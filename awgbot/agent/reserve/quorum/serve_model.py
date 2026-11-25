"""serve_model.py — договор общей части стороны лидера сервера: память взглядов своих шлюзов со слов, раздел `quorum`
документа шлюза, плановая пауза, карточка «голоса о моём боте», таблица слов; швы к готовым сторонам подпакета (лидер
`lead_side.LeadSide`, ключи `qk_side.QkSide`, зонды `probe_side.ProbeSide`).

Взгляд шлюза со слов — память процесса: слово `qview` канала своего шлюза (цель `h` — о сервере линии, `r` — о его
клоне у второго сервера) и блок `quo` снимка шлюза (только цель `h`). Счёт правила лидера идёт по пробам на ответчике,
не по этим словам: слова — карточке (взгляд шлюза, пока проб от него нет, и момент взгляда) и стороне кандидата
(взгляды шлюзов о своём клоне). Закрытие сессии шлюза слов не стирает: карточка показывает последнее, сторона
кандидата сверяет с живостью канала сама (`alive`). После перезапуска память пуста.

Слова расходятся по таблице: тип слова → обработчики в порядке регистрации, до первого ответа «взял» (`True`).
Обработчик канала пары — `PairTake`, обработчик слова своего шлюза — `GwTake` (первым аргументом — слот). Исключение
обработчика уходит вызывающему (сессия пишет строку журнала и остаётся открытой — `session.api.Route`); следующим
обработчикам слово при этом не идёт.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Final, Literal, Protocol

from awgbot.agent.quorum.model import Tally
from awgbot.agent.wire.gwchan.doc import QuorumPoint
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.nodes import Node
from awgbot.agent.wire.quorum.probe import ProbeInfo, Role, View
from awgbot.agent.wire.quorum.words import ProbeParams, Target
from awgbot.proto.types import Addr4, Moment

SHARED_EVERY_S: Final = 60               # общие сети голосующих: источники адресов читаются не чаще
SHARED_PREFIX: Final = 24                # «одна сеть» — общий префикс такой длины

PairTake = Callable[[Any], bool]         # слово канала пары своего типа; `False` — не моё: следующему обработчику
GwTake = Callable[[int, Any], bool]      # (слот, слово своего шлюза); `False` — не моё: следующему обработчику


@dataclass(frozen=True)
class GwView:
    """Взгляд своего шлюза со слов: слово взгляда, с какого момента (строкой шлюза — его часы; пусто — не назвал),
    известная ему эпоха, поколение состава, когда принято (часы сервера), откуда (`link` — слово `qview` канала,
    `snap` — блок `quo` снимка), справка ответчика из слова (в снимке её нет)."""
    w: View
    since: str
    e: int
    g: int
    at: Moment
    via: Literal["link", "snap"]
    i: ProbeInfo | None = None


class LeadReads(Protocol):
    """Чтения стороны лидера своей линии, которые нужны разделу, паузе и карточке (исполняет `lead_side.LeadSide`).
    Замка входов не берут; `st_part` открывает свою транзакцию чтения. Отказ базы уходит вызывающему."""

    def st_part(self) -> StQuo | None:
        """Своя линия, действующий состав (`g`, `members`; нет — 0 и пусто), включён ли кворум (`active`), порт
        ответчика, цифры (`tm`); пары нет — `None`."""

    def proposed(self) -> MembersForm | None:
        """Предложенный состав своей линии; пары или состава нет — `None`."""

    def away(self) -> bool:
        """Отъезд: своим шлюзам сказано, что пользователи у второго сервера."""

    def tally(self) -> Tally | None:
        """Счёт машины лидера; машины нет — `None`."""

    def views(self) -> dict[Node, View]:
        """Последний взгляд каждого голосующего по его пробам; машины нет — пусто."""

    def ages(self) -> dict[Node, float]:
        """Возраст последней пробы каждого голосующего, с; проб от узла не было — узла нет."""

    def role(self) -> Role | None:
        """Роль ответчика по машине лидера; машины нет — `None`."""


class ProbeFor(Protocol):
    """Параметры зонда узла своей линии (исполняет `probe_side.ProbeSide`): `None` — зонда нет либо его не узнать;
    исключений нет. `host` — адрес сервера для конечной точки зонда `h`; не назван — собственный адрес."""

    def probe_for(self, node: Node, target: Target, host: Addr4 | None = None) -> ProbeParams | None: ...


class PointOf(Protocol):
    """Точка шлюза `slot` ключа кворума (исполняет `qk_side.QkSide.point`; секрет); многочлена или точки нет —
    `None`. Чтение своего ключа состояния без транзакции."""

    def __call__(self, slot: int) -> QuorumPoint | None: ...


__all__ = ["GwTake", "GwView", "LeadReads", "PairTake", "PointOf", "ProbeFor", "SHARED_EVERY_S", "SHARED_PREFIX"]
