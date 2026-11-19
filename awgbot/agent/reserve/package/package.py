"""package.py — исполнитель `Package`: основа (сборка и отправка — `sender`, `make`) и сторона приёма (`receiver`)
одним объектом; слова второй стороны — по виду, чтения — из состояния подпакета и каталога данных (`disk`)."""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.journal.store.model import SnapMarks
from awgbot.agent.reserve.package import records
from awgbot.agent.reserve.package.disk import Bases
from awgbot.agent.reserve.package.make import Maker
from awgbot.agent.reserve.package.model import PkgBuild, PkgBuilt, PkgIn, PkgSent, PkgTrouble
from awgbot.agent.reserve.package.receiver import Receiver
from awgbot.agent.reserve.package.sender import Sender
from awgbot.agent.wire.pair.st import StPkg
from awgbot.agent.wire.pair.words import Pkg, PkgBad, PkgOk
from awgbot.proto.types import Moment


class Package:
    def __init__(self, *, sender: Sender, receiver: Receiver, maker: Maker, state: State, bases: Bases) -> None:
        self._out: Final = sender
        self._in: Final = receiver
        self._maker: Final = maker
        self._state: Final = state
        self._bases: Final = bases

    # ── основа ───────────────────────────────────────────────────────────────
    def mark(self) -> None:
        self._out.mark()

    def snap_need(self, reset: bool) -> None:
        self._out.snap_need(reset)

    def in_flight(self) -> int | None:
        return self._out.in_flight()

    def due(self) -> bool:
        return self._out.due()

    def build(self, *, force: bool = False) -> PkgBuilt | None:
        return self._out.build(force=force)

    def send(self) -> bool:
        return self._out.send()

    def execute(self, op: PkgBuild, key: str) -> Event:
        return self._out.execute(op, key)

    # ── слова ────────────────────────────────────────────────────────────────
    def word_in(self, word: Pkg | PkgOk | PkgBad) -> None:
        if isinstance(word, Pkg):
            self._in.word_in(word)
        elif isinstance(word, PkgOk):
            self._out.ok_in(word)
        else:
            self._out.bad_in(word)

    # ── чтения ───────────────────────────────────────────────────────────────
    def sent(self) -> PkgSent | None:
        ok = records.load_sent(self._state).ok
        if ok is None:
            return None
        return PkgSent(gen=ok.gen, fp=ok.fp, at=Moment(ok.at), jrn=records.jrn_of(ok.marks))

    def received(self) -> PkgIn | None:
        return self._in.received()

    def st_part(self) -> StPkg:
        return self._in.st_part()

    def trouble(self) -> PkgTrouble | None:
        return self._out.trouble()

    def replica(self, *, marks: bool = False, base: int = 0) -> tuple[bytes, SnapMarks | None]:
        return self._maker.replica(marks=marks, base=base, reset=self._out.reset_asked())

    def base(self, gen: int) -> str | None:
        return self._bases.get(gen)

    def in_drop(self) -> None:
        self._in.drop()


__all__ = ["Package"]
