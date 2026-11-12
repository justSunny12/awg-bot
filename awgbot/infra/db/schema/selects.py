"""selects.py — часть пакета schema (см. __init__): имя служебного пользователя,
реестр исторических таблиц, JOIN-выборки пользователей и устройств."""
from __future__ import annotations

# Имя служебного пользователя, к которому цепляются пиры без владельца (карантин).
SERVICE_CLIENT_NAME = "Устройства без пользователя"
# Прежнее имя (до 4.0.2 включительно): базы, созданные раньше, переименовываются на
# старте (SchemaMixin._ensure_service_client). Границ две (docs/RELEASING.md §5): UPDATE_FROM
# не ниже 4.1.0 (есть) и COMPAT_FLOOR не ниже 4.1.0 — копия 4.0.x несёт прежнее имя.
LEGACY_SERVICE_CLIENT_NAME = "Устройства без клиента"

# Реестр исторических таблиц для дженерик-очистки (слой 3c) — util/dbnames
# (его же читает часть бота пакета переезда без зависимости от infra).
from awgbot.util.dbnames import HISTORY_TABLES  # noqa: E402 — реэкспорт схемы

__all_history__ = HISTORY_TABLES

# JOIN-выборки профиля (с его Telegram-аккаунтом, сроком и квотой) и устройства (со
# счётчиками, слотом, держателем и владельцем) — у хранилищ модулей-владельцев, тем же
# текстом; здесь — прежние имена тех же объектов (их же берут тесты).
from awgbot.agent.users.store import CLIENTS_V as _CLIENTS_V, CLIENT_SELECT as _CLIENT_SELECT  # noqa: E402,F401
from awgbot.agent.devices.store import DEVICE_SELECT as _DEVICE_SELECT  # noqa: E402,F401
