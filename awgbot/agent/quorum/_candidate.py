"""_candidate.py — правило кандидата: счёт «нет», опрос, решение, ничья.

«Нет» за лидера — свой взгляд `uns` и `qview{uns}` шлюзов линии по живому каналу. Сначала смотрим сами: свой `uns` и
хотя бы один `uns` шлюза — опрос `qask` всех, кто ещё не сказал «нет» (повтор через `ask_repeat_s` ± 40 %; при
большинстве опрос лишний, но быстрый — счёт для карточки и ничьей); «нет» больше половины v — отсчёт T_up. Свой взгляд
`see` при «нет» шлюзов > v/2 — кандидат сам видит лидера: ждём T_up_rf; свой взгляд стал `uns` в tb — забираем не раньше
min(начало + T_up_rf, tb + T_up). Любое «вижу» или молчание, роняющее «нет» до ≤ v/2, — отсчёт сначала и `Rel`
(вызывающий шлёт `qrel` голосующим). Решение `Take` — когда «нет» > v/2 держится срок; предусловия открытия
проверяет вызывающий (`blocked`). Ничья: v чётно, «да» = «нет» = v/2 без молчащих дольше T_tie — эпизод `Tie`; ничьей
нет не меньше `tie_clear_s` — отбой `Tie(over=True)`.

Обязательство «нет» сказавшего «нет» и снова приславшего «вижу» держится зря, когда кандидат ничего не решает: нет
отсчёта и решения — `seen_again` называет такие узлы, вызывающий шлёт им `qrel` по одному на обязательство.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Final, Iterable

from awgbot.agent.quorum.model import Ask, CandidateStep, Rel, Tally, Take, Tie, Timing, majority
from awgbot.agent.wire.quorum.nodes import Node, Side
from awgbot.agent.wire.quorum.probe import ProbeInfo, View


@dataclass
class _Vote:
    w: View = "new"
    since: str = ""            # с какого момента взгляд (ISO, со слов голосующего)
    e: int = 0
    at: float = 0.0            # когда пришёл (монотонные секунды)
    alive: bool = True         # канал голосующего жив
    said_no: bool = False      # сказал «нет» под этой эпохой — держит обязательство до qrel/qtake
    info: ProbeInfo = field(default_factory=ProbeInfo)


_SPREAD: Final = 0.4                               # ± 40 %: повтор опроса не по расписанию (маячок)


class CandidateMachine:
    def __init__(self, l: Side, v: int, me: Node, timing: Timing, spread: Callable[[float, float], float]) -> None:
        self.l, self.v, self.me, self.timing = l, int(v), me, timing
        self.spread = spread                          # источник случайности — у вызывающего
        self.voters: tuple[Node, ...] = ()            # все голосующие, кроме меня, — шлюзы линии
        self.own: View = "new"
        self.votes: dict[Node, _Vote] = {}
        self.no_since: float | None = None            # большинство «нет» держится с
        self.rf_since: float | None = None            # шлюзы не видят, я вижу — с
        self.asked_at: float | None = None
        self.ask_next = 0.0
        self.asked: set[Node] = set()
        self.tie_since: float | None = None
        self.tie_told = False
        self.tie_gone_since: float | None = None
        self._decided = False                         # «забираю» отдано — до сброса ничего

    # ── вход ────────────────────────────────────────────────────────────────
    def set_members(self, voters: Iterable[Node], v: int) -> None:
        # состав сменился: голоса снятых уходят, «решено» снимается (порог другой — решение заново по тому же счёту)
        new_voters = tuple(n for n in voters if n != self.me)
        if new_voters != self.voters or int(v) != self.v:
            self._decided = False
        self.voters = new_voters
        self.v = int(v)
        for n in list(self.votes):
            if n not in self.voters:
                del self.votes[n]

    def set_own(self, w: View, now: float) -> None:
        self.own = w

    def view_in(self, node: Node, w: View, now: float, *, since: str = "", e: int = 0,
                info: ProbeInfo | None = None) -> None:
        if node not in self.voters:
            return
        vt = self.votes.get(node) or _Vote()
        vt.w, vt.since, vt.e, vt.at, vt.alive = w, since, int(e), now, True
        if w == "uns":
            vt.said_no = True
        if info is not None:
            vt.info = info
        self.votes[node] = vt

    def channel(self, node: Node, alive: bool) -> None:
        vt = self.votes.get(node)
        if vt is not None:
            vt.alive = bool(alive)
        elif node in self.voters:
            self.votes[node] = _Vote(alive=bool(alive))

    # ── такт ────────────────────────────────────────────────────────────────
    def tick(self, now: float) -> tuple[CandidateStep, ...]:
        out: list[CandidateStep] = []
        no = self._no()
        if majority(len(no), self.v):
            if self.own == "uns":
                if self.no_since is None:
                    self.no_since = now
            elif self.rf_since is None:
                self.rf_since = now                   # шлюзы не видят, я вижу
            if self.own != "uns" and self.no_since is not None:
                self.no_since = None                  # свой взгляд вернулся — короткий отсчёт снят
            dl = self.take_deadline()
            if dl is not None and now >= dl and not self._decided:
                self._decided = True
                out.append(Take())
        elif self.no_since is not None or self.rf_since is not None:
            self.no_since = self.rf_since = None
            self._decided = False
            out.append(Rel())                         # и без опроса: обязательства «нет», окно кода, исполнение
            self.asked_at = None
            self.asked.clear()
        if self.own == "uns" and self._gateway_no() >= 1 and not self._decided:
            pending = tuple(n for n in self.voters if n not in no)
            if pending and (self.asked_at is None or now >= self.ask_next):
                self.asked_at = now
                self.ask_next = now + float(self.timing.ask_repeat_s) * self.spread(1.0 - _SPREAD, 1.0 + _SPREAD)
                self.asked.update(pending)
                out.append(Ask(nodes=pending))
        if self.is_tie():
            self.tie_gone_since = None
            if self.tie_since is None:
                self.tie_since = now
            if not self.tie_told and now - self.tie_since >= self.timing.tie_s:
                self.tie_told = True
                out.append(Tie())
        elif self.tie_told:
            if self.tie_gone_since is None:
                self.tie_gone_since = now
            if now - self.tie_gone_since >= self.timing.tie_clear_s:
                self.tie_told, self.tie_since, self.tie_gone_since = False, None, None
                out.append(Tie(over=True))
        else:
            self.tie_since = None
        return tuple(out)

    def blocked(self) -> tuple[CandidateStep, ...]:
        self._decided = False
        self.no_since = self.rf_since = None
        if self.asked_at is not None:
            self.asked_at = None
            self.asked.clear()
        return (Rel(),)

    def reset(self) -> None:
        self.no_since = self.rf_since = self.asked_at = None
        self.asked.clear()
        self._decided = False

    # ── обязательства и чтения ──────────────────────────────────────────────
    def pledged(self) -> tuple[Node, ...]:
        """Кто держит обязательство «нет» (сказал «нет» и ещё не получил qrel/qtake) при живом канале."""
        return tuple(n for n, vt in self.votes.items() if vt.said_no and vt.alive)

    def unpledge(self, nodes: Iterable[Node]) -> None:
        for n in nodes:
            vt = self.votes.get(n)
            if vt is not None:
                vt.said_no = False

    def seen_again(self) -> tuple[Node, ...]:
        # пусто, пока идёт отсчёт или решение: тогда обязательство снимает `Rel` такта или исход; снятие (`unpledge`)
        # — за вызывающим, вместе с `qrel`: одно слово на обязательство
        if not self.idle():
            return ()
        return tuple(n for n, vt in self.votes.items() if vt.said_no and vt.alive and vt.w == "see")

    def idle(self) -> bool:
        return self.no_since is None and self.rf_since is None and not self._decided

    def decided(self) -> bool:
        return self._decided

    def take_deadline(self) -> float | None:
        if self.own == "uns" and self.no_since is not None:
            d = self.no_since + self.timing.up_s
            if self.rf_since is not None:
                d = min(d, self.rf_since + self.timing.rf_block_s)
            return d
        if self.own != "uns" and self.rf_since is not None:
            return self.rf_since + self.timing.rf_block_s
        return None

    def is_tie(self) -> bool:
        no, see = len(self._no()), len(self._see())
        return self.v % 2 == 0 and no == see == self.v // 2

    def tally(self) -> Tally:
        no, see = self._no(), self._see()
        known = set(no) | set(see)
        return Tally(yes=see, no=no, silent=tuple(n for n in (self.me,) + self.voters if n not in known))

    def infos(self) -> dict[Node, ProbeInfo]:
        return {n: vt.info for n, vt in self.votes.items()}

    def _no(self) -> tuple[Node, ...]:
        out = [self.me] if self.own == "uns" else []
        out += [n for n, vt in self.votes.items() if vt.w == "uns" and vt.alive]
        return tuple(out)

    def _see(self) -> tuple[Node, ...]:
        out = [self.me] if self.own in ("see", "held") else []
        out += [n for n, vt in self.votes.items() if vt.w in ("see", "held") and vt.alive]
        return tuple(out)

    def _gateway_no(self) -> int:
        return len([n for n in self._no() if n != self.me])


__all__ = ["CandidateMachine"]
