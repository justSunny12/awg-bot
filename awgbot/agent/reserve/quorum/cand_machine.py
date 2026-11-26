"""cand_machine.py — держатель машины кандидата линии второй стороны в памяти процесса (`agent/quorum.Candidate`):
создание и снятие, ансамбли счёта, свой взгляд, слова и каналы шлюзов её основы, тело `tick:quorum_candidate`, отметка
удержания. Исполняет шов `cand_needs.CandMem`.

Правилам таблицы машина недоступна, а таблица не знает о ней: машину подстраивает сверка (`sync`) по снимку без
соседей-служб (`CandCore`). Машина нужна, пока её линию есть смысл считать (`wanted`); иначе её нет, и счёта нет.
Пересоздаётся она только при смене линии либо своих цифр: смена ансамблей, своего взгляда и каналов идёт входами той же
машины — иначе запрет подтверждения от создания задерживал бы каждое решение.

Слова шлюзов помнит держатель, а не машина: последнее слово `qview` слота живёт, пока жив его канал, и переживает
снятие машины. Шлюз повторяет взгляд только по смене, поэтому новой машине (и узлу, вошедшему в ансамбли) помнимое
слово подаётся заново словом без номера круга — иначе машина, созданная при «вижу сама, шлюзы не видят», эпизода не
открыла бы. Живость каналов держатель получает готовым множеством слотов: гостевой канал спрашивают вне его замка.

Замок свой и листовой: под ним нет ни базы, ни сети, ни входов голосующих, ни событий автомату. Чтения шва и отметку
удержания зовут из транзакции перехода и из-под замка входов голосующих.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Final

from awgbot.agent.quorum import api as quorum_api
from awgbot.agent.quorum.model import CandidateStep, Ensemble, Members
from awgbot.agent.reserve.quorum import cand_tie
from awgbot.agent.reserve.quorum.cand_facts import CandCore, off_of
from awgbot.agent.reserve.quorum.cand_model import CandTick
from awgbot.agent.reserve.quorum.cand_take import slot_of
from awgbot.agent.reserve.quorum.cand_win import ZONE_FREE
from awgbot.agent.wire.quorum.nodes import Node, Side, gateway_node, server_node
from awgbot.agent.wire.quorum.probe import View
from awgbot.agent.wire.quorum.words import QView, TakeWhy
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.reserve")

Pair = tuple[Ensemble, Ensemble | None]          # действующий ансамбль и предложенный, пока он не вступил в силу
SEEN: Final[tuple[View, ...]] = ("see", "held")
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


def _gateways(ens: Pair | None) -> tuple[Node, ...]:
    """Шлюзы обоих ансамблей в порядке составов; серверы не идут."""
    out: list[Node] = []
    for one in ens or ():
        if one is None:
            continue
        for node in one.voters:
            if slot_of(node) and node not in out:
                out.append(node)
    return tuple(out)


class CandMachine:
    def __init__(self, spread: quorum_api.Spread) -> None:
        self._lock: Final = threading.RLock()
        self._spread: Final = spread
        self._cd: quorum_api.Candidate | None = None
        self._side: Side | None = None           # её линия от последней сверки — словам шлюзов; пары нет — `None`
        self._made: tuple[Side, object] | None = None    # линия и свои цифры, при которых машина создана
        self._ens: Pair | None = None
        self._own: View | None = None
        self._words: dict[int, QView] = {}       # последнее слово слота, пока жив его канал
        self._live: frozenset[int] = frozenset()
        self._open: set[Node] = set()            # узлы, чей канал машина считает открытым

    # ── сверка ───────────────────────────────────────────────────────────────
    def sync(self, c: CandCore, own: View, live: frozenset[int], now: float) -> None:
        """Машина — по снимку: нужна ли, ансамбли, каналы шлюзов (`live` — слоты с живым гостевым каналом), свой
        взгляд. Входы машине — только при перемене."""
        with self._lock:
            self._side = c.side if c.paired else None
            for slot in [s for s in self._words if s not in live]:
                del self._words[slot]                # канал закрылся: слово о нынешнем взгляде шлюза ничего не говорит
            side, mine = c.side, c.mine
            ens = ensembles(c) if wanted(c) else None
            if ens is None or side is None or mine is None:
                if self._cd is not None:
                    log.info("%s", LOG_GONE)
                self._cd, self._made, self._ens, self._own = None, None, None, None
                self._open.clear()
                self._live = live
                return
            made = (side, c.own.digits())
            cd = self._cd
            if cd is None or self._made != made:
                cd = quorum_api.candidate(side, server_node(mine), c.own, self._spread, now)
                self._cd, self._made, self._ens, self._own = cd, made, None, None
                self._open.clear()
                log.info("%s side=%s", LOG_MADE, side)
            was = _gateways(self._ens)
            if ens != self._ens:
                cd.set_members(ens[0], ens[1], now)
                self._ens = ens
            for node in _gateways(ens):
                slot = slot_of(node)
                if slot not in live:
                    if node in self._open:
                        self._open.discard(node)
                        cd.channel(node, False, now)
                    continue
                word = self._words.get(slot)
                if word is not None and (node not in was or node not in self._open):
                    # вне ансамблей машина слов узла не слушала: помнимое — заново, не голосом
                    self._open.add(node)
                    cd.view_in(node, word.w, now, since=word.since, e=word.e, info=word.i)
                elif node not in self._open:
                    self._open.add(node)
                    cd.channel(node, True, now)
            self._live = live
            if own != self._own:
                cd.set_own(own, now)
                self._own = own

    def forget(self) -> None:
        """Пары больше нет: ни машины, ни помнимых слов, ни линии."""
        with self._lock:
            if self._cd is not None:
                log.info("%s", LOG_GONE)
            self._cd, self._made, self._ens, self._own, self._side = None, None, None, None, None
            self._words.clear()
            self._open.clear()
            self._live = frozenset()

    # ── входы машины ─────────────────────────────────────────────────────────
    def word(self, slot: int, v: QView, now: float) -> bool:
        """Слово `qview` шлюза основы по гостевому каналу; не о её линии, не о её сервере, пары нет либо слот не по
        форме — `False`. Слово помнится и без машины, и у узла вне ансамблей."""
        with self._lock:
            side = self._side
            if side is None or v.l != side or v.t != "h":
                return False
            try:
                node = gateway_node(side, slot)
            except ValueError:
                return False
            self._words[int(slot)] = v
            cd = self._cd
            if cd is not None:
                if node in _gateways(self._ens):
                    self._open.add(node)             # первое слово узла открывает его канал у машины
                cd.view_in(node, v.w, now, n=v.n, since=v.since, e=v.e, info=v.i)
            return True

    def take_ok(self, node: Node, n: int, now: float) -> None:
        with self._lock:
            if self._cd is not None:
                self._cd.take_ok(node, n, now)

    def take_no(self, node: Node, n: int, why: TakeWhy, now: float) -> None:
        with self._lock:
            if self._cd is not None:
                self._cd.take_no(node, n, why, now)

    def steps(self, now: float) -> tuple[CandidateStep, ...]:
        """Шаги машины в порядке исполнения; машины нет — пусто."""
        with self._lock:
            return tuple(self._cd.tick(now)) if self._cd is not None else ()

    def body(self, step: CandidateStep | None, now: float, wall: Callable[[float], Moment]) -> CandTick | None:
        """Тело `tick:quorum_candidate` после шага; машины нет — `None`. Моменты машины (монотонные часы) в часы
        стены переводит `wall`."""
        with self._lock:
            cd = self._cd
            if cd is None:
                return None
            tally = cd.tally(now)
            no, tie = cd.no_since(now), cd.tie_since(now)
            info, by = cand_tie.best(tally.yes, cd.infos())
            return CandTick(step=step, tally=tally, no_since=wall(no) if no is not None else None,
                            confirming=cd.confirming(), decided=cd.decided(), tie=cd.is_tie(now),
                            tie_since=wall(tie) if tie is not None else None, info=info, info_by=by)

    def drop(self, now: float) -> None:
        with self._lock:
            if self._cd is not None:
                self._cd.drop(now)

    def hold_mark(self, now: float) -> bool:
        """Ставить ли отметку удержания в пробу своего голосующего; истина — отметка считается отправленной."""
        with self._lock:
            cd = self._cd
            if cd is None or not cd.holding(now):
                return False
            cd.held_sent(now)
            return True

    # ── чтения ───────────────────────────────────────────────────────────────
    def confirming(self) -> bool:
        with self._lock:
            return self._cd is not None and self._cd.confirming()

    def decided(self) -> bool:
        with self._lock:
            return self._cd is not None and self._cd.decided()

    def deadline(self, now: float) -> float | None:
        with self._lock:
            return self._cd.deadline(now) if self._cd is not None else None

    def exists(self) -> bool:
        with self._lock:
            return self._cd is not None

    def heard(self) -> tuple[int, ...]:
        """Слоты, чьё слово помнится: живость их каналов сверка спрашивает и вне её состава — шлюз, которого её
        состав ещё не назвал, повторит взгляд только по смене, и его слово должно дожить до входа в ансамбли."""
        with self._lock:
            return tuple(self._words)

    def gw_sees(self) -> bool:
        with self._lock:
            if self._cd is None:
                return False
            return any(slot in self._live and v.w in SEEN for slot, v in self._words.items())

    def gw_live(self) -> tuple[Node, ...]:
        with self._lock:
            if self._cd is None or self._ens is None:
                return ()
            return tuple(n for n in self._ens[0].voters if slot_of(n) and slot_of(n) in self._live)


__all__ = ["CandMachine", "LOG_GONE", "LOG_MADE", "ensembles", "wanted"]
