"""
compat.py — часть пакета reserve (см. __init__): возможности пары и матрица
направлений.

Возможности уходят в `hello`/`st`: по ним сторона понимает, что умеет вторая,
без разбора номеров версий. Туда же сторона кладёт свою линию совместимости
(`floor`): матрица сверяет линии, которые стороны назвали сами. Направление «мои пользователи → к резерву» готово, когда
обе стороны говорят новой формой канала пары (`id1`), резерв умеет прочитать мой пакет
(старший общий формат `pkg*`), поднять зону, бот основы и голосование, его выпуск не младше моего и линия совместимости
одна, поколение AWG одно, порты пользователей не пересекаются, у меня есть шлюз с
`rsv1`, обе стороны готовы (тумблер) и пакет у резерва свежий. Одинаковые
версии — оба направления; разные — «новый принимает старого». Списка
совместимых версий нет: правило вычисляется.
"""
from __future__ import annotations

import logging

from awgbot.common import config, pairid1
from awgbot.common.compat import COMPAT_FLOOR, version_key
from typing import Any

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
awglock: Any = None                                 # awgbot.infra.awglock — в момент вызова
hostmetrics: Any = None                             # awgbot.infra.hostmetrics — в момент вызова
rsvjrn: Any = None                                  # awgbot.util.rsvjrn — в момент вызова
rsvzone: Any = None                                 # awgbot.infra.rsvzone — в момент вызова
triggers: Any = None                                # awgbot.util.rsvjrn.triggers — в момент вызова

log = logging.getLogger("awgbot.domain.services.reserve.compat")   # имя журнала — прежнее

# возможности основного бота в паре (контракт канала, не версия)
# seal1 — ключ пакета при переезде кнопкой принимается только конвертом к разовому ключу
# процесса открытия (`go_req` → `open_eph` → `go{sealed}`)
# quo1 — кворум: состав линии, зонды, взгляды и решения по большинству (с 4.2.0)
# ret1 — слово `resume` (возврат сорвался у основы — гость снова у резерва) и `oid` в `up`/`taken`
# pult1 — пульт у основы: поле `tg_pult` в `st` и слово `pult_back` (основа отдаёт Telegram гостю)
# id1 — новая форма канала пары (common/pairid1): администратор назван описателем идентичности; второй
# стороне без неё переезд, голосование и журнал не идут
# pkg4 — один формат пакета (версия записи 3): журнал — его частью `jrn`, есть она или нет
CAPS: tuple[str, ...] = pairid1.CAPS


def peer_can(peer: dict, cap: str) -> bool:
    """Умеет ли вторая сторона возможность `cap` (по её последнему `st`/hello)."""
    return cap in (peer.get("caps") or [])


def peer_speaks_id1(peer: dict) -> bool | None:
    """Говорит ли вторая сторона новой формой канала пары (`pairid1.speaks` по её последнему
    `st`/hello): None — возможностей она ещё не называла."""
    return pairid1.speaks(peer.get("caps"))


def peer_below_floor(peer: dict) -> bool:
    """Вторая сторона названа без новой формы канала пары: возможности она назвала, `id1` среди
    них нет. Ей не идут пакет, журнал, голосование и переезд кнопкой. Возможностей ещё не
    называла — не «ниже»: решать рано, поведение прежнее."""
    return peer_speaks_id1(peer) is False
# журнал данных (util/rsvjrn): события вместо пакета на каждое изменение, снимок с частью `jrn`, возврат
# без слияния — объявляется, только если у SQLite есть JSON-функции и захват событий встал
JOURNAL_CAPS: tuple[str, ...] = (pairid1.JOURNAL,)
PKG_FORMATS: tuple[str, ...] = pairid1.PKG_FORMATS    # по старшинству: последний — самый новый


_JSON_OK: dict = {}


def journal_capable() -> bool:
    """Умеет ли этот процесс журнал: JSON-функции SQLite есть, захват не отказал.
    Проба JSON — один раз за процесс (зовётся из `st` раз в 5 с)."""
    import sqlite3
    if triggers.capture_failed():
        return False
    probe = rsvjrn.json_ok                                   # ключ — сама проба (подмена в тестах — своя запись)
    if probe not in _JSON_OK:
        con = sqlite3.connect(":memory:")
        try:
            _JSON_OK[probe] = probe(con)
        finally:
            con.close()
    return bool(_JSON_OK[probe])


def tg_path_capable() -> bool:
    """Оболочка зоны с veth `awggx` стоит (state.json: tg=up) — агенты шлюзов
    основы могут выходить в Telegram через мою зону (`rsvtg1`)."""
    try:
        return str(rsvzone.state().get("tg") or "") == "up"
    except Exception:                                         # noqa: BLE001
        return False


def caps() -> list[str]:
    """Возможности этого процесса в паре: постоянные, если умеет — журнал, если
    оболочка зоны с `awggx` стоит — выход агентов в Telegram."""
    return list(CAPS) + (list(JOURNAL_CAPS) if journal_capable() else []) + (["rsvtg1"] if tg_path_capable() else [])


def journal_pair(mine: list[str], theirs: list[str]) -> bool:
    """Направление идёт журналом, когда `jrn1` у обеих сторон и обе говорят новой формой
    канала (`id1`): журнал новой схемы базы прежний выпуск не прочтёт, а `jrn1` он объявляет."""
    return "jrn1" in (mine or []) and "jrn1" in (theirs or []) and pairid1.spoken(mine or [], theirs or [])


# минимум выпуска второго сервера для пары — выпуск, с которого идёт новая форма канала пары (id1,
# common/pairid1): одно значение на разбор приглашения, рубеж сопряжения, слова отказов и причину
# матрицы. Сама пара решается по возможности (id1), номер — только для строки приглашения и слов
PAIR_FLOOR = pairid1.PAIR_FLOOR
PAIR_FLOOR_RELEASE = pairid1.PAIR_FLOOR_RELEASE        # он же в словах для человека — номер, который можно поставить


def below_pair_floor(version: str) -> bool:
    """Выпуск второго сервера ниже PAIR_FLOOR (не читается — тоже ниже: пару с ним не создать)."""
    have = version_key(str(version or "").lstrip("v"))
    return have is None or have[:3] < version_key(PAIR_FLOOR)[:3]


# линия совместимости стороны, которая её не назвала: поле `floor` не шлют только выпуски до его
# появления, а все они — от 4.2.0 (кворум и пакет формата 2) до последнего без поля — стоят на
# линии 4.0.0. Своя линия сюда не годится: она сдвинется, а молчащая сторона останется на прежней
LEGACY_FLOOR = "4.0.0"

_BAD_FLOOR: dict = {}


def _line(raw) -> tuple | None:
    key = version_key(str(raw or "").strip().lstrip("v"))
    return tuple(key[:3]) if key else None                # линии сравниваются по X.Y.Z, как выпуски


def peer_floor(raw) -> str:
    """Линия совместимости второго сервера из его `floor` (`hello`, `pair_eph`, `st`):
    поля нет — LEGACY_FLOOR; значение не по форме версии — как отсутствующее, со
    строкой в журнал (раз на значение: `st` приходит с каждой сменой)."""
    if raw is None or raw == "":
        return LEGACY_FLOOR
    key = _line(raw) if isinstance(raw, str) else None
    if key is None:
        if _BAD_FLOOR.get("last") != repr(raw):
            _BAD_FLOOR["last"] = repr(raw)
            log.warning("резерв: линия совместимости второго сервера не читается (%.40r) — считаю v%s",
                        raw, LEGACY_FLOOR)
        return LEGACY_FLOOR
    return ".".join(str(x) for x in key)


def side_line(s: dict) -> tuple | None:
    """Линия совместимости стороны для сравнения. Сторона без неё — запись прежнего
    вида — на LEGACY_FLOOR, как и сторона, не приславшая поле."""
    return _line((s or {}).get("floor") or LEGACY_FLOOR)


_NEEDED_TO_HOST: tuple[str, ...] = ("zone1", "guest1", "quo1")   # quo1 — переезд решает кворум: без него направления не готовы


def pkg_format(mine: list[str], theirs: list[str]) -> str:
    """Старший общий формат пакета; пусто — общего нет."""
    common = [f for f in PKG_FORMATS if f in mine and f in theirs]
    return common[-1] if common else ""


def side(name: str, version: str, caps: list[str], gen: int, ports: list[int], ready: bool,
         has_gateway: bool, *, floor: str, zone: str = "") -> dict:
    """Описание стороны для матрицы — одно и то же для своей и чужой. `floor` —
    линия совместимости ЭТОЙ стороны, умолчания нет: своя — COMPAT_FLOOR, второго
    сервера — `peer_floor(его поле)`; подставленная в чужую сторону своя линия
    делала проверку линии всегда «равны». `zone` — почему сторона не может
    принять пользователей (нет порта вебхука, dnsmasq…); пусто — может."""
    return {"name": name, "version": str(version or ""), "caps": list(caps or []), "gen": int(gen or 0),
            "ports": [int(p) for p in (ports or [])], "ready": bool(ready), "gw": bool(has_gateway),
            "floor": str(floor or ""), "zone": str(zone or "")[:120]}


def mem_available_mb() -> int | None:
    """Доступная память хоста (MemAvailable, без свопа), МБ; не прочитать — None."""
    ram = hostmetrics.read_ram()
    return None if ram is None else int(ram[1])


def mem_why(db_bytes: int | None, free_mb: int | None) -> str:
    """Не хватает памяти гостевому экземпляру с базой `db_bytes` (вес гостя с хранилищем —
    `rsvzone.guest_need_mb`) — причина словами; хватает, память не прочитана или проверять
    нечего (`db_bytes` None: зона занята — гость уже здесь, его память уже занята) — пусто:
    «не узнать» не значит «не хватает»."""
    if db_bytes is None:
        return ""
    need = rsvzone.guest_need_mb(int(db_bytes or 0))
    if free_mb is None or free_mb >= need:
        return ""
    return f"на сервере не хватает памяти для гостевого экземпляра: нужно {need} МБ, доступно {free_mb} МБ"


def zone_why(db_bytes: int | None = 0) -> str:
    """Чего не хватает гостевой зоне на этом сервере — по плану скрипта зоны и
    доступной памяти (под базу второй стороны `db_bytes`, 0 — не известна; None —
    память не проверять, зона занята);
    пусто — всё есть. Кэш на 10 минут: план — вызов скрипта; память читается
    вместе с ним, чтобы причина не мигала на каждом `st` у порога."""
    import time
    cache = zone_why.__dict__
    now = time.monotonic()
    if cache.get("at") and now - cache["at"] < 600:
        return str(cache.get("why") or "") or mem_why(db_bytes, cache.get("free"))
    plan = rsvzone.plan()
    why = ""
    if plan.get("error"):
        why = "план зоны не прочитан"
    elif str(plan.get("dnsmasq") or "yes") == "no":
        why = "на сервере нет dnsmasq — резолвер зоны не поднимется"
    elif str(plan.get("python") or "yes") == "no":
        why = "на сервере нет python для состояния зоны"
    elif str(plan.get("webhook_port") or "") in ("", "none"):
        why = "нет свободного порта для вебхука (443, 80, 88, 8443 заняты)"
    free = mem_available_mb()
    cache.update(at=now, why=why, free=free)
    return why or mem_why(db_bytes, free)


def my_side(ready: bool, has_gateway: bool, ports: list[int], db_bytes: int | None = 0) -> dict:
    try:
        gen = int(awglock.generation())
    except Exception:                                     # noqa: BLE001 — манифеста нет (стенд без модуля)
        gen = 0
    try:
        zone = zone_why(db_bytes) if ready else ""       # db_bytes — база второй стороны: её гость понесёт здесь
    except Exception:                                     # noqa: BLE001 — план недоступен
        zone = ""
    return {**side(name=str(config.SERVER_NAME or ""), version=str(config.INSTALLED_VERSION).lstrip("v"),
                   caps=caps(), gen=gen, ports=ports, ready=ready, has_gateway=has_gateway,
                   floor=COMPAT_FLOOR, zone=zone), "me": True}


def _not_ready(s: dict) -> str:
    """Причина «готовность выключена» — с указанием стороны; своя сторона — по
    признаку `me` (имена серверов могут совпадать)."""
    return "здесь выключено «Готов быть резервом»" if s.get("me") else f"у «{s.get('name') or 'резерв'}» выключено «Готов быть резервом»"


def _ver_at(s: dict) -> str:
    """Версия стороны словами причины: своя — «здесь vX», вторая — «у «Имя» vX»."""
    return f"здесь v{s.get('version')}" if s.get("me") else f"у «{s.get('name') or 'резерв'}» v{s.get('version')}"


def _below_floor_why(s: dict, named: bool = True) -> str:
    """Сторона без новой формы канала пары (возможности названы, `id1` нет) — причина «обнови»;
    пусто — сторона её знает или возможностей ещё не называла. Слова несут «обнов»: по ним
    уведомление о несовместимости узнаёт причину про версию (session._compat_reason). `named` —
    вторая сторона названа по имени (карточка); без имени — когда её уже называет заголовок
    уведомления. Номер — выпуска, который можно поставить, а не пола в коде."""
    if not peer_below_floor(s):
        return ""
    if s.get("me"):
        return f"здесь v{s.get('version')} — обнови этот сервер до v{PAIR_FLOOR_RELEASE} или новее"
    who = f"«{s.get('name') or 'резерв'}» " if named else ""
    return f"{who}на v{s.get('version')} — обнови его до v{PAIR_FLOOR_RELEASE} или новее"


def direction_ready(src: dict, dst: dict, *, pkg_fresh: bool = True, named: bool = True) -> tuple[bool, str]:
    """Готово ли направление «пользователи src → на dst». (True, "") или (False, причина
    для строки карточки; `named=False` — причина «обнови» без имени второй стороны: его
    называет заголовок уведомления)."""
    vs, vd = version_key(src.get("version", "")), version_key(dst.get("version", ""))
    if vs is None or vd is None:
        return False, "версия второго сервера не прочитана"
    # сторона без id1 — раньше готовности: при выключенном у неё тумблере карточка назвала бы тумблер,
    # а чинить нужно выпуск; и раньше формата пакета и кворума — их отказ звал бы «выпуск новее» не туда
    old = _below_floor_why(src, named) or _below_floor_why(dst, named)
    if old:
        return False, old
    if not src.get("ready"):
        return False, _not_ready(src)
    if not dst.get("ready"):
        return False, _not_ready(dst)
    if not pkg_format(src.get("caps", []), dst.get("caps", [])):
        return False, f"«{dst.get('name') or 'резерв'}» не читает формат данных переезда — нужен выпуск новее"
    missing = [c for c in _NEEDED_TO_HOST if c not in dst.get("caps", [])]
    if missing == ["quo1"]:
        return False, f"«{dst.get('name') or 'резерв'}» не поддерживает кворум (версия ниже v4.2.0) — требуется обновление"
    if missing:
        return False, f"«{dst.get('name') or 'резерв'}» не умеет принимать пользователей — нужен выпуск новее"
    if "quo1" not in src.get("caps", []):                    # переезд решает кворум: без quo1 у любой стороны направлений нет
        return False, f"«{src.get('name') or 'резерв'}» не поддерживает кворум (версия ниже v4.2.0) — требуется обновление"
    if dst.get("zone"):
        return False, (f"здесь: {dst['zone']}" if dst.get("me") else f"у «{dst.get('name') or 'резерв'}»: {dst['zone']}")
    if not src.get("gw"):
        return False, "нужен хотя бы один шлюз с агентом новой линии"
    if vd[:3] < vs[:3]:
        # «здесь» — только о своей стороне (`me`): причина направления к себе (src — вторая сторона)
        # иначе называла бы «здесь» чужую версию
        return False, f"{_ver_at(dst)}, {_ver_at(src)} — нужен резерв не младше"
    if side_line(src) != side_line(dst):
        return False, "у серверов разные линии совместимости"
    if src.get("gen") and dst.get("gen") and src["gen"] != dst["gen"]:
        return False, "у серверов разные поколения AmneziaWG"
    clash = sorted(set(src.get("ports", [])) & set(dst.get("ports", [])))
    if clash:
        return False, f"порт AWG {clash[0]} занят на обоих серверах"
    if not pkg_fresh:
        return False, "данные для переезда у резерва устарели"
    return True, ""
