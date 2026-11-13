"""pairid1.py — новая форма канала пары серверов: возможность `id1`.

Под возможностью — та же идея, что в канале шлюза: человек назван описателем
идентичности, а не номером аккаунта. Отсюда: описатель администратора в
конвертах сопряжения и в слове `st`, один формат пакета `pkg4` вместо двух
прежних, пол совместимости пары — выпуск, с которого идёт новая схема базы.

Новой формой стороны говорят, только когда возможность есть у обеих. Второй
стороне без неё этот сервер называет меньше, чем умеет: переезд, зона, голосование
и журнал с ней не идут (реплика новой схемы прежнему коду не читается), поэтому
их возможности ей не объявляются, а готовность — «нет».

Разбор конвертов строгий: лишнее поле, не тот тип, значение не по форме — отказ
целиком (`PairFormError`, причина — кодовым словом).
"""
from __future__ import annotations

import re
from typing import Final, Iterable

from awgbot.common import idwire

CAP: Final = "id1"
PKG: Final = "pkg4"                                      # один формат пакета: журнал — частью `jrn`, есть она или нет
JOURNAL: Final = "jrn1"
TG_PATH: Final = "rsvtg1"                                # выход агентов шлюзов в Telegram через зону — по оболочке зоны
PAIR_FLOOR: Final = "4.9.0"                              # с этого выпуска сторона читает новую форму
# Тот же пол в словах для человека («обнови до…», «не ниже…»): номер выпуска, который можно поставить.
# Пол в коде ниже — его проходят и сборки дерева до выпуска, а выпуска с номером пола нет.
PAIR_FLOOR_RELEASE: Final = "5.0.0"

# Прежняя форма — замороженные перечни выпуска, с которого идёт обновление: по ним
# строятся эталоны провода.
CAPS_PRIOR: Final[tuple[str, ...]] = ("pair1", "pkg2", "zone1", "guest1", "keys1", "peer1", "hook1", "seal1", "quo1",
                                      "ret1", "pult1")
JOURNAL_CAPS_PRIOR: Final[tuple[str, ...]] = ("pkg3", "jrn1")
PKG_FORMATS_PRIOR: Final[tuple[str, ...]] = ("pkg2", "pkg3")

# Новая форма: постоянные возможности; журнал и выход в Telegram через зону — по условию.
CAPS: Final[tuple[str, ...]] = ("pair1", "zone1", "guest1", "keys1", "peer1", "hook1", "seal1", "quo1", "ret1",
                                "pult1", PKG, CAP)
PKG_FORMATS: Final[tuple[str, ...]] = (PKG,)
CAPS_MAX: Final = 16                                     # потолок числа возможностей в слове (словарь провода)

# Что остаётся от пары со второй стороной без `id1`: сопряжение и ключи, взгляд «вторая сторона жива»,
# приём сообщений Telegram на её адресе, конверт ключа, возврат и пульт — то, что не везёт реплику.
BELOW_FLOOR: Final[frozenset[str]] = frozenset({"pair1", "keys1", "peer1", "hook1", "seal1", "ret1", "pult1", TG_PATH})
# Слова, которые такой стороне не уходят и от неё не принимаются: пакет и реплика, журнал целиком (события,
# подтверждения, досылка, «эпоха ушла», пачки счётчиков, хвост), голосование и опрос взглядов, переезд кнопкой.
# Перечень закрытый — поимённо: новый вид слова канала пары обязан попасть либо сюда, либо в
# BELOW_FLOOR_SPOKEN (сторож — тест словаря).
BELOW_FLOOR_SILENT: Final[frozenset[str]] = frozenset({
    "pkg", "go_req", "go", "released", "ask", "ask_no",
    "jev", "jack", "jneed", "jstale", "jcnt", "jcack", "jtail", "jtail_ok", "jc9none",
    "qkeys", "qkeys_ok", "qmem", "qmem_ok", "qpause", "qprobe", "qstate", "qview",
})
# Из перечня молчания одно слово двойного смысла: `released` — и конец переезда кнопкой (я отдаю бота),
# и ответ резерва в возврате (реплика или право записи). В идущем возврате оно идёт и принимается —
# эпизод, начатый до обновления, обязан закончиться; вне возврата — молчание и отказ.
BELOW_FLOOR_RETURN_WORDS: Final[frozenset[str]] = frozenset({"released"})
# Слова, которые идут и ей: сессия и сопряжение, состояние, стороны зоны для линков её шлюзов, ответы на её
# пакет, слова уже идущего эпизода переезда и возврата (его начала новая форма не допустит, а начатый до
# обновления эпизод обязан закончиться), пульт.
BELOW_FLOOR_SPOKEN: Final[frozenset[str]] = frozenset({
    "hello", "ping", "pong", "st", "slots", "slots_ok", "relay",
    "pair_eph", "pair_ok", "pair_admin", "pair_refused", "pair_wrong",
    "pkg_ok", "pkg_bad",
    "open_eph", "up", "taken", "down", "back_req", "back", "resume", "wiped", "gone", "evict", "blocks", "pult_back",
})
# Поля слова `st`, которые ей не кладутся.
BELOW_FLOOR_ST_DROPPED: Final[frozenset[str]] = frozenset({"jrn", "quo", "rfp", "exposed", "tg_pult", "admin", "you"})

# Пакет `pkg4`: метка формата в заголовке — версия записи 3 (прежний пакет процесс открытия
# отвергает до разбора); части под ключом пакета. Часть `ui` — живое меню и служебные
# сообщения чатов из хранилища бота основы (common/uihand); основа кладёт её всегда, а пакет
# без неё открывается — гость тогда рисует меню заново.
PKG_RECORD: Final = 3
PKG_PARTS: Final[tuple[str, ...]] = ("vpn", "conf.agent", "conf.bot", "app_guest", "lists", "ui", "db", "jrn")
PKG_PARTS_OPTIONAL: Final[frozenset[str]] = frozenset({"jrn", "ui"})

_KEY: Final = re.compile(r"[A-Za-z0-9+/]{43}=\Z")        # ключ WireGuard: base64 от 32 байт
_OBF_KEYS: Final[tuple[str, ...]] = ("jc", "jmin", "jmax", "s1", "s2", "s3", "s4", "h1", "h2", "h3", "h4")
_OBF_VALUE: Final = re.compile(r"[0-9]{1,10}(-[0-9]{1,10})?\Z")
_HOST: Final = re.compile(r"[A-Za-z0-9.:_-]{0,253}\Z")
_LINE: Final = re.compile(r"[A-Za-z0-9_-]{0,64}\Z")


class PairFormError(ValueError):
    """Конверт сопряжения не принят; причина — кодовым словом: `not_dict`,
    `extra_key`, `missing`, `key`, `obf`, `host`, `line`, `admin <причина описателя>`."""


def spoken(own: Iterable[str], peer: Iterable[str]) -> bool:
    """Говорят ли стороны новой формой: возможность есть у обеих."""
    return CAP in tuple(own) and CAP in tuple(peer)


def prior_caps(mine: Iterable[str]) -> list[str]:
    """Из своих возможностей — те, что не требуют новой схемы базы; порядок — свой. Второй
    стороне без `id1` слово `st` называет их и саму `id1` (floor.st_below_floor)."""
    return [c for c in mine if c in BELOW_FLOOR]


def silent_below_floor(kind: str) -> bool:
    """Вид сообщения, который второй стороне без `id1` не уходит (и от неё не принимается)."""
    return kind in BELOW_FLOOR_SILENT


def speaks(peer_caps: Iterable[str] | None) -> bool | None:
    """Говорит ли вторая сторона новой формой, по её возможностям из последнего `hello`/`st`:
    True — `id1` среди них; False — возможности названы, `id1` нет; None — она их ещё не называла
    (до первого слова с возможностями решать рано: ни запрещать, ни говорить новой формой)."""
    caps = tuple(peer_caps or ())
    if not caps:
        return None
    return CAP in caps


def _descriptor(raw: object) -> list[dict[str, str]]:
    try:
        return idwire.check_descriptor(raw)
    except idwire.IdWireError as e:
        raise PairFormError(f"admin {e}") from None


def _host(raw: object) -> str:
    if not isinstance(raw, str) or _HOST.match(raw) is None:
        raise PairFormError("host")
    return raw


def check_pair_admin(raw: object) -> dict[str, object]:
    """Конверт `pair_admin` принявшего приглашение: его администратор описателем
    и собственный адрес сервера (пусто — не задан)."""
    if not isinstance(raw, dict):
        raise PairFormError("not_dict")
    if set(raw) != {"admin", "self_host"}:
        raise PairFormError("extra_key" if set(raw) - {"admin", "self_host"} else "missing")
    return {"admin": _descriptor(raw.get("admin")), "self_host": _host(raw.get("self_host"))}


def check_pair_ok(raw: object) -> dict[str, object]:
    """Конверт `pair_ok` пригласившего: ключи линка пары, параметры обфускации,
    его администратор описателем, собственный адрес и линия базы (принявший
    сверяет её со своей: одна линия — базы серверов копии одной)."""
    if not isinstance(raw, dict):
        raise PairFormError("not_dict")
    need = {"psk", "priv", "peer_pub", "obf", "admin", "self_host", "line"}
    if set(raw) != need:
        raise PairFormError("extra_key" if set(raw) - need else "missing")
    keys: dict[str, str] = {}
    for name in ("psk", "priv", "peer_pub"):
        val = raw.get(name)
        if not isinstance(val, str) or _KEY.match(val) is None:
            raise PairFormError("key")
        keys[name] = val
    obf = raw.get("obf")
    if not isinstance(obf, dict) or {str(k).lower() for k in obf} != set(_OBF_KEYS) or len(obf) != len(_OBF_KEYS):
        raise PairFormError("obf")
    clean: dict[str, str] = {}
    for k, v in obf.items():
        if not isinstance(k, str) or not isinstance(v, (str, int)) or isinstance(v, bool) \
                or _OBF_VALUE.match(str(v)) is None:
            raise PairFormError("obf")
        clean[k] = str(v)
    line = raw.get("line")
    if not isinstance(line, str) or _LINE.match(line) is None:
        raise PairFormError("line")
    return {**keys, "obf": clean, "admin": _descriptor(raw.get("admin")), "self_host": _host(raw.get("self_host")),
            "line": line}


def st_admin(descriptor: list[dict[str, str]]) -> dict[str, object]:
    """Поля слова `st` об администраторе: описатель и — на окно совместимости —
    номер основной привязки, которого требует сторона прежнего выпуска (нет
    привязок — 0)."""
    subjects = idwire.subjects(descriptor)
    return {"admin": descriptor, "admin_id": int(subjects[0]) if subjects else 0}
