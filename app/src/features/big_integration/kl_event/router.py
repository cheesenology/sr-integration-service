from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..auth import BigIntegrationBasicAuthDep
from ..http import read_json_object
from .deps import KlEventServiceDep
from .openapi_examples import KL_EVENT_BODY, KL_EVENT_RESPONSES

router = APIRouter()


@router.post(
    "/kl-event",
    summary="Квартирный лист появился или изменился (уведомление BI)",
    description=(
        "BI Group сообщает, что у помещения появился квартирный лист (`KL_CREATED`) или на листе "
        "изменилась планировка (`KL_UPDATED`). Поля проверяет сервис (ошибка — 400), уведомление "
        "пишется в журнал (`sp: rest.ddu__kl_event` → `rs_bi_kl_event_tab`). Лист Smart Remont "
        "потом скачивает через `loadSheet` и сравнивает сам, поэтому повтор безопасен. "
        "Ответ без `data` (`null`)."
    ),
    responses=KL_EVENT_RESPONSES,
    openapi_extra=KL_EVENT_BODY,
)
async def kl_event(
    request: Request,
    _: BigIntegrationBasicAuthDep,
    service: KlEventServiceDep,
) -> JSONResponse:
    body = await read_json_object(request)
    if isinstance(body, JSONResponse):
        return body

    return await service.save_kl_event(body)
