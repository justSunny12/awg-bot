"""_leader.py — правило лидера: счёт «да», удержание по слову второго сервера, лишение кворума, возврат к лидерству.

«Да» узла — его последняя проба со взглядом `see` под моей эпохой, пришедшая не раньше чем окно W назад. Кворум —
«да» не меньше половины ансамбля; пока идёт смена состава — не меньше половины и действующего, и предложенного,
каждого отдельно: голос узла идёт в счёт каждого ансамбля, где узел есть, а поколение в пробе условием не служит
(голосующий узнаёт новый состав с задержкой — его «да» от этого не хуже). Кворум есть и без половины «да», пока свежа
отметка удержания — проба второго сервера с `h` под моей эпохой не старше W: без него кандидат решения не примет, а
он лидера видит. От шлюза отметка не слушается: удержать лидера может только участник, без которого забор невозможен.

Кворума нет T_down подряд — лишение кворума (`fence`). Срок идёт от момента, когда кворума не стало, а он известен
точно: истечение «да» или отметки — приход пробы + W; проба, сменившая «вижу» на другое, смена ансамблей — их
собственный момент. Поэтому счёт ведётся по событиям, а такт только сверяет срок: огорожен лидер не позже, чем
считает связка цифр, сколь бы редко его ни будили. Возврат (`unfence`): кворум U подряд. На старте лидер без права
записи: первый же кворум снимает ограждение без окна U. Проба с эпохой больше моей — `adopt`: эпоху держит другая
сторона, решает вызывающий.

Эпоха у лидера по решению о переезде, а кворума под ней ещё не было (не вооружён): право записи есть, срок лишения
не идёт — правило вступает в силу с первого кворума; голосующие о госте — основа и её шлюзы, и при открытии по
аварийному коду они молчат по определению. В отъезде ответчик на своём сервере считает «да» для возврата «сразу»:
роль в ответе `follow`, эпоха пробы не сверяется.

Пробы приходят из потока ответчика, такт — из своего: входы и чтения идут под одним замком. Сроки сравниваются в
одном виде — «момент ≥ начало + срок», тем же выражением, что отдаёт `deadline`: побудка ровно в отданный момент
обязана срок застать.
"""
from __future__ import annotations

import math
import threading
from dataclasses import dataclass

from awgbot.agent.quorum.model import Ensemble, LeaderStep, ProbeVerdict, Tally, Timing, half_or_more
from awgbot.agent.wire.quorum.nodes import Node, Side, is_server
from awgbot.agent.wire.quorum.probe import Probe, ProbeInfo, Reply, Role, View


@dataclass
class _Seen:
    w: View
    e: int
    at: float


@dataclass
class _Mark:
    e: int
    at: float


def _half_until(ens: Ensemble, yes: dict[Node, float]) -> float | None:
    """До какого момента «да» в ансамбле не меньше половины: истечение того «да», без которого половины нет. Половины
    нет уже сейчас — `None`."""
    need = (ens.v + 1) // 2                 # наименьшее k, при котором 2k ≥ v
    if need == 0:
        return math.inf
    ends = sorted((yes[n] for n in ens.voters if n in yes), reverse=True)
    return ends[need - 1] if len(ends) >= need else None


class LeaderMachine:
    def __init__(self, l: Side, epoch: int, timing: Timing) -> None:
        self.l, self.epoch, self.timing = l, int(epoch), timing
        self.active: Ensemble | None = None
        self.proposed: Ensemble | None = None
        self.seen: dict[Node, _Seen] = {}             # узел → последняя проба (любая)
        self.marks: dict[Node, _Mark] = {}            # узел-сервер → последняя проба с отметкой удержания
        self._fenced = True                           # на старте — без права записи
        self._starting = True                         # первый кворум снимает ограждение без U
        self.until: float | None = None               # кворум по пришедшим пробам держится до; None — кворума нет
        self.low_since: float | None = None           # кворума нет с
        self.high_since: float | None = None          # кворум подряд с
        self.fenced_at = 0.0
        self.q2 = False                               # отъезд: счёт «да» для возврата «сразу», роль follow
        self.unarmed = False                          # эпоха по решению, кворума под ней не было — не ограждает
        self._lock = threading.RLock()

    # ── вход ────────────────────────────────────────────────────────────────
    def probe_in(self, p: Probe, now: float) -> ProbeVerdict:
        with self._lock:
            if p.l != self.l or not self._member(p.n):
                return "ignore"
            self._follow(now)                         # что истекло до этой пробы — истекло в свой момент
            self.seen[p.n] = _Seen(p.w, int(p.e), now)
            if p.h and is_server(p.n):
                self.marks[p.n] = _Mark(int(p.e), now)
            self._follow(now)
            # в отъезде эпоху линии держит гость: эпоха пробы больше моей — не повод её принимать
            return "adopt" if not self.q2 and int(p.e) > int(self.epoch) else "count"

    def reply_for(self, p: Probe, now: float, info: ProbeInfo | None = None) -> Reply:
        with self._lock:
            a = self.active
            yes = self._yes(now)
            y = sum(1 for n in a.voters if n in yes) if a is not None else 0
            return Reply(self.l, a.g if a is not None else 0, int(self.epoch), self.role(), p.s, y,
                         a.v if a is not None else 0, info or ProbeInfo())

    def set_members(self, active: Ensemble, proposed: Ensemble | None, now: float) -> None:
        with self._lock:
            self._follow(now)
            self.active, self.proposed = active, proposed
            for n in [n for n in self.seen if not self._member(n)]:
                del self.seen[n]
            for n in [n for n in self.marks if not self._member(n)]:
                del self.marks[n]
            # пробы остальных — в счёте: срок лишения сама смена не трогает, а кворум, которого под новыми ансамблями
            # не стало или который появился, — событие этого момента
            self._follow(now)

    def set_epoch(self, e: int) -> None:
        with self._lock:
            if int(e) != int(self.epoch):
                self.epoch = int(e)
                # момента у слова нет: счёт под новой эпохой — с первого входа; кворум под прежней в срок возврата
                # не идёт
                self.until = self.high_since = None

    # ── такт ────────────────────────────────────────────────────────────────
    def tick(self, now: float) -> LeaderStep:
        with self._lock:
            self._follow(now)
            t = self.timing
            if self.until is not None:
                if not self._fenced:
                    return "hold"
                if self._starting or (self.high_since is not None and now >= self.high_since + t.unfence_s):
                    self._fenced, self._starting = False, False
                    return "unfence"
                return "hold"
            if self._fenced or self.unarmed or self.low_since is None:
                return "hold"
            if now >= self.low_since + t.down_s:
                self._fenced, self.fenced_at = True, now
                return "fence"
            return "hold"

    def deadline(self, now: float) -> float | None:
        with self._lock:
            self._follow(now)
            t = self.timing
            marks: list[float] = []
            if self.until is not None:
                if not self._fenced:
                    if self.until < math.inf:
                        marks.append(self.until + t.down_s)       # новых проб не будет — срок лишения
                elif self._starting:
                    marks.append(float(now))
                elif self.high_since is not None and self.high_since + t.unfence_s <= self.until:
                    marks.append(self.high_since + t.unfence_s)
                if now < self.until < math.inf:
                    marks.append(self.until)
            elif not self._fenced and not self.unarmed and self.low_since is not None:
                marks.append(self.low_since + t.down_s)
            return max(float(now), min(marks)) if marks else None

    def fence_now(self, now: float) -> None:
        with self._lock:
            self._follow(now)
            self._fenced, self.fenced_at = True, now
            self.high_since = now if self.until is not None else None

    def unfence_now(self, now: float) -> None:
        with self._lock:
            self._follow(now)
            if not self._fenced:
                return                                # повтор каждым тактом потребителя срок лишения не двигает
            self._fenced, self._starting = False, False
            self.high_since = now if self.until is not None else None
            # кворума могло не быть давно, но лишаться было нечего: срок — от возврата права, не от пропажи кворума
            self.low_since = None if self.until is not None or self.unarmed else now

    def arm(self, armed: bool) -> None:
        with self._lock:
            self.unarmed = not armed

    def away(self, q2: bool) -> None:
        with self._lock:
            if bool(q2) != self.q2:
                self.q2 = bool(q2)
                self.until = self.high_since = None   # счёт без сверки эпохи — другой: заново с первого входа

    # ── чтения ──────────────────────────────────────────────────────────────
    def role(self) -> Role:
        if self.q2:
            return "follow"
        return "fenced" if self._fenced else "lead"

    def fenced(self) -> bool:
        return self._fenced

    def starting(self) -> bool:
        return self._starting

    def start_hopeful(self, now: float) -> bool:
        # «да» вместе с голосующими, от которых с создания машины не пришло ни одной пробы, дают половину: старт без
        # кворума — не потеря кворума, а подъём площадок (голосующие ещё не начали)
        with self._lock:
            yes = self._yes(now)
            unheard_any = False
            for ens in (self.active, self.proposed):
                if ens is None:
                    continue
                unheard = sum(1 for n in ens.voters if n not in self.seen)
                unheard_any = unheard_any or unheard > 0
                if not half_or_more(sum(1 for n in ens.voters if n in yes) + unheard, ens.v):
                    return False
            return unheard_any

    def held(self, now: float) -> bool:
        with self._lock:
            return self._mark_until(now) is not None

    def tally(self, now: float) -> Tally:
        with self._lock:
            a = self.active
            if a is None:
                return Tally(yes=(), no=(), silent=())
            fresh = self._yes(now)
            w = self.timing.yes_window_s
            yes = tuple(n for n in a.voters if n in fresh)
            silent = tuple(n for n in a.voters if n not in self.seen or now > self.seen[n].at + w)
            no = tuple(n for n in a.voters if n not in yes and n not in silent)
            return Tally(yes=yes, no=no, silent=silent)

    def views(self) -> dict[Node, View]:
        with self._lock:
            return {n: s.w for n, s in self.seen.items()}

    def ages(self, now: float) -> dict[Node, float]:
        with self._lock:
            return {n: max(0.0, now - s.at) for n, s in self.seen.items()}

    # ── счёт ────────────────────────────────────────────────────────────────
    def _member(self, n: Node) -> bool:
        return any(ens is not None and n in ens.voters for ens in (self.active, self.proposed))

    def _yes(self, now: float) -> dict[Node, float]:
        """Узел с «да» → момент, до которого оно в окне."""
        w = self.timing.yes_window_s
        return {n: s.at + w for n, s in self.seen.items()
                if s.w == "see" and (self.q2 or s.e == int(self.epoch)) and now <= s.at + w}

    def _mark_until(self, now: float) -> float | None:
        w = self.timing.yes_window_s
        ends = [m.at + w for m in self.marks.values()
                if (self.q2 or m.e == int(self.epoch)) and now <= m.at + w]
        return max(ends) if ends else None

    def _quorum_until(self, now: float) -> float | None:
        """До какого момента кворум держится без новых проб; кворума нет — `None`."""
        if self.active is None:
            return None
        mark = self._mark_until(now)
        yes = self._yes(now)
        by_yes = math.inf
        for ens in (self.active, self.proposed):
            if ens is None:
                continue
            u = _half_until(ens, yes)
            if u is None:
                return mark
            by_yes = min(by_yes, u)
        return by_yes if mark is None else max(by_yes, mark)

    def _follow(self, now: float) -> None:
        """Довести счёт до `now`: кворум, кончившийся истечением, кончился в свой момент, а не сейчас."""
        if self.until is not None and now > self.until:
            self._lost(self.until)
        u = self._quorum_until(now)
        if u is None:
            self._lost(now)
            return
        self.until = u
        self.low_since = None
        self.unarmed = False                          # правило лишения — с первого кворума под эпохой
        if self.high_since is None:
            self.high_since = now

    def _lost(self, at: float) -> None:
        self.until = None
        self.high_since = None
        if self.low_since is None and not self.unarmed:
            self.low_since = at


__all__ = ["LeaderMachine"]
