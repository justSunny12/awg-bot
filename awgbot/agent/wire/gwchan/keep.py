"""keep.py — копия настроек шлюза на сервере (слова `keep`, `keep_ok`, `keep_none`, `keep_back`): форма блока.

Шлюз шлёт свой блок настроек (объявления своих настроек с `keep=True`, правила файервола входа, ящик почты)
и счётчики месяца; сервер блок только хранит и возвращает (та же машина — молча, другое устройство и после
восстановления сервера — вопросом на шлюзе). Закрытого перечня ключей `conf` в проводе нет: перечень — у
владельцев настроек шлюза; здесь — форма (ключ `[a-z0-9_.]{1,64}`, значение bool / int / строка ≤ 256, не
больше 64 ключей). Группы ключей для человека — кодами `KeepGroup`; какой ключ в какой группе — `gw.keep`,
слова групп — `render/gateway`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal, Mapping

from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto.types import Max

V: Final = 1                                     # версия формы блока
FW_KEYS: Final = ("ADMIN_IPS_EXTRA", "SSH_FILTER", "SSH_ALLOW")
MAIL_KEYS: Final = ("login", "password", "imap_host", "imap_port", "smtp_host", "smtp_port", "keep")
CONF_KEYS_MAX: Final = 64
KEY_RE: Final = r"[a-z0-9_.]{1,64}"
MAX_STR: Final = 256
MAX_FW: Final = 2048
MONTH_RE: Final = r"\d{4}-\d{2}"

KeepGroup = Literal["notices", "quiet", "loads", "monitor", "ssh_tunnel", "ssh_filter", "ssh_allow", "mail"]
Value = bool | int | Annotated[str, Max(MAX_STR)]


@dataclass(frozen=True)
class Traffic:
    """Счётчики месяца шлюза (поле `traffic`)."""
    month: Annotated[str, Max(7)]                # «ГГГГ-ММ»
    rx: int
    tx: int


@dataclass(frozen=True)
class Items:
    """Блок настроек: `conf` — ключи настроек, `fw` — правила файервола входа, `mail` — ящик (`None` — не
    настроен)."""
    conf: Mapping[str, Value]
    fw: Mapping[str, Annotated[str, Max(MAX_FW)]]
    mail: Mapping[str, Value] | None


def clean(items: Json) -> Items:
    """Принятый блок → форма; ключ не по форме или лишний — отброшен."""
    ...


def print_(items: Items) -> str:
    """Отпечаток блока (поля `hash`, `hello.keep_hash`): 16 hex."""
    ...


def traffic_clean(raw: Json) -> Traffic | None:
    ...


def block(items: Items, *, at: str, traffic: Traffic | None = None) -> dict[str, Json]:
    """Тело слова `keep` (сторона шлюза): `v`, `hash`, `at`, `items`, `traffic`."""
    ...
