"""plan.py — версии ролей в выпуске, участники, шаг хода (выпуск набора и цель кнопки — `updates/_aim.py`).

Версия роли в выпуске T — новейший выпуск своей линии ≤ T, адресованный роли.

Участник хода — шлюз на связи (сессия канала открыта), своей линии выпуска (`Slot.usable`; шлюз другой линии —
«голая карточка», никогда не участник) и на сборке из выпуска; прочие никого не держат. Порядок хода — резервные
по номеру слота, активный последним.
"""
from __future__ import annotations

from functools import partial
from typing import Callable, TypeVar

from awgbot.agent.slots.model import NO_SLOT, Channel, Slot, SlotId
from awgbot.agent.updates import _cache as cache
from awgbot.agent.updates import store as st
from awgbot.agent.updates._aim import release, release_of, releases
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet.common import IN_FLIGHT, Rec
from awgbot.agent.updates.github import pick as pk
from awgbot.agent.updates.github.release import Release, parse_version
from awgbot.agent.updates.store import ACTIVE_RUN
from awgbot.proto import release as own_release
from awgbot.proto.errors import ApiError


def gw_target(c: Ctx, rel: str = "") -> Release | None:
    """Версия агента шлюза в выпуске (пусто — в выпуске набора); `None` — шлюзов выпуск не трогает."""
    ver = parse_version(rel or release(c))
    got = releases(c)
    if ver is None or got is None:
        return None
    return pk.role_target(got, "gateway", ver, own_release.LINE)


Rows = Callable[[], list[Rec]]
"""Строки слотов одного такта: первый вызов собирает (`gateways`), следующие отдают собранное."""


T = TypeVar("T")


def _of_slot(read: Callable[[], T]) -> T | None:
    """Чтение о слоте: слот снят (`failed{no_slot}`) — `None`, прочие отказы — наверх. Слот, снятый между
    чтением перечня и его каналом, строки не даёт, а не роняет такт."""
    try:
        return read()
    except ApiError as e:
        if e.name == "failed" and (e.data or {}).get("why") == NO_SLOT:
            return None
        raise


def _row(s: Slot, ch: Channel, got: list[Release], active: SlotId | None) -> Rec:
    """Строка слота для набора. Поля: slot, name, label, version, online, since (момент открытия сессии; не
    назван — пусто), active, usable, release, participant."""
    ver = str(ch.version or "")
    parsed = parse_version(ver)
    is_release = parsed is not None and bool(got) and pk.is_release_build(parsed, got)
    online = bool(ch.online)
    row: Rec = {"slot": int(s.id), "name": str(s.name), "label": str(s.label or ""), "version": ver,
                "online": online, "since": str(ch.since or ""),
                "active": active is not None and int(active) == int(s.id),
                "usable": bool(s.usable), "release": is_release}
    row["participant"] = online and bool(s.usable) and is_release
    return row


def _active(c: Ctx) -> SlotId | None:
    return c.routing.active().slot if c.routing is not None else None


def gateways(c: Ctx, slots: list[Slot] | None = None) -> list[Rec]:
    """Слоты для набора по порядку хода: резервные (по номеру), активный последним. `slots` — перечень, уже
    прочитанный тактом (не назван — читается здесь); канал каждого слота — вызов службы хоста."""
    api = c.slots
    if api is None:
        return []
    got = releases(c) or []
    active = _active(c)
    out = []
    for s in api.list() if slots is None else slots:
        ch = _of_slot(partial(api.channel, s.id))
        if ch is not None:
            out.append(_row(s, ch, got, active))
    out.sort(key=lambda r: (r["active"], r["slot"]))
    return out


def once(c: Ctx, slots: list[Slot] | None = None) -> Rows:
    """Сборщик строк одного такта: каналы читаются не раньше, чем строки понадобились, и не больше раза — такт,
    где сервер посреди своего шага, их не читает вовсе."""
    made: list[list[Rec]] = []

    def rows() -> list[Rec]:
        if not made:
            made.append(gateways(c, slots))
        return made[0]
    return rows


def slot_of(c: Ctx, slot: int) -> Slot | None:
    """Строка слота без канала (без вызова службы хоста); слота нет — `None`."""
    api = c.slots
    if api is None:
        return None
    return _of_slot(partial(api.get, int(slot)))


def row(c: Ctx, slot: int) -> Rec | None:
    """Строка одного слота — одним каналом; слота нет — `None`."""
    s = slot_of(c, slot)
    if s is None or c.slots is None:
        return None
    ch = _of_slot(partial(c.slots.channel, s.id))
    return None if ch is None else _row(s, ch, releases(c) or [], _active(c))


def server_step(c: Ctx, tgt: Release | None, top: int | None) -> Release | None:
    """Ступень сервера к его версии в выпуске `tgt` (тем же выбором цели роли среди выпусков «≤ tgt» под потолком
    поколения `top`, прочитанным вызывающим); `None` — сервер уже на своей версии в выпуске или ступени нет."""
    inst = cache.installed()
    got = releases(c) or []
    if inst is None or tgt is None:
        return None
    want = pk.role_target(got, "main", tgt.version, own_release.LINE)
    if want is None or want.version <= inst:
        return None
    capped = [r for r in got if r.version <= tgt.version]
    return pk.pick_target(inst, capped, "main", own_release.LINE, top)


def main_target(c: Ctx, tgt: Release | None) -> Release | None:
    if tgt is None:
        return None
    mt = pk.role_target(releases(c) or [], "main", tgt.version, own_release.LINE)
    inst = cache.installed()
    return mt if mt is not None and inst is not None and mt.version > inst else None


def behind(version: str, want: tuple[int, ...]) -> bool:
    """Шлюзу нужен шаг хода: версия не прочитана либо ниже выпуска набора (новее его — вниз не ведём)."""
    got = parse_version(version)
    return got is None or got < want


def progress(c: Ctx, run: Rec, rows: Rows) -> tuple[int, int]:
    """(шаг, всего) хода — строке главной и слову хода; строки — сборщика такта. Счёт — из знания агента: запись
    хода (цель, выбранная при старте) и сохранённый список, без потолка поколения — он чтение службы хоста, а
    главная и слово хода от её молчания при идущем переезде не падают. Ступень сервера, которую держит потолок,
    в счёте остаётся: «шаг N из M» — оценка, ступень под потолком выбирает такт."""
    tgt = release_of(c, str(run.get("tag") or ""))
    steps = run.get("steps") or []
    gw_done = {int(s[1]) for s in steps if s[0] == "gw"}
    main = any(s[0] == "main" for s in steps)
    want = gw_target(c, tgt.tag) if tgt is not None else None
    left = 0
    if want is not None:
        left = sum(1 for g in rows() if g["participant"] and g["slot"] not in gw_done
                   and behind(g["version"], want.version))
    server_left = 1 if not main and server_step(c, tgt, None) is not None else 0
    done = len(gw_done) + (1 if main else 0)
    total = max(1, done + left + server_left)
    return min(done + 1, total), total


def running(c: Ctx) -> bool:
    return c.store.get_dict(st.RUN).get("state") in ACTIVE_RUN


def in_flight(c: Ctx, slot: int | None = None) -> bool:
    """Шаг шлюза `slot` (не назван — какого-либо) ещё не закончен: команда поставлена, ушла или принята — в ходе
    набора или вне его."""
    slots = c.store.gw_slots() if slot is None else [int(slot)]
    return any(c.store.gw(s).get("state") in IN_FLIGHT for s in slots)


def links_busy(c: Ctx) -> bool:
    """Идёт смена ключей линка или подключение шлюза: ход их ждёт — как и они ждут ход (перезапуск агента
    посреди переключения ключей сжёг бы попытку)."""
    if c.slots is None:
        return False
    if c.slots.joins():
        return True
    return any(c.slots.rekey_state(s.id).busy for s in c.slots.list())


__all__ = ["Rows", "behind", "gateways", "gw_target", "in_flight", "links_busy", "main_target", "once", "progress",
           "row", "running", "server_step", "slot_of"]
