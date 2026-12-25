"""OpenAPI metadata: service description and tag descriptions shown in Scalar."""

DESCRIPTION = (
    "HTTP-слой над функциями PostgreSQL для банковских и партнёрских интеграций Smart Remont. "
    "Бизнес-правила и валидация данных — в функциях БД (`asyncpg`, без ORM).\n\n"
    "| Тип API | Префикс | Auth | Ответ |\n"
    "|---|---|---|---|\n"
    "| Внутренний REST | `/api/v1/...` | Basic, для прокси CRM ещё JWT `X-Integration-Context` "
    "| Pydantic-схемы, обычные HTTP-коды |\n"
    "| BIG Integration | `/api/big_integration/...` | Basic | конверт `{data, response, error}` |\n"
    "| Kaspi (перенос из PHP) | `/api/kaspi/...` | заголовок от nginx, адреса Kaspi в nginx "
    "| XML как в PHP |\n"
    "| SMS Kcell (перенос из PHP) | `/api/sms/...` | Basic, вызывает крон | текст как в PHP |\n"
    "| Автоподпись компании (перенос из PHP) | `/api/auto_sign/...` | Basic, вызывает крон "
    "| пустой ответ как в PHP |\n"
    "| Подпись документов клиентом (перенос из PHP) | `/api/client_sign/...` "
    "| hash или uuid в ссылке, колбэк по ключу в адресе | HTML, файл или JSON в формате PHP |\n"
    "| Лиды Albato (перенос из PHP) | `/api/albato/...` | токен в адресе, сверка с настройкой "
    "в БД | JSON как в PHP |\n"
    "| Шоурумы для BI Group (перенос из PHP) | `/api/showroom/...` | Basic, вызывает крон "
    "| ответ BI Group как есть |\n"
    "| Обмен с 1С (перенос из PHP) | `/api/buh_1c/...` | Basic, вызывает 1С | JSON как в PHP |\n"
    "| Письма и служебные кроны (перенос из PHP) | `/api/mailing/...` | Basic, вызывает крон "
    "| как в PHP |\n"
    "| Новые партнёры | `/api/v1/...` | токен OAuth2 из `POST /oauth/token`, область маршрута "
    "| Pydantic-схемы, обычные HTTP-коды |\n"
    "| Входящие вебхуки | `.../webhook*`, `.../sign-callback` | проверка в обработчике | см. операцию |\n"
    "| MCP-шлюз для Nexora | `/mcp` (не в этой схеме) | токен Nexora `sr-mcp`, обмен у MySpace "
    "| JSON-RPC MCP |\n"
)

TAGS = [
    {
        "name": "Partner OAuth2",
        "description": (
            "Выдача токена серверу партнёра: OAuth2 client credentials (RFC 6749, 4.4). Токен живёт "
            "15 минут, refresh-токена нет. Партнёры и области — `admin.api_client_tab`, "
            "`admin.api_scope_tab` с `kind = partner`."
        ),
    },
    {
        "name": "Mailing and service crons",
        "description": (
            "Кроны, перенесённые из PHP `RestController`: наполнение и отправка очереди писем, а "
            "также `paid-client-request-to-remont`, который создаёт ремонты по оплаченным заявкам. "
            "Письма такие же до байта, ссылки ведут на Office. Вход Basic, вызывает только крон."
        ),
    },
    {
        "name": "Client documents signing",
        "description": (
            "Страницы подписи договора и ДС клиентом, колбэк MyNCA и скачивание документов. "
            "Перенос из PHP `ClientSignController`. Побайтно сверены с PHP в закрытом контуре, "
            "заглушка вместо настоящего MyNCA. Намеренно отличается от PHP: колбэку нужен ключ в "
            "адресе, а неподписанный документ в `download-agreement` и `download-ds` конвертирует "
            "MyNCA, а не LibreOffice. Страницы без входа: проверка только `hash` или `uuid` в "
            "ссылке."
        ),
    },
    {
        "name": "Installment (Freedom Finance)",
        "description": (
            "Онлайн-рассрочка Freedom Finance (FF) и беззалоговый кредит BI Finance (BIF): каталог, "
            "создание заявок, статусы банка (webhook FF и BIF, опрос FF), запись выданных в сделку, "
            "возвраты (FF через банк, BIF — отметка сотрудника), срок заявок BIF, список и аналитика "
            "для MySpace. Пути под `/api/v1/installment/ff` — для обоих банков."
        ),
    },
    {
        "name": "Big Integration",
        "description": (
            "API ДДУ для BI Group (боевые маршруты, nginx office → этот сервис). Тело запроса — сырой "
            "JSON без Pydantic, проверки в функции БД. Ответ — конверт "
            '`{"data", "response", "error"}`: `data` — первая строка refcursor как есть, ошибка '
            "функции БД — HTTP 500 и `error.message`. Контракт заморожен: "
            "`app/tests/big_integration/`. Маршруты, перенесённые из PHP позже, отдают numeric и "
            "даты текстом, как PHP."
        ),
    },
    {
        "name": "Kaspi",
        "description": (
            "Оплата заявок через Kaspi, перенос из PHP `ClientController`. Ответ совпадает с PHP побайтно, "
            "включая ошибки в XML с кодом 200. Kaspi запросы не подписывает: маршрут "
            "доступен только через nginx: там список адресов Kaspi и заголовок "
            "`X-Kaspi-Proxy-Secret`."
        ),
    },
    {
        "name": "SMS (Kcell)",
        "description": (
            "Кроны отправки SMS и чтения статусов, перенос из PHP `IntegrationController`. Запросы к "
            "Kcell и ответы совпадают с PHP. Вызов этих адресов отправляет настоящие SMS из очереди."
        ),
    },
    {
        "name": "Auto signing (MyNCA)",
        "description": (
            "Кроны подписи документов ключом компании и загрузки подписанного договора в заявку, "
            "перенос из PHP `IntegrationController`. Запросы к MyNCA, "
            "вызовы функций и пустой ответ как в PHP. Вызов этих адресов ставит настоящую подпись "
            "компании: на стенде не вызывать с настоящей базой и ключами."
        ),
    },
    {
        "name": "Albato Meta",
        "description": (
            "Лиды Meta через Albato, перенос из PHP `IntegrationController`. Коды и тела ответов "
            "как в PHP. Токен в адресе сверяется с настройкой `ALBATO_META_TOKEN` в БД: "
            "пустая настройка даёт 503."
        ),
    },
    {
        "name": "Showroom (BI Group)",
        "description": (
            "Крон: список шоурумов из БД уходит POST в BI Group, ответ BI Group отдаётся вызвавшему "
            "как есть, код всегда 200. Вызов отправляет настоящие данные партнёру."
        ),
    },
    {
        "name": "1C exchange",
        "description": (
            "Обмен с 1С, перенос из PHP `RestController::buhAction`. Коды, заголовки и тела как в "
            "PHP. Перенесены только живые `what`: `lot`, `lot_guid`, `material_guid`, "
            "`warehouse_guid`. Остальные из PHP отвечают 410 и ничего не делают."
        ),
    },
    {
        "name": "File Storage",
        "description": (
            "Загрузка файлов в MinIO (S3). Контракт `{filename, path, ext}` совместим с "
            "myspace `file_store()`. Неизвестный `mode` → HTTP 400."
        ),
    },
    {
        "name": "KL Recognition (BI Group)",
        "description": (
            "Распознавание квартирных листов BI Group: по GUID квартиры — помещения с площадями "
            "и статус `auto`/`manual` по сверке суммы с листом и площадью BI. Читает Composer "
            "через Cursor SDK; без БД."
        ),
    },
    {
        "name": "APP Recognition (Buildest)",
        "description": (
            "Распознавание замечаний с фото бумажного акта приёма-передачи (АПП) для мобильного "
            "приложения Buildest: квартира по шапке листа и рукописные замечания. Читает Composer."
        ),
    },
    {
        "name": "Health",
        "description": "`/health` — процесс жив (liveness), `/health/ready` — есть связь с БД.",
    },
]
