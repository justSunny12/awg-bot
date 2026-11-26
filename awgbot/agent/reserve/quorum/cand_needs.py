"""cand_needs.py — швы стороны кандидата. Читателю фактов `quorum_cand` (`cand_facts.CandReader`) — чтения, которых
нет среди соседей сборки `Quorum`: их исполняют другие части того же подпакета (свои голосующие, держатель машины
кандидата, запись ключей линии второй стороны) и общая сборка резерва (пакет второй стороны, отметка «открывал бот»).
Стороне в памяти (`cand_side`) — входы своего голосующего о линии второй стороны (`OwnEpochs`); исполнению открытия
(`cand_exec`) — ключи её линии с секретами (`PeerSecrets`); стороне хозяина гостя (`cand_host`) — слово гостевому
экземпляру (`GuestWord`). Сторона кандидата получает швы именованными аргументами
своей сборки — как сторона лидера швы `lead_needs`.

Все чтения зовутся из транзакции перехода `quorum_cand` (снимок фактов) и из чтений стороны, в том числе из чужих
транзакций: исполнитель берёт только замок своей памяти либо читает состояние соединением вызывающего потока; своей
пишущей транзакции не открывает, `Engine.send` не зовёт, в сеть и к службе хоста не ходит. Под замком своей памяти
исполнитель в базу не ходит (порядок замков: транзакция, затем память).
"""
from __future__ import annotations

from typing import Protocol, Sequence

from awgbot.agent.reserve.package.model import PkgIn
from awgbot.agent.reserve.quorum.cand_model import PeerKeys, PeerQ
from awgbot.agent.reserve.quorum.sock_model import OwnSeen
from awgbot.agent.wire.quorum.nodes import Node, Side
from awgbot.agent.wire.quorum.timing import TimingDigits
from awgbot.proto.types import IfName


class OwnSeenRead(Protocol):
    """Свой голосующий на интерфейсе зонда (`OwnVoters.seen`); голосующего на этом интерфейсе нет — `None`."""

    def __call__(self, name: IfName) -> OwnSeen | None: ...


class OwnEpochs(Protocol):
    """Входы своего голосующего на интерфейсе зонда, которые зовёт сторона кандидата (исполняет `OwnVoters`).
    Каждый берёт замок входов голосующих: из-под замка памяти стороны кандидата и из метки удержания (`HoldMark`)
    не звать. Голосующего на интерфейсе нет — `False`."""

    def epoch_in(self, name: IfName, e: int) -> bool:
        """Эпоха линии — факт: голосующий не ниже неё (отметка `CandData.line_e`, эпоха состоявшегося приёма)."""

    def raise_to(self, name: IfName, e: int) -> bool:
        """Эпоха, поднятая своим «забираю» (e + 1 решения): не факт — откатывается (`rollback`)."""

    def rollback(self, name: IfName) -> bool:
        """Поднятая своим «забираю» эпоха — назад к факту: решение снято без приёма."""

    def restart(self, name: IfName) -> bool:
        """Взгляд заново (`new`): вторая сторона забрала своих пользователей — набранное до того «не вижу» о ней
        сейчас ничего не говорит."""

    def pause(self, l: Side, seconds: float) -> bool:
        """Плановая пауза лидера линии `l` (её слово `qpause`): свой голосующий о её сервере столько секунд молчание
        отказом не считает; ноль — пауза снята."""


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


class PeerSecrets(Protocol):
    """Ключи линии второй стороны у этого сервера вместе с секретами (исполняет сторона ключей резерва
    `cand_keys.PeerKeysSide`) — только входу процесса открытия по точкам (`take.model.SharesSecret`): в строку,
    событие, журнал и очередь действий не идут. Читает состояние соединением вызывающего потока, замка памяти и
    своей транзакции нет."""

    def chosen(self, pkg: PkgIn | None) -> PeerKeys | None:
        """Ключи поколения, которым открывается её пакет у меня (выбор — как у `PeerKeysRead`); записи нет —
        `None`."""


class GuestWord(Protocol):
    """Слово `quorum` гостевому экземпляру на этом сервере по локальному каналу (исполняет прокси
    `guest.ctl.api.GuestSide` — одна её операция). Слово одностороннее: ответа нет; нет связи (канал закрыт либо
    запись не прошла за срок) — `ConnectionError`, слово гостем не исполнено. Пишет в канал: под замком своей памяти
    и из потока канала не звать."""

    def quorum(self, l: str, members: Sequence[str], timing: TimingDigits, port: int,  # noqa: E741
               active: bool) -> None: ...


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


__all__ = ["AdminOpened", "CandMem", "GuestWord", "OwnEpochs", "OwnSeenRead", "PeerKeysRead", "PeerSecrets", "PkgRead"]
