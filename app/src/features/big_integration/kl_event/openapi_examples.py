"""Scalar examples of ``kl-event``."""

from ..openapi_examples import json_body

KL_EVENT_BODY = json_body(
    {
        "event": "KL_UPDATED",
        "placementUUID": "3638fe51-e660-499d-aa62-461886349684",
        "event_date": "2026-11-25T14:03:00+05:00",
    }
)

KL_EVENT_RESPONSES: dict[int | str, dict[str, object]] = {
    200: {
        "description": "Уведомление сохранено",
        "content": {
            "application/json": {
                "example": {"data": None, "response": True, "error": {"message": ""}},
            },
        },
    },
    400: {
        "description": "Ошибка в уведомлении: тело не JSON-объект, неизвестный `event`, "
        "неверный `placementUUID`, `event_date` без часового пояса. Повторять не нужно",
        "content": {
            "application/json": {
                "example": {
                    "data": None,
                    "response": False,
                    "error": {
                        "message": "Неизвестный event: KL_DELETED",
                        "reason": "INVALID_FIELD",
                    },
                },
            },
        },
    },
    401: {"description": "Нет учётки Basic или она неверная"},
    500: {
        "description": "Сбой у нас (база недоступна и т. п.) — уведомление можно повторить",
        "content": {
            "application/json": {
                "example": {
                    "data": None,
                    "response": False,
                    "error": {"message": "Текст ошибки", "reason": "INTERNAL_ERROR"},
                },
            },
        },
    },
}
