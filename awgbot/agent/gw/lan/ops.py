"""ops.py — исполнение договора gw.lan: VPN-транзит по последнему такту, рецепт роутера, списки сейчас, шаг такта
монитора."""
from __future__ import annotations

from typing import Final

from awgbot.agent.gw.host.model import Probe
from awgbot.agent.gw.lan import lists, status
from awgbot.agent.gw.lan.ctx import Ctx
from awgbot.agent.gw.lan.model import Lists, Router, Transit
from awgbot.agent.gw.model import Check
from awgbot.proto.types import Addr4, Net4


class Lan:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    def state(self) -> Transit | None:
        return self._ctx.store.seen()

    def router(self) -> Router:
        """Подсеть из юнита обвязки, адрес шлюза — из итога обвязки. Подсетей соседей рецепт не берёт: роутер
        сам открывает им маскарад шлюза."""
        c = self._ctx
        env = c.gwhost.env()
        plumbing = c.gwhost.plumbing()
        addr = plumbing.lan_addr
        return Router(net=Net4(str(env.lan_subnets[0])) if env.lan_subnets else None,
                      addr=None if addr is None else Addr4(str(addr)),
                      seats=status.seats(c, plumbing.lan_nets or ()))

    def lists_refresh(self) -> Lists:
        return lists.refresh(self._ctx)

    def observe(self, probe: Probe) -> tuple[Transit | None, tuple[Check, ...]]:
        return status.observe(self._ctx, probe)


__all__ = ["Lan"]
