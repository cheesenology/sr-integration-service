from enum import IntEnum
from uuid import UUID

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
    flat_guid: UUID | None = Field(
        description="GUID квартиры в BI. null — квартира не определена, её выбирает человек."
    )
    message: str | None = Field(
        description=(
            "Сообщение для человека: квартира не найдена, на фото нет акта, замечаний нет. "
            "null — всё определено."
        )
    )
    remarks: list[AppRemark] = Field(
        description="Замечания с листа. Отдаются и тогда, когда квартира не найдена."
    )
