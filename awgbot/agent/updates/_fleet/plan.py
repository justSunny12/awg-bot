"""plan.py — выпуск набора, версии ролей в выпуске, цель кнопки, участники, шаг хода.

Выпуск набора — версия сервера AWG; выпуск только для шлюзов не двигает версию сервера, и после зафиксированного
хода к нему выпуском набора остаётся его тег — пока версия сервера в нём та же, что стоит. Версия роли в выпуске T
— новейший выпуск своей линии ≤ T, адресованный роли. Цель кнопки — новейший рассматриваемый выпуск своей линии
для любой роли выше выпуска набора (барьер непрочитанных и потолок поколения — как у выбора цели роли).

Участник хода — шлюз на связи (сессия канала открыта), своей линии выпуска (`Slot.usable`; шлюз другой линии —
«голая карточка», никогда не участник) и на сборке из выпуска; прочие никого не держат. Порядок хода — резервные
по номеру слота, активный последним.
"""
from __future__ import annotations

from typing import Optional

from awgbot.agent.updates import store as st
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet.common import ACTIVE_RUN, IN_FLIGHT, Rec
from awgbot.agent.updates._self import cache
from awgbot.agent.updates.github import pick as pk
from awgbot.agent.updates.github.release import Release, parse_version, tag_of
from awgbot.proto import release as own_release


def releases(c: Ctx) -> Optional[list[Release]]:
    return cache.cached(c, strict=False)


def release_of(c: Ctx, tag: str) -> Release | None:
    return cache.release_of(c, tag)


def release(c: Ctx) -> str:
    """Выпуск набора — тег; пусто — сервер не на сборке из выпуска или выпуски ещё не проверялись."""
    inst = cache.installed()
    got = releases(c)
    if inst is None or got is None or not pk.is_release_build(inst, got):
        return ""
    kept = c.store.get(st.RELEASE)
    want = parse_version(kept)
    if want is not None and want > inst:
        main = pk.role_target(got, "main", want, own_release.LINE)
        if main is not None and main.version == inst:
            return tag_of(kept)
    return tag_of(own_release.VERSION)


def gw_target(c: Ctx, rel: str = "") -> Release | None:
    """Версия агента шлюза в выпуске (пусто — в выпуске набора); `None` — шлюзов выпуск не трогает."""
    ver = parse_version(rel or release(c))
    got = releases(c)
    if ver is None or got is None:
        return None
    return pk.role_target(got, "gateway", ver, own_release.LINE)


def pick(c: Ctx, inst: tuple[int, ...], got: list[Release], ceiling: Optional[int]) -> Release | None:
    """Цель кнопки по списку: новейший выпуск своей линии для любой роли выше выпуска набора."""
    base = parse_version(release(c) or "") or inst
    stop = pk.barrier(inst, got)
    best: Release | None = None
    for r in got:
        if r.version <= base or (stop is not None and r.version >= stop):
            continue
        if r.not_target or r.line() != own_release.LINE or not (r.applies_to("main") or r.applies_to("gateway")):
            continue
        if ceiling is not None and r.awg_generation() > ceiling:
            continue
        if best is None or r.version > best.version:
            best = r
    return best


def target(c: Ctx) -> Release | None:
    """Цель кнопки без сети — по сохранённому списку; `None` — обновлять не на что."""
    from awgbot.agent.updates._self.target import ceiling
    inst = cache.installed()
    got = releases(c)
    if inst is None or got is None or not pk.is_release_build(inst, got):
        return None
    return pick(c, inst, got, ceiling(c))


def gateways(c: Ctx) -> list[Rec]:
    """Слоты для набора по порядку хода: резервные (по номеру), активный последним. Поля: slot, name, label,
    version, online, active, device, usable, release, participant."""
    if c.slots is None:
        return []
    got = releases(c) or []
    active = c.routing.active().slot if c.routing is not None else None
    out: list[Rec] = []
    for s in c.slots.list():
        ch = c.slots.channel(s.id)
        ver = str(ch.version or "")
        parsed = parse_version(ver)
        is_release = parsed is not None and bool(got) and pk.is_release_build(parsed, got)
        online = bool(ch.online)
        row: Rec = {"slot": int(s.id), "name": str(s.name), "label": str(s.label or ""), "version": ver,
                    "online": online, "active": active is not None and int(active) == int(s.id), "device": True,
                    "usable": bool(s.usable), "release": is_release}
        row["participant"] = online and bool(s.usable) and is_release
        out.append(row)
    out.sort(key=lambda r: (r["active"], r["slot"]))
    return out


def server_step(c: Ctx, tgt: Release | None) -> Release | None:
    """Ступень сервера к его версии в выпуске `tgt` (тем же выбором цели роли под потолком «≤ tgt»); `None` —
    сервер уже на своей версии в выпуске или ступени нет."""
    from awgbot.agent.updates._self.target import ceiling
    inst = cache.installed()
    got = releases(c) or []
    if inst is None or tgt is None:
        return None
    want = pk.role_target(got, "main", tgt.version, own_release.LINE)
    if want is None or want.version <= inst:
        return None
    capped = [r for r in got if r.version <= tgt.version]
    return pk.pick_target(inst, capped, "main", own_release.LINE, ceiling(c))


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


def progress(c: Ctx, run: Rec) -> tuple[int, int]:
    """(шаг, всего) хода — строке главной и слову хода."""
    tgt = release_of(c, str(run.get("tag") or ""))
    steps = run.get("steps") or []
    gw_done = {int(s[1]) for s in steps if s[0] == "gw"}
    main = any(s[0] == "main" for s in steps)
    want = gw_target(c, tgt.tag) if tgt is not None else None
    left = 0
    if want is not None:
        left = sum(1 for g in gateways(c) if g["participant"] and g["slot"] not in gw_done
                   and behind(g["version"], want.version))
    server_left = 1 if not main and server_step(c, tgt) is not None else 0
    done = len(gw_done) + (1 if main else 0)
    total = max(1, done + left + server_left)
    return min(done + 1, total), total


def running(c: Ctx) -> bool:
    return c.store.get_dict(st.RUN).get("state") in ACTIVE_RUN


def in_flight(c: Ctx) -> bool:
    """Шаг какого-либо шлюза ещё не закончен: команда поставлена, ушла или принята — в ходе набора или вне его."""
    return any(c.store.gw(slot).get("state") in IN_FLIGHT for slot in c.store.gw_slots())


def links_busy(c: Ctx) -> bool:
    """Идёт смена ключей линка или подключение шлюза: ход их ждёт — как и они ждут ход (перезапуск агента
    посреди переключения ключей сжёг бы попытку)."""
    if c.slots is None:
        return False
    if c.slots.joins():
        return True
    return any(c.slots.rekey_state(s.id).busy for s in c.slots.list())


def any_of(rows: list[Rec], slot: int) -> Rec | None:
    return next((g for g in rows if g["slot"] == int(slot)), None)


__all__ = ["any_of", "gateways", "gw_target", "links_busy", "main_target", "pick", "progress", "release",
           "release_of", "releases", "running", "server_step", "target"]
