"""tick.py — шаг такта монитора: сверка файлов (правка мимо агента — правкой в очередь и серверу), отложенный канон
(обвязка обновилась) — применить, повтор доставки после поломки, состояние и проверка группы `own`.

Сверка идёт и без канала: правка мимо агента ложится в очередь сразу, и панель честно показывает «ждут
синхронизации», а не «синхронизированы». Повтор после поломки на шлюзе — когда канал скажет, что пора
(`gw.channel.retry_due("own")`, сроки и момент прошлой просьбы — у канала): поломка записи — по сроку от отказа;
канон, не применённый из-за того, что файлов своих списков не было, — канал спрашивается, только когда файлы
легли. Просьба — слово `own_ev` без правок (`{"run": метка или "-", "ev": []}`): оно сбрасывает у сервера «уже слал
этот канон в этой сессии», и сервер присылает канон снова.
"""
from __future__ import annotations

import logging

from awgbot.agent.gw.mon.model import Check
from awgbot.agent.gw.own import apply, edits, status
from awgbot.agent.gw.own.ctx import Ctx
from awgbot.agent.gw.own.model import Own
from awgbot.agent.gw.own.store import ERROR, SEEN
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.own")


def _asking(ctx: Ctx) -> bool:
    """Спрашивать ли канал о повторе: канон отвергнут «файлов нет» — только когда файлы легли."""
    err = ctx.store.obj(ERROR)
    return err.get("why") != "no_files" or edits.local(ctx) is not None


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
        if _asking(ctx):
            try:
                due = ctx.channel.retry_due("own")
            except ApiError:
                due = False
            if due:
                edits.ask(ctx)
    own, checks = status.status(ctx)
    remember(ctx, own)
    return own, checks


__all__ = ["observe", "remember"]
