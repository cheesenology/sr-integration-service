"""Images Composer reads: every photo whole plus its enlarged bands. Handwriting on a whole page is
small, and the notes often go on under the signatures, at the very bottom."""

import cv2
import numpy as np

PAGE_SIDE = 2000
BAND_WIDTH = 1600
# Header, notes, bottom of the sheet; they overlap, so a line on a seam is whole in one of them.
BANDS = ((0.0, 0.4), (0.5, 0.8), (0.7, 1.0))
JPEG_QUALITY = 92
# A black or a white picture uploaded instead of the act has almost no contrast; a photo of a sheet
# has 30 and more.
BLANK_CONTRAST = 6.0


class UnreadablePhotoError(Exception):
    """The file starts like an image, but does not open."""


def build_act_images(photos: list[bytes]) -> list[bytes]:
    """JPEGs for Composer, four per photo. Blank photos are left out: an empty list means no act."""
    images: list[bytes] = []
    for photo in photos:
        # imdecode also turns the picture as the phone's EXIF tells.
        page = cv2.imdecode(np.frombuffer(photo, np.uint8), cv2.IMREAD_COLOR)
        if page is None:
            raise UnreadablePhotoError
        if is_blank(page):
            continue
        height = page.shape[0]
        images.append(_jpeg(_shrink(page)))
        images.extend(
            _jpeg(_to_width(page[int(height * top) : int(height * bottom)], BAND_WIDTH))
            for top, bottom in BANDS
        )
    return images


def is_blank(page: np.ndarray) -> bool:
    small = cv2.resize(page, (200, 200), interpolation=cv2.INTER_AREA)
    return float(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).std()) < BLANK_CONTRAST


def images_text(photos: int) -> str:
    """How the prompt tells what the pictures are."""
    parts = (
        "лист целиком, затем три его части крупно с нахлёстом сверху вниз: шапка, примечания, "
        "низ листа. Одно и то же замечание может быть видно на двух картинках — не повторяй его."
    )
    if photos == 1:
        return f"Картинки: {parts}"
    return (
        f"Это {photos} фото. Для каждого по четыре картинки подряд: {parts} "
        "Обычно это части или страницы одного акта: шапка может быть на одном фото, а замечания "
        "на другом, просмотри все."
    )


def _shrink(image: np.ndarray) -> np.ndarray:
    scale = PAGE_SIDE / max(image.shape[:2])
    if scale >= 1:
        return image
    return cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)


def _to_width(image: np.ndarray, width: int) -> np.ndarray:
    scale = width / image.shape[1]
    interpolation = cv2.INTER_AREA if scale < 1 else cv2.INTER_LANCZOS4
    return cv2.resize(image, None, fx=scale, fy=scale, interpolation=interpolation)


def _jpeg(image: np.ndarray) -> bytes:
    return cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])[1].tobytes()
