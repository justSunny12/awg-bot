"""cand_machine.py — машина кандидата линии второй стороны в памяти процесса (`agent/quorum.Candidate`): нужна ли
машина и её ансамбли по снимку, тело `tick:quorum_candidate`. Создание и снятие, свой взгляд, слова и каналы шлюзов,
входы и чтения машины, отметка удержания и чтения о шлюзах её основы — общий держатель (`cand_hold`) в поле `hold`;
он и исполняет шов `cand_needs.CandMem` и метку `sock_model.HoldMark` (`hold.hold_mark`).

Правилам таблицы машина недоступна, а таблица не знает о ней: машину подстраивает сверка (`sync`) по снимку без
соседей-служб (`CandCore`). Машина нужна, пока её линию есть смысл считать (`wanted`); иначе её нет, и счёта нет.

Своего замка нет — только листовой замок общего держателя: под ним нет ни базы, ни сети, ни входов голосующих, ни событий автомату.
Чтения шва и отметку удержания зовут из транзакции перехода и из-под замка входов голосующих.
"""
from __future__ import annotations

from typing import Callable, Final

from awgbot.agent.quorum import api as quorum_api
from awgbot.agent.quorum.model import CandidateStep, Members
from awgbot.agent.reserve.quorum import cand_tie
from awgbot.agent.reserve.quorum.cand_facts import CandCore, off_of
from awgbot.agent.reserve.quorum.cand_hold import CandHold, Need, Pair
from awgbot.agent.reserve.quorum.cand_model import CandTick
from awgbot.agent.reserve.quorum.cand_win import ZONE_FREE
from awgbot.agent.wire.quorum.nodes import server_node
from awgbot.agent.wire.quorum.probe import View
from awgbot.proto.types import Moment

# коды строк журнала — первым аргументом записи
LOG_MADE: Final = "qcand_made"
LOG_GONE: Final = "qcand_gone"


def wanted(c: CandCore) -> bool:
    """Нужна ли машина: пара и обе линии известны, её действующий состав есть и мой сервер в нём, её кворум включён её
    словом, причин против нет (расхождение цифр, `release`, названные ею), приёма её пользователей нет."""
    if not c.paired or c.side is None or c.mine is None:
        return False
    if c.members is None or server_node(c.mine) not in c.members.form.members:
        return False
    if c.quo is None or not c.quo.active:
        return False
    if off_of(c):
        return False
    return c.inn.state in ZONE_FREE


def ensembles(c: CandCore) -> Pair | None:
    """Ансамбли счёта её линии по строке автомата; состава нет либо он не по форме (её сервера в нём нет) — `None`."""
    side, d = c.side, c.d
    if side is None or d.peer is None:
        return None
    leader = server_node(side)
    try:
        return (Members(d.peer).ensemble(leader),
                Members(d.peer_next).ensemble(leader) if d.peer_next is not None else None)
    except ValueError:
        return None


class CandMachine:
    def __init__(self, spread: quorum_api.Spread) -> None:
        self.hold: Final = CandHold(spread, "h", LOG_MADE, LOG_GONE)

    # ── сверка ───────────────────────────────────────────────────────────────
    def sync(self, c: CandCore, own: View, live: frozenset[int], now: float) -> None:
        """Машина — по снимку: нужна ли, ансамбли, каналы шлюзов (`live` — слоты с живым гостевым каналом), свой
        взгляд. Входы машине — только при перемене."""
        side, mine = c.side, c.mine
        ens = ensembles(c) if wanted(c) else None
        need: Need | None = None
        if ens is not None and side is not None and mine is not None:
            need = Need(side=side, me=server_node(mine), timing=c.own, ens=ens)
        self.hold.apply(c.side if c.paired else None, need, own, live, now)

    # ── тело такта ───────────────────────────────────────────────────────────
    def body(self, step: CandidateStep | None, now: float, wall: Callable[[float], Moment]) -> CandTick | None:
        """Тело `tick:quorum_candidate` после шага; машины нет — `None`. Моменты машины (монотонные часы) в часы
        стены переводит `wall`."""
        snap = self.hold.snap(now)
        if snap is None:
            return None
        no, tie = snap.no_since, snap.tie_since
        info, by = cand_tie.best(snap.tally.yes, snap.infos)
        return CandTick(step=step, tally=snap.tally, no_since=wall(no) if no is not None else None,
                        confirming=snap.confirming, decided=snap.decided, tie=snap.tie,
                        tie_since=wall(tie) if tie is not None else None, info=info, info_by=by)


__all__ = ["CandMachine", "LOG_GONE", "LOG_MADE", "ensembles", "wanted"]
