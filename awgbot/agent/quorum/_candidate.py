"""_candidate.py — машина кандидата: эпизод, круги опроса, решение «забираю» с подтверждением, ничья, сроки.

Правило целиком — докстрока протокола `api.Candidate`. Память об узлах (годность голосов, окна «нет», счёт по
ансамблям) — `_votes.py`; здесь то, что идёт во времени: когда выдать круг, когда просить подтверждение, когда
решение принято или снято, когда сказать о ничьей — и ближайший срок всего этого чтением `deadline`.

Шаги выдаёт только `tick`. Вход шагов не возвращает, но сначала доводит память до своего момента, а потом
пересчитывает эпизод и ничью: срок идёт от входа, а не от такта, его заметившего. Ничью без входа рвёт только
просрочка ответа шлюза — её момент известен точно, им и отмечается разрыв.

Решение начинается только в эпизоде: внеочередной круг — тоже `Ask`, а вне эпизода опросов нет.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Literal

from awgbot.agent.quorum._votes import Votes
from awgbot.agent.quorum.model import Ask, CandidateStep, Confirm, Ensemble, Rel, Take, Tally, Tie, Timing
from awgbot.agent.wire.quorum.nodes import Node, Side
from awgbot.agent.wire.quorum.probe import ProbeInfo, View
from awgbot.agent.wire.quorum.words import TakeWhy

_LOW, _HIGH = 0.6, 1.4                     # ± 40 %: строго периодический опрос выглядит маячком


@dataclass
class _Decision:
    since: float                           # первый `Confirm`: от него срок подтверждения
    nodes: list[Node]                      # N: шлюзы со зрелым окном, без отказавших
    sent: tuple[Node, ...]                 # кому шёл `Confirm` — им `qrel` при снятии
    waiting: set[Node]                     # из N ещё не ответили
    ok: list[Node]                         # подтвердили, в порядке ответов
    nums: set[int]                         # номера `Confirm` этого решения: ответ на чужой номер не засчитывается
    taken: bool = False


class CandidateMachine:
    def __init__(self, l: Side, me: Node, timing: Timing, spread: Callable[[float, float], float],
                 now: float) -> None:
        self.l, self.me, self.timing = l, me, timing
        self._spread = spread                          # источник случайности — у вызывающего
        self._v = Votes(me, timing, int(spread(0, 2 ** 30)))
        self._created = now
        self._held_at: float | None = None             # последняя своя отметка удержания
        self._ep = False                               # эпизод после последнего входа
        self._asap = False                             # круг ближайшим тактом
        self._last_at: float | None = None             # выдача последнего круга
        self._fast = self._slow = 0.0                  # интервалы до следующего, вытянутые при выдаче
        self._dec: _Decision | None = None
        self._wait_round = False                       # после снятия решения новое — только с очередным кругом
        self._tie_since: float | None = None           # ничья сложена с
        self._tie_told = False
        self._tie_gone: float | None = None            # объявленной ничьей нет с

    # ── входы ───────────────────────────────────────────────────────────────
    def set_members(self, active: Ensemble, proposed: Ensemble | None, now: float) -> None:
        self._sync(now)
        self._v.members(active, proposed)
        d = self._dec
        if d is not None:
            # решение не снимается: условия проверит ближайший такт по новым ансамблям; ушедшим из обоих `qrel`
            # всё равно положен — в `sent` они остаются
            keep = set(self._v.gateways)
            d.nodes = [n for n in d.nodes if n in keep]
            d.ok = [n for n in d.ok if n in keep]
            d.waiting &= keep
        self._after(now)

    def set_own(self, w: View, now: float) -> None:
        self._sync(now)
        self._after(now, kick=self._v.own_set(w, now))

    def view_in(self, node: Node, w: View, now: float, *, n: int | None = None, since: str = "", e: int = 0,
                info: ProbeInfo | None = None) -> None:
        self._sync(now)
        heard = self._v.word(node, w, now, n, info)
        self._after(now, kick=heard and n is None)

    def channel(self, node: Node, alive: bool, now: float) -> None:
        self._sync(now)
        self._v.channel(node, bool(alive))
        self._after(now)

    def take_ok(self, node: Node, n: int, now: float) -> None:
        self._sync(now)
        d = self._dec
        if d is None or node not in d.nodes or n not in d.nums:
            return
        d.waiting.discard(node)
        if node not in d.ok:
            d.ok.append(node)

    def take_no(self, node: Node, n: int, why: TakeWhy, now: float) -> None:
        self._sync(now)
        d = self._dec
        if d is None or node not in d.nodes or n not in d.nums:
            return
        d.nodes.remove(node)
        d.waiting.discard(node)
        if node in d.ok:
            d.ok.remove(node)
        if why != "epoch":                 # «вижу» и «обязательства нет» — «нет» узла больше не держится
            self._v.unvote(node)
        self._after(now)

    def drop(self, now: float) -> None:
        self._sync(now)
        if self._dec is not None:
            self._dec, self._wait_round = None, True

    def reset(self, now: float) -> None:
        self._sync(now)
        self._v.wipe(now)
        self._dec, self._wait_round = None, False
        # ответы на прежние круги голосами не станут: новые голоса даст только новый круг — эпизод, открытый и
        # после сброса, открывается заново (круг сразу)
        self._ep = False
        self._after(now)

    def held_sent(self, now: float) -> None:
        self._sync(now)
        self._held_at = now

    # ── такт ────────────────────────────────────────────────────────────────
    def tick(self, now: float) -> tuple[CandidateStep, ...]:
        self._sync(now)
        if not self._v.ready:
            return ()
        out: list[CandidateStep] = []
        take: Take | None = None
        d = self._dec
        if d is not None:
            verdict = self._verdict(d, now)
            if verdict == "rel":
                out.append(Rel(d.sent))
                self._dec, self._wait_round = None, True
            elif verdict == "take":
                d.taken = True
                take = Take(tuple(d.ok))
        due = self._round_at(now)
        ask = self._issue(now) if due is not None and now >= due else None
        confirm: Confirm | None = None
        d = self._dec
        if d is None:
            at = self._ripe_at(now)
            if at is not None and now >= at and (ask is not None or not self._wait_round):
                if ask is None:
                    ask = self._issue(now)             # внеочередной: подтверждение несёт номер своего круга
                if ask is not None:
                    nodes = self._v.ripe_gateways(now, now)
                    self._dec = _Decision(now, list(nodes), nodes, set(nodes), [], {ask.n})
                    confirm = Confirm(nodes, ask.n)
        elif not d.taken and ask is not None:
            rest = tuple(n for n in d.nodes if n in d.waiting)
            if rest:
                d.nums.add(ask.n)
                confirm = Confirm(rest, ask.n)
        out += [s for s in (ask, confirm, take) if s is not None]
        if self._tie_since is not None and not self._tie_told and now >= self._tie_since + self.timing.tie_s:
            self._tie_told = True
            out.append(Tie())
        elif self._tie_told and self._tie_gone is not None and now >= self._tie_gone + self.timing.tie_clear_s:
            self._tie_told, self._tie_gone = False, None
            out.append(Tie(over=True))
        return tuple(out)

    def deadline(self, now: float) -> float | None:
        self._sync(now)
        if not self._v.ready:
            return None
        t = self.timing
        at: list[float | None] = [self._round_at(now), *self._v.lapses(now)]
        d = self._dec
        if d is None:
            at.append(None if self._wait_round else self._ripe_at(now))
        else:
            if self._verdict(d, now) is not None:
                at.append(now)
            if not d.taken:
                at.append(d.since + t.confirm_s)
                own = self._v.start(self.me, now)
                if own is not None and own + t.up_s > now:     # свой голос дозреет — подтвердивших может хватить
                    at.append(own + t.up_s)
        if self._tie_since is not None and not self._tie_told:
            at.append(self._tie_since + t.tie_s)
        if self._tie_told and self._tie_gone is not None:
            at.append(self._tie_gone + t.tie_clear_s)
        return min((x for x in at if x is not None), default=None)

    # ── чтения ──────────────────────────────────────────────────────────────
    def holding(self, now: float) -> bool:
        self._sync(now)
        return self._v.own == "see" and not self._v.no_most(now) and self._dec is None

    def episode(self) -> bool:
        return self._v.episode()

    def idle(self, now: float) -> bool:
        self._sync(now)
        return not self._v.any_window(now) and self._dec is None

    def confirming(self) -> bool:
        return self._dec is not None and not self._dec.taken

    def decided(self) -> bool:
        return self._dec is not None and self._dec.taken

    def no_since(self, now: float) -> float | None:
        self._sync(now)
        return self._v.no_since(now)

    def ripe_at(self, now: float) -> float | None:
        self._sync(now)
        # тем же условием, каким этот срок берёт `deadline`: иначе карточка обещала бы решение, которого не будет
        if not self._v.ready or self._dec is not None or self._wait_round:
            return None
        return self._ripe_at(now)

    def is_tie(self, now: float) -> bool:
        self._sync(now)
        return self._v.is_tie(now)

    def tie_since(self, now: float) -> float | None:
        self._sync(now)
        return self._tie_since

    def tally(self, now: float) -> Tally:
        self._sync(now)
        return self._v.tally(now)

    def infos(self) -> dict[Node, ProbeInfo]:
        return self._v.infos()

    # ── внутреннее ──────────────────────────────────────────────────────────
    def _sync(self, now: float) -> None:
        self._v.advance(now)
        if self._tie_since is not None and not self._v.is_tie(now):
            self._tie_off(self._v.lapsed_at(now))

    def _after(self, now: float, kick: bool = False) -> None:
        ep = self._v.episode()
        self._asap = ep and (self._asap or kick or not self._ep)
        self._ep = ep
        tie = self._v.is_tie(now)
        if tie and self._tie_since is None:
            self._tie_since, self._tie_gone = now, None        # вернулась в срок отбоя — то же объявление
        elif not tie and self._tie_since is not None:
            self._tie_off(now)

    def _tie_off(self, at: float) -> None:
        self._tie_since = None
        self._tie_gone = at if self._tie_told else None        # не объявленная ничья отбоя не даёт

    def _round_at(self, now: float) -> float | None:
        if not self._ep or not self._v.live():
            return None
        if self._asap or self._last_at is None:
            return now
        quick = self._dec is not None or self._v.possible(now)
        return self._last_at + (self._fast if quick else self._slow)

    def _issue(self, now: float) -> Ask | None:
        ask = self._v.ask(now)
        if ask is None:
            return None
        self._asap = self._wait_round = False
        self._last_at = now
        self._fast = self.timing.ask_repeat_s * self._spread(_LOW, _HIGH)
        self._slow = self.timing.ask_slow_s * self._spread(_LOW, _HIGH)
        return ask

    def _ripe_at(self, now: float) -> float | None:
        """Момент первого `Confirm` при нынешних голосах; решения не будет — `None`."""
        if not self._ep:
            return None
        at = self._v.ripe_at(now)
        if at is None:
            return None
        hold = self.timing.hold_s
        at = max(at, self._created + hold, at if self._held_at is None else self._held_at + hold)
        # большинство одним своим голосом — подтверждать некому: решения нет и будить незачем
        return at if self._v.ripe_gateways(now, max(at, now)) else None

    def _verdict(self, d: _Decision, now: float) -> Literal["rel", "take"] | None:
        v = self._v
        if not v.no_most(now):
            return "rel"
        if d.taken:
            return None
        own = v.ripe(self.me, now)
        if v.most(lambda n: n in d.ok or (own and n == self.me)):
            return "take"
        if now >= d.since + self.timing.confirm_s:
            return "rel"
        if not v.most(lambda n: n in d.ok or n in d.waiting or (own and n == self.me)):
            return "rel"
        return None


__all__ = ["CandidateMachine"]
