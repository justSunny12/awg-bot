"""_leader.py — правило лидера: счёт «да», лишение кворума, возврат к лидерству.

Каждый такт: Y — голосующие, чья последняя проба пришла со взглядом `see`, моей эпохой, действующим поколением (или
прежним в окне) и не старше окна W. Y ≥ v/2 — лидер держится; Y < v/2 с момента s дольше T_down — лишение кворума
(`fence`); «да» кандидата в счёте — кандидат сам видит лидера: лидер держится T_down_rf. Возврат (`unfence`): Y ≥ v/2
дольше U (взгляд `held` не считается). На старте лидер без права записи: первое большинство «да» снимает ограждение без
окна U. Проба с эпохой больше моей — `adopt`: эпоху держит другая сторона, решает вызывающий.
Эпоха у лидера по решению о переезде, а большинства «да» под ней ещё не было (не вооружён): право записи есть, счёт
«нет» не идёт — правило вступает в силу с первого большинства «да»; голосующие о госте — основа и её шлюзы, и при
открытии по аварийному коду они молчат по определению. В отъезде ответчик на своём сервере считает «да» для возврата
«сразу»: роль в ответе `follow`, эпоха пробы не сверяется, ограждения нет.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from awgbot.agent.quorum.model import LeaderStep, ProbeVerdict, Tally, Timing, half_or_more
from awgbot.agent.wire.quorum.nodes import Node, Side
from awgbot.agent.wire.quorum.probe import Probe, ProbeInfo, Reply, Role, View


@dataclass
class _Seen:
    w: View
    e: int
    g: int
    at: float


class GenWindow:
    """Действующее поколение состава и окно прежнего: после смены `grace_s` голос с прежним `g` ещё в счёте."""

    def __init__(self) -> None:
        self.g = 0
        self.prev_g = 0
        self.until = 0.0

    def bump(self, g: int, now: float, grace_s: float) -> None:
        g = int(g)
        if g == self.g:
            return
        self.prev_g, self.g, self.until = self.g, g, now + float(grace_s)

    def accepts(self, g: int, now: float) -> bool:
        g = int(g)
        if g == self.g:
            return True
        return g == self.prev_g and self.prev_g > 0 and now < self.until


class LeaderMachine:
    def __init__(self, l: Side, v: int, epoch: int, candidate: Node, timing: Timing) -> None:
        self.l, self.v, self.epoch, self.candidate, self.timing = l, int(v), int(epoch), candidate, timing
        self.gen = GenWindow()
        self.voters: tuple[Node, ...] = ()
        self.seen: dict[Node, _Seen] = {}             # узел → последняя проба (любая)
        self._fenced = True                           # на старте — без права записи
        self._starting = True                         # первое большинство снимает ограждение без U
        self.low_since: float | None = None
        self.high_since: float | None = None
        self.fenced_at = 0.0
        self.q2 = False                               # отъезд: счёт «да» для возврата «сразу», роль follow
        self.unarmed = False                          # эпоха по решению, большинства «да» под ней не было — не ограждает

    # ── вход ────────────────────────────────────────────────────────────────
    def probe_in(self, p: Probe, now: float) -> ProbeVerdict:
        if p.l != self.l or p.n not in self.voters:
            return "ignore"
        self.seen[p.n] = _Seen(p.w, int(p.e), int(p.g), now)
        # в отъезде эпоху линии держит гость: эпоха пробы больше моей — не повод её принимать
        return "adopt" if not self.q2 and int(p.e) > int(self.epoch) else "count"

    def reply_for(self, p: Probe, now: float, info: ProbeInfo | None = None) -> Reply:
        return Reply(self.l, self.gen.g, int(self.epoch), self.role(), p.s, len(self._yes(now)), self.v,
                     info or ProbeInfo())

    def set_members(self, voters: Iterable[Node], v: int, g: int, now: float) -> None:
        self.voters = tuple(voters)
        self.v = int(v)
        self.gen.bump(int(g), now, self.timing.grace_s)
        for n in list(self.seen):
            if n not in self.voters:
                del self.seen[n]

    def set_epoch(self, e: int) -> None:
        self.epoch = int(e)

    # ── такт ────────────────────────────────────────────────────────────────
    def tick(self, now: float) -> LeaderStep:
        yes = self._yes(now)
        if half_or_more(len(yes), self.v):
            self.low_since = None
            self.unarmed = False
            if not self._fenced:
                return "hold"
            if self.high_since is None:
                self.high_since = now
            if self._starting or now - self.high_since >= self.timing.unfence_s:
                self._fenced, self._starting, self.high_since = False, False, None
                return "unfence"
            return "hold"
        self.high_since = None
        if self._fenced or self.unarmed:
            return "hold"
        if self.low_since is None:
            self.low_since = now
        limit = self.timing.down_rf_s if self.candidate in yes else self.timing.down_s
        if now - self.low_since >= limit:
            self._fenced, self.fenced_at = True, now
            return "fence"
        return "hold"

    def fence_now(self, now: float) -> None:
        self._fenced, self.fenced_at, self.high_since = True, now, None

    def arm(self, armed: bool) -> None:
        self.unarmed = not armed

    def away(self, q2: bool) -> None:
        self.q2 = bool(q2)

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
        # «да» вместе с голосующими, от которых с создания машины не пришло ни одной пробы, дают большинство: старт без
        # большинства — не потеря кворума, а подъём площадок (голосующие ещё не начали)
        unheard = sum(1 for n in self.voters if n not in self.seen)
        return unheard > 0 and half_or_more(len(self._yes(now)) + unheard, self.v)

    def tally(self, now: float) -> Tally:
        yes = self._yes(now)
        silent = tuple(n for n in self.voters
                       if n not in self.seen or now - self.seen[n].at > self.timing.yes_window_s)
        no = tuple(n for n in self.voters if n not in yes and n not in silent)
        return Tally(yes=yes, no=no, silent=silent)

    def views(self) -> dict[Node, View]:
        return {n: s.w for n, s in list(self.seen.items())}

    def _yes(self, now: float) -> tuple[Node, ...]:
        out = []
        for n, s in list(self.seen.items()):            # ответчик правит словарь в другом потоке
            if s.w == "see" and (self.q2 or s.e == int(self.epoch)) and self.gen.accepts(s.g, now) \
                    and now - s.at <= self.timing.yes_window_s:
                out.append(n)
        return tuple(out)


__all__ = ["GenWindow", "LeaderMachine"]
