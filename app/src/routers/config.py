class APIV1PrefixConfig:
    prefix: str = "/v1"
    installment_ff: str = "/installment/ff"
    storage: str = "/storage"
    kl_recognition: str = "/kl_recognition"
    partner: str = "/partner"
    app_recognition: str = "/app_recognition"


class APIBigIntegrationPrefixConfig:
    prefix: str = "/big_integration"


class APIKaspiPrefixConfig:
    prefix: str = "/kaspi"


class APISmsPrefixConfig:
    prefix: str = "/sms"


class APIClientSignPrefixConfig:
    prefix: str = "/client_sign"


class APIAutoSignPrefixConfig:
    prefix: str = "/auto_sign"


class APIAlbatoMetaPrefixConfig:
    prefix: str = "/albato"


class APIMailingPrefixConfig:
    prefix: str = "/mailing"


class APIShowroomPrefixConfig:
    prefix: str = "/showroom"


class APIBuh1cPrefixConfig:
    prefix: str = "/buh_1c"


class APIPrefixConfig:
    prefix: str = "/api"
    v1: APIV1PrefixConfig = APIV1PrefixConfig()
    big_integration: APIBigIntegrationPrefixConfig = APIBigIntegrationPrefixConfig()
    kaspi: APIKaspiPrefixConfig = APIKaspiPrefixConfig()
    sms: APISmsPrefixConfig = APISmsPrefixConfig()
    client_sign: APIClientSignPrefixConfig = APIClientSignPrefixConfig()
    auto_sign: APIAutoSignPrefixConfig = APIAutoSignPrefixConfig()
    albato_meta: APIAlbatoMetaPrefixConfig = APIAlbatoMetaPrefixConfig()
    showroom: APIShowroomPrefixConfig = APIShowroomPrefixConfig()
    mailing: APIMailingPrefixConfig = APIMailingPrefixConfig()
    buh_1c: APIBuh1cPrefixConfig = APIBuh1cPrefixConfig()


api_prefix_config = APIPrefixConfig()
