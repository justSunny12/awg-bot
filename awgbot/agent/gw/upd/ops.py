"""ops.py — исполнение договора gw.upd: команда обновления с сервера для чтения."""
from __future__ import annotations

from typing import Final

from awgbot.agent.gw.upd import ack
from awgbot.agent.gw.upd.ctx import Ctx
from awgbot.agent.gw.upd.model import Upd


class GwUpd:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    def state(self) -> Upd:
        return ack.view(self._ctx.store.cmd())


__all__ = ["GwUpd"]
