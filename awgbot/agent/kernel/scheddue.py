"""scheddue.py — сроки запусков вне расписания (`schedrun.Scheduler`) и перевод часов хоста.

Три ячейки на такт. Повод (коммит нижнего, правка настройки, `wake`, повтор после сбоя) и момент, который вернул
ход, копятся меньшим сроком, и один ход гасит оба; отложенный запуск (`after`, старт) заменяется и снимается. В одной
ячейке `after` и `cancel` затирали бы ждущий повод — такт не узнал бы о записи нижнего.

Сроки — по монотонным часам, и перевод часов хоста их не касается, кроме двух мест:
- момент хода отсчитан от «сейчас» прежних часов: часы перевели вперёд — такт опоздал бы на столько же (хост без
  батарейных часов загружается с отставшими и ставит их по сети уже при работающем агенте). Момент помнит и час
  хоста, срок считается от него заново (`Dues.moved`);
- исполнитель расписания (APScheduler) держит следующий запуск часом хоста: часы перевели назад — все периодические
  такты стоят, пока часы не догонят прежний час. Поправляет `engine.Engine.clock_moved`.

Перевод узнаёт поток планировщика сверкой двух часов (`ClockWatch`) на каждом своём обороте, не реже раза в `TURN_S`.
Плавная подводка часов (доли миллисекунды в секунду) переводом не считается. Сон хоста монотонные часы не считают — он
виден как перевод вперёд, и поправка та же.

Замка в `Dues` нет: зовут под замком планировщика.
"""
from __future__ import annotations

from typing import Callable, Final

TURN_S: Final = 10.0                     # оборот потока планировщика — не реже: столько перевод часов живёт незамеченным
CLOCK_STEP_S: Final = 2.0                # расхождение за один оборот больше — перевод, а не подводка


class Dues:
    """`monotonic` — часы сроков; `wall` — часы хоста, секунды."""

    def __init__(self, monotonic: Callable[[], float], wall: Callable[[], float]) -> None:
        self._mono: Final = monotonic
        self._wall: Final = wall
        self._reasons: Final[dict[str, float]] = {}
        self._moments: Final[dict[str, tuple[float, float]]] = {}      # срок и час хоста, которому он отвечает
        self._later: Final[dict[str, float]] = {}

    def reason(self, name: str, seconds: float) -> None:
        due = self._mono() + seconds
        self._reasons[name] = min(due, self._reasons.get(name, due))

    def moment(self, name: str, seconds: float) -> None:
        got = (self._mono() + seconds, self._wall() + seconds)
        self._moments[name] = min(got, self._moments.get(name, got))

    def later(self, name: str, seconds: float) -> None:
        self._later[name] = self._mono() + seconds

    def cancel(self, name: str) -> None:
        self._later.pop(name, None)

    def moved(self) -> None:
        """Часы хоста перевели: сроки моментов — от нынешнего часа, но не позже прежних. Моментом такт называет и паузу
        («ещё раз через пять секунд»): часы назад растянули бы её на весь перевод. Пришедший раньше своего часа такт
        видит «рано» и называет момент снова."""
        shift = self._mono() - self._wall()
        for name, (due, at) in self._moments.items():
            self._moments[name] = (min(due, at + shift), at)

    def ready(self) -> list[str]:
        """Кому пора — по порядку, без повторов; их сроки сняты."""
        now, out = self._mono(), dict[str, None]()
        for name in [n for n, at in self._reasons.items() if at <= now] \
                + [n for n, (at, _) in self._moments.items() if at <= now]:
            self._reasons.pop(name, None)
            self._moments.pop(name, None)
            out[name] = None
        for name in [n for n, at in self._later.items() if at <= now]:
            del self._later[name]
            out[name] = None
        return list(out)

    def left(self) -> dict[str, float]:
        """Такт → секунд до ближайшего срока (0 — уже пора)."""
        now, at = self._mono(), dict(self._later)
        for name, due in (*self._reasons.items(), *((n, d) for n, (d, _) in self._moments.items())):
            at[name] = min(due, at.get(name, due))
        return {name: max(0.0, due - now) for name, due in at.items()}


class ClockWatch:
    """Сверка часов хоста (`wall`, секунды) с монотонными. Зовёт один поток."""

    def __init__(self, monotonic: Callable[[], float], wall: Callable[[], float]) -> None:
        self._mono: Final = monotonic
        self._wall: Final = wall
        self._base: float | None = None

    def step(self) -> float:
        """На сколько секунд часы перевели с прошлой сверки: больше нуля — вперёд, меньше — назад, 0 — не переводили."""
        now = self._wall() - self._mono()
        base, self._base = self._base, now
        return 0.0 if base is None or abs(now - base) < CLOCK_STEP_S else now - base


__all__ = ["CLOCK_STEP_S", "ClockWatch", "Dues", "TURN_S"]
