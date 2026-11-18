"""core.py — сторона хоста модуля blocks над клиентом службы хоста (`fw.drop_get`, `fw.drop_put`,
`fw.drop_live`)."""
from __future__ import annotations

from typing import Final

from awgbot.agent.blocks._host import Image, Stale
from awgbot.agent.kernel.host import HostClient, HostRefused
from awgbot.core.fw import api as fw_api
from awgbot.proto.types import Addr4


class Core:
    def __init__(self, host: HostClient) -> None:
        self._fw: Final = host.of("fw", fw_api.Api)

    def image(self) -> Image:
        got = self._fw.drop_get()
        return Image(gen=int(got.gen), addrs=frozenset(str(a) for a in got.addrs))

    def put(self, addrs: frozenset[str], gen: int) -> bool:
        try:
            return bool(self._fw.drop_put(tuple(Addr4(a) for a in sorted(addrs)), int(gen)).changed)
        except HostRefused as e:
            if e.refusal.code == "stale":
                raise Stale() from None
            raise

    def live(self) -> frozenset[Addr4]:
        return frozenset(self._fw.drop_live())


__all__ = ["Core"]
