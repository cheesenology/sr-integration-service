"""The BI Finance provider row every call to the gateway starts from."""

from fastapi import HTTPException, status

from ..constants import ProviderCode
from ..repo import InstallmentProvider, InstallmentRepository


async def require_bif_provider(
    repository: InstallmentRepository, app_env: str
) -> InstallmentProvider:
    provider = await repository.get_provider_by_code(ProviderCode.BIF)
    if provider is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Провайдер BI Finance не настроен или выключен.",
        )
    # The client secret and the borrower's IIN travel to this address.
    if app_env == "prod" and not provider.base_url.startswith("https://"):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="BI Finance: на бою адрес шлюза — только https.",
        )
    return provider
