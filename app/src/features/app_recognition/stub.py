"""Ready answers while the recognition is being built: the mobile app of Buildest is developed
against them. The photo is not read. Texts are marked as a test, so that a remark created from
them by accident is visible."""

from enum import StrEnum

from src.config import app_recognition_config

from .schemas import AppRecognitionResult, AppRemark, RemarkCode


class StubCase(StrEnum):
    RECOGNIZED = "recognized"
    FLAT_NOT_FOUND = "flat_not_found"
    NO_REMARKS = "no_remarks"
    NOT_AN_ACT = "not_an_act"


REMARKS = [
    AppRemark(type_code=RemarkCode.PLUMBING, text="[ТЕСТ] Кухня: труба слива лежит на полу"),
    AppRemark(type_code=RemarkCode.PAINTING, text="[ТЕСТ] Кухня: заделать дыру в стене"),
    AppRemark(type_code=None, text="[ТЕСТ] Спальня: не закрывается окно"),
]


def stub_answer(case: StubCase) -> AppRecognitionResult:
    flat_guid = app_recognition_config.stub_flat_guid
    match case:
        case StubCase.RECOGNIZED:
            return AppRecognitionResult(flat_guid=flat_guid, message=None, remarks=REMARKS)
        case StubCase.FLAT_NOT_FOUND:
            return AppRecognitionResult(
                flat_guid=None,
                message="Квартира не найдена. На листе: «OIU 1», подъезд 6, этаж 3, кв. 195",
                remarks=REMARKS,
            )
        case StubCase.NO_REMARKS:
            return AppRecognitionResult(
                flat_guid=flat_guid, message="На листе нет замечаний", remarks=[]
            )
        case StubCase.NOT_AN_ACT:
            return AppRecognitionResult(
                flat_guid=None, message="На фото не видно акта приёма-передачи", remarks=[]
            )
