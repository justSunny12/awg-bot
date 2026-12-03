"""Гонки за замком модуля devices — ожиданием факта, а не сном.

`spy_lock(w)` ставит на место замка модуля наблюдателя: вызов, заставший замок занятым, ставит `waiting` (и
`settled`) и только затем встаёт ждать. `run(fn, also=spy.settled)` ставит `settled` и тогда, когда вызов
вернулся, не встав к замку, — тест, ждущий `settled`, не висит ни при верном теле, ни при теле без замка.
"""
from __future__ import annotations

import threading
from typing import Any, Callable


class LockSpy:
    def __init__(self, real: Any) -> None:
        self._real = real
        self.waiting, self.settled = threading.Event(), threading.Event()

    def __enter__(self) -> LockSpy:
        if not self._real.acquire(False):
            self.waiting.set()
            self.settled.set()
            self._real.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self._real.release()


def spy_lock(w: Any) -> LockSpy:
    core = w.devices._core
    spy = LockSpy(core.lock)
    object.__setattr__(core, "lock", spy)
    return spy


def run(fn: Callable[[], Any], also: threading.Event | None = None) -> tuple[dict[str, Any], threading.Event]:
    out: dict[str, Any] = {}
    done = threading.Event()

    def body() -> None:
        try:
            out["ok"] = fn()
        except BaseException as e:                       # noqa: BLE001 — отказ сверяет тест
            out["err"] = e
        finally:
            done.set()
            if also is not None:
                also.set()
    threading.Thread(target=body, daemon=True).start()
    return out, done


class StateGate:
    """Первое чтение окна переезда ждёт `go` (перевод читает его под замком, до транзакции); остальные идут
    сразу."""

    def __init__(self, w: Any) -> None:
        self.entered, self.go = threading.Event(), threading.Event()
        self._first = True
        self._lock = threading.Lock()
        self._w = w
        w.window.port.reset("state").answer_with("state", self._state)

    def _state(self) -> Any:
        with self._lock:
            first, self._first = self._first, False
        if first:
            self.entered.set()
            assert self.go.wait(10), "придержанное чтение окна не отпущено"
        return self._w.window.state


__all__ = ["LockSpy", "StateGate", "run", "spy_lock"]
