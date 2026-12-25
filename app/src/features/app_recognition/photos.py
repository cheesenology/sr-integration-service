from fastapi import HTTPException, UploadFile, status

MAX_PHOTOS = 5
MAX_PHOTO_MB = 10
# A small file can unpack into gigabytes; phones take pictures of 12–50 megapixels.
MAX_MEGAPIXELS = 60
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
IMAGE_SIGNATURES = (b"\xff\xd8\xff", PNG_SIGNATURE)


async def read_photos(photos: list[UploadFile]) -> list[bytes]:
    """Phones send HEIC under any name and type, so the format is told by the first bytes."""
    if len(photos) > MAX_PHOTOS:
        raise _refused(f"Не больше {MAX_PHOTOS} фото за раз")
    contents = []
    for photo in photos:
        if (photo.size or 0) > MAX_PHOTO_MB * 1024 * 1024:
            raise _refused(f"Фото больше {MAX_PHOTO_MB} МБ: {photo.filename}")
        content = await photo.read()
        if not content.startswith(IMAGE_SIGNATURES):
            raise _refused(f"Нужно фото в JPEG или PNG: {photo.filename}")
        if _pixels(content) > MAX_MEGAPIXELS * 1_000_000:
            raise _refused(f"Слишком большое разрешение фото: {photo.filename}")
        contents.append(content)
    return contents


def _pixels(content: bytes) -> int:
    """By the header, without unpacking; 0 for a broken file, which decoding refuses later."""
    if content.startswith(PNG_SIGNATURE):
        return int.from_bytes(content[16:20]) * int.from_bytes(content[20:24])
    # JPEG is a chain of segments: FF, marker, two bytes of length. The size is in the frame header.
    position = 2
    while position + 9 <= len(content) and content[position] == 0xFF:
        marker = content[position + 1]
        if marker == 0xFF:  # padding
            position += 1
            continue
        if 0xC0 <= marker <= 0xCF and marker not in {0xC4, 0xC8, 0xCC}:
            height = int.from_bytes(content[position + 5 : position + 7])
            return height * int.from_bytes(content[position + 7 : position + 9])
        position += 2 + int.from_bytes(content[position + 2 : position + 4])
    return 0


def _refused(text: str) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, text)
