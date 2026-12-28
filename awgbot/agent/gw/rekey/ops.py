"""ops.py — исполнение договора gw.rekey: идущий переход, «занят ли», тело такта."""
from __future__ import annotations

from typing import Final

from awgbot.agent.gw.rekey import search
from awgbot.agent.gw.rekey.ctx import Ctx
from awgbot.agent.gw.rekey.model import Auto, Phase, Rekey
from awgbot.agent.gw.rekey.store import Rec
from awgbot.agent.gw.rekey.tick import Tick
from awgbot.proto.types import KEY_PRINT_MAX

PHASES: Final[tuple[Phase, ...]] = ("ready", "switched", "back", "declined")
BUSY: Final = ("ready", "switched", "back")      # обновляться нельзя: `link_go` может прийти посреди установки
AUTOS: Final[tuple[Auto, ...]] = ("", "i1", "join")


def view(st: Rec) -> Rekey | None:
    phase, auto = st.get("phase"), str(st.get("auto") or "")
    if phase not in PHASES:
        return None
    return Rekey(phase=next(p for p in PHASES if p == phase), key_print=str(st.get("fp") or "")[:KEY_PRINT_MAX],
                 auto=next((a for a in AUTOS if a == auto), ""))


class GwRekey:
    def __init__(self, ctx: Ctx, tick: Tick) -> None:
        self._ctx: Final = ctx
        self._tick: Final = tick

    def state(self) -> Rekey | None:
        return view(self._ctx.store.rec())

    def busy(self) -> bool:
        return self._ctx.store.rec().get("phase") in BUSY

    def step(self) -> None:
        search.step(self._ctx)


__all__ = ["AUTOS", "BUSY", "GwRekey", "PHASES", "view"]
