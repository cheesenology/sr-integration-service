from typing import Annotated

from fastapi import Depends

from src.config import app_recognition_auth_config
from src.security import basic_auth_dependency

AppRecognitionBasicAuthDep = Annotated[
    None, Depends(basic_auth_dependency(app_recognition_auth_config, api_name="APP recognition"))
]
