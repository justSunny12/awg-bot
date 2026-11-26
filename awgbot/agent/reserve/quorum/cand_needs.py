"""cand_needs.py — швы читателя фактов `quorum_cand` (`cand_facts.CandReader`): чтения, которых нет среди соседей
сборки `Quorum`. Их исполняют другие части того же подпакета (свои голосующие, держатель машины кандидата, запись
ключей линии второй стороны) и общая сборка резерва (пакет второй стороны, отметка «открывал бот»). Сторона кандидата
получает их именованными аргументами своей сборки — как сторона лидера швы `lead_needs`.

Все чтения зовутся из транзакции перехода `quorum_cand` (снимок фактов) и из чтений стороны, в том числе из чужих
транзакций: исполнитель берёт только замок своей памяти либо читает состояние соединением вызывающего потока; своей
пишущей транзакции не открывает, `Engine.send` не зовёт, в сеть и к службе хоста не ходит. Под замком своей памяти
исполнитель в базу не ходит (порядок замков: транзакция, затем память).
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.reserve.package.model import PkgIn
from awgbot.agent.reserve.quorum.cand_model import PeerQ
from awgbot.agent.reserve.quorum.sock_model import OwnSeen
from awgbot.agent.wire.quorum.nodes import Node
from awgbot.proto.types import IfName


class OwnSeenRead(Protocol):
    """Свой голосующий на интерфейсе зонда (`OwnVoters.seen`); голосующего на этом интерфейсе нет — `None`."""

    def __call__(self, name: IfName) -> OwnSeen | None: ...


class CandMem(Protocol):
    """Память стороны кандидата о линии второй стороны — исполняет держатель машины `agent/quorum.Candidate`."""

    def exists(self) -> bool:
        """Машина кандидата есть в памяти процесса."""

    def gw_sees(self) -> bool:
        """Хотя бы один шлюз основы с живым гостевым каналом видит её: его последнее слово `qview` — `see` либо
        `held`. Машины нет — ложь."""

    def gw_live(self) -> tuple[Node, ...]:
        """Голосующие шлюзы основы с живым гостевым каналом — узлами состава её линии, в порядке состава. Машины
        нет — пусто."""


class PkgRead(Protocol):
    """Пакет второго сервера у меня (`package.api.Package.received`): отметка принятого пакета; нет — `None`."""

    def __call__(self) -> PkgIn | None: ...


class AdminOpened(Protocol):
    """Кто-то из привязок роли администратора второго сервера писал нынешнему адаптеру бота этого сервера
    (`identity`: `Binding.seen_by` против `channels.telegram.adapter().number`) — ему можно сказать. Тот же факт,
    что `session.model.StAbout.admin_opened`; привязок роли нет — ложь."""

    def __call__(self) -> bool: ...


class PeerKeysRead(Protocol):
    """Ключи линии второй стороны у этого сервера без секретов (исполняет сторона ключей резерва `cand_keys`).
    Поколение выбирается по пакету (`pkg` — отметка пакета у меня либо `None`): пакет у меня ещё прежнего `M`, а
    последние принятые ключи уже нового — отдаются ключи прежнего поколения, если они того же `M`, что пакет."""

    def info(self, pkg: PkgIn | None) -> PeerQ | None:
        """Ключ кворума её линии выбранного поколения; записи нет — `None`. Части многочлена в записи нет —
        `PeerQ` с нулями и пустым отпечатком."""

    def code_box(self, pkg: PkgIn | None) -> bool:
        """У выбранного поколения есть ящик кода, и оно того же `M` (номер и отпечаток), что пакет; пакета нет —
        ложь."""


__all__ = ["AdminOpened", "CandMem", "OwnSeenRead", "PeerKeysRead", "PkgRead"]
