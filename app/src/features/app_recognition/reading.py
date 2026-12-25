"""What Composer read on the act, checked before it is used."""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from .schemas import AppRemark, RemarkCode

# Two readings of one act share 69–100 % of the handwriting; a made-up one shared 9–15 % with the rest.
SAME_NOTES = 0.6


class BadReadingError(Exception):
    """The answer cannot be trusted: no JSON, or remarks without the text they come from."""


@dataclass(frozen=True)
class ActReading:
    is_act: bool
    different_acts: bool
    object_text: str | None
    object_matches: bool | None
    entrance: str | None
    floor: str | None
    flat: str | None
    notes: str
    remarks: list[AppRemark]


def act_reading(data: dict[str, Any] | None) -> ActReading:
    if data is None:
        raise BadReadingError("ответ без JSON")
    remarks = [
        AppRemark(type_code=_type_code(item.get("type_code")), text=text)
        for item in _dicts(data.get("remarks"))
        if (text := _text(item.get("text")))
    ]
    # The agent first copies the handwriting into `notes`, and makes remarks only from them.
    notes = _letters(data.get("notes"))
    if remarks and not notes:
        raise BadReadingError("замечания без текста с листа")
    return ActReading(
        is_act=data.get("is_act") is True,
        different_acts=data.get("different_acts") is True,
        object_text=_text(data.get("object_text")),
        object_matches=matches if isinstance(matches := data.get("object_matches"), bool) else None,
        entrance=_text(data.get("entrance")),
        floor=_text(data.get("floor")),
        flat=_text(data.get("flat")),
        notes=notes,
        remarks=remarks,
    )


def readings_agree(one: ActReading | None, other: ActReading | None) -> bool:
    """Composer now and then makes up a whole list of believable remarks, or finds none where there
    are seven. It never does so twice alike, so an answer needs two readings that agree."""
    if one is None or other is None or one.is_act != other.is_act:
        return False
    if not one.is_act or (one.different_acts and other.different_acts):
        return True
    return SequenceMatcher(None, one.notes, other.notes, autojunk=False).ratio() >= SAME_NOTES


def _letters(value: object) -> str:
    lines = value if isinstance(value, list) else [value]
    return re.sub(
        r"[^а-яёa-z]", "", " ".join(line for line in lines if isinstance(line, str)).lower()
    )


def _dicts(value: object) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _text(value: object) -> str | None:
    if isinstance(value, bool) or not isinstance(value, str | int):
        return None
    return str(value).strip() or None


def _type_code(value: object) -> RemarkCode | None:
    text = _text(value)
    return RemarkCode(int(text)) if text in {str(code.value) for code in RemarkCode} else None
