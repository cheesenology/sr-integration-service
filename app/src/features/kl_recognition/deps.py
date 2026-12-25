from typing import Annotated

from fastapi import Depends

from src.config import kl_recognition_config
from src.shared.composer import ComposerClient

from .client import BiLoadSheetClient
from .plan_images import build_plan_images
from .service import KlRecognitionService


def get_kl_recognition_service() -> KlRecognitionService:
    return KlRecognitionService(
        sheet_client=BiLoadSheetClient(kl_recognition_config),
        composer=ComposerClient(kl_recognition_config, queue="kl"),
        build_images=build_plan_images,
        model=kl_recognition_config.cursor_model,
    )


KlRecognitionServiceDep = Annotated[KlRecognitionService, Depends(get_kl_recognition_service)]
