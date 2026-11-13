"""steps.py — шаги одной операции зондов: запуск программ, вывод, итог и общий срок.

Операция зондов — последовательность программ, у каждой из которых своя судьба:
отказ одной — повод остановиться, другой — нет, а вывод одних идёт в итог, других —
отбрасывается (вопрос «стоит ли интерфейс» ничего не печатает в итог). Здесь это
названо у каждого шага: `out`/`err` — оставить ли его вывод, код программы — у
вызывающего. Итог операции — код (0 или 1), строки вывода и строки ошибок отдельно:
вызывающий склеивает их так, как склеивал вывод прежнего скрипта (сначала весь вывод,
потом все ошибки).

Срок — один на операцию (класс операции в договоре), не на программу: каждая следующая
получает остаток. Не уложилась — `Late`, операция обрывается там, где была (как
прежде скрипт, снятый по сроку вместе с потомками).

Программы на хосте нет — код 127 и строка «не найдено», как у оболочки: операция идёт
дальше и решает по коду, как решала бы по коду оболочки.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Final, NoReturn, Sequence

from awgbot.core.os.host import Done, Host
from awgbot.proto.errors import ApiError

# коды программ — как их видит оболочка: снятая сигналом — 128 + номер сигнала
_CODES: Final = frozenset(range(-128, 256))


class Died(Exception):
    """Операция остановилась отказом (строка «ОШИБКА: …» уже в ошибках)."""


class Late(Exception):
    """Срок операции вышел."""


@dataclass(frozen=True)
class Result:
    """Итог операции: код, вывод и ошибки — каждое целиком, в порядке появления."""
    code: int
    out: str
    err: str


class Steps:
    """Шаги одной операции над хостом: `ns` — пространство зондов (для `nsx`)."""

    def __init__(self, host: Host, ns: str, budget: float, clock: Callable[[], float]) -> None:
        self._host: Final = host
        self.ns: Final = ns
        self._budget: Final = budget
        self._clock: Final = clock
        self._t0: Final = clock()
        self._out: list[str] = []
        self._err: list[str] = []

    def run(self, argv: Sequence[str], *, stdin: bytes | None = None, out: bool = True, err: bool = True) -> Done:
        """Программа с остатком срока; её код — в ответе, вывод — в итог, если назван."""
        left = self._budget - (self._clock() - self._t0)
        if left <= 0:
            raise Late()
        try:
            done = self._host.run(list(argv), timeout=left, stdin=stdin, ok=_CODES)
        except ApiError as e:
            if e.name == "failed" and e.data.get("why") == "timeout":
                raise Late() from None
            if e.name != "unavailable":
                raise
            done = Done(127, "", f"{argv[0]}: not found\n")
        if done.code < 0:
            done = Done(128 - done.code, done.out, done.err)
        if out:
            self._out.append(done.out)
        if err:
            self._err.append(done.err)
        return done

    def nsx(self, *argv: str, stdin: bytes | None = None, out: bool = True, err: bool = True) -> Done:
        """Программа в пространстве зондов (`ip netns exec`)."""
        return self.run(["ip", "netns", "exec", self.ns, *argv], stdin=stdin, out=out, err=err)

    def say(self, line: str) -> None:
        self._out.append(line + "\n")

    def die(self, why: str) -> NoReturn:
        self._err.append(f"ОШИБКА: {why}\n")
        raise Died()

    def result(self, code: int) -> Result:
        return Result(code, "".join(self._out), "".join(self._err))


def perform(steps: Steps, body: Callable[[Steps], None]) -> Result:
    """Тело операции над шагами: дошло до конца — код 0, остановилось отказом — 1;
    `Late` уходит вызывающему."""
    try:
        body(steps)
    except Died:
        return steps.result(1)
    return steps.result(0)
