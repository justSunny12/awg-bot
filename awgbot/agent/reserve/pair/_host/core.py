"""core.py — сторона хоста подпакета пары над клиентом службы хоста: операции `core.link` линка пары.

Исход скриптового шага: прошло — без исключения; отказ скрипта или снятие по сроку — `LinkRefused` (код исполнителя,
текст системы — хвост, уже вычищенный службой хоста от ключей). Отказ самой службы хоста (`HostRefused`) не
разбирается: «не узнать» — не «линка нет», решает вызывающий.
"""
from __future__ import annotations

from typing import Final, TypeVar

from awgbot.agent.kernel.host import HostClient
from awgbot.agent.reserve.pair.api import LinkRefused
from awgbot.core.link import api as link_api
from awgbot.core.link.model import Endpoint, Obf, PairLink, PairRekeyStep, PairSecret, PairStaged, PairState
from awgbot.core.model import Ran
from awgbot.proto.types import IfName, WgKey, WgPriv

H = TypeVar("H")
TIMEOUT: Final = "timeout"               # скрипт снят по сроку: кода причины у исполнителя нет


def passed(ran: Ran[H]) -> None:
    """Исход исполнителя: прошло — ничего; отказ скрипта или снятие по сроку — `LinkRefused`."""
    if ran.end == "ok":
        return
    if ran.end == "timeout":
        raise LinkRefused(TIMEOUT, ran.text)
    raise LinkRefused(str(ran.why or ran.end), ran.text)


class Core:
    """`pair.api.PairHost` над клиентом службы хоста."""

    def __init__(self, host: HostClient) -> None:
        self._link: Final = host.of("link", link_api.Api)

    def stage(self, link: PairLink) -> PairStaged:
        got = self._link.pair_stage(link)
        passed(got.ran)
        return got

    def join(self, link: PairLink, priv: WgPriv, peer_pub: WgKey, endpoint: Endpoint, obf: Obf) -> None:
        passed(self._link.pair_join(link, priv, peer_pub, endpoint, obf))

    def peer_put(self, link: PairLink, priv: WgPriv, peer_pub: WgKey, psk: WgPriv | None, obf: Obf) -> None:
        passed(self._link.pair_peer_put(link, priv, peer_pub, psk, obf))

    def endpoint_put(self, link: PairLink, endpoint: Endpoint) -> None:
        # ядро уже говорит с этим адресом (оно само идёт за второй стороной): запоминается только конфиг
        passed(self._link.pair_endpoint_put(link, endpoint))

    def rekey_stage(self, link: PairLink) -> PairStaged:
        got = self._link.pair_rekey_stage(link)
        passed(got.ran)
        return got

    def rekey(self, link: PairLink, step: str) -> None:
        how: PairRekeyStep
        if step == "commit":
            how = "commit"
        elif step == "drop":
            how = "drop"
        else:
            raise LinkRefused("arg_shape", step)
        passed(self._link.pair_rekey(link, how))

    def rollback(self, link: PairLink) -> None:
        passed(self._link.pair_rollback(link))

    def state(self, iface: IfName) -> PairState:
        return self._link.pair_state(iface)

    def keys(self, iface: IfName) -> PairSecret:
        return self._link.pair_keys(iface)


__all__ = ["Core", "TIMEOUT", "passed"]
