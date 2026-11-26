"""_host.py — стенд стороны хозяина гостя: тело `CandHost` над стендом стороны кандидата (`_side`: настоящие ядро,
движок и читатель фактов) и подставной гость.

Подставной гость — исполнитель шва `GuestWord`: дошедшие слова — `words`, все вызовы — `tries`; отказ по слову теста
(`fail`), действие изнутри вызова — один раз (`inside`). Он же сторож двух свойств в каждом тесте: слова без линии
либо с пустым составом ему не говорят, и из транзакции — пишущей и читающей — его не зовут (`broken` — тест сверяет
в конце; сам вызов при нарушении падает).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, NamedTuple, Sequence

import pytest

from awgbot.agent.reserve.quorum.cand_facts import CandCore
from awgbot.agent.reserve.quorum.cand_host import CandHost
from awgbot.agent.wire.quorum.timing import TimingDigits
from tests5.reserve.qcand._make import inn
from tests5.reserve.qcand._side import LOGGER, Rig, make


class Said(NamedTuple):
    l: str  # noqa: E741
    members: tuple[str, ...]
    timing: TimingDigits
    port: int
    active: bool


@dataclass
class Guest:
    rig: Rig
    words: list[Said] = field(default_factory=list)
    tries: int = 0
    fail: BaseException | None = None
    inside: Callable[[], None] | None = None
    broken: list[str] = field(default_factory=list)

    def quorum(self, l: str, members: Sequence[str], timing: TimingDigits, port: int,  # noqa: E741
               active: bool) -> None:
        self.tries += 1
        if l not in ("a", "b") or not tuple(members):
            self.broken.append("no_members")
        outside: list[bool] = []                         # вне транзакции потока ядро исполняет отложенное сразу
        self.rig.kernel.after_commit(lambda: outside.append(True))
        if not outside or self.rig.kernel.conn().in_transaction:
            self.broken.append("in_tx")
        assert not self.broken, self.broken
        act, self.inside = self.inside, None
        if act is not None:
            act()
        if self.fail is not None:
            raise self.fail
        self.words.append(Said(l, tuple(members), timing, port, active))


@dataclass
class Stand:
    rig: Rig
    guest: Guest
    host: CandHost
    caplog: pytest.LogCaptureFixture

    def logged(self, code: str) -> int:
        """Сколько строк журнала с названным кодом написано."""
        return len(lines(self.caplog, code))

    def tick(self, n: int = 1) -> None:
        for _ in range(n):
            self.host.tick()

    def restart(self) -> None:
        """Процесс хозяина перезапущен: новые движок, читатель и тело над той же базой; гость — прежний."""
        self.rig.restart()
        self.host = CandHost(self.rig.kernel, self.rig.reader, self.guest)

    def core(self) -> CandCore:
        with self.rig.kernel.tx() as cur:
            core: CandCore = self.rig.reader.core(cur)
        return core


def up(tmp_path: Path, caplog: pytest.LogCaptureFixture, *, state: str = "serving", paired: bool = True) -> Stand:
    """Принявший сервер пары, приём идёт (состояние названо), её слово о кворуме сказано."""
    rig = make(tmp_path, paired=paired)
    rig.inn = inn(state)
    guest = Guest(rig)
    return Stand(rig, guest, CandHost(rig.kernel, rig.reader, guest), caplog)


def lines(caplog: pytest.LogCaptureFixture, code: str | None = None) -> list[logging.LogRecord]:
    """Записи журнала стороны хозяина гостя: с названным кодом либо все."""
    return [r for r in caplog.records
            if r.name == LOGGER and isinstance(r.args, tuple) and r.args and str(r.args[0]).startswith("qhost_")
            and (code is None or r.args[0] == code)]


__all__ = ["Guest", "Said", "Stand", "lines", "up"]
