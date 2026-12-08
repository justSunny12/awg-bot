"""_auto.py — второй интерфейс поднимается сам, когда ядро ждёт переезда (такт `migration.prepare`).

Поставка новее применённого поколения — окно переезда должно быть: это состояние, которое агент приводит сам, а
администратор решает только, когда начать переезд. Такт идёт после старта процесса и зовёт то же тело, что кнопка,
с теми же умолчаниями (порт выбирает служба хоста, подсеть — первая свободная). Итог говорит такт, а не тело
подготовки: иначе нажатие кнопки дало бы и экран итога, и уведомление.

Конца обновления такт не ждёт: обрыв подъёма безвреден — занятое имя досверит следующая сверка (`_state.settle`).
Свежий подъём — один на жизнь процесса: причины отказа лежат в хосте и требуют человека, дальше кнопка. Возвраты —
только пока есть что досверить: идёт задание подъёма, служба хоста молчит или отказ оставил имя занятым. Сообщение
одно на исход: отказ с занятым именем молчит, говорит ближайшая сверка.
"""
from __future__ import annotations

import logging

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.migration import _state
from awgbot.agent.migration._ctx import Ctx
from awgbot.agent.migration._view import window
from awgbot.agent.migration.model import PREPARE_AGAIN_S, Generation, Prepared
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.migration")


def tick(c: Ctx) -> Moment | None:
    if c.store.restart():
        return None                             # до перезапуска основной для процесса — прежний: окно — после
    if c.prep.busy() or _state.running(c) or window(c) is not None:
        return None                             # поднимает кнопка: при отказе с занятым именем она разбудит такт
    try:
        with c.prep():
            return _locked(c)
    except ApiError as e:
        if _state.preparing(e):
            return None                         # кнопка взяла замок между проверкой и захватом
        raise


def _again(c: Ctx) -> Moment:
    return c.clock.after(PREPARE_AGAIN_S)


def _aside(c: Ctx, e: Exception, g: Generation | None) -> Moment | None:
    if _state.preparing(e):
        log.debug("переезд: сверка подъёма второго интерфейса отложена: %s", e)
        return _again(c)
    if g is not None and window(c) is not None:
        # окно поднято, отказал хвост сверки — исход «готово», а не «не поднялся» и не повтор
        c.prep.why = ""
        _say(c, g, "ready")
        return None
    if _state.quiet(e):
        log.debug("переезд: сверка подъёма второго интерфейса отложена: %s", e)
        return _again(c)
    log.warning("переезд: начатый подъём второго интерфейса не сверен: %s", e)
    if g is not None and g.pending and (c.prep.why or not c.prep.tried):
        # сверка требует человека, а в этой жизни такт ещё не говорил: имя прежнего процесса отказывает так же на
        # каждом ходе, и без этого сообщения не было бы ни в эту жизнь, ни в следующие
        why, c.prep.why = c.prep.why or _state.reason(e), ""
        c.prep.tried = True
        _say(c, g, "interface_pending", why)
    return None


def _say(c: Ctx, g: Generation, variant: str, why: str = "") -> None:
    if not g.pending:
        return
    fields: dict[str, object] = {"generation": g.target, "applied": g.applied}
    if why:
        fields["why"] = why
    c.events.emit(ev.evt_migration_needed, variant, fields)


def _locked(c: Ctx) -> Moment | None:
    try:
        # поколение — до сверки: отказ чтения после доводки оставил бы поднятое окно без «готово»
        g = _state.generation(c)
    except (ApiError, HostRefused) as e:
        return _aside(c, e, None)
    try:
        got = _state.settle(c)
    except (ApiError, HostRefused) as e:
        return _aside(c, e, g)
    if isinstance(got, Prepared):
        c.prep.why = ""
        _say(c, g, "ready")
        return None
    if c.prep.why:
        # исход прежнего отказа узнан: имя снято, окна нет — сказать причину. После «не поднялся» такт сам не
        # поднимает: застрявший подъём прежнего процесса гасится сверкой без свежей попытки этой жизни
        why, c.prep.why = c.prep.why, ""
        c.prep.tried = True
        log.warning("переезд: второй интерфейс не поднялся (%s) — повтор кнопкой", why)
        _say(c, g, "interface_pending", why)
        return None
    if not g.pending or c.prep.tried:
        return None
    c.prep.tried = True
    try:
        _state.held(c, None, "")
    except (ApiError, HostRefused) as e:
        if window(c) is not None:
            # строка окна записана, отказал только хвост подготовки — исход «готово», а не «не поднялся»
            c.prep.why = ""
            _say(c, g, "ready")
            return None
        why = _state.reason(e)
        if c.store.prep()[0]:
            # отказ оставил имя занятым: причину скажет исход ближайшей сверки — одно сообщение на исход. Отказ
            # кнопки причины не оставляет: её итог уже показал экран
            if not _state.preparing(e):
                c.prep.why = why
            return _again(c)
        log.warning("переезд: второй интерфейс сам не поднялся (%s) — повтор кнопкой", why)
        _say(c, g, "interface_pending", why)
        return None
    _say(c, g, "ready")
    return None


__all__ = ["tick"]
