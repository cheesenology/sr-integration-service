import io

import cv2
import numpy as np
import pytest
from fastapi import HTTPException, UploadFile

from src.features.app_recognition.photos import _pixels, read_photos


@pytest.mark.parametrize("extension", [".jpg", ".png"])
async def test_huge_resolution_is_refused_before_unpacking(extension: str) -> None:
    huge = cv2.imencode(extension, np.full((9000, 9000), 255, np.uint8))[1].tobytes()
    assert len(huge) < 2 * 1024 * 1024
    with pytest.raises(HTTPException) as failure:
        await read_photos([UploadFile(io.BytesIO(huge), filename="act", size=len(huge))])
    assert failure.value.status_code == 400
    assert "разрешение" in failure.value.detail


@pytest.mark.parametrize("extension", [".jpg", ".png"])
def test_pixels_by_the_header(extension: str) -> None:
    image = cv2.imencode(extension, np.zeros((300, 200, 3), np.uint8))[1].tobytes()
    assert _pixels(image) == 60_000


@pytest.mark.parametrize(
    "content", [b"\xff\xd8\xff", b"\xff\xd8\xff\xe0\x00\x00", b"\x89PNG\r\n\x1a\n"]
)
def test_broken_header(content: bytes) -> None:
    assert _pixels(content) == 0
