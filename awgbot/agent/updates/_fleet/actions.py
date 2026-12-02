"""actions.py — действия администратора над набором: начать ход, повторить откатившийся, догнать шлюз.

Ход начинается со свежего списка выпусков (кнопка ведёт к выпуску, который администратор видел, — список
сверяется перед ходом), затем ход записан, и такт будится сразу. Пока идёт установка, фиксация или откат (в том
числе ход переходного пакета, который держит замок установки), ход не начинается — постоянный отказ, а не
ожидание; не узнать занятость — отказ службы хоста, а не «свободна». Повтор того же нажатия под тем же ключом
идемпотентности отдаёт тот же номер хода (ключ ведёт диспетчер), второе нажатие с другим ключом — «ход уже идёт».
"""
from __future__ import annotations

from awgbot.agent.updates import _aim as aim
from awgbot.agent.updates import _cache as cache
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet import order, plan, rollback
from awgbot.agent.updates._fleet.state import run, run_set
from awgbot.agent.updates._fleet.tick import kick, progress
from awgbot.agent.updates._self import apply as own
from awgbot.agent.updates._self import target as tg
from awgbot.agent.updates.github.release import parse_version
from awgbot.agent.updates.model import CHANGED, CHECK, INSTALLING, LINE, LINKS, NOTHING, RUNNING, RunId
from awgbot.agent.updates.store import ACTIVE_RUN, ROLLBACK_FAILED, ROLLED_BACK
from awgbot.proto import release as own_release


def _installing(c: Ctx) -> None:
    if c.host.state().busy:
        raise own.failed(INSTALLING)


def _same(a: str, b: str) -> bool:
    return parse_version(a) is not None and parse_version(a) == parse_version(b)


def _begin(c: Ctx, tag: str) -> RunId:
    """Ход к цели кнопки (замок — у вызывающего): событие `started`, такт будится."""
    tgt = aim.target(c)
    if tgt is None:
        raise own.failed(NOTHING)
    if not _same(tgt.tag, tag):
        raise own.failed(CHANGED)
    if plan.links_busy(c):
        raise own.failed(LINKS)
    rid = order.begin(c, tgt)
    e = progress(c, run(c), "started", plan.once(c))
    c.events.emit(e.kind, e.variant, e.fields)
    return rid


def fleet_start(c: Ctx, tag: str) -> RunId:
    _installing(c)
    cache.check_note(c)                                  # поход на GitHub — в счёт «не чаще интервала», как у кнопки
    _found, failed = tg.scan(c)
    if failed:
        raise own.failed(CHECK)
    with c.mem.lock:
        if run(c).get("state") in ACTIVE_RUN:
            raise own.failed(RUNNING)
        refused = own.older(tag)
        if refused is not None:
            raise refused
        rel = aim.release_of(c, tag)
        # линию называют метаданные выпуска: без них (не прочитаны или не читались — своя установленная версия
        # ниже линии) выпуск не другой линии, а не цель — это скажет выбор цели (`nothing`)
        if rel is not None and rel.usable() and rel.line() != own_release.LINE:
            raise own.failed(LINE, line=rel.line(), own=own_release.LINE)
        rid = _begin(c, tag)
    kick(c)
    return rid


def fleet_retry(c: Ctx) -> RunId | None:
    _installing(c)
    with c.mem.lock:
        r = rollback.retry_reset(c)
        if r.get("state") not in (ROLLED_BACK, ROLLBACK_FAILED):
            kick(c)                                      # хода нет: сброшенные догоны ведёт такт, не их срок
            return None
        tgt = aim.target(c)
        if tgt is None:
            raise own.failed(NOTHING)
        if r.get("state") == ROLLED_BACK and not _same(tgt.tag, str(r.get("tag") or "")):
            raise own.failed(CHANGED)                    # повтор пошёл бы на другую цель — пусть её и выберут
        if plan.links_busy(c):
            raise own.failed(LINKS)
        r["state"] = ""                                  # ход закрыт — новый с того, что стоит
        run_set(c, r)
        rid = _begin(c, tgt.tag)
    kick(c)
    return rid


def fleet_gw_retry(c: Ctx, slot: int) -> None:
    _installing(c)
    why = rollback.gw_retry(c, slot)
    if why:
        raise own.failed(why)
    kick(c)


__all__ = ["fleet_gw_retry", "fleet_retry", "fleet_start"]
