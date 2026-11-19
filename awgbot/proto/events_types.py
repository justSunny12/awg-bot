"""events_types.py — виды полей событий и сигналов: закрытый перечень, проверка значения, образец.

Всё, что лежит в событии, можно показать любому из его адресатов, поэтому вида
для секрета нет и добавить его нельзя: перечень — константа. Ссылка на сущность
(профиль, устройство, шлюз, участник) несёт номер и имя на момент события: к
показу сущность могла исчезнуть или сменить имя.

Слов для человека в полях нет. Причина — код (`reason_code`: перечень называет
договор модуля-владельца события); текст ошибки системы — отдельным видом
`os_text` (одна строка, до `OS_TEXT_MAX` знаков; режет место выпуска функцией
`proto.types.sys_text`); в шаблонах ключей `thread`, `dedup`, `live` поля вида
`os_text` не участвуют (загрузчик каталога отказывает). Шаблон показа выводит
такое поле отдельной моноширинной строкой, обрезанной до ≈ 200 знаков, и не
вставляет его в середину фразы.

Вида `marked` (готовая размеченная строка из места выпуска) в итоге нет: строки
перечней собирает показ из типизированных полей.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Final, Mapping

from awgbot.proto.types import OS_TEXT_MAX, SHAPES, Actor, Addr4, Moment, Net4

_REASON: Final = re.compile(r"[a-z0-9_]+")
_OP_NAME: Final = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+")
_VERSION: Final = re.compile(r"[0-9]+(\.[0-9]+){1,3}")
_BREAKS: Final = re.compile(r"[\r\n\x00-\x1f\x7f]")

# ── скаляры ──────────────────────────────────────────────────────────────────
#   int, str, bool   как есть (`str` — имя, которое дал человек, либо значение настройки; не причина и
#                    не текст системы)
#   bytes_count      число байт
#   moment           момент (`proto.types.Moment`)
#   duration         секунды
#   address          IPv4-адрес
#   net              IPv4-сеть в записи CIDR
#   allow_entry      запись списка доступа файервола, как её принимает список: адрес или сеть в записи CIDR
#                    (IPv4 либо IPv6) либо имя хоста
#   reason_code      код причины: `[a-z0-9_]+`, перечень — в договоре модуля-владельца
#   op_name          имя операции провода «<модуль>.<операция>» (на какой операции встало действие): код,
#                    а не слова; точка в нём есть, поэтому не `reason_code`
#   os_text          текст ошибки системы (см. шапку)
#   version          версия «5.0.0» или «5.0.0.1»
#   server           имя второго сервера пары
#   actor            актор провода (`proto.types.Actor`) — только в сигналах
SCALARS: Final = ("int", "str", "bool", "bytes_count", "moment", "duration", "address", "net", "allow_entry",
                  "reason_code", "op_name", "os_text", "version", "server", "actor")

# ── ссылки на сущности: номер и имя на момент события ────────────────────────
REFS: Final = ("participant", "profile", "device", "slot")

# ── составные виды: запись из именованных частей ─────────────────────────────
# Общие и виды отдельных записей каталога — в одном словаре: «имя → {часть: скалярный вид или ссылка}»; «?» — часть
# необязательна.
RECORDS: Final[Mapping[str, Mapping[str, str]]] = {
    # замечание при запуске: код, место строки в перечне и данные к словам (числа, имена, адреса) JSON-объектом
    # «имя → int | str»; слова — `render/remarks.py` по коду
    "remark": {"code": "reason_code", "rank": "int", "data": "str"},
    # привязка участника: поставщик, номер аккаунта у поставщика, имя и короткое имя, как назвал поставщик
    "binding": {"provider": "reason_code", "subject": "str", "name": "str", "handle": "str?"},
    # строка события `evt_service_settings_refused`: файл части, ключ (пусто — файл не разобран целиком), почему не
    # принято (`settings.model.FlawWhy`), что записано в файле (как лежит, обрезано до 64 знаков; пусто у `file`)
    "setting_flaw": {"file": "str", "key": "str", "why": "reason_code", "value": "str"},
    # элемент расхождения конфигурации слота: kind — `slots.model.DriftKind`; key — `slots.model.DriftKey` (пусто —
    # нет); mine — что выдал сервер; theirs — что стоит на шлюзе (значения настроек обвязки и номера аккаунтов)
    "drift_item": {"kind": "reason_code", "key": "reason_code?", "mine": "str", "theirs": "str"},
    # адрес, с которого шлюз приходил в сессию сопряжения, и имя хоста из его приветствия (пусто — не назвал)
    "join_host": {"addr": "address", "host": "str"},
    # пояснение проверки шлюза: код проверки (`gw.mon.model.CheckCode`), код пояснения (`NoteCode`), данные — имена
    # через запятую (цепочки, интерфейсы, подсети, адреса: данные хоста, не слова) и число
    "gw_check": {"code": "reason_code", "note": "reason_code?", "names": "str?", "number": "int?"},
    # пояснение итога документа конфигурации (`gw.cfg.model.DocNote`), текст системы и о чём пояснение — имена
    # через запятую (строки настроек обвязки, которые не применились: данные, не слова)
    "gw_doc_note": {"code": "reason_code", "os": "os_text?", "names": "str?"},
    # строка сводки переноса хвоста: kind — вид спорного (column | delete | unique | gone | failed); won — чьё значение
    # осталось (holder | tail); table — таблица записи (clients | devices | claims | …); col — спорная колонка;
    # secret — значение секретное (не показывается); tail, kept — значения хвоста и держателя, как в базе (данные
    # человека; секретные — пусто); profile — профиль строки; device — устройство (у строки устройства); name — имя
    # записи, если профиля нет; taken_device, taken_profile — кто занял уникальное. Слова строки —
    # `render/reserve/tail.py` по этим полям
    "tail_row": {"kind": "reason_code", "won": "reason_code", "table": "reason_code", "col": "reason_code?",
                 "secret": "bool?", "tail": "str?", "kept": "str?", "profile": "profile?", "device": "device?",
                 "name": "str?", "taken_device": "device?", "taken_profile": "profile?"},
    # строка основы, не вставшая при слиянии возврата (`backups.model.LostRow`): kind — conflict | orphan; table; id;
    # name; col — колонка конфликта; value — значение, как его записала база; owner — имя профиля (пусто — не известно)
    "lost_row": {"kind": "reason_code", "table": "reason_code", "id": "int", "name": "str", "col": "reason_code?",
                 "value": "str?", "owner": "str?"},
    # переходный пакет 5.0.0 (виды снимаются вместе с пакетом): строка участника живого сообщения хода — шлюз,
    # состояние вперёд (`upgrade42.model.Fwd`), состояние возврата (`Back`, пусто — возврата нет), признак «через него
    # шёл VPN-транзит»
    "u42_member": {"slot": "slot", "fwd": "reason_code", "back": "reason_code?", "transit": "bool?"},
    # голый шлюз хода: не участник с самого начала (`upgrade42.model.BareWhy`)
    "u42_bare": {"slot": "slot", "why": "reason_code"},
}

TYPES: Final = SCALARS + REFS + tuple(RECORDS)

# значение-образец каждого вида: постоянное, сериализуемое, проходит `fits`
SAMPLES: Final[Mapping[str, object]] = {
    "int": 3,
    "str": "Проба",
    "bool": True,
    "bytes_count": 1_610_612_736,
    "moment": "2026-01-15T12:00:00+03:00",
    "duration": 5400,
    "address": "192.0.2.10",
    "net": "192.0.2.0/24",
    "allow_entry": "198.51.100.0/24",
    "reason_code": "unknown",
    "op_name": "route.domains_put",
    "os_text": "connect: Connection refused",
    "version": "5.0.0",
    "server": "Сервер 2",
    "actor": "telegram:100200300",
    "participant": {"id": 7, "name": "Проба"},
    "profile": {"id": 12, "name": "Проба"},
    "device": {"id": 40, "name": "Ноутбук"},
    "slot": {"id": 1, "name": "Шлюз"},
    "remark": {"code": "disk_low", "rank": 40, "data": "{\"free_mb\": 512}"},
    "binding": {"provider": "telegram", "subject": "100200300", "name": "Проба", "handle": "proba"},
    "setting_flaw": {"file": "agent/updates.yaml", "key": "updates.poll_hour", "why": "range", "value": "25"},
    "drift_item": {"kind": "env", "key": "lan_subnets", "mine": "192.0.2.0/24", "theirs": "198.51.100.0/24"},
    "join_host": {"addr": "203.0.113.7", "host": "gw-one"},
    "gw_check": {"code": "chains", "note": "missing", "names": "gw_fwd, gw_nat"},
    "gw_doc_note": {"code": "reserve_link_failed", "os": "link_down"},
    "tail_row": {"kind": "column", "won": "holder", "table": "devices", "col": "name", "tail": "Ноутбук",
                 "kept": "Планшет", "profile": {"id": 12, "name": "Проба"}, "device": {"id": 40, "name": "Ноутбук"}},
    "lost_row": {"kind": "conflict", "table": "devices", "id": 40, "name": "Ноутбук", "col": "address",
                 "value": "198.51.100.7", "owner": "Проба"},
    "u42_member": {"slot": {"id": 1, "name": "Север"}, "fwd": "waiting", "transit": True},
    "u42_bare": {"slot": {"id": 3, "name": "Запад"}, "why": "offline"},
}

# виды, которым нельзя стоять в шаблоне ключа (`thread`, `dedup`, `live`)
UNKEYED: Final = frozenset({"os_text"} | set(RECORDS))
# виды, допустимые только в сигналах `sig_*`
SIGNAL_ONLY: Final = frozenset({"actor"})


def optional(kind: str) -> bool:
    """Поле необязательное: вид записан с `?` — события без него бывают."""
    return kind.endswith("?")


def base_of(kind: str) -> str:
    """Вид без пометки необязательности."""
    return kind[:-1] if kind.endswith("?") else kind


def item_of(kind: str) -> str | None:
    """Вид элемента у `list<вид>`; у прочих — `None`. Вложенных перечней нет."""
    kind = base_of(kind)
    if kind.startswith("list<") and kind.endswith(">"):
        return kind[5:-1]
    return None


def known_type(kind: str) -> bool:
    """Вид из перечня (сам либо элементом перечня)."""
    item = item_of(kind)
    return (item if item is not None else base_of(kind)) in TYPES


def sample_of(kind: str) -> object:
    """Значение-образец вида."""
    item = item_of(kind)
    if item is not None:
        return [SAMPLES[item]]
    return SAMPLES[base_of(kind)]


_HOST_NAME: Final = re.compile(r"(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
                               r"(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*\.?")


def _allow_entry(value: object) -> bool:
    if not isinstance(value, str) or not value or value != value.strip():
        return False
    try:
        ipaddress.ip_network(value, strict=True)
        return True
    except ValueError:
        pass
    if "/" in value or ":" in value:
        return False                                     # сеть с битами хоста или адрес не по форме — не имя
    if value.replace(".", "").isdigit():
        return False                                     # «10.0.0.300» — не адрес и не имя
    return _HOST_NAME.fullmatch(value) is not None


def fits(kind: str, value: object) -> bool:
    """Значение по виду: скаляр — своей проверкой (`os_text` — строка без переводов строк не
    длиннее `proto.types.OS_TEXT_MAX`; `reason_code` — `[a-z0-9_]+`; `address` — IPv4-адрес;
    `net` — IPv4-сеть; `allow_entry` — адрес или сеть любого из двух семейств либо имя хоста; `op_name` — «модуль.операция»; `actor` —
    актор провода), ссылка — `{id: int ≥ 1, name: str}`,
    составной — все обязательные части по своим видам и ни одной лишней, перечень — каждый
    элемент."""
    kind = base_of(kind)
    item = item_of(kind)
    if item is not None:
        return isinstance(value, (list, tuple)) and all(fits(item, v) for v in value)
    if kind in REFS:
        return (isinstance(value, Mapping) and set(value) == {"id", "name"}
                and isinstance(value["id"], int) and not isinstance(value["id"], bool) and value["id"] >= 1
                and isinstance(value["name"], str))
    record = RECORDS.get(kind)
    if record is not None:
        return _record_fits(record, value)
    if kind == "bool":
        return isinstance(value, bool)
    if kind in ("int", "bytes_count", "duration"):
        if not isinstance(value, int) or isinstance(value, bool):
            return False
        return kind == "int" or value >= 0
    if kind == "moment":
        return SHAPES[Moment](value)
    if kind == "address":
        return SHAPES[Addr4](value)
    if kind == "net":
        return SHAPES[Net4](value)
    if kind == "allow_entry":
        return _allow_entry(value)
    if kind == "actor":
        return SHAPES[Actor](value)
    if not isinstance(value, str):
        return False
    if kind == "reason_code":
        return _REASON.fullmatch(value) is not None
    if kind == "op_name":
        return _OP_NAME.fullmatch(value) is not None
    if kind == "os_text":
        return len(value) <= OS_TEXT_MAX and _BREAKS.search(value) is None
    if kind == "version":
        return _VERSION.fullmatch(value) is not None
    if kind == "server":
        return bool(value)
    return kind == "str"


def _record_fits(parts: Mapping[str, str], value: object) -> bool:
    """Составное значение: словарь из частей записи — обязательные все, лишних нет."""
    if not isinstance(value, Mapping) or any(not isinstance(k, str) or k not in parts for k in value):
        return False
    for name, kind in parts.items():
        if name not in value:
            if optional(kind):
                continue
            return False
        if not fits(kind, value[name]):
            return False
    return True
