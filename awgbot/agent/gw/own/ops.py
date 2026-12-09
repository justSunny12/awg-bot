"""ops.py — исполнение договора gw.own: свои списки по последней сверке, перечень доменов со слов хоста, правка
одним действием, шаг такта монитора и шаг после него."""
from __future__ import annotations

from typing import Final

from awgbot.agent.gw.host.model import Probe
from awgbot.agent.gw.mon.model import Check
from awgbot.agent.gw.own import canon, edits, status, tick
from awgbot.agent.gw.own import edit as edit_step
from awgbot.agent.gw.own.ctx import Ctx
from awgbot.agent.gw.own.model import Cmd, Domains, Edited, Item, Own
from awgbot.agent.gw.own.store import SEEN


class OwnLists:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    def state(self) -> Own:
        return status.own_of(self._ctx.store.obj(SEEN))

    def items(self) -> list[Item]:
        """Со слов помощника: не ответил — отказ службы хоста как есть, а не пустой список."""
        got = canon.local_of(self._ctx.host.items())
        return [Item(kind=k, domain=d) for d, k in got.items()]

    def edit(self, cmd: Cmd, domains: Domains) -> Edited:
        done = edit_step.edit(self._ctx, cmd, domains)
        own, _checks = status.status(self._ctx, edits.lan_on(self._ctx))
        tick.remember(self._ctx, own)            # счётчики на панели — сразу, не с ближайшим тактом
        return done

    def observe(self, probe: Probe) -> tuple[Own, tuple[Check, ...]]:
        return tick.observe(self._ctx, probe.env)

    def tick(self, lan_mode: bool | None) -> None:
        tick.tick(self._ctx, lan_mode)


__all__ = ["OwnLists"]
