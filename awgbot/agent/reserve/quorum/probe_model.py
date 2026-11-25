"""probe_model.py — типы зондов кворума стороны сервера: запись `rsv_probes`, желаемый интерфейс зонда, швы стороны
зондов.

Сервер линии делает ключи зондов всем голосующим о нём (обоим серверам и шлюзам своей линии) и держит их пирами на
своём интерфейсе AWG: зонд узла — интерфейс у голосующего с адресом узла по плану блока зондов
(`wire/quorum/addrs.node_addr`), его пир — интерфейс AWG сервера линии, разрешённый адрес — адрес ответчика.
Параметры зонда второму серверу едут словом `qprobe`, своим шлюзам — разделом `quorum` документа. Свои интерфейсы
зондов этого сервера (в пространстве зондов службы хоста): `awgq<её линия>h` — к ответчику второго сервера по
принятому от него `qprobe`; `awgq<своя линия>r` — к своему клону у второго сервера, пока пользователи в отъезде.

Запись `rsv_probes` — секрет (закрытые и общие ключи зондов), в копию не идёт: после восстановления ключи заводятся
заново, слово `qprobe` и разделы документов расходятся снова. Форма записи строгая (`probe_record`): прежних форм нет.
В событиях, отказах и строках журнала ключей нет.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Protocol

from awgbot.agent.kernel.wgkeys import OBF_KEYS
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.nodes import Node, Side
from awgbot.agent.wire.quorum.probe import View
from awgbot.agent.wire.quorum.words import ProbeParams, Target
from awgbot.core.zone.model import Probe
from awgbot.proto.types import Addr4, IfName, Max, Min, Moment, Port, WgKey, WgPriv

# параметры протокола интерфейса AWG сервера, которые несёт зонд к нему (остальные ключи конфига — не зонду)
PROBE_OPT_KEYS: Final[tuple[str, ...]] = (*OBF_KEYS, "I1")
# предел значения параметра в слове `qprobe` (`wire.quorum.words.AwgOpt.value`) и у интерфейса
# (`core.iface.model.OPT_VALUE`): параметр длиннее в зонд не идёт
PROBE_OPT_VALUE_MAX: Final = 8192
NODES_MAX: Final = 64                    # узлов состава линии — как предел `QMem.members`


def probe_iface(l: Side, target: Target) -> IfName:
    """Имя своего интерфейса зонда к ответчику линии `l`: цель `h` — сервер линии, `r` — его клон у второй
    стороны."""
    return IfName(f"awgq{l}{target}")


@dataclass(frozen=True)
class ProbeNode:
    """Зонд узла состава своей линии: адрес узла по плану, ключи его интерфейса (закрытый — секрет: едет только
    словом `qprobe` и разделом документа своего шлюза) и общий ключ с интерфейсом AWG сервера (секрет); когда
    заведён. Открытый ключ — пир-зонд на интерфейсе AWG сервера."""
    node: Node
    addr: Addr4
    priv: WgPriv
    pub: WgKey
    psk: WgPriv
    created: Moment


@dataclass(frozen=True)
class OwnProbe:
    """Принятые словом `qprobe` параметры своего зонда к ответчику сервера линии `l` (вторая линия; интерфейс
    `awgq<l>h`): поколение её состава из слова, параметры (секрет), когда приняты."""
    l: Side
    g: Annotated[int, Min(0)]
    probe: ProbeParams
    at: Moment


@dataclass(frozen=True)
class ProbesState:
    """Запись `rsv_probes`: своя линия, зонды узлов её состава (по одному на узел, в порядке состава), свой зонд к
    ответчику второго сервера (`None` — она `qprobe` ещё не присылала). Запись другой линии (осталась от прежней
    пары) — как нет записи."""
    l: Side
    nodes: Annotated[tuple[ProbeNode, ...], Max(NODES_MAX)] = ()
    mine: OwnProbe | None = None


@dataclass(frozen=True)
class WantedProbe:
    """Свой интерфейс зонда, который должен стоять: имя, линия ответчика и цель, параметры для `quo_up` (с
    подставленным адресом второй стороны, если подстановка стоит; секрет), порт ответчика той линии (`None` — свой:
    порт из окружения стороны хоста). Адрес своего сокета зонда — `probe.addr`, адрес ответчика — `probe.allowed`."""
    name: IfName
    l: Side
    target: Target
    probe: Probe
    port: Port | None


# ── швы стороны зондов: чтения, которых нет среди соседей сборки `Quorum` ─────
class LeadRead(Protocol):
    """Чтения стороны лидера своей линии (`lead_side.LeadSide`)."""

    def proposed(self) -> MembersForm | None:
        """Предложенный состав своей линии (по нему ключи зондов и `qprobe`); пары или состава нет — `None`."""

    def away(self) -> bool:
        """Отъезд: своим шлюзам сказано, что пользователи у второго сервера."""


class Addrs(Protocol):
    """Адреса серверов пары для конечных точек зондов и сверки хоста `qprobe` (исполняет `record.api.Record`; без
    похода в сеть на каждый вызов — память модуля записи). Не определился — `None`."""

    def own_ip(self) -> Addr4 | None: ...

    def peer_ip(self) -> Addr4 | None: ...


class OwnView(Protocol):
    """Взгляд своего голосующего через интерфейс зонда `name` (его ведёт сторона сокетов); голосующего на этом
    интерфейсе нет — `None`."""

    def __call__(self, name: IfName) -> View | None: ...


__all__ = ["Addrs", "LeadRead", "NODES_MAX", "OwnProbe", "OwnView", "PROBE_OPT_KEYS", "PROBE_OPT_VALUE_MAX",
           "ProbeNode", "ProbesState", "WantedProbe", "probe_iface"]
