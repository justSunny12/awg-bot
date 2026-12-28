"""leftover.py — записи живых сообщений ходов обновления, которых у агента уже нет.

`awg-bot rollback` возвращает базу бота снимком, снятым посреди хода: запись его сообщения в ней открыта, а ход у
возвращённого агента другой или его нет — строки, которая её закрыла бы, не придёт никогда. Запись снимается на привете
агента; само сообщение остаётся, каким было.

Не узнать — не закрывать: агент не ответил, чату отказано — запись ждёт следующего привета. Записи читаются раньше хода:
ход, начатый между чтениями, свою запись в перечень уже не внесёт. Строка хода ещё ждёт доставки — она и закроет.
"""
from __future__ import annotations

import logging

from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates.model import Run
from awgbot.bot.agent import SELF, Link, acting
from awgbot.bot.events.loop import CHANNEL
from awgbot.bot.fleet import running
from awgbot.bot.store import Db
from awgbot.bot.store import live as records
from awgbot.proto.errors import RemoteError

log = logging.getLogger("awgbot.bot.fleet")


async def _run(link: Link, chats: list[int]) -> Run | None:
    """Ход агента — от имени человека чата: первого, кому он ответил; не ответил никому — отказ последнего."""
    upd = link.of(updates_api.Api, "updates")
    for chat in chats[:-1]:
        try:
            with acting(f"telegram:{chat}"):
                first: Run | None = await upd.run()
                return first
        except RemoteError:
            continue                                           # уже не администратор или не ответил — спросит следующий чат
    with acting(f"telegram:{chats[-1]}"):
        last: Run | None = await upd.run()
        return last


async def close(link: Link, db: Db) -> None:
    """Снять записи ходов, которых у агента нет; отказ чтения — наружу, записи целы."""
    rows = await db.run(records.held, running.PREFIX)
    if not rows:
        return
    run = await _run(link, list(dict.fromkeys(chat for _, chat, _ in rows)))
    known = "" if run is None else running.key(str(run.id))
    left = [row for row in rows if row[0] != known]
    if not left:
        return
    with acting(SELF):
        waiting = {str(e.live) for e in await link.of(eventq_api.Api, "notify.eventq").waiting(CHANNEL)}
    left = [row for row in left if row[0] not in waiting]
    if left:
        await db.run(records.drop, left)
        log.info("обновления: записи живых сообщений сняты — хода у агента нет: %s", ", ".join(sorted({r[0] for r in left})))


__all__ = ["close"]
