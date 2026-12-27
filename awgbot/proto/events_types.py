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

import re
from typing import Final, Mapping

from awgbot.proto.types import OS_TEXT_MAX, SHAPES, Actor, Addr4, IfName, Moment, Net4

_REASON: Final = re.compile(r"[a-z0-9_]+")
_OP_NAME: Final = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+")
_VERSION: Final = re.compile(r"[0-9]+(\.[0-9]+){1,3}")
_BREAKS: Final = re.compile(r"[\r\n\x00-\x1f\x7f]")
_CONF_KEY: Final = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,31}")
_HOST_PATH: Final = re.compile(r"/[^\x00-\x1f\x7f]{0,511}")

# ── скаляры ──────────────────────────────────────────────────────────────────
#   int, str, bool   как есть (`str` — имя, которое дал человек, либо значение настройки; не причина и
#                    не текст системы)
#   bytes_count      число байт
#   moment           момент (`proto.types.Moment`)
#   duration         секунды
#   address          IPv4-адрес
#   net              IPv4-сеть в записи CIDR
#   ifname           имя сетевого интерфейса — то же правило, что у `proto.types.IfName` договоров: имя уходит
#                    аргументом команды, и событие не несёт того, что команда не примет
#   reason_code      код причины: `[a-z0-9_]+`, перечень — в договоре модуля-владельца
#   op_name          имя операции провода «<модуль>.<операция>» (на какой операции встало действие): код,
#                    а не слова; точка в нём есть, поэтому не `reason_code`
#   conf_key         имя ключа конфига как записано (`PostUp`, `DNS`) — без значения: `[A-Za-z][A-Za-z0-9_]{0,31}`;
#                    кусок ключа WireGuard (43 знака) или строка с пробелом именем не пройдут
#   host_path        путь файла на хосте: абсолютный, одной строкой, до 512 знаков
#   os_text          текст ошибки системы (см. шапку)
#   version          версия «5.0.0» или «5.0.0.1»
#   server           имя сервера
#   actor            актор провода (`proto.types.Actor`) — только в сигналах
SCALARS: Final = ("int", "str", "bool", "bytes_count", "moment", "duration", "address", "net",
                  "ifname", "reason_code", "op_name", "conf_key", "host_path", "os_text", "version", "server",
                  "actor")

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
    # принято (`settings.model.FlawWhy`), что записано в файле (как лежит, обрезано до 64 знаков; у `file` — место
    # ошибки разбора «строка:столбец» через запятую, пусто — не узнать), действует ли принятое раньше (ложь — умолчание)
    "setting_flaw": {"file": "str", "key": "str", "why": "reason_code", "value": "str", "kept": "bool"},
    # элемент расхождения конфигурации слота: kind — `slots.model.DriftKind`; key — `slots.model.DriftKey` (пусто —
    # нет); mine — что выдал сервер; theirs — что стоит на шлюзе (значения настроек обвязки и номера аккаунтов);
    # у `contract`, `link_unreverted`, `env_unreverted` (шлюз не применил и не вернул прежнее) значений нет; name —
    # имя устройства у `admin_*`, у удалённого — последнее из истории (нет — не узнано)
    "drift_item": {"kind": "reason_code", "key": "reason_code?", "mine": "str", "theirs": "str", "name": "str?"},
    # адрес, с которого шлюз приходил в сессию сопряжения, и имя хоста из его приветствия (пусто — не назвал)
    "join_host": {"addr": "address", "host": "str"},
    # пояснение проверки шлюза: код проверки (`gw.model.CheckCode`), код пояснения (`NoteCode`), данные — имена
    # через запятую (цепочки, интерфейсы, подсети, адреса: данные хоста, не слова) и число
    "gw_check": {"code": "reason_code", "note": "reason_code?", "names": "str?", "number": "int?"},
    # пояснение итога документа конфигурации (`gw.cfg.model.DocNote`), текст системы и о чём пояснение — имена
    # через запятую (данные, не слова): у `env_failed` — строки настроек обвязки, которые не применились, у
    # `env_unreverted` — разделы `env`, `link`, чьё прежнее значение не вернулось; причина пояснения — те же части,
    # что у события расхождения: у `env_failed`, `env_unreverted` — код (`wire.gwchan.reasons.CfgWhy`),
    # о чём код и число причины раздела из ответа, у `uplink_refused`, `uplink_revert_failed` — код причины обвязки;
    # `env_settled` — итог, ждавший долга перевыставления обвязки, сложился (частей нет)
    "gw_doc_note": {"code": "reason_code", "os": "os_text?", "names": "str?", "reason": "reason_code?", "key": "str?",
                    "n": "int?"},
    # оставшийся на новой версии после отката хода: шлюз (`slot`; нет — сервер AWG), на чём остался, причина его
    # неудачи (`updates.model.FleetWhy`), её код второго уровня, данные кода и текст системы — те же части, что у
    # причины хода; причина не разобрана — частей причины нет. Ссылка внутри записи — номер и имя на момент события
    "fleet_stay": {"slot": "slot?", "version": "version?", "reason": "reason_code?", "code": "reason_code?",
                   "key": "str?", "generation": "int?", "os": "os_text?"},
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
    "ifname": "awg0",
    "reason_code": "unknown",
    "op_name": "route.domains_put",
    "conf_key": "PostUp",
    "host_path": "/var/lib/awg-core/iface-prev/awg0.conf",
    "os_text": "connect: Connection refused",
    "version": "5.0.0",
    "server": "Сервер 2",
    "actor": "telegram:100200300",
    "participant": {"id": 7, "name": "Проба"},
    "profile": {"id": 12, "name": "Проба"},
    "device": {"id": 40, "name": "Ноутбук"},
    "slot": {"id": 1, "name": "Шлюз"},
    "remark": {"code": "disk_low", "rank": 110, "data": "{\"free_mb\": 512, \"need_mb\": 1024}"},
    "binding": {"provider": "telegram", "subject": "100200300", "name": "Проба", "handle": "proba"},
    "setting_flaw": {"file": "agent/updates.yaml", "key": "updates.poll_hour", "why": "range", "value": "25", "kept": True},
    "drift_item": {"kind": "env", "key": "lan_subnets", "mine": "192.0.2.0/24", "theirs": "198.51.100.0/24"},
    "join_host": {"addr": "203.0.113.7", "host": "gw-one"},
    "gw_check": {"code": "chains", "note": "missing", "names": "gw_fwd, gw_nat"},
    "gw_doc_note": {"code": "uplink_recover_failed", "os": "link_down"},
    "fleet_stay": {"slot": {"id": 1, "name": "Шлюз"}, "version": "5.0.1", "reason": "gateway", "code": "revert"},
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


def fits(kind: str, value: object) -> bool:
    """Значение по виду: скаляр — своей проверкой (`os_text` — строка без переводов строк не
    длиннее `proto.types.OS_TEXT_MAX`; `reason_code` — `[a-z0-9_]+`; `address` — IPv4-адрес;
    `net` — IPv4-сеть; `ifname` — имя интерфейса (`proto.types.IfName`); `op_name` — «модуль.операция»;
    `conf_key` — имя ключа конфига; `host_path` — абсолютный путь одной строкой; `actor` —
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
    if kind == "ifname":
        return SHAPES[IfName](value)
    if kind == "actor":
        return SHAPES[Actor](value)
    if not isinstance(value, str):
        return False
    if kind == "reason_code":
        return _REASON.fullmatch(value) is not None
    if kind == "op_name":
        return _OP_NAME.fullmatch(value) is not None
    if kind == "conf_key":
        return _CONF_KEY.fullmatch(value) is not None
    if kind == "host_path":
        return _HOST_PATH.fullmatch(value) is not None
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
