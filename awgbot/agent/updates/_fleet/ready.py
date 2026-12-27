"""ready.py — все ли шлюзы парка в строю: без этого ход не начинается.

Ошибка любого хоста возвращает весь парк, поэтому и начинать можно, только когда каждый шлюз способен дойти до
выпуска: на связи, своей линии, на сборке из выпуска, не посреди своей команды и на версии, с которой ход его поведёт.
Судят действие (`actions` — до первой записи) и экран (`view.plan_of`) одним и тем же: отказ не спорит с кнопкой.

Версия: шлюз — на версии сервера или уже на выпуске хода. Ход к версии самого сервера (после неудавшегося отката сервер
остался на выпуске хода) ведёт отставших — там годится и версия ниже.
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


def stands(c: Ctx) -> Release | None:
    """Цель повтора, когда выше сервера ничего нет: откат не удался, и сервер остался на выпуске хода — вернувшиеся шлюзы
    догоняют его ходом. Иначе — `None`: парк стоял бы вразнобой до следующего выпуска, а команд без повтора нет."""
    r = run(c)
    tag = str(r.get("tag") or "")
    if r.get("state") != ROLLBACK_FAILED or plan.behind(own_release.VERSION, parse_version(tag) or ()):
        return None
    return aim.release_of(c, tag)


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


__all__ = ["fits", "obstacles", "stands"]
