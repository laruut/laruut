import secrets
import time
from typing import Optional
import requests
from bs4 import BeautifulSoup

FORM_URL = "https://sutiste33.ee/"
LINK_TTL = 900  # seconds (15 minutes)

# token → (html: str, expires_at: float)
_store: dict[str, tuple[str, float]] = {}

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 13; Pixel 7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Mobile Safari/537.36"
    )
}

# Mapping from Estonian field label keywords to profile/reading keys
_LABEL_MAP = {
    "eesnimi":  "first_name",
    "perenimi": "last_name",
    "korter":   "apartment",
    "külm":     "cold",
    "soe":      "hot",
    "gaas":     "gas",
}


def _fill_inputs(soup: BeautifulSoup, values: dict[str, str]) -> None:
    """
    Match <input>/<textarea> elements to values via their associated <label> text.
    Tries three strategies in order: aria-labelledby, for= attribute, preceding sibling text.
    """
    inputs = soup.find_all(["input", "textarea"])
    for inp in inputs:
        if inp.get("type") in ("submit", "hidden", "button"):
            continue

        label_text = ""

        # Strategy 1: explicit <label for="id">
        inp_id = inp.get("id") or inp.get("name", "")
        if inp_id:
            label_tag = soup.find("label", {"for": inp_id})
            if label_tag:
                label_text = label_tag.get_text(" ", strip=True).lower()

        # Strategy 2: wrapping <label>
        if not label_text:
            parent = inp.find_parent("label")
            if parent:
                label_text = parent.get_text(" ", strip=True).lower()

        # Strategy 3: nearest preceding text node / sibling
        if not label_text:
            prev = inp.find_previous(string=True)
            if prev:
                label_text = prev.strip().lower()

        for keyword, field_key in _LABEL_MAP.items():
            if keyword in label_text and field_key in values:
                inp["value"] = values[field_key]
                break


def build_prefilled_page(profile: dict, cold: str, hot: str) -> Optional[str]:
    """
    Fetch the real sutiste33.ee form, pre-fill all fields, return modified HTML.
    Returns None if the page could not be fetched.
    """
    try:
        resp = requests.get(FORM_URL, headers=_HEADERS, timeout=15)
        resp.raise_for_status()
    except requests.RequestException:
        return None

    soup = BeautifulSoup(resp.text, "html.parser")

    # Rewrite form action to absolute URL so the browser POSTs to the right place
    form = soup.find("form")
    if form:
        action = form.get("action", "")
        if not action.startswith("http"):
            base = FORM_URL.rstrip("/")
            form["action"] = base + ("/" if not action.startswith("/") else "") + action

    values = {
        "first_name": profile.get("first_name", ""),
        "last_name":  profile.get("last_name", ""),
        "apartment":  profile.get("apartment", ""),
        "cold":       cold,
        "hot":        hot,
        "gas":        "0",
    }
    _fill_inputs(soup, values)

    # Inject a small banner so the user knows this is a pre-filled helper page
    banner_html = (
        '<div style="background:#1a73e8;color:#fff;padding:12px 16px;'
        'font-family:sans-serif;font-size:14px;text-align:center;">'
        "Veemõõtja bot — kontrolli numbrid ja vajuta <strong>SAADA</strong>"
        "</div>"
    )
    body = soup.find("body")
    if body:
        body.insert(0, BeautifulSoup(banner_html, "html.parser"))

    return str(soup)


def store_form(html: str) -> str:
    """Store pre-filled HTML, return a random token."""
    _purge_expired()
    token = secrets.token_urlsafe(12)
    _store[token] = (html, time.monotonic() + LINK_TTL)
    return token


def retrieve_form(token: str) -> Optional[str]:
    """Return stored HTML for token, or None if expired/missing."""
    entry = _store.get(token)
    if not entry:
        return None
    html, expires_at = entry
    if time.monotonic() > expires_at:
        del _store[token]
        return None
    return html


def _purge_expired() -> None:
    now = time.monotonic()
    expired = [t for t, (_, exp) in _store.items() if now > exp]
    for t in expired:
        del _store[t]
