"""Ready answers while APP_RECOGNITION_LIVE is off: the mobile app of Buildest is developed
against them. The photo is not read. Texts are marked as a test, so that a remark created from
them by accident is visible."""

from enum import StrEnum

from .schemas import AppRecognitionResult, AppRemark, RemarkCode


class StubCase(StrEnum):
    RECOGNIZED = "recognized"
    OTHER_FLAT = "other_flat"
    NO_REMARKS = "no_remarks"
    NOT_AN_ACT = "not_an_act"


REMARKS = [
    AppRemark(type_code=RemarkCode.PLUMBING, text="[ТЕСТ] Кухня: труба слива лежит на полу"),
    AppRemark(type_code=RemarkCode.PAINTING, text="[ТЕСТ] Кухня: заделать дыру в стене"),
    AppRemark(type_code=None, text="[ТЕСТ] Спальня: не закрывается окно"),
]


def stub_answer(case: StubCase) -> AppRecognitionResult:
    match case:
        case StubCase.RECOGNIZED:
            return AppRecognitionResult(message=None, remarks=REMARKS)
        case StubCase.OTHER_FLAT:
            return AppRecognitionResult(
                message=(
                    "Возможно, это другая квартира. "
                    "Выбрана: OIU, подъезд 6, этаж 3, кв. 190. "
                    "На листе: «OIU 1», подъезд 6, этаж 3, кв. 195"
                ),
                remarks=REMARKS,
            )
        case StubCase.NO_REMARKS:
            return AppRecognitionResult(message="На листе нет замечаний", remarks=[])
        case StubCase.NOT_AN_ACT:
            return AppRecognitionResult(message="На фото не видно акта приёма-передачи", remarks=[])
