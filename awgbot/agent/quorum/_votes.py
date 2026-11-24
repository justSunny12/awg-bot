"""_votes.py — память кандидата об узлах: круги опроса, годность голосов, окна «нет», счёт по ансамблям.

Узлы — свой и шлюзы ансамблей счёта. У шлюза помнится: последнее слово (держит эпизод, срока нет), последний
принятый ответ на круг (слово для показа и ничьей — и после срока годности), до какого момента голос годен, начало
окна «нет» и выдача самого раннего круга, оставшегося без ответа (от неё идёт просрочка). Состояние канала помнится
и для узла вне ансамблей: узел может войти в состав при уже открытой сессии.

Время — только аргументом. Истечение голоса исполняет `advance`: голос, истёкший к моменту входа, окно уже сбросил,
и новый ответ «нет» начинает окно заново. Просрочка ответа в памяти не отмечается — она считается от `pend` на
каждый момент, поэтому ответ опоздавшего узла возвращает его в счёт без особого хода.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Final, Literal

from awgbot.agent.quorum.model import Ask, Ensemble, Tally, Timing, majority, threshold
from awgbot.agent.wire.quorum.nodes import Node
from awgbot.agent.wire.quorum.probe import ProbeInfo, View

_YES: Final = ("see", "held")


@dataclass
class _Mem:
    word: View | None = None         # последнее слово узла: с номером круга или без, голос или нет
    ans: View | None = None          # последний принятый ответ на круг
    ans_n: int | None = None         # номер круга этого ответа: ответ на круг старше — не голос
    until: float | None = None       # голос годен до этого момента (выдача круга + vote_s)
    win: float | None = None         # начало окна «нет»: получение первого годного «нет»
    pend: float | None = None        # выдача самого раннего круга без ответа после круга принятого ответа
    info: ProbeInfo | None = None


@dataclass
class _Round:
    n: int
    at: float
    nodes: list[Node]


class Votes:
    def __init__(self, me: Node, timing: Timing, first: int) -> None:
        self.me = me
        self._vote_s = float(timing.vote_s)
        self._up_s = float(timing.up_s)
        self._ens: tuple[Ensemble, ...] = ()
        self._gws: tuple[Node, ...] = ()
        self._mem: dict[Node, _Mem] = {}
        self._alive: set[Node] = set()
        self.own: View = "new"
        self.own_win: float | None = None
        self._rounds: list[_Round] = []      # круги, выданные меньше чем vote_s назад: только на них отвечают голосом
        self._last: _Round | None = None     # последний круг — и старше vote_s: по нему «ответ ждём»
        self._next = int(first)

    # ── состав и каналы ─────────────────────────────────────────────────────
    @property
    def ready(self) -> bool:
        return bool(self._ens)

    @property
    def gateways(self) -> tuple[Node, ...]:
        """Шлюзы ансамблей: действующий, затем предложенный."""
        return self._gws

    def live(self) -> tuple[Node, ...]:
        return tuple(n for n in self._gws if n in self._alive)

    def members(self, active: Ensemble, proposed: Ensemble | None) -> None:
        self._ens = (active,) if proposed is None else (active, proposed)
        gws: list[Node] = []
        for e in self._ens:
            gws += [n for n in e.voters if n != self.me and n not in gws]
        self._gws = tuple(gws)
        for n in [n for n in self._mem if n not in gws]:
            del self._mem[n]
            self._unask(n)
        for n in gws:
            self._mem.setdefault(n, _Mem())

    def channel(self, node: Node, alive: bool) -> None:
        if alive:
            self._alive.add(node)
            return
        self._alive.discard(node)
        m = self._mem.get(node)
        if m is not None:
            m.word = m.ans = None
            m.until = m.win = m.pend = None
        # круги, выданные в закрытую сессию, узлу больше не выданы: ответ на них из новой сессии — не голос
        self._unask(node)

    def _unask(self, node: Node) -> None:
        for r in self._rounds + ([self._last] if self._last is not None else []):
            if node in r.nodes:
                r.nodes.remove(node)

    # ── входы ───────────────────────────────────────────────────────────────
    def advance(self, now: float) -> None:
        for m in self._mem.values():
            if m.until is not None and now >= m.until:
                m.until = m.win = None
        self._rounds = [r for r in self._rounds if now < r.at + self._vote_s]

    def own_set(self, w: View, now: float) -> bool:
        """Свой взгляд; ответ — сменился ли (`held` читается как `see`)."""
        w = "see" if w == "held" else w
        if w == self.own:
            return False
        self.own = w
        self.own_win = now if w == "uns" else None
        return True

    def word(self, node: Node, w: View, now: float, n: int | None, info: ProbeInfo | None) -> bool:
        """Слово шлюза; ответ — услышано ли (узел в ансамблях)."""
        m = self._mem.get(node)
        if m is None:
            return False
        self._alive.add(node)
        m.word = w
        if info is not None:
            m.info = info
        if n is None:
            if w != "uns":                   # узел сам сказал, что «нет» больше не держит
                self.unvote(node)
            return True
        r = next((r for r in self._rounds if r.n == n and node in r.nodes), None)
        if r is None or now >= r.at + self._vote_s or (m.ans_n is not None and n < m.ans_n):
            return True
        m.ans, m.ans_n, m.until = w, n, r.at + self._vote_s
        if w != "uns":
            m.win = None
        elif m.win is None:
            m.win = now
        later = [q.at for q in self._rounds if q.n > n and node in q.nodes]
        m.pend = min(later) if later else None
        return True

    def unvote(self, node: Node) -> None:
        m = self._mem.get(node)
        if m is not None:
            m.ans = None
            m.until = m.win = None

    def wipe(self, now: float) -> None:
        """Слова, голоса и окна шлюзов — заново; ответ на круг, выданный до этого, — не голос."""
        self._mem = {n: _Mem() for n in self._gws}
        self._rounds, self._last = [], None
        self.own_win = now if self.own == "uns" else None

    def ask(self, now: float) -> Ask | None:
        nodes = self.live()
        if not nodes:
            return None
        r = _Round(self._next, now, list(nodes))
        self._next += 1
        self._rounds.append(r)
        self._last = r
        for n in nodes:
            m = self._mem[n]
            if m.pend is None:
                m.pend = now
        return Ask(nodes, r.n)

    # ── узел ────────────────────────────────────────────────────────────────
    def no(self, node: Node, now: float) -> bool:
        """«Нет» узла годно сейчас."""
        if node == self.me:
            return self.own == "uns"
        m = self._mem.get(node)
        return m is not None and m.ans == "uns" and m.until is not None and now < m.until

    def start(self, node: Node, now: float) -> float | None:
        """Начало окна «нет» узла; годного «нет» нет — `None`."""
        if node == self.me:
            return self.own_win if self.own == "uns" else None
        return self._mem[node].win if self.no(node, now) else None

    def ripe(self, node: Node, now: float) -> bool:
        s = self.start(node, now)
        return s is not None and now >= s + self._up_s

    def overdue(self, node: Node, now: float) -> bool:
        m = self._mem.get(node)
        return m is not None and m.pend is not None and now >= m.pend + self._vote_s

    def awaited(self, node: Node, now: float) -> bool:
        m, last = self._mem.get(node), self._last
        if m is None or last is None or node not in self._alive or node not in last.nodes:
            return False
        # шлюз с годным голосом не ждём: его «вижу» известно, а передумает — скажет сам словом без номера круга;
        # иначе при задержке ответа дольше быстрого интервала круги не стали бы редкими никогда
        fresh = m.until is not None and now < m.until
        return (m.ans_n is None or m.ans_n < last.n) and not fresh and not self.overdue(node, now)

    def silent(self, node: Node, now: float) -> bool:
        m = self._mem.get(node)
        return m is None or node not in self._alive or m.ans is None or self.overdue(node, now)

    def said(self, node: Node, now: float) -> Literal["yes", "no"] | None:
        """Слово узла для показа и ничьей: последний принятый ответ немолчащего шлюза, свой взгляд."""
        w = self.own if node == self.me else None if self.silent(node, now) else self._mem[node].ans
        return "yes" if w in _YES else "no" if w == "uns" else None

    # ── счёт ────────────────────────────────────────────────────────────────
    def most(self, pred: Callable[[Node], bool]) -> bool:
        """Узлов по условию больше половины — в каждом ансамбле отдельно."""
        return bool(self._ens) and all(majority(sum(1 for n in e.voters if pred(n)), e.v) for e in self._ens)

    def episode(self) -> bool:
        if not self._ens:
            return False
        return self.own != "see" or any(self._mem[n].word == "uns" for n in self.live())

    def possible(self, now: float) -> bool:
        return self.most(lambda n: self.no(n, now) or self.awaited(n, now))

    def no_most(self, now: float) -> bool:
        return self.most(lambda n: self.no(n, now))

    def any_window(self, now: float) -> bool:
        return self.own == "uns" or any(self.no(n, now) for n in self._gws)

    def ripe_at(self, now: float) -> float | None:
        """Момент, когда окна нынешних годных «нет» дадут большинство в каждом ансамбле (уже дали — в прошлом)."""
        out: float | None = None
        for e in self._ens:
            at = self._closing(e, now)
            if at is None:
                return None
            out = at + self._up_s if out is None else max(out, at + self._up_s)
        return out

    def ripe_gateways(self, now: float, at: float) -> tuple[Node, ...]:
        """Шлюзы, чьё окно зрело к моменту `at`."""
        out = []
        for n in self._gws:
            s = self.start(n, now)
            if s is not None and at >= s + self._up_s:
                out.append(n)
        return tuple(out)

    def no_since(self, now: float) -> float | None:
        return self._closing(self._ens[0], now) if self._ens else None

    def _closing(self, e: Ensemble, now: float) -> float | None:
        # большинство держится с начала окна узла, замыкающего его: порог-е по порядку начало
        starts = sorted(s for s in (self.start(n, now) for n in e.voters if n == self.me or n in self._mem)
                        if s is not None)
        k = threshold(e.v)
        return starts[k - 1] if len(starts) >= k else None

    def is_tie(self, now: float) -> bool:
        if not self._ens or self._ens[0].v % 2:
            return False
        e = self._ens[0]
        said = [self.said(n, now) for n in e.voters]
        return said.count("yes") == said.count("no") == e.v // 2

    def tally(self, now: float) -> Tally:
        voters = self._ens[0].voters if self._ens else ()
        said = {n: self.said(n, now) for n in voters}
        return Tally(yes=tuple(n for n in voters if said[n] == "yes"), no=tuple(n for n in voters if said[n] == "no"),
                     silent=tuple(n for n in voters if said[n] is None))

    def infos(self) -> dict[Node, ProbeInfo]:
        return {n: m.info for n, m in self._mem.items() if m.info is not None}

    # ── сроки ───────────────────────────────────────────────────────────────
    def lapses(self, now: float) -> list[float]:
        """Будущие моменты, меняющие счёт без входа: истечение голоса, просрочка ответа."""
        out: list[float] = []
        for m in self._mem.values():
            if m.until is not None and m.until > now:
                out.append(m.until)
            if m.pend is not None and m.pend + self._vote_s > now:
                out.append(m.pend + self._vote_s)
        return out

    def lapsed_at(self, now: float) -> float:
        """Когда шлюз действующего ансамбля замолчал по просрочке (самый ранний такой момент не позже `now`)."""
        due = [m.pend + self._vote_s for n in (self._ens[0].voters if self._ens else ())
               if (m := self._mem.get(n)) is not None and m.pend is not None and m.pend + self._vote_s <= now]
        return min(due, default=now)


__all__ = ["Votes"]
