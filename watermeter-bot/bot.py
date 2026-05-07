import asyncio
import logging
import os
import re

from telegram import Update, ReplyKeyboardMarkup, ReplyKeyboardRemove
from telegram.ext import (
    Application,
    CommandHandler,
    ConversationHandler,
    MessageHandler,
    filters,
    ContextTypes,
)

import ocr
import proxy
import profile as prof
import server

logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
APP_BASE_URL = os.environ.get("APP_BASE_URL", "http://localhost:8080").rstrip("/")

# Conversation states
(
    SETUP_FIRST,
    SETUP_LAST,
    SETUP_APT,
    REPORT_COLD_PHOTO,
    REPORT_COLD_CONFIRM,
    REPORT_HOT_PHOTO,
    REPORT_HOT_CONFIRM,
) = range(7)

# Context data keys
_COLD = "cold_reading"
_HOT = "hot_reading"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _is_valid_reading(text: str) -> bool:
    return bool(re.fullmatch(r"\d{1,7}\.\d{3}", text.strip()))


async def _download_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bytes:
    photo = update.message.photo[-1]  # largest resolution
    file = await context.bot.get_file(photo.file_id)
    return await file.download_as_bytearray()


def _format_ocr_message(label: str, result: ocr.OcrResult) -> tuple[str, str | None]:
    """
    Returns (bot_message, reading_or_None).
    reading_or_None is the extracted value if we have one, else None.
    """
    if result.value and result.confident:
        msg = (
            f"{label} Lugesin: *{result.value}*\n\n"
            "Kas õige? Vasta *JAH* või kirjuta õige number (nt `921.530`)."
        )
        return msg, result.value

    if result.value and not result.confident:
        msg = (
            f"{label} Lugesin (ebaselge foto — kontrolli hoolikalt): *{result.value}* ⚠️\n\n"
            "Kas õige? Vasta *JAH* või kirjuta õige number (nt `921.530`)."
        )
        return msg, result.value

    msg = (
        f"{label} Ei suutnud fotolt numbrit lugeda.\n\n"
        "Kirjuta number käsitsi (nt `921.530`):"
    )
    return msg, None


# ---------------------------------------------------------------------------
# /start → profile setup
# ---------------------------------------------------------------------------

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if prof.profile_exists():
        p = prof.load_profile()
        await update.message.reply_text(
            f"Tere! Profiil on juba seadistatud:\n"
            f"Nimi: {p['first_name']} {p['last_name']}\n"
            f"Korter: {p['apartment']}\n\n"
            "Saada /report, et alustada näitude sisestamist.\n"
            "Saada /profile, et profiili muuta."
        )
        return ConversationHandler.END

    await update.message.reply_text(
        "Tere tulemast veemõõtja botisse!\n\n"
        "Esmalt seadistame profiili. Sisesta oma *eesnimi*:",
        parse_mode="Markdown",
        reply_markup=ReplyKeyboardRemove(),
    )
    return SETUP_FIRST


async def setup_first(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["first_name"] = update.message.text.strip()
    await update.message.reply_text("Sisesta oma *perenimi*:", parse_mode="Markdown")
    return SETUP_LAST


async def setup_last(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["last_name"] = update.message.text.strip()
    await update.message.reply_text("Sisesta oma *korteri number*:", parse_mode="Markdown")
    return SETUP_APT


async def setup_apt(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    apt = update.message.text.strip()
    data = {
        "first_name": context.user_data["first_name"],
        "last_name":  context.user_data["last_name"],
        "apartment":  apt,
    }
    prof.save_profile(data)
    await update.message.reply_text(
        f"Profiil salvestatud!\n"
        f"{data['first_name']} {data['last_name']}, korter {apt}\n\n"
        "Saada /report, kui tahad näidud sisestada.",
        reply_markup=ReplyKeyboardRemove(),
    )
    return ConversationHandler.END


# ---------------------------------------------------------------------------
# /profile — view / re-setup
# ---------------------------------------------------------------------------

async def cmd_profile(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if prof.profile_exists():
        p = prof.load_profile()
        await update.message.reply_text(
            f"Praegune profiil:\n"
            f"Nimi: {p['first_name']} {p['last_name']}\n"
            f"Korter: {p['apartment']}\n\n"
            "Muutmiseks saada /start uuesti."
        )
    else:
        await update.message.reply_text("Profiil puudub. Saada /start.")
    return ConversationHandler.END


# ---------------------------------------------------------------------------
# /report — meter reading flow
# ---------------------------------------------------------------------------

async def cmd_report(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not prof.profile_exists():
        await update.message.reply_text(
            "Profiil on seadistamata. Saada /start esmalt."
        )
        return ConversationHandler.END

    context.user_data.pop(_COLD, None)
    context.user_data.pop(_HOT, None)

    await update.message.reply_text(
        "Alustame näitude sisestamist.\n\n"
        "Saada foto *KÜLMA vee* mõõtjast ❄️\n\n"
        "_Nipp: hoia telefoni otse mõõtja ees, et numbrid oleksid selgelt näha._",
        parse_mode="Markdown",
        reply_markup=ReplyKeyboardRemove(),
    )
    return REPORT_COLD_PHOTO


async def cold_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text("Töötlen fotot... ⏳")
    try:
        image_bytes = await _download_photo(update, context)
        result = ocr.read_meter(bytes(image_bytes))
    except Exception as e:
        logger.exception("OCR error on cold photo")
        await update.message.reply_text(
            "Foto töötlemisel tekkis viga. Proovi uuesti saata."
        )
        return REPORT_COLD_PHOTO

    msg, reading = _format_ocr_message("❄️ *Külm vesi.*", result)
    context.user_data[_COLD] = reading
    await update.message.reply_text(msg, parse_mode="Markdown")
    return REPORT_COLD_CONFIRM


async def cold_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip().upper()

    if text == "JAH" and context.user_data.get(_COLD):
        pass  # reading already stored
    elif re.fullmatch(r"\d{1,7}[.,]\d{1,3}", update.message.text.strip()):
        value = update.message.text.strip().replace(",", ".")
        # normalise to NNN.NNN
        parts = value.split(".")
        context.user_data[_COLD] = f"{int(parts[0])}.{parts[1].ljust(3, '0')[:3]}"
    elif text == "JAH" and not context.user_data.get(_COLD):
        await update.message.reply_text(
            "Lugemine ebaõnnestus. Kirjuta number käsitsi (nt `123.456`):",
            parse_mode="Markdown",
        )
        return REPORT_COLD_CONFIRM
    else:
        await update.message.reply_text(
            "Ei saanud aru. Vasta *JAH* või kirjuta number (nt `123.456`):",
            parse_mode="Markdown",
        )
        return REPORT_COLD_CONFIRM

    cold = context.user_data[_COLD]
    await update.message.reply_text(
        f"❄️ Külm vesi: *{cold}* — salvestatud.\n\n"
        "Nüüd saada foto *SOE vee* mõõtjast 🔥\n\n"
        "_Nipp: foto tehes hoia telefoni otse mõõtja ees._",
        parse_mode="Markdown",
    )
    return REPORT_HOT_PHOTO


async def hot_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text("Töötlen fotot... ⏳")
    try:
        image_bytes = await _download_photo(update, context)
        result = ocr.read_meter(bytes(image_bytes))
    except Exception as e:
        logger.exception("OCR error on hot photo")
        await update.message.reply_text(
            "Foto töötlemisel tekkis viga. Proovi uuesti saata."
        )
        return REPORT_HOT_PHOTO

    msg, reading = _format_ocr_message("🔥 *Soe vesi.*", result)
    context.user_data[_HOT] = reading
    await update.message.reply_text(msg, parse_mode="Markdown")
    return REPORT_HOT_CONFIRM


async def hot_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip().upper()

    if text == "JAH" and context.user_data.get(_HOT):
        pass
    elif re.fullmatch(r"\d{1,7}[.,]\d{1,3}", update.message.text.strip()):
        value = update.message.text.strip().replace(",", ".")
        parts = value.split(".")
        context.user_data[_HOT] = f"{int(parts[0])}.{parts[1].ljust(3, '0')[:3]}"
    elif text == "JAH" and not context.user_data.get(_HOT):
        await update.message.reply_text(
            "Lugemine ebaõnnestus. Kirjuta number käsitsi (nt `921.530`):",
            parse_mode="Markdown",
        )
        return REPORT_HOT_CONFIRM
    else:
        await update.message.reply_text(
            "Ei saanud aru. Vasta *JAH* või kirjuta number (nt `921.530`):",
            parse_mode="Markdown",
        )
        return REPORT_HOT_CONFIRM

    cold = context.user_data[_COLD]
    hot  = context.user_data[_HOT]
    p    = prof.load_profile()

    await update.message.reply_text("Koostan vormi... ⏳")

    html = proxy.build_prefilled_page(p, cold, hot)
    if html is None:
        await update.message.reply_text(
            "Ei suutnud sutiste33.ee vormi laadida.\n\n"
            f"Sisesta käsitsi:\n"
            f"❄️ Külm vesi: *{cold}*\n"
            f"🔥 Soe vesi: *{hot}*\n"
            f"⛽ Gaas: *0*",
            parse_mode="Markdown",
        )
        return ConversationHandler.END

    token = proxy.store_form(html)
    link = f"{APP_BASE_URL}/form/{token}"

    await update.message.reply_text(
        f"Vorm on valmis! ✅\n\n"
        f"Näidud:\n"
        f"  ❄️ Külm vesi: *{cold}*\n"
        f"  🔥 Soe vesi: *{hot}*\n"
        f"  ⛽ Gaas: *0*\n\n"
        f"Ava link, kontrolli numbrid ja vajuta *SAADA*:\n"
        f"{link}\n\n"
        f"_(Link aegub 15 minuti pärast)_",
        parse_mode="Markdown",
    )
    return ConversationHandler.END


# ---------------------------------------------------------------------------
# Cancel / fallback
# ---------------------------------------------------------------------------

async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text(
        "Tühistatud. Saada /report uuesti alustamiseks.",
        reply_markup=ReplyKeyboardRemove(),
    )
    return ConversationHandler.END


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    server.start()

    app_builder = Application.builder().token(TOKEN)
    application = app_builder.build()

    setup_conv = ConversationHandler(
        entry_points=[CommandHandler("start", cmd_start)],
        states={
            SETUP_FIRST: [MessageHandler(filters.TEXT & ~filters.COMMAND, setup_first)],
            SETUP_LAST:  [MessageHandler(filters.TEXT & ~filters.COMMAND, setup_last)],
            SETUP_APT:   [MessageHandler(filters.TEXT & ~filters.COMMAND, setup_apt)],
        },
        fallbacks=[CommandHandler("cancel", cmd_cancel)],
    )

    report_conv = ConversationHandler(
        entry_points=[CommandHandler("report", cmd_report)],
        states={
            REPORT_COLD_PHOTO:   [MessageHandler(filters.PHOTO, cold_photo)],
            REPORT_COLD_CONFIRM: [MessageHandler(filters.TEXT & ~filters.COMMAND, cold_confirm)],
            REPORT_HOT_PHOTO:    [MessageHandler(filters.PHOTO, hot_photo)],
            REPORT_HOT_CONFIRM:  [MessageHandler(filters.TEXT & ~filters.COMMAND, hot_confirm)],
        },
        fallbacks=[CommandHandler("cancel", cmd_cancel)],
    )

    application.add_handler(setup_conv)
    application.add_handler(report_conv)
    application.add_handler(CommandHandler("profile", cmd_profile))

    logger.info("Bot starting...")
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
