from fastapi import HTTPException, UploadFile, status

MAX_PHOTOS = 5
MAX_PHOTO_MB = 10
IMAGE_SIGNATURES = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")


async def check_photos(photos: list[UploadFile]) -> None:
    """Phones send HEIC under any name and type, so the format is told by the first bytes."""
    if len(photos) > MAX_PHOTOS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Не больше {MAX_PHOTOS} фото за раз")
    for photo in photos:
        if (photo.size or 0) > MAX_PHOTO_MB * 1024 * 1024:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, f"Фото больше {MAX_PHOTO_MB} МБ: {photo.filename}"
            )
        head = await photo.read(8)
        await photo.seek(0)
        if not head.startswith(IMAGE_SIGNATURES):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, f"Нужно фото в JPEG или PNG: {photo.filename}"
            )
