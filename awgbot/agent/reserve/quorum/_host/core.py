"""core.py — сторона хоста зондов кворума сервера над клиентом службы хоста.

Отказ службы хоста (`HostRefused`) здесь не ловится: это «не узнать», а не «зондов нет» и не отказ исполнителя.
Параметры зонда — секрет: в исключение идёт только хвост вывода исполнителя, который служба хоста уже вычистила от
ключей.
"""
from __future__ import annotations

from typing import Final, Literal, TypeVar

from awgbot.agent.kernel.host import HostClient
from awgbot.agent.reserve.quorum.api import QuoRefused
from awgbot.core.model import Ran
from awgbot.core.net import api as net_api
from awgbot.core.zone import api as zone_api
from awgbot.core.zone.model import Probe, QuoEnv, QuoState, QuoUpHow
from awgbot.proto.types import Addr4, Fd, IfName, Port

H = TypeVar("H")


def _how(ran: Ran[H]) -> H | None:
    """Исход исполнителя: прошло — как именно; отказ скрипта или снятие по сроку — `QuoRefused` с кодом."""
    if ran.end == "ok":
        return ran.how
    if ran.end == "timeout":
        raise QuoRefused("timeout", ran.text)
    raise QuoRefused(str(ran.why or "unknown"), ran.text)


class Core:
    """`quorum.api.QuorumHost` над клиентом службы хоста; `port` — порт своего ответчика."""

    def __init__(self, host: HostClient, port: Port) -> None:
        self._zone: Final = host.of("zone", zone_api.Api)
        self._net: Final = host.of("net", net_api.Api)
        self._env: Final = QuoEnv(role="server", port=port)

    def quo_state(self) -> QuoState:
        return self._zone.quo_state(self._env)

    def quo_up(self, name: IfName, probe: Probe, port: Port | None) -> QuoUpHow:
        how = _how(self._zone.quo_up(self._env, name, probe, port))
        # «прошло» без слова «как» кодек не пропускает; случись такое — это не «стоял с тем же конфигом»
        return "up" if how is None else how

    def quo_down(self, name: IfName) -> None:
        _how(self._zone.quo_down(self._env, name))

    def quo_wipe(self) -> None:
        _how(self._zone.quo_wipe(self._env))

    def socket(self, purpose: Literal["quo_probe", "quo_responder"], addr: Addr4, port: Port | None = None,
               iface: IfName | None = None) -> Fd:
        return self._net.socket(purpose, addr, port, iface)


__all__ = ["Core"]
