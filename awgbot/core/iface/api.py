"""api.py — договор модуля iface: команды core об интерфейсах AWG."""
from __future__ import annotations

from typing import Protocol

from awgbot.core.iface.model import ConfPeer, Params, Peer, PeerState
from awgbot.proto.ops import act, read
from awgbot.proto.types import IfName, WgKey


class Api(Protocol):
    @read
    def show(self, iface: IfName) -> tuple[PeerState, ...]:
        """Пиры интерфейса со слов ядра: рукопожатия и счётчики. Счётчики живут
        в ядре по интерфейсам — опрос одного не видит пиров другого."""

    @read
    def params(self, iface: IfName) -> Params:
        """Открытый ключ, порт и параметры протокола интерфейса — из его конфига.
        Интерфейса с таким конфигом нет — `invalid`."""

    @read
    def conf_peers(self, iface: IfName) -> tuple[ConfPeer, ...]:
        """Пиры, записанные в конфиге интерфейса (а не в ядре): ключ и адреса."""

    @act
    def peer_put(self, iface: IfName, peer: Peer) -> bool:
        """Пир — в конфиг интерфейса и в ядро, без перезапуска интерфейса. Пир с
        таким ключом уже записан — конфиг не трогается (`false`). Ядро не
        приняло новый конфиг — прежний возвращён, отказ `failed`."""

    @act
    def peer_del(self, iface: IfName, pub: WgKey) -> bool:
        """Пир — из конфига интерфейса и из ядра. Не было — `false`."""

    @act(time="script")
    def restart(self, iface: IfName) -> None:
        """Интерфейс — вниз и вверх по его конфигу. Рвёт живые соединения."""
