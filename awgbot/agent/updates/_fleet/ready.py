"""ready.py — куда ведёт ход кнопка и все ли шлюзы парка в строю: без этого ход не начинается.

Ошибка любого хоста возвращает весь парк, поэтому и начинать можно, только когда каждый шлюз способен дойти до
выпуска: на связи, своей линии, на сборке из выпуска, не посреди своей команды и на версии, с которой ход его поведёт.
Судят действие (`actions` — до первой записи) и экран (`view.plan_of`) одним и тем же: отказ не спорит с кнопкой.

Версия: шлюз — на версии сервера или уже на выпуске хода. Ход к версии самого сервера ведёт отставших — там годится и
версия ниже.

Цель (`goal`) — одна «Обновить», «🔁 Повторить» и экрану. Есть шлюз ниже сервера — версия сервера (`level`): сам сервер
вперёд его не ведёт, а ход к выпуску новее с ним не начать. Откат не удался — выпуск того же хода: на нём остались не
вернувшиеся, и к выпуску новее их не поведёт никакой ход. Иначе — новейший выпуск.
"""
from __future__ import annotations

from awgbot.agent.slots.model import SlotId
from awgbot.agent.updates import _aim as aim
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet import outside, plan
from awgbot.agent.updates._fleet.common import BACK_GRACE_S, GW_STEP_MAX_S, IN_FLIGHT, Rec, since
from awgbot.agent.updates._fleet.state import gw, run
from awgbot.agent.updates.github.release import Release, parse_version
from awgbot.agent.updates.model import Obstacle, ObstacleWhy
from awgbot.agent.updates.store import ROLLBACK_FAILED
from awgbot.proto import release as own_release


def level(c: Ctx, rows: list[Rec]) -> Release | None:
    """Выпуск версии сервера, если есть шлюз ниже неё; шлюз чужой линии и сборка не из выпуска не в счёт: их ход не ведёт."""
    own = parse_version(own_release.VERSION)
    late = [ver for g in rows if g["usable"] and g["release"] and (ver := parse_version(g["version"])) is not None]
    if own is None or all(ver >= own for ver in late):
        return None
    return aim.release_of(c, aim.release(c))


def _same_run(c: Ctx, top: int | None) -> Release | None:
    """Выпуск хода, чей откат не удался, — если сервер на нём или может до него дойти."""
    r = run(c)
    rel = aim.release_of(c, str(r.get("tag") or "")) if r.get("state") == ROLLBACK_FAILED else None
    if rel is None or (rel.version != parse_version(own_release.VERSION) and plan.server_step(c, rel, top) is None):
        return None
    return rel


def goal(c: Ctx, rows: list[Rec], top: int | None) -> Release | None:
    """Выпуск, к которому ход поведёт кнопка; `None` — некуда. `top` — потолок поколения, прочитанный вызывающим."""
    return level(c, rows) or _same_run(c, top) or aim.target(c, top)


def fits(version: str, want: tuple[int, ...]) -> bool:
    """С версии `version` ход к `want` шлюз поведёт или уже привёл."""
    got, server = parse_version(version), parse_version(own_release.VERSION)
    return got is not None and (got in (server, want) or (server == want and got < want))


def _engaged(c: Ctx, slot: int) -> bool:
    """Шлюз посреди своей команды. Не ответивший за весь срок с минутой вернувшемуся — уже нет: после неудавшегося отката
    его команду не судит никто, и без срока парк не обновить никогда."""
    return outside.away(c, slot) and since(c, str(gw(c, slot).get("at") or "")) < GW_STEP_MAX_S + BACK_GRACE_S


def _why(c: Ctx, g: Rec, want: tuple[int, ...]) -> ObstacleWhy | None:
    if not g["usable"]:
        return "line"
    if not g["online"]:
        return "offline"
    if _engaged(c, g["slot"]):
        return "updating" if gw(c, g["slot"]).get("state") in IN_FLIGHT else "returning"
    if not g["release"]:
        return "build"
    return None if fits(g["version"], want) else "version"


def obstacles(c: Ctx, rows: list[Rec], tgt: Release) -> list[Obstacle]:
    """Кто не даёт начать ход к `tgt` и почему — по номеру слота; пусто — парк в строю."""
    found = [(g, _why(c, g, tgt.version)) for g in sorted(rows, key=lambda r: r["slot"])]
    return [Obstacle(slot=SlotId(int(g["slot"])), why=why, version=str(g["version"] or "")) for g, why in found
            if why is not None]


__all__ = ["fits", "goal", "level", "obstacles"]
