"""tick.py — свои списки в такте монитора: шаг такта (`observe` — состояние и проверка группы `own`) и шаг после
такта (`tick` — сверка файлов: правка мимо агента — правкой в очередь и серверу; отложенный канон — обвязка
обновилась — применить; повтор доставки после поломки).

Шаг после такта, а не внутри него: сверка читает файлы через помощника, отложенный канон ждёт задание полного
списка (до `DOMAIN_S`) и перевыставляет обвязку — всё это обращения к службе хоста, и замок записи базы на это время
никто не держит. Каждая запись — своей короткой транзакцией после чтений.

Сверка идёт и без канала: правка мимо агента ложится в очередь сразу, и панель честно показывает «ждут
синхронизации», а не «синхронизированы». Повтор после поломки на шлюзе — когда канал скажет, что пора
(`gw.channel.retry_due("own")`, сроки и момент прошлой просьбы — у канала): поломка записи — по сроку от отказа;
канон, не применённый из-за того, что файлов своих списков не было, — канал спрашивается, только когда файлы
легли. Просьба — слово `own_ev` без правок (`{"run": метка или "-", "ev": []}`): оно сбрасывает у сервера «уже слал
этот канон в этой сессии», и сервер присылает канон снова.
"""
from __future__ import annotations

import logging

from awgbot.agent.gw.host.model import Env
from awgbot.agent.gw.mon.model import Check
from awgbot.agent.gw.own import apply, edits, status
from awgbot.agent.gw.own.ctx import Ctx
from awgbot.agent.gw.own.model import Own
from awgbot.agent.gw.own.store import ERROR, SEEN
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.own")


def _asking(ctx: Ctx, on: bool | None) -> bool:
    """Спрашивать ли канал о повторе: канон отвергнут «файлов нет» — только когда файлы легли."""
    err = ctx.store.obj(ERROR)
    return err.get("why") != "no_files" or edits.local_on(ctx, on) is not None


def remember(ctx: Ctx, own: Own) -> None:
    with ctx.store.tx():
        ctx.store.put(SEEN, status.own_rec(own))


def observe(ctx: Ctx, env: Env | None) -> tuple[Own, tuple[Check, ...]]:
    """Шаг такта монитора по строкам юнита обхода `env`: состояние и проверка, запомнить."""
    own, checks = status.status(ctx, edits.mode_of(env))
    remember(ctx, own)
    return own, checks


def tick(ctx: Ctx, lan_mode: bool | None) -> None:
    """Шаг после такта монитора: сверка, отправка, отложенный канон, просьба повтора. Режим VPN-транзита —
    по обходу такта; не дан (обхода не было или строки юнита не прочитаны) — одно живое чтение на шаг."""
    on = lan_mode if lan_mode is not None else edits.lan_on(ctx)
    with ctx.lock:
        changed = edits.reconcile_on(ctx, on)
    try:
        online = bool(ctx.channel.state().online)
    except ApiError as e:
        log.warning("свои списки: состояние канала не прочитано: %s", e)
        online = False
    if online:
        if changed or edits.unsent(ctx):
            edits.push(ctx)
        got = apply.retry_deferred(ctx, on)
        if got is not None:
            apply.answer(ctx, got)
        if _asking(ctx, on):
            try:
                due = ctx.channel.retry_due("own")
            except ApiError:
                due = False
            if due:
                edits.ask(ctx)


__all__ = ["observe", "remember", "tick"]
