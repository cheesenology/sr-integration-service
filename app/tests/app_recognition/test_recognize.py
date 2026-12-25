"""POST /api/v1/app_recognition/recognize: the contract the mobile app of Buildest is built on."""

import base64
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from src.config import app_recognition_auth_config, app_recognition_config
from src.features.app_recognition.photos import MAX_PHOTO_MB, MAX_PHOTOS
from src.main import app

URL = "/api/v1/app_recognition/recognize"
PASSWORD = "app-secret"
FLAT_GUID = "11111111-1111-4111-8111-111111111111"
JPEG = b"\xff\xd8\xff\xe0photo"
PNG = b"\x89PNG\r\n\x1a\nphoto"
HEIC = b"\x00\x00\x00\x18ftypheic"

type Files = list[tuple[str, tuple[str, bytes, str]]]


@pytest.fixture(autouse=True)
def settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app_recognition_auth_config, "username", "buildest")
    monkeypatch.setattr(app_recognition_auth_config, "password", PASSWORD)
    monkeypatch.setattr(app_recognition_config, "stub_flat_guid", FLAT_GUID)


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


def auth(password: str | None = None) -> dict[str, str]:
    token = base64.b64encode(f"buildest:{password or PASSWORD}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def photos(*contents: bytes) -> Files:
    return [("photos", ("act.jpg", content, "image/jpeg")) for content in contents]


async def test_requires_basic_auth(client: AsyncClient) -> None:
    assert (await client.post(URL, files=photos(JPEG))).status_code == 401
    wrong = await client.post(URL, files=photos(JPEG), headers=auth("wrong"))
    assert wrong.status_code == 401


async def test_not_configured_credentials_mean_503(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_recognition_auth_config, "password", "")
    assert (await client.post(URL, files=photos(JPEG), headers=auth())).status_code == 503


async def test_recognized_by_default(client: AsyncClient) -> None:
    response = await client.post(URL, files=photos(JPEG, PNG), headers=auth())
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"flat_guid", "message", "remarks"}
    assert body["flat_guid"] == FLAT_GUID
    assert body["message"] is None
    assert [remark["type_code"] for remark in body["remarks"]] == [200, 100, None]
    assert all(remark["text"].startswith("[ТЕСТ]") for remark in body["remarks"])


async def test_flat_not_found_still_returns_remarks(client: AsyncClient) -> None:
    response = await client.post(f"{URL}?stub=flat_not_found", files=photos(JPEG), headers=auth())
    body = response.json()
    assert body["flat_guid"] is None
    assert body["message"].startswith("Квартира не найдена")
    assert len(body["remarks"]) == 3


@pytest.mark.parametrize(("case", "flat"), [("no_remarks", FLAT_GUID), ("not_an_act", None)])
async def test_nothing_to_create(client: AsyncClient, case: str, flat: str | None) -> None:
    response = await client.post(f"{URL}?stub={case}", files=photos(JPEG), headers=auth())
    body = response.json()
    assert (body["flat_guid"], body["remarks"]) == (flat, [])
    assert body["message"]


@pytest.mark.parametrize(
    ("files", "text"),
    [
        (photos(HEIC), "JPEG или PNG"),
        (photos(b""), "JPEG или PNG"),
        (photos(*[JPEG] * (MAX_PHOTOS + 1)), "Не больше"),
        (photos(JPEG + b"0" * MAX_PHOTO_MB * 1024 * 1024), "Фото больше"),
    ],
)
async def test_wrong_photos(client: AsyncClient, files: Files, text: str) -> None:
    response = await client.post(URL, files=files, headers=auth())
    assert response.status_code == 400
    assert text in response.json()["detail"]


async def test_photo_is_required(client: AsyncClient) -> None:
    assert (await client.post(URL, headers=auth())).status_code == 422
