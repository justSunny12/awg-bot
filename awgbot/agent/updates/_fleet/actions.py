"""actions.py — действия администратора над набором: начать ход, повторить откатившийся, вернуть шлюз вслед за сервером.

Ход начинается со свежего списка выпусков (кнопка ведёт к выпуску, который администратор видел, — список
сверяется перед ходом), затем ход записан, и такт будится сразу. Пока идёт установка, фиксация или откат (в том
числе ход переходного пакета, который держит замок установки), идёт ход или меняются ключи линка, ход не
начинается — отказ `busy`: он не хранится под ключом идемпотентности, и то же нажатие после конца занятости
исполняется. Занятость проверяется раньше сети и раньше первой записи: после отказа запись хода и записи шлюзов
прежние. Не узнать занятость — отказ службы хоста, а не «свободна». Не все шлюзы в строю (`ready`) — отказ с перечнем
мешающих, тоже до первой записи. Повтор того же нажатия под тем же ключом
идемпотентности отдаёт тот же номер хода (ключ ведёт диспетчер), второе нажатие с другим ключом — «ход уже идёт».
"""
from __future__ import annotations

from dataclasses import asdict

from awgbot.agent.updates import _aim as aim
from awgbot.agent.updates import _cache as cache
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet import order, plan, ready, rollback
from awgbot.agent.updates._fleet.state import run
from awgbot.agent.updates._fleet.tick import kick, progress
from awgbot.agent.updates._self import apply as own
from awgbot.agent.updates._self import target as tg
from awgbot.agent.updates.github.release import Release, parse_version
from awgbot.agent.updates.model import CHANGED, CHECK, INSTALLING, LINE, LINKS, NOT_READY, NOTHING, RUNNING, RunId
from awgbot.agent.updates.store import ACTIVE_RUN, ROLLBACK_FAILED, ROLLED_BACK
from awgbot.proto import release as own_release
from awgbot.proto.errors import ApiError


def _installing(c: Ctx) -> None:
    if c.host.state().busy:
        raise own.busy(INSTALLING)


def _links(c: Ctx) -> None:
    if plan.links_busy(c):
        raise own.busy(LINKS)


def _running(c: Ctx) -> None:
    if run(c).get("state") in ACTIVE_RUN:
        raise own.busy(RUNNING)


def _same(a: str, b: str) -> bool:
    return parse_version(a) is not None and parse_version(a) == parse_version(b)


def _in_order(c: Ctx, tgt: Release, rows: plan.Rows) -> None:
    """Каждый шлюз в строю; иначе — отказ с перечнем мешающих."""
    bad = ready.obstacles(c, rows(), tgt)
    if bad:
        raise own.failed(NOT_READY, gateways=[asdict(o) for o in bad])


def _begin(c: Ctx, tgt: Release | None, tag: str, rows: plan.Rows) -> RunId:
    """Ход к цели, выбранной вызывающим под тем же замком (потолок поколения прочитан один раз — до первой
    записи): событие `started`, такт будится. Слово старта считается по черновику до записи хода: всё, что
    спрашивает службу хоста или соседей, идёт раньше записи, и отказ такого чтения не оставляет хода без слова. `rows` —
    строки слотов этого нажатия."""
    if tgt is None:
        raise own.failed(NOTHING)
    if not _same(tgt.tag, tag):
        raise own.failed(CHANGED)
    _in_order(c, tgt, rows)
    r = order.draft(c, tgt)
    e = progress(c, r, "started", rows)
    rid = order.begin(c, r)
    c.events.emit(e.kind, e.variant, e.fields)
    return rid


def fleet_start(c: Ctx, tag: str) -> RunId:
    _installing(c)
    _running(c)
    _links(c)
    cache.check_note(c)                                  # поход на GitHub — в счёт «не чаще интервала», как у кнопки
    # цель выбрана по свежему списку под потолком поколения — единственное чтение поколения за нажатие
    found, failed = tg.scan(c)
    if failed:
        raise ApiError("unavailable", {"why": CHECK})
    with c.mem.lock:
        _running(c)                                      # пока ходили на GitHub, ход мог начать другое нажатие,
        _links(c)                                        # а ключи линка — начать меняться
        refused = own.older(tag)
        if refused is not None:
            raise refused
        rel = aim.release_of(c, tag)
        # линию называют метаданные выпуска: без них (не прочитаны или не читались — своя установленная версия
        # ниже линии) выпуск не другой линии, а не цель — это скажет выбор цели (`nothing`)
        if rel is not None and rel.usable() and rel.line() != own_release.LINE:
            raise own.failed(LINE, line=rel.line(), own=own_release.LINE)
        # выровнять парк по серверу можно и тогда, когда есть выпуск новее; к нему самому с отставшим шлюзом не начать
        rows = plan.once(c)
        level = ready.level(c, rows()) if _same(tag, own_release.VERSION) else None
        rid = _begin(c, level or found, tag, rows)
    kick(c)
    return rid


def fleet_retry(c: Ctx) -> RunId | None:
    _installing(c)
    with c.mem.lock:
        rolled = run(c).get("state") in (ROLLED_BACK, ROLLBACK_FAILED)
        tgt, rows = None, plan.once(c)
        if rolled:
            _links(c)                                    # до сброса возвратов: отказ ничего не трогает
            # поколение — до первой записи: его отказ не закрывает откатившийся ход и не сбрасывает возвраты
            tgt = ready.goal(c, rows(), aim.ceiling(c))
            if tgt is not None:
                _in_order(c, tgt, rows)                  # тоже до сброса
        r = rollback.retry_reset(c)
        if not rolled:
            kick(c)                                      # хода нет: сброшенные возвраты ведёт такт
            return None
        if tgt is None:
            raise own.failed(NOTHING)
        if r.get("state") == ROLLED_BACK and not _same(tgt.tag, str(r.get("tag") or "")):
            raise own.failed(CHANGED)                    # повтор пошёл бы на другую цель — пусть её и выберут
        rid = _begin(c, tgt, tgt.tag, rows)                    # запись нового хода закрывает откатившийся
    kick(c)
    return rid


def fleet_gw_retry(c: Ctx, slot: int) -> None:
    _installing(c)
    why = rollback.gw_retry(c, slot)
    if why == RUNNING:
        raise own.busy(RUNNING)
    if why:
        raise own.failed(why)
    kick(c)


__all__ = ["fleet_gw_retry", "fleet_retry", "fleet_start"]
