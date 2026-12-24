"""ops.py — исполнение договора gw.keep: копия настроек шлюза на сервере (своих резервных копий у шлюза нет).

Обмен с сервером — часть канала (`serves.Part`); здесь — состояние копии и такт: блок серверу, если пора, и перевыставление обвязки, которого ждёт SSH-доступ из
копии.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.gw.keep import back, block, send
from awgbot.agent.gw.keep.ctx import Ctx
from awgbot.agent.gw.keep.model import Kept
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import keep
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.gw.keep")


class Keep:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    def state(self) -> Kept:
        store = self._ctx.store
        with store.snapshot():                      # четыре ключа — одно состояние базы
            sent = store.sent()
            acked, last = store.acked(), str(sent.get("hash") or "")
            synced, fw_pending = store.synced(), store.fw_pending()
        at = sent.get("at")
        return Kept(synced=synced, acked=bool(acked) and (not last or last == acked),
                    sent_at=Moment(at) if isinstance(at, str) and at else None, fw_pending=fw_pending)

    def tick(self) -> None:
        ctx = self._ctx
        try:
            if not ctx.store.base() and block.first_start(ctx):
                block.note_base(ctx, keep.print_(block.collect(ctx)))
            back.fw_finish(ctx, throttled=True)
            send.push(ctx)
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: такт копии настроек: %s", e)


__all__ = ["Keep"]
