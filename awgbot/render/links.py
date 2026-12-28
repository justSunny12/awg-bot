"""links.py — грамматика параметра `/start`: построение и разбор в одном месте.

Параметр `/start` — одновременно то, что бот сам вписал в ссылку текста, и ввод человека. Обе стороны
знают одну грамматику: тексты строят ссылку функциями отсюда, бот разбирает её этими же функциями и
решает только, какой экран открыть (`awgbot/bot/links.py`). Алфавит Telegram — `[A-Za-z0-9_-]`, не
длиннее 64 знаков.

Два вида параметра:

    list-<вид>[-<ref>|-<ключ>][-n]     экран «весь список» (`Link`, `build`, `parse`)
        ref: слот, десятичное число 1…10⁶; ключ: ключ снимка события [a-z0-9]{10}
        -n : открыть новым сообщением (ссылка из уведомления или следа события)
    <слово>[-<id>[-t]]                 экран роли (`param`, `parse_param`)
        id: до девяти ASCII-цифр

Вид — короткое имя `[a-z]{2,10}`; какие виды есть и кому они видны, знает реестр экранов «весь
список» бота. Разбор — одной регуляркой на вид параметра: всё, что не по грамматике, — не наша
ссылка (у пользователя такой параметр идёт дальше кодом приглашения).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

# ── слова экранов ролей ─────────────────────────────────────────────────────
# Те же слова, что у выпущенного бота: ссылки в сообщениях, отправленных до обновления, открывают тот же экран.
ONLINE: Final = "online"                # «📶 Онлайн» на главной администратора
EXPIRING: Final = "expiring"            # «🟡 Истекают»
UNASSIGNED: Final = "unassigned"        # «📦 Без владельца»
UPD: Final = "upd"                      # раздел обновлений
CHANGES: Final = "changes"              # доступный выпуск: список изменений и «⬆️ Обновить»
TRAFFIC: Final = "traffic"              # трафик за месяц; traffic-<id>[-t] — трафик профиля
TRAFFIC_LOCAL: Final = "traffic_local"  # прежние ссылки на экраны РФ — открывают трафик
MIGRATION: Final = "migration"          # обзор переезда; migration-<id> — профиль в нём
GATEWAYS: Final = "gateways"            # корень «🛰 Шлюзы»
GW: Final = "gw"                        # gw-<слот> — карточка слота
REFRESH: Final = "refresh"              # «обновлено … 🔄» — перерисовать главную или панель шлюза на месте
EXTEND: Final = "extend"                # extend-<id> — продление профиля
CL: Final = "cl"                        # cl-<id> — карточка профиля
DEV: Final = "dev"                      # dev-<id> — карточка устройства (у администратора и у пользователя)
SUB: Final = "sub"                      # подписка пользователя
RF: Final = "rf"                        # РФ-доступ пользователя

# id в ссылке — ASCII-цифры с пределом: str.isdigit пропускал цифры Юникода («²»), а число без
# предела роняло запрос к базе
_PARAM = re.compile(r"(?P<word>[a-z_]+)(?:-(?P<id>[0-9]{1,9})(?P<t>-t)?)?")


@dataclass(frozen=True)
class Param:
    """Разобранный параметр экрана роли: слово, id (None — без него) и хвост «-t»."""
    word: str
    ref: int | None = None
    t: bool = False


def param(word: str, ref: int | None = None, t: bool = False) -> str:
    """Параметр экрана роли: `word`, `word-<id>` или `word-<id>-t`."""
    if ref is None:
        return word
    return f"{word}-{int(ref)}" + ("-t" if t else "")


def parse_param(payload: str) -> Param | None:
    """Параметр экрана роли или None (не по грамматике). Какое слово какой экран открывает и у кого —
    решает бот."""
    m = _PARAM.fullmatch(payload or "")
    if m is None:
        return None
    ref = m.group("id")
    return Param(word=m.group("word"), ref=None if ref is None else int(ref), t=bool(m.group("t")))


# ── экран «весь список» ─────────────────────────────────────────────────────
PREFIX: Final = "list-"
REF_MAX: Final = 10 ** 6
# вид, ставший экраном раздела: ссылку по-прежнему строит подтверждение завершения переезда, открывает её реестр экранов
MIGDROP: Final = "migdrop"              # «Потеряют связь» при завершении переезда
PEERNETS: Final = "peernets"            # «🔗 Связь подсетей» всех шлюзов
# виды со слотом: подсети шлюза (и прежняя ссылка на связь подсетей шлюза), расхождения конфигурации шлюза
GWNETS: Final = "gwnets"
GWPEERS: Final = "gwpeers"
DRIFT: Final = "drift"
# ref — число до семи цифр или ключ снимка ровно в десять знаков: десять цифр подряд — ключ (первая
# ветка их не берёт). Самый длинный параметр — 28 знаков из 64.
_LIST = re.compile(r"list-(?P<kind>[a-z]{2,10})(?:-(?P<ref>[0-9]{1,7})|-(?P<key>[a-z0-9]{10}))?(?P<new>-n)?")


@dataclass(frozen=True)
class Link:
    kind: str
    ref: int = 0
    key: str = ""
    new: bool = False


def build(kind: str, ref: int = 0, key: str = "", new: bool = False) -> str:
    """Параметр `/start` для вида: ref — слот (0 — без него), key — ключ снимка."""
    out = PREFIX + kind
    if key:
        out += "-" + key
    elif ref:
        out += f"-{int(ref)}"
    return out + ("-n" if new else "")


def parse(payload: str) -> Link | None:
    m = _LIST.fullmatch(payload or "")
    if m is None:
        return None
    ref = int(m.group("ref") or 0)
    if m.group("ref") is not None and not 0 < ref <= REF_MAX:
        return None
    return Link(kind=m.group("kind"), ref=ref, key=m.group("key") or "", new=bool(m.group("new")))


def is_list(payload: str) -> bool:
    return parse(payload) is not None


__all__ = ["CHANGES", "CL", "DEV", "DRIFT", "EXPIRING", "EXTEND", "GATEWAYS", "GW", "GWNETS", "GWPEERS", "Link", "MIGDROP",
           "MIGRATION", "ONLINE", "PEERNETS", "PREFIX", "Param", "REF_MAX", "REFRESH", "RF", "SUB", "TRAFFIC",
           "TRAFFIC_LOCAL", "UNASSIGNED", "UPD", "build", "is_list", "param", "parse", "parse_param"]
