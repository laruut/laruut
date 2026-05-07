import re
import cv2
import numpy as np
import pytesseract
from dataclasses import dataclass
from typing import Optional


@dataclass
class OcrResult:
    value: Optional[str]   # formatted reading e.g. "921.530", or None
    raw: str               # raw pytesseract output for debugging
    confident: bool        # True if 8-digit sequence was found cleanly


def _perspective_correct(gray: np.ndarray) -> np.ndarray:
    """Try to find the rectangular meter display and warp it flat."""
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blurred, 50, 150)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contours = sorted(contours, key=cv2.contourArea, reverse=True)

    for cnt in contours[:10]:
        peri = cv2.arcLength(cnt, True)
        approx = cv2.approxPolyDP(cnt, 0.02 * peri, True)
        if len(approx) == 4:
            area = cv2.contourArea(approx)
            # must be at least 5% of total image area to be the display
            if area < gray.shape[0] * gray.shape[1] * 0.05:
                continue
            pts = approx.reshape(4, 2).astype(np.float32)
            # order: top-left, top-right, bottom-right, bottom-left
            s = pts.sum(axis=1)
            diff = np.diff(pts, axis=1)
            ordered = np.array([
                pts[np.argmin(s)],
                pts[np.argmin(diff)],
                pts[np.argmax(s)],
                pts[np.argmax(diff)],
            ], dtype=np.float32)
            w = int(max(
                np.linalg.norm(ordered[1] - ordered[0]),
                np.linalg.norm(ordered[2] - ordered[3]),
            ))
            h = int(max(
                np.linalg.norm(ordered[3] - ordered[0]),
                np.linalg.norm(ordered[2] - ordered[1]),
            ))
            if w < 50 or h < 10:
                continue
            dst = np.array([[0, 0], [w, 0], [w, h], [0, h]], dtype=np.float32)
            M = cv2.getPerspectiveTransform(ordered, dst)
            return cv2.warpPerspective(gray, M, (w, h))

    return gray  # no suitable rectangle found


def _enhance(gray: np.ndarray) -> np.ndarray:
    """Upscale, sharpen, CLAHE, and binarize."""
    # Upscale if too small — Tesseract needs at least ~300 DPI equivalent
    if gray.shape[1] < 800:
        scale = 800 / gray.shape[1]
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)

    # CLAHE — adaptive contrast, handles uneven lighting from glass reflections
    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
    gray = clahe.apply(gray)

    # Unsharp mask — partially reverses blur
    blurred = cv2.GaussianBlur(gray, (0, 0), 3)
    gray = cv2.addWeighted(gray, 1.5, blurred, -0.5, 0)

    # Otsu binarization
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

    # Morphological close — reconnect broken digit strokes
    kernel = np.ones((2, 2), np.uint8)
    binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel)

    return binary


def _run_tesseract(img: np.ndarray, psm: int) -> str:
    config = f"--psm {psm} --oem 3 -c tessedit_char_whitelist=0123456789."
    return pytesseract.image_to_string(img, config=config).strip()


def _parse_reading(text: str) -> Optional[str]:
    """
    Extract a meter reading from OCR text and format it as NNN.NNN.
    Meter displays show 8 digits total, last 3 are decimals: 00921530 → 921.530
    """
    # Remove all non-digit characters for the main search
    digits_only = re.sub(r"[^\d]", "", text)

    # Prefer an 8-digit sequence (full meter display)
    m = re.search(r"\d{8}", digits_only)
    if m:
        raw = m.group()
        integer_part = str(int(raw[:5]))  # strip leading zeros
        decimal_part = raw[5:]
        return f"{integer_part}.{decimal_part}"

    # Accept 5-8 digits with an embedded dot (user may have cropped the display)
    m = re.search(r"(\d{3,7})\.(\d{3})", text)
    if m:
        integer_part = str(int(m.group(1)))
        return f"{integer_part}.{m.group(2)}"

    # Accept any 5+ digit run as a last resort (uncertain)
    m = re.search(r"\d{5,}", digits_only)
    if m:
        raw = m.group()
        if len(raw) >= 3:
            return f"{int(raw[:-3])}.{raw[-3:]}"

    return None


def read_meter(image_bytes: bytes) -> OcrResult:
    """
    Main entry point. Returns an OcrResult with the formatted reading.
    image_bytes: raw JPEG/PNG bytes downloaded from Telegram.
    """
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        return OcrResult(value=None, raw="", confident=False)

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    # Stage 1: perspective correction (best effort)
    try:
        gray = _perspective_correct(gray)
    except Exception:
        pass

    # Stage 2: enhancement
    enhanced = _enhance(gray)

    # Stage 3: three OCR attempts with different page segmentation modes
    results = []
    for psm in (7, 6, 13):
        try:
            text = _run_tesseract(enhanced, psm)
            reading = _parse_reading(text)
            results.append((reading, text))
        except Exception:
            results.append((None, ""))

    # Pick the first attempt that produced a clean 8-digit result
    for reading, raw in results:
        if reading and "." in reading:
            parts = reading.split(".")
            # 8-digit result: integer part is 5 meaningful chars, decimal 3
            confident = len(parts[1]) == 3 and len(re.sub(r"\D", "", reading)) >= 6
            return OcrResult(value=reading, raw=raw, confident=confident)

    # Nothing clean — return best partial result if any
    for reading, raw in results:
        if reading:
            return OcrResult(value=reading, raw=raw, confident=False)

    raw_all = " | ".join(r for _, r in results if r)
    return OcrResult(value=None, raw=raw_all, confident=False)
