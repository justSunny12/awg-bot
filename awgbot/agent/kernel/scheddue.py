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

Возраст чужого момента (`Past`). Рукопожатие ядро помнит часом хоста, и после перевода часов вперёд все они разом
«старые», а после перевода назад — «из будущего». `Past` поправляет такой момент на величину переводов, случившихся
после него: возраст выходит тот, что был бы без перевода, и настоящее молчание видно в прежний срок. Сон хоста — тоже
перевод вперёд: возраст продолжается с того, каким был до сна.
"""
from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Final, Mapping

TURN_S: Final = 10.0                     # оборот потока планировщика — не реже: столько перевод часов живёт незамеченным
CLOCK_STEP_S: Final = 2.0                # расхождение за один оборот больше — перевод, а не подводка
ERAS: Final = 16                         # столько последних эпох помнит `Past`: момент старше — к самой ранней из них
SLACK_S: Final = CLOCK_STEP_S + 1        # моменты — целые секунды, а перевод до `CLOCK_STEP_S` не замечен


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


@dataclass
class _Group:
    """Моменты одного чтения: когда его начали (монотонные) и ключ → (момент как прочитан, эпоха часов)."""

    read: float
    seen: dict[str, tuple[int, float]] = field(default_factory=dict)


class Past:
    """Моменты по часам хоста, записанные не нами (рукопожатия ядра), — в нынешних часах хоста.

    Эпоха — время между двумя переводами; её число — сумма всех переводов до неё. Момент, отнесённый к своей эпохе,
    поправляется на переводы после неё. Эпоха узнаётся один раз, когда момент увидели впервые, и помнится, пока он не
    сменился: часы, переведённые назад, проходят прежние значения заново, и давний момент иначе сошёл бы за свежий.

    Новый момент относится к самой поздней эпохе, в которую он укладывается: не раньше её начала и прошлого чтения, не
    позже «сейчас». Ни в одну не уложился (часы перевели назад до старта процесса, переводов два за одно чтение) —
    поправить не на что, известно лишь, что он не позже этого чтения: им и считается. Живой линк так не назван мёртвым,
    а мёртвый замечен не позже чем через свой обычный срок. Переводов с прошлого чтения не видно — прошлый момент
    берётся как есть, сколь бы давним он ни был.

    Группа — одно чтение (интерфейс): ключей, которых в нём нет, помнить незачем. Зовут из разных потоков."""

    def __init__(self, monotonic: Callable[[], float], wall: Callable[[], float]) -> None:
        self._mono: Final = monotonic
        self._wall: Final = wall
        self._lock: Final = threading.Lock()
        self._watch: Final = ClockWatch(monotonic, wall)
        self._watch.step()
        self._checked = monotonic()                        # прошлая сверка: перевод случился после неё
        self._total = 0.0
        self._eras: Final[deque[tuple[float, float]]] = deque([(self._checked, 0.0)], maxlen=ERAS)
        self._groups: Final[dict[str, _Group]] = {}

    def moved(self) -> float:
        """Сумма переводов с создания, с (вперёд — больше нуля): сменилась — часы перевели."""
        with self._lock:
            return self._look()

    def began(self) -> float:
        """Отметка начала чтения — для `mend`: чтение, начатое раньше уже записанного, памяти не меняет."""
        return self._mono()

    def mend(self, group: str, raws: Mapping[str, int | None], began: float) -> dict[str, int]:
        """Моменты (секунды эпохи) в нынешних часах; ключа без момента в ответе нет."""
        with self._lock:
            total, now, wall = self._look(), self._mono(), self._wall()
            had = self._groups.get(group)
            fresh, out = _Group(began), dict[str, int]()
            for key, raw in raws.items():
                if not raw:
                    continue
                known = had.seen.get(key) if had is not None else None
                era = known[1] if known is not None and known[0] == raw else \
                    self._era(raw, now, wall, had.read if had is not None and had.read <= began else None)
                fresh.seen[key] = (raw, era)
                out[key] = raw + round(total - era)
            if had is None or had.read <= began:
                self._groups[group] = fresh
            return out

    def _look(self) -> float:
        at, step = self._mono(), self._watch.step()
        if step:
            self._total += step
            self._eras.append((self._checked, self._total))
        self._checked = at
        return self._total

    def _era(self, raw: int, now: float, wall: float, read: float | None) -> float:
        """Эпоха момента, увиденного впервые; `read` — прошлое чтение его группы (`None` — не было)."""
        since: float | None = None
        for n, (start, era) in enumerate(reversed(self._eras), 1):
            age = wall - raw - (self._total - era)
            if read is not None and start < read:         # прошлое чтение — уже в этой эпохе, прежние не нужны
                since = None if n == 1 else read           # переводов с него не было: сверять не с чем
            else:
                since = None if read is None and n == len(self._eras) else start
            if age >= -SLACK_S and (since is None or now - age >= since - SLACK_S):
                return era
            if read is not None and start < read:
                break
        return self._total - (int(wall) - raw)


__all__ = ["CLOCK_STEP_S", "ClockWatch", "Dues", "Past", "TURN_S"]
