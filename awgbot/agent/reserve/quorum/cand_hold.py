"""cand_hold.py — общий держатель машины кандидата (`agent/quorum.Candidate`) в памяти процесса, без знания линии:
создание и снятие по готовому «что нужно» (`Need`), свой взгляд, слова и каналы шлюзов, входы и чтения машины. На нём
строятся держатель кандидата линии второй стороны (`cand_machine`) и держатель кандидата своей линии в отъезде
(`qback_machine`): у каждого своё «нужна ли машина» и своё тело такта.

Машина пересоздаётся только при смене линии либо цифр: смена ансамблей, своего взгляда и каналов идёт входами той же
машины — иначе запрет подтверждения от создания задерживал бы каждое решение.

Слова шлюзов помнит держатель, а не машина: последнее слово `qview` слота живёт, пока жив его канал, и переживает
снятие машины. Шлюз повторяет взгляд только по смене, поэтому новой машине (и узлу, вошедшему в ансамбли) помнимое
слово подаётся заново словом без номера круга — иначе машина, созданная при «вижу сама, шлюзы не видят», эпизода не
открыла бы. Живость каналов держатель получает готовым множеством слотов: канал спрашивают вне его замка. Держатель
слушает слова об одном ответчике (`target`): `h` — сервер линии, `r` — его клон у второй стороны.

Замок свой и листовой: под ним нет ни базы, ни сети, ни входов голосующих, ни событий автомату.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import timedelta
from typing import Callable, Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.quorum import api as quorum_api
from awgbot.agent.quorum.model import CandidateStep, Ensemble, Tally, Timing
from awgbot.agent.reserve.quorum.cand_take import slot_of
from awgbot.agent.wire.quorum.nodes import Node, Side, gateway_node
from awgbot.agent.wire.quorum.probe import View
from awgbot.agent.wire.quorum.words import QView, TakeWhy, Target
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.reserve")

Pair = tuple[Ensemble, Ensemble | None]          # действующий ансамбль и предложенный, пока он не вступил в силу


@dataclass(frozen=True)
class Need:
    """Что нужно от машины: линия счёта, свой узел, цифры и ансамбли."""
    side: Side
    me: Node
    timing: Timing
    ens: Pair


def gateways(ens: Pair | None) -> tuple[Node, ...]:
    """Шлюзы обоих ансамблей в порядке составов; серверы не идут."""
    out: list[Node] = []
    for one in ens or ():
        if one is None:
            continue
        for node in one.voters:
            if slot_of(node) and node not in out:
                out.append(node)
    return tuple(out)


def wall_of(clock: Clock, now: float) -> Callable[[float], Moment]:
    """Момент машины (монотонные часы) — часами стены: «сейчас» минус возраст момента."""
    base = clock.now()

    def wall(at: float) -> Moment:
        return clock.moment(base - timedelta(seconds=max(0.0, now - at)))
    return wall


class CandHold:
    def __init__(self, spread: quorum_api.Spread, target: Target, made: str, gone: str) -> None:
        self._lock: Final = threading.RLock()
        self._spread: Final = spread
        self._target: Final[Target] = target
        self._log_made: Final = made             # коды строк журнала — первым аргументом записи
        self._log_gone: Final = gone
        self._cd: quorum_api.Candidate | None = None
        self._side: Side | None = None           # линия счёта от последней сверки — словам шлюзов; пары нет — `None`
        self._made: tuple[Side, object] | None = None    # линия и цифры, при которых машина создана
        self._ens: Pair | None = None
        self._own: View | None = None
        self._words: dict[int, QView] = {}       # последнее слово слота, пока жив его канал
        self._live: frozenset[int] = frozenset()
        self._open: set[Node] = set()            # узлы, чей канал машина считает открытым

    # ── сверка ───────────────────────────────────────────────────────────────
    def apply(self, side: Side | None, need: Need | None, own: View, live: frozenset[int], now: float) -> None:
        """Машина — по готовому «что нужно» (`None` — не нужна): ансамбли, каналы шлюзов (`live` — слоты с живым
        каналом), свой взгляд. `side` — линия, слова о которой держатель слушает и без машины. Входы машине — только
        при перемене."""
        with self._lock:
            self._side = side
            for slot in [s for s in self._words if s not in live]:
                del self._words[slot]                # канал закрылся: слово о нынешнем взгляде шлюза ничего не говорит
            if need is None:
                if self._cd is not None:
                    log.info("%s", self._log_gone)
                self._cd, self._made, self._ens, self._own = None, None, None, None
                self._open.clear()
                self._live = live
                return
            ens = need.ens
            made = (need.side, need.timing.digits())
            cd = self._cd
            if cd is None or self._made != made:
                cd = quorum_api.candidate(need.side, need.me, need.timing, self._spread, now)
                self._cd, self._made, self._ens, self._own = cd, made, None, None
                self._open.clear()
                log.info("%s side=%s", self._log_made, need.side)
            was = gateways(self._ens)
            if ens != self._ens:
                cd.set_members(ens[0], ens[1], now)
                self._ens = ens
            for node in gateways(ens):
                slot = slot_of(node)
                if slot not in live:
                    if node in self._open:
                        self._open.discard(node)
                        cd.channel(node, False, now)
                    continue
                word = self._words.get(slot)
                if word is not None and node not in was:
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
                log.info("%s", self._log_gone)
            self._cd, self._made, self._ens, self._own, self._side = None, None, None, None, None
            self._words.clear()
            self._open.clear()
            self._live = frozenset()

    # ── входы машины ─────────────────────────────────────────────────────────
    def word(self, slot: int, v: QView, now: float) -> bool:
        """Слово `qview` шлюза линии счёта; не о ней, не о своём ответчике, пары нет либо слот не по форме —
        `False`. Слово помнится и без машины, и у узла вне ансамблей."""
        with self._lock:
            side = self._side
            if side is None or v.l != side or v.t != self._target:
                return False
            try:
                node = gateway_node(side, slot)
            except ValueError:
                return False
            self._words[int(slot)] = v
            cd = self._cd
            if cd is not None:
                if node in gateways(self._ens):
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

    def drop(self, now: float) -> None:
        with self._lock:
            if self._cd is not None:
                self._cd.drop(now)

    def to_row(self, stage: str | None, now: float) -> None:
        """Машина — к решению в строке автомата (`stage` — его стадия; решения нет — `None`). Машина ведёт
        подтверждение, а решение в строке подтверждений не ждёт, — решение машины снимается. Машина сочла
        подтверждение состоявшимся, а решения в строке нет либо оно всё ещё ждёт подтверждений (событие её шага
        автомату не прошло, а второй раз она его не выдаст) — тоже: строку и машину сведёт сверка без шага либо
        следующий круг подтверждения."""
        with self._lock:
            cd = self._cd
            if cd is None:
                return
            if (cd.confirming() and stage != "confirm") or (cd.decided() and stage in (None, "confirm")):
                cd.drop(now)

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
        """Слоты, чьё слово помнится: живость их каналов сверка спрашивает и вне состава — шлюз, которого состав
        ещё не назвал, повторит взгляд только по смене, и его слово должно дожить до входа в ансамбли."""
        with self._lock:
            return tuple(self._words)

    def tally(self, now: float) -> Tally | None:
        """Счёт машины по действующему ансамблю; машины нет — `None`."""
        with self._lock:
            return self._cd.tally(now) if self._cd is not None else None


__all__ = ["CandHold", "Need", "Pair", "gateways", "wall_of"]
