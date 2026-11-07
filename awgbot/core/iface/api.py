"""api.py — договор модуля iface: команды core об интерфейсах AWG."""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.core.iface.model import ALLOWED_LIVE, LINE_VALUE, ConfPeer, Params, Peer, PeerState
from awgbot.proto.ops import act, read
from awgbot.proto.types import IfAddr4, IfName, Max, Net4, WgKey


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

    @read
    def allowed(self, iface: IfName) -> tuple[Annotated[str, Max(LINE_VALUE)], ...]:
        """Строки `AllowedIPs` всех пиров конфига как записаны — и пиров с ключом не
        по форме (их `conf_peers` не отдаёт): по ним считаются занятые адреса."""

    @read
    def addrs(self, iface: IfName) -> tuple[Annotated[str, Max(LINE_VALUE)], ...]:
        """Строки `Address` конфига интерфейса как записаны: значение каждой."""

    @read
    def live_addrs(self, iface: IfName) -> tuple[IfAddr4, ...]:
        """Адреса IPv4 интерфейса со слов ядра (с длиной префикса); интерфейса
        нет — пусто. Ядро — источник вернее конфига, который могли не применить."""

    @act
    def addr_put(self, iface: IfName, cidr: IfAddr4) -> bool:
        """Второй адрес интерфейса: строкой в конфиг (после первой `Address`) и на
        живой интерфейс. `true` — конфиг изменился; строка уже есть — адрес на
        интерфейс всё равно ставится."""

    @act
    def addr_del(self, iface: IfName, cidr: IfAddr4) -> bool:
        """Второй адрес — из конфига и с живого интерфейса. `true` — конфиг изменился."""

    @act
    def peer_put(self, iface: IfName, peer: Peer) -> bool:
        """Пир — в конфиг интерфейса и в ядро, без перезапуска интерфейса. Пир с
        таким ключом уже записан — конфиг не трогается (`false`). Ядро не
        приняло новый конфиг — прежний возвращён, отказ `failed`. Адрес пира —
        ровно один (`/32`) и из сетей адресов самого интерфейса, иначе `invalid`."""

    @act
    def peer_allowed_live(self, iface: IfName, pub: WgKey, allowed: Annotated[tuple[Net4, ...], Max(ALLOWED_LIVE)]) -> None:
        """`AllowedIPs` пира — в ядре, не в конфиге (`awg set`): линк пары серверов
        на время транзита расширяется до всего интернета, а в конфиге без
        `Table = off` такой пир увёл бы маршрут по умолчанию в линк. Интерфейса
        без своего конфига — `invalid`; программа отказала (интерфейс опущен) —
        `failed` без ключей; ключ, которого у интерфейса не было, программа заводит
        пиром — вызывающий передаёт ключ стоящего пира."""

    @act
    def peer_del(self, iface: IfName, pub: WgKey) -> bool:
        """Пир — из конфига интерфейса и из ядра. Не было — `false`."""

    @act(time="script")
    def restart(self, iface: IfName) -> None:
        """Интерфейс — вниз и вверх по его конфигу. Рвёт живые соединения."""
