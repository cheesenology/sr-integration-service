from enum import IntEnum

from pydantic import Field

from src.schema import BaseSchema


class RemarkCode(IntEnum):
    """Main remark types of Smart Remont (`grt_remake_type_tab`, group MAIN)."""

    PAINTING = 100
    PLUMBING = 200
    ELECTRICITY = 300
    DOORS = 400
    TILES = 500
    LAMINATE = 600
    SMART_HOME = 700
    FURNITURE = 800


class AppRemark(BaseSchema):
    type_code: RemarkCode | None = Field(
        description=(
            "Вид работ: 100 Малярные работы, 200 Сантехника, 300 Электрика, 400 Двери, 500 Кафель, "
            "600 Ламинат, 700 Умный дом, 800 Мебель. null — не подходит ни один, вид выбирает человек."
        )
    )
    text: str = Field(description="Текст замечания с листа.")


class AppRecognitionResult(BaseSchema):
    message: str | None = Field(
        description=(
            "Сообщение для человека: лист, возможно, от другой квартиры, на фото нет акта, "
            "замечаний нет. null — предупреждать не о чем."
        )
    )
    remarks: list[AppRemark] = Field(
        description="Замечания с листа. Отдаются и тогда, когда лист, возможно, от другой квартиры."
    )
