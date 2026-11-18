"""steps.py — шаги одной операции зондов: запуск программ, вывод, исход и общий срок.

Операция зондов — последовательность программ, у каждой из которых своя судьба:
отказ одной — повод остановиться, другой — нет, а вывод одних идёт в текст исхода, других —
отбрасывается (вопрос «стоит ли интерфейс» ничего не печатает). Здесь это названо у каждого
шага: `out`/`err` — оставить ли его вывод, код программы — у вызывающего. Исход операции —
`Ran`: дошла до конца — `ok` с вариантом, остановилась отказом — `refused` с кодом шага
(`die`), срок вышел — `timeout`; текст — сначала весь вывод, потом все ошибки.

Срок — один на операцию (класс операции в договоре), не на программу: каждая следующая
получает остаток. Срок операции идёт в масштабе сроков процесса, как и сроки программ у
хоста. Не уложилась — операция обрывается там, где была.

Программы на хосте нет — код 127 и строка «не найдено», как у оболочки: операция идёт
дальше и решает по коду.
"""
from __future__ import annotations

from typing import Callable, Final, NoReturn, Sequence, TypeVar

from awgbot.core.model import Ran, Why
from awgbot.core.os import scriptout
from awgbot.core.os.host import Done, Host
from awgbot.proto.errors import ApiError

H = TypeVar("H")

# коды программ — как их видит оболочка: снятая сигналом — 128 + номер сигнала
_CODES: Final = frozenset(range(-128, 256))


class Died(Exception):
    """Операция остановилась отказом шага (код — у шагов)."""


class Late(Exception):
    """Срок операции вышел."""


class Steps:
    """Шаги одной операции над хостом: `ns` — пространство зондов (для `nsx`); `budget` —
    срок операции в секундах договора, `scale` — множитель сроков процесса."""

    def __init__(self, host: Host, ns: str, budget: float, clock: Callable[[], float], scale: float = 1.0) -> None:
        self._host: Final = host
        self.ns: Final = ns
        self._budget: Final = budget
        self._scale: Final = scale
        self._clock: Final = clock
        self._t0: Final = clock()
        self._out: list[str] = []
        self._err: list[str] = []
        self.why: Why = "unknown"

    def run(self, argv: Sequence[str], *, stdin: bytes | None = None, out: bool = True, err: bool = True) -> Done:
        """Программа с остатком срока; её код — в ответе, вывод — в текст исхода, если назван."""
        left = self._budget - (self._clock() - self._t0) / self._scale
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

    def die(self, why: Why, words: str) -> NoReturn:
        """Отказ шага с кодом причины — та же форма строки, что у скриптов поставки."""
        self.why = why
        self._err.append(f"ОШИБКА[{why}]: {words}\n")
        raise Died()

    def text(self) -> str:
        return "".join(self._out) + "".join(self._err)


def perform(steps: Steps, body: Callable[[Steps], H]) -> Ran[H]:
    """Тело операции над шагами исходом: вариант удачи — что вернуло тело. Файл службы хоста
    не записался или не убрался — отказ шага `write`."""
    try:
        how = body(steps)
    except Died:
        return scriptout.refused(steps.why, text=steps.text())
    except Late:
        return scriptout.timed_out(steps.text())
    except OSError:
        return scriptout.refused("write", text=steps.text())
    return scriptout.ok(how, text=steps.text())
