"""Основа мира кворума: виртуальное время, часы участников, датаграммы проб, каналы слов, побудка по срокам.

Настоящих часов и сна нет: всё, что случается, — событие в очереди по истинному времени. Машинам идёт местное время
участника (`местное = ход · истинное + сдвиг`, ход постоянен за прогон), свойства сверяются по истинному. Случайность
— один `random.Random(семя)`: прогон по семени повторяется точно.

Датаграмма идёт не дольше `way` секунд (допущение договора — 3 с: не дошедшая за это время не доходит никогда);
разрыв связи узла с лидером — по направлениям, и застигнутая им в пути датаграмма пропадает. При `way` до полутора
секунд ответ успевает в срок ответа голосующего; при 2,9 с путь туда и обратно длиннее срока — почти половина
ответов опаздывает, и голосующие теряют живого лидера сами собой: худшая сеть в пределах допущения. Канал слов шлюз ↔
кандидат держит порядок слов в каждую сторону; задержка слова произвольная; закрытие канала роняет слова в пути.
"""
from __future__ import annotations

import heapq
import math
import random
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from awgbot.agent.quorum.model import Timing

Word = tuple[Any, ...]


class TwoWriters(AssertionError):
    """Лидер пишет, а кандидат забрал."""


class NoMargin(AssertionError):
    """К моменту решения кандидата лидер не пишет меньше положенного запаса."""


class Timed(Protocol):
    def deadline(self, now: float) -> float | None: ...


@dataclass
class Chan:
    """Канал слов шлюза с кандидатом. Полуоткрытый — стороны (или одна из них) считают его живым, а слова в одну
    или обе стороны не доходят."""
    c_alive: bool = False                  # кандидат считает канал живым
    g_alive: bool = False                  # шлюз считает канал живым: шлёт слова
    up: bool = False                       # слова шлюза доходят
    down: bool = False                     # слова кандидата доходят
    gen: int = 0                           # номер соединения: слова прежнего в пути пропадают
    last: dict[str, float] = field(default_factory=lambda: {"up": 0.0, "down": 0.0})

    @property
    def whole(self) -> bool:
        return self.c_alive and self.g_alive and self.up and self.down


class Net:
    def __init__(self, seed: int, names: tuple[str, ...], tm: Timing, *, drift: float = 0.01, way: float = 1.4,
                 word_lag: float = 0.3, wake_lag: float = 0.0, beat_only: tuple[str, ...] = ()) -> None:
        self.seed = seed
        self.rng = random.Random(seed)
        self.tm = tm
        self.t = 0.0
        self.end = 0.0
        self.way = way
        self.word_lag = word_lag
        self.wake_lag = wake_lag                 # разовый запуск такта у планировщика — целыми секундами, с опозданием
        self.beat_only = beat_only               # кого будит только запасной такт: худший путь
        self.rate = {n: 1.0 + self.rng.uniform(-drift, drift) for n in names}
        self.off = {n: self.rng.uniform(0.0, 5000.0) for n in names}
        self.alive = {n: False for n in names}
        self.gen = {n: 0 for n in names}
        self.cut: set[tuple[str, str]] = set()   # (узел, "out" — пробы к лидеру / "in" — ответы узлу)
        self.loss = 0.0
        self.sock: dict[str, int] = {}           # сколько ближайших проб узла не уйдут из своего сокета
        self.ch: dict[str, Chan] = {}
        self.lag: dict[tuple[str, str], float] = {}
        self.drop: Callable[[str, str, Word], bool] | None = None
        self._hold: dict[tuple[str, str], Callable[[Word], bool]] = {}
        self._held: dict[tuple[str, str], list[tuple[int, Word]]] = {}
        self.log: list[tuple[float, str, str, Any]] = []
        self.plan_log: list[tuple[float, str, tuple[Any, ...]]] = []
        self.stuck: dict[str, int] = {}
        self._q: list[tuple[float, int, Callable[..., None], tuple[Any, ...]]] = []
        self._seq = 0
        self._tok: dict[str, int] = {}
        self._due: dict[str, float] = {}

    # ── время и очередь ─────────────────────────────────────────────────────
    def loc(self, p: str) -> float:
        return self.rate[p] * self.t + self.off[p]

    def true(self, p: str, local: float) -> float:
        """Истинный момент, когда местные часы участника покажут не меньше `local`."""
        t = (local - self.off[p]) / self.rate[p]
        while self.rate[p] * t + self.off[p] < local:
            t = math.nextafter(t, math.inf)
        return t

    def at(self, t: float, fn: Callable[..., None], *a: Any) -> None:
        heapq.heappush(self._q, (max(t, self.t), self._seq, fn, a))
        self._seq += 1

    def plan(self, t: float, name: str, *a: Any) -> None:
        """Событие расписания: метод мира по имени — в очередь и в перечень расписания для отчёта."""
        self.plan_log.append((t, name, a))
        self.at(t, self._do, name, a)

    def _do(self, name: str, a: tuple[Any, ...]) -> None:
        self.note("*", name, a)
        getattr(self, name)(*a)

    def run(self, until: float) -> None:
        while self._q and self._q[0][0] <= until:
            t, _, fn, a = heapq.heappop(self._q)
            self.t = t
            fn(*a)
            self.check()
        self.t = max(self.t, until)

    def go(self, until: float) -> None:
        """До `until`; решение кандидата продлевает прогон (свойство «вперёд» смотрит и после него)."""
        self.end = max(self.end, until)
        while self.t < self.end:
            self.run(self.end)

    def note(self, who: str, what: str, detail: Any = None) -> None:
        self.log.append((self.t, who, what, detail))

    def report(self, head: str, span: float = 60.0) -> str:
        plan = "\n".join(f"  {t:8.2f} {name} {a}" for t, name, a in sorted(self.plan_log, key=lambda x: x[0]))
        tail = "\n".join(f"  {t:8.2f} {who:3} {what} {'' if d is None else d}"
                         for t, who, what, d in self.log if t >= self.t - span)
        return f"{head}: семя {self.seed}, t = {self.t:.2f}\nрасписание:\n{plan}\nтрасса последних {span:.0f} с:\n{tail}"

    # ── побудка по сроку и запасной такт ────────────────────────────────────
    def arm(self, key: str, p: str, m: Timed | None, *, ticked: bool = False) -> None:
        """Завести побудку машины к её `deadline`. `ticked` — зов сразу после `tick`: срок, оставшийся не позже
        «сейчас», — не повод крутиться на месте (счётчик `stuck`, следующая побудка — через секунду)."""
        if m is None or not self.alive[p] or key in self.beat_only:
            return
        now = self.loc(p)
        d = m.deadline(now)
        if d is None:
            self.disarm(key)
            return
        if self._due.get(key) == d:
            return
        if d > now:
            when = self.true(p, d)
        elif ticked:
            self.stuck[key] = self.stuck.get(key, 0) + 1
            when = self.t + 1.0
        else:
            when = self.t
        if self.wake_lag:
            when += self.rng.uniform(0.0, self.wake_lag)
        tok = self._tok[key] = self._tok.get(key, 0) + 1
        self._due[key] = d
        self.at(when, self._wake, key, tok)

    def disarm(self, key: str) -> None:
        self._tok[key] = self._tok.get(key, 0) + 1
        self._due.pop(key, None)

    def _wake(self, key: str, tok: int) -> None:
        if self._tok.get(key) != tok:
            return
        self._due.pop(key, None)
        self.wake(key)

    def beat(self, p: str, gen: int) -> None:
        if gen != self.gen[p] or not self.alive[p]:
            return
        self.tick_all(p)
        self.at(self.t + self.tm.tick_s / self.rate[p], self.beat, p, gen)

    def boot(self, p: str) -> None:
        """Участник поднят: новое поколение процесса (ответы и такты прежнего — мимо), запасной такт со своей фазой."""
        self.alive[p] = True
        self.gen[p] += 1
        self.at(self.t + self.rng.uniform(0.0, self.tm.tick_s), self.beat, p, self.gen[p])

    # ── датаграммы ──────────────────────────────────────────────────────────
    def dgram(self, node: str, d: str, fn: Callable[..., None], *a: Any) -> None:
        if (node, d) in self.cut or self.rng.random() < self.loss:
            return
        self.at(self.t + self.rng.uniform(0.0, self.way), self._land, node, d, fn, a)

    def _land(self, node: str, d: str, fn: Callable[..., None], a: tuple[Any, ...]) -> None:
        if (node, d) not in self.cut:
            fn(*a)

    # ── слова ───────────────────────────────────────────────────────────────
    def word(self, node: str, d: str, w: Word) -> None:
        """Слово по каналу шлюза `node`: `up` — кандидату, `down` — шлюзу."""
        ch = self.ch[node]
        self.note(node if d == "up" else "b", f"{d}:{node}", w)
        if not (ch.up if d == "up" else ch.down) or (self.drop is not None and self.drop(node, d, w)):
            return
        hold = self._hold.get((node, d))
        if hold is not None and hold(w):
            self._held.setdefault((node, d), []).append((ch.gen, w))
            return
        self._post(node, d, ch.gen, w)

    def _post(self, node: str, d: str, gen: int, w: Word) -> None:
        ch = self.ch[node]
        when = max(self.t + self.rng.uniform(0.0, self.lag.get((node, d), self.word_lag)), ch.last[d])
        ch.last[d] = when
        self.at(when, self._word_in, node, d, gen, w)

    def _word_in(self, node: str, d: str, gen: int, w: Word) -> None:
        if gen == self.ch[node].gen:
            self.deliver(node, d, w)

    def hold(self, node: str, d: str, which: Callable[[Word], bool] = lambda w: True) -> None:
        """Слова канала (все или отобранные) застревают в пути до `release`: задержка слова произвольная."""
        self._hold[(node, d)] = which

    def release(self, node: str, d: str) -> None:
        self._hold.pop((node, d), None)
        for gen, w in self._held.pop((node, d), []):
            self._post(node, d, gen, w)

    def unhold(self, node: str) -> None:
        for d in ("up", "down"):
            self._hold.pop((node, d), None)
            self._held.pop((node, d), None)

    # ── что даёт мир ────────────────────────────────────────────────────────
    def wake(self, key: str) -> None:
        raise NotImplementedError

    def tick_all(self, p: str) -> None:
        raise NotImplementedError

    def deliver(self, node: str, d: str, w: Word) -> None:
        raise NotImplementedError

    def check(self) -> None:
        raise NotImplementedError
