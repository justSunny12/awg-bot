"""tick.py — шаг такта монитора: сверка файлов (правка мимо агента — правкой в очередь и серверу), отложенный канон
(обвязка обновилась) — применить, повтор доставки после поломки, состояние и проверка группы `own`.

Сверка идёт и без канала: правка мимо агента ложится в очередь сразу, и панель честно показывает «ждут
синхронизации», а не «синхронизированы». Повтор после поломки на шлюзе (нет места, диск только для чтения) — когда
канал скажет, что пора (`gw.channel.retry_due`); канон, не применённый из-за того, что файлов своих списков не
было, шлюз просит снова сразу, как только файлы легли, — и дальше не чаще `RETRY_AFTER_S`, пока отказ стоит: сервер
за сессию тот же канон второй раз сам не пришлёт.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from awgbot.agent.gw.channel.model import RETRY_AFTER_S
from awgbot.agent.gw.mon.model import Check
from awgbot.agent.gw.own import apply, edits, status
from awgbot.agent.gw.own.ctx import Ctx
from awgbot.agent.gw.own.model import Own
from awgbot.agent.gw.own.store import ERROR, SEEN
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.own")


def _files_back(ctx: Ctx) -> bool:
    """Канон отвергнут «файлов нет», а файлы уже легли, и с прошлой просьбы прошло `RETRY_AFTER_S`: пора просить
    снова. Момент просьбы запоминается."""
    err = ctx.store.obj(ERROR)
    if err.get("why") != "no_files" or edits.local(ctx) is None:
        return False
    asked = err.get("asked")
    now = ctx.clock.now()
    if isinstance(asked, str) and asked:
        try:
            if now - ctx.clock.parse(asked) < timedelta(seconds=RETRY_AFTER_S):
                return False
        except ValueError:
            pass
    with ctx.store.tx():
        ctx.store.put(ERROR, {**err, "asked": str(ctx.clock.moment(now))})
    return True


def remember(ctx: Ctx, own: Own) -> None:
    with ctx.store.tx():
        ctx.store.put(SEEN, status.own_rec(own))


def observe(ctx: Ctx) -> tuple[Own, tuple[Check, ...]]:
    with ctx.lock:
        changed = edits.reconcile(ctx)
    try:
        online = bool(ctx.channel.state().online)
    except ApiError as e:
        log.warning("свои списки: состояние канала не прочитано: %s", e)
        online = False
    if online:
        if changed or edits.unsent(ctx):
            edits.push(ctx)
        got = apply.retry_deferred(ctx)
        if got is not None:
            apply.answer(ctx, got)
        try:
            due = ctx.channel.retry_due("own")
        except ApiError:
            due = False
        if due or _files_back(ctx):
            edits.ask(ctx)
    own, checks = status.status(ctx)
    remember(ctx, own)
    return own, checks


__all__ = ["observe", "remember"]
