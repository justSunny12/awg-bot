"""check.py — проверка формы значений разделов документа и тел сопряжения: обе стороны проверяют одинаково
(сервер — до отправки, чтобы раздел, который шлюз отверг бы, не уехал; шлюз — до первого действия).

Отказ — `CfgRefused(section, code, data)`: раздел, код семейства `cfg` (`reasons.CfgWhy`) и данные к словам
(ключ, значение; без текста для человека). Проверки конфигов (линк, аплинк, смена ключей, документ целиком:
им нужен вывод открытого ключа) — `check_conf.py`.
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.wire.gwchan.doc import BotSec, EnvPut, MailSec, ServerSec
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.reasons import CfgWhy
from awgbot.agent.wire.ident import Entry

ADMIN_IPS_MAX: Final = 64
SUBNETS_MAX: Final = 64
TOKEN_RE: Final = r"[0-9]{5,}:[A-Za-z0-9_-]{20,}"
NAME_RE: Final = r"[A-Za-z0-9._-]{1,64}"
HANDLE_RE: Final = r"[A-Za-z0-9_]{1,32}"


class CfgRefused(ValueError):
    """Раздел не принят: `section` — раздел (или «join», «adapters»), `code` — код, `data` — что именно (ключ,
    подсеть) — строками для показа, без слов."""

    def __init__(self, section: str, code: CfgWhy, data: Mapping[str, str] | None = None) -> None:
        super().__init__(f"{section}: {code}")
        self.section = section
        self.code: CfgWhy = code
        self.data: Mapping[str, str] = dict(data or {})


def check_env(raw: Json) -> EnvPut:
    """Раздел `env`: все `ENV_KEYS`; подсеть пользователей — частная /16…/28; адреса администратора — IPv4, не
    больше 64; `LAN_MODE` — 0 или 1; резолвер — IPv4 или пусто; подсети — IPv4; подсети соседей — частные, не
    хост, не пересекаются; порт канала — 1…65535."""
    ...


def check_mail(raw: Json) -> MailSec:
    """Раздел `mail`: логин ≤ 254, пароль не пуст, хосты — имена, порты 1…65535."""
    ...


def check_bot(raw: Json) -> BotSec:
    """Раздел `bot`: `{"p": "telegram", "token": …}` либо `{"p": ""}` (без бота); лишнее поле — `extra_key`."""
    ...


def check_admin(raw: Json) -> tuple[Entry, ...]:
    """Раздел `admin` — описатель (`wire/ident.check_descriptor`); не по форме — `admin_descriptor`."""
    ...


def check_server(raw: Json) -> ServerSec:
    """Раздел `server`: имя `[A-Za-z0-9._-]{1,64}`."""
    ...


def check_adapters(raw: Json) -> tuple[Mapping[str, str], ...]:
    """Перечень адаптеров `{"p", "handle", "name"}` (≤ `doc.ADAPTERS_MAX`; пустой — бота нет): поле `adapters`
    слова `role` и снимка, `server_adapters` ящика `join_ok`. Строгий: лишнее поле — отказ."""
    ...


def check_join_box(raw: Json) -> Mapping[str, Json]:
    """Ящик `join_ok`: ровно `admin` (описатель), `server_adapters`, `slot` (≥ 1), `name` (≤ 64, печатные).
    Строгий: лишний ключ — отказ (`extra_key`)."""
    ...
