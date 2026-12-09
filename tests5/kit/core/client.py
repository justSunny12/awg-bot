"""Вызов операции службы хоста через её диспетчер от имени клиента заданного класса.

Вызов идёт тем же путём, что по сокету, только в процессе (`proto.transport.inproc.InProc`):
кадр провода, привет, класс клиента в сессии, права по реестру, разбор аргументов по
сигнатуре, исполнитель, кодирование ответа. Аргументы — значения Python, ответ — значение
Python по типу договора (разобран кодеком и сверен с инвариантами: `outcome.check_answer`).
Отказ — `RemoteError` (подкласс `ApiError`: `name`, `data`); отказ с кодом службы хоста, которого договор
операции не называет (`outcome.unnamed`), — провал теста.

    agent = CoreCaller(dispatcher, "agent")
    ports = agent.call("host.sshd_listening")
    err = CoreCaller(dispatcher, "cli").refused("host.boot")

Вызов, не вернувшийся за потолок своего класса времени с запасом, — провал теста
«служба хоста зависла», а не зависший прогон.
"""
from __future__ import annotations

import threading
from typing import Any, Final

from awgbot.proto import codec
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import time_ms
from awgbot.proto.transport.inproc import InProc

from tests5.kit.core import contract, outcome

MARGIN_S: Final = 15.0          # запас над потолком класса времени, прежде чем объявить вызов зависшим


class Hung(AssertionError):
    """Вызов не вернулся за потолок класса времени с запасом."""


class CoreCaller:
    """Клиент класса `cls` над диспетчером службы хоста."""

    def __init__(self, dispatcher: Dispatcher, cls: str, *, part: str | None = None, greet: bool = True) -> None:
        self.cls = cls
        self.wire: Final = InProc(dispatcher, client=cls, part=part or cls, via="core")
        self._greeted = not greet

    def hello(self) -> None:
        self.wire.hello()
        self._greeted = True

    def raw(self, op: str, params: dict[str, Any] | None = None, *, fds: tuple[int, ...] = (),
            actor: str | None = None, within: float | None = None) -> tuple[Any, list[int]]:
        """Вызов с аргументами провода как есть (для отказов разбора)."""
        if not self._greeted:
            self.hello()
        limit = within if within is not None else self._limit(op)
        box: dict[str, Any] = {}

        def run() -> None:
            try:
                box["ok"] = self.wire.call(op, params or {}, actor=actor, fds=fds)
            except BaseException as e:          # noqa: BLE001 — отдаём тесту как есть
                box["err"] = e
        t = threading.Thread(target=run, name=f"core5-call-{op}", daemon=True)
        t.start()
        t.join(limit)
        if t.is_alive():
            raise Hung(f"{op}: служба хоста не ответила за {limit:.0f} с — зависла вместо отказа по сроку")
        if "err" in box:
            raise box["err"]
        result: tuple[Any, list[int]] = box["ok"]
        return result

    @staticmethod
    def _limit(op: str) -> float:
        try:
            return time_ms(contract.op_fn(op)) / 1000 + MARGIN_S
        except (KeyError, ValueError, ModuleNotFoundError, AttributeError):
            return 5.0 + MARGIN_S

    def call(self, op: str, *, within: float | None = None, actor: str | None = None, **kwargs: Any) -> Any:
        """Вызвать `op` с аргументами Python (дескрипторы — числами; служба хоста получает
        их копии). Ответ — значение по типу договора; дескриптор ответа — новый номер,
        закрывает тест."""
        fn = contract.op_fn(op)
        mc = codec.MethodCodec(fn, owner=op.split(".", 1)[0])
        fds: list[int] = []
        plain: dict[str, Any] = {}
        for name, value in kwargs.items():
            if name in mc.fd_params:
                plain[name] = len(fds)
                fds.append(value)
            else:
                plain[name] = value
        wire = mc.encode_params(plain)
        try:
            result, out_fds = self.raw(op, wire, fds=tuple(fds), actor=actor, within=within)
        except ApiError as e:
            # отказ, которого договор операции не обещает, клиент по договору не разберёт — провал теста
            gap = outcome.unnamed(op, e)
            if gap is not None:
                raise AssertionError(gap) from e
            raise
        if mc.fd_result:
            assert isinstance(result, int) and 0 <= result < len(out_fds), \
                f"{op}: ответ-дескриптор {result!r} без приложенного дескриптора ({out_fds})"
            keep = out_fds[result]
            for i, fd in enumerate(out_fds):
                if i != result:
                    _close(fd)
            return keep
        for fd in out_fds:
            _close(fd)
        try:
            value = mc.decode_result(result)
        except ApiError as e:
            # ответ, который кодек не принял (тип, предел, инвариант `wire_problem`), — провал теста,
            # а не отказ службы хоста: `refused` иначе принял бы его за предметный отказ
            raise AssertionError(f"{op}: ответ не по договору — {e.name} {e.data}") from None
        outcome.check_answer(op, value)
        return value

    def refused(self, op: str, **kwargs: Any) -> ApiError:
        """Вызов, который обязан кончиться отказом; ответ — сам отказ (сверен по форме)."""
        try:
            got = self.call(op, **kwargs)
        except ApiError as e:
            outcome.check_refusal(e)
            return e
        raise AssertionError(f"{op} от класса {self.cls}: ждали отказ, пришёл ответ {got!r}")


def _close(fd: int) -> None:
    import os
    try:
        os.close(fd)
    except OSError:
        pass


__all__ = ["CoreCaller", "Hung", "MARGIN_S"]
