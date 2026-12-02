"""ops.py — исполнение договора gw.join: подключение командой, ход, фаза, правило первого аплинка, конец сопряжения,
отметка первого запуска."""
from __future__ import annotations

from typing import Final

from awgbot.agent.gw.join import begin as bg
from awgbot.agent.gw.join import finish
from awgbot.agent.gw.join.ctx import Ctx
from awgbot.agent.gw.join.model import CONFIRMED, PHASES, Phase, Progress, Token
from awgbot.agent.gw.join.store import FIRST_START
from awgbot.proto.types import Moment


class GwJoin:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    def begin(self, token: Token) -> Progress:
        return bg.begin(self._ctx, token)

    def progress(self) -> Progress | None:
        return bg.progress(self._ctx)

    def phase(self) -> Phase | None:
        got = self._ctx.store.join().get("phase")
        return next((p for p in PHASES if p == got), None)

    def fresh_uplink(self) -> bool:
        return self._ctx.store.join().get("phase") in CONFIRMED

    def doc_applied(self) -> bool:
        return finish.doc_applied(self._ctx)

    def first_start(self) -> Moment | None:
        got = self._ctx.store.text(FIRST_START)
        return Moment(got) if got else None


__all__ = ["GwJoin"]
