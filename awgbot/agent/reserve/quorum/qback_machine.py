"""qback_machine.py — держатель машины кандидата своей линии в отъезде (`agent/quorum.Candidate`): нужна ли машина и
её ансамбли, тело `tick:quorum_back`, счёт для экрана. Создание и снятие, свой взгляд на клон, слова и каналы своих
шлюзов, входы и чтения машины — общий держатель (`cand_hold`). Исполняет шов `qback_needs.QBackMem`.

Машина нужна, пока мои пользователи у второго сервера и кворум своей линии включён: лидер линии тогда — мой гостевой
экземпляр у второго сервера, а счёт идёт по тому составу, который этот сервер назвал в своём `st` (и по предложенному,
пока он новее), — по нему же считает клон. Иначе машины нет, и счёта нет; слова шлюзов помнятся и без неё.

Замок — листовой замок общего держателя: чтения шва зовут из транзакции перехода.
"""
from __future__ import annotations

from typing import Callable, Final

from awgbot.agent.quorum import api as quorum_api
from awgbot.agent.quorum.model import Confirm, Members, Rel, Take, Timing
from awgbot.agent.reserve.quorum.cand_hold import CandHold, Need, Pair
from awgbot.agent.reserve.quorum.qback_facts import QBackCore
from awgbot.agent.reserve.quorum.qback_model import QBackTick
from awgbot.agent.reserve.res.model import Seen
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.nodes import other_side, server_node
from awgbot.agent.wire.quorum.probe import View
from awgbot.proto.types import Moment

# коды строк журнала — первым аргументом записи
LOG_MADE: Final = "qback_made"
LOG_GONE: Final = "qback_gone"


def need(c: QBackCore, said: StQuo | None, proposed: MembersForm | None, away: bool) -> Need | None:
    """Что нужно от машины: пара и своя линия известны, отъезд, своё слово о кворуме — о своей линии и «включён»,
    названный в нём состав по форме. Иначе — `None`: машины нет. Лидер линии — клон у второго сервера: его узел —
    сервер второй стороны; предложенный состав идёт вторым ансамблем, пока он той же линии и новее действующего."""
    side = c.side
    if not c.paired or side is None or not away:
        return None
    if said is None or said.l != side or not said.active:
        return None
    leader = server_node(other_side(side))
    try:
        form = MembersForm.from_dict({"l": said.l, "g": said.g, "members": list(said.members)})
        ens: Pair = (Members(form).ensemble(leader),
                     Members(proposed).ensemble(leader)
                     if proposed is not None and proposed.l == side and proposed.g > form.g else None)
    except ValueError:
        return None
    return Need(side=side, me=server_node(side), timing=Timing.of(said.tm, said.port), ens=ens)


class QBackMachine(CandHold):
    def __init__(self, spread: quorum_api.Spread) -> None:
        super().__init__(spread, "r", LOG_MADE, LOG_GONE)

    def sync(self, c: QBackCore, said: StQuo | None, proposed: MembersForm | None, away: bool, own: View,
             live: frozenset[int], now: float) -> None:
        """Машина — по снимку и своему слову о линии: нужна ли, ансамбли, каналы своих шлюзов (`live` — слоты с
        живым каналом конфигурации), свой взгляд на клон."""
        self.apply(c.side if c.paired else None, need(c, said, proposed, away), own, live, now)

    def body(self, step: Rel | Confirm | Take | None, now: float,
             wall: Callable[[float], Moment]) -> QBackTick | None:
        """Тело `tick:quorum_back` после шага; машины нет — `None`. Моменты машины (монотонные часы) в часы стены
        переводит `wall`."""
        with self._lock:
            cd = self._cd
            if cd is None:
                return None
            tally = cd.tally(now)
            no = cd.no_since(now)
            return QBackTick(step=step, tally=tally, no_since=wall(no) if no is not None else None,
                             confirming=cd.confirming(), decided=cd.decided())

    def seen(self, now: float) -> Seen | None:
        """Сколько голосующих видят клон и из скольких; машины нет — `None`."""
        tally = self.tally(now)
        if tally is None:
            return None
        return Seen(y=len(tally.yes), v=len(tally.yes) + len(tally.no) + len(tally.silent))


__all__ = ["LOG_GONE", "LOG_MADE", "QBackMachine", "need"]
