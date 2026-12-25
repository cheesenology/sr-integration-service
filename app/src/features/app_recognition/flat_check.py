"""Is the act about the flat Buildest named."""

import re
from dataclasses import dataclass
from enum import StrEnum

from .reading import ActReading

OTHER_FLAT = "Возможно, это другая квартира"
FLAT_NOT_CHECKED = "Не удалось сверить квартиру с листом, проверьте сами"


class FlatCheck(StrEnum):
    SAME = "SAME"
    OTHER = "OTHER"
    NOT_CHECKED = "NOT_CHECKED"


@dataclass(frozen=True)
class Flat:
    resident: str
    entrance: str
    floor: str
    flat: str


def check_flat(flat: Flat | None, reading: ActReading) -> tuple[FlatCheck, str | None]:
    """The result and the warning for a person. `flat` is None when the GUID is not in the database."""
    on_the_act = f"На листе: «{reading.object_text or '—'}», " + _place(
        reading.entrance, reading.floor, reading.flat
    )
    if flat is None:
        return FlatCheck.NOT_CHECKED, f"{FLAT_NOT_CHECKED}. {on_the_act}"
    checks = [
        _same(reading.entrance, flat.entrance),
        _same(reading.floor, flat.floor),
        _same(reading.flat, flat.flat),
    ]
    # An unread name alone is not a reason to warn when all three numbers are right.
    if all(checks) and reading.object_matches is not False:
        return FlatCheck.SAME, None
    if False in checks or reading.object_matches is False:
        check, warning = FlatCheck.OTHER, OTHER_FLAT
    else:
        check, warning = FlatCheck.NOT_CHECKED, FLAT_NOT_CHECKED
    chosen = f"Выбрана: {flat.resident}, " + _place(flat.entrance, flat.floor, flat.flat)
    return check, f"{warning}. {chosen}. {on_the_act}"


def _place(entrance: str | None, floor: str | None, flat: str | None) -> str:
    return f"подъезд {entrance or '—'}, этаж {floor or '—'}, кв. {flat or '—'}"


def _same(on_the_act: str | None, in_database: str) -> bool | None:
    """None — not read. A flat has two numbers at times, «100(312)», and an act has either of them."""
    written = _numbers(on_the_act or "")
    return written <= _numbers(in_database) if written else None


def _numbers(text: str) -> set[int]:
    return {int(number) for number in re.findall(r"\d+", text)}
