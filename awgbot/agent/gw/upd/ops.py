"""ops.py — команда набора обновлений с сервера AWG на агенте шлюза.

Тела — функциями по частям (`_cmd` — состояние, приём, ход и итог; `_plan` —
проверки, ступень, фиксация и откат набора); здесь — исполнитель с прежними
именами для прежнего слоя (ответы — прежние словари). Сам агент обновлений не
ищет: только по команде сервера.
"""
from __future__ import annotations

from typing import Any, Final

from awgbot.agent.gw._kit import Rec
from awgbot.agent.gw.upd import _cmd, _plan
from awgbot.agent.gw.upd._ports import Host, Ports, Release, Svc
from awgbot.agent.kernel.clock import Clock

__all__ = ["Host", "Ports", "Release", "Svc", "Upd"]


class Upd:
    def __init__(self, *, clock: Clock, ports: Ports) -> None:
        self.clock: Final = clock
        self.p: Final = ports

    # ── состояние ───────────────────────────────────────────────────────────
    def cmd(self) -> Rec:
        return _cmd.upd_cmd(self)

    def save(self, cmd: Rec) -> None:
        _cmd.upd_save(self, cmd)

    def ack_pending(self) -> Rec:
        return _cmd.upd_ack_pending(self)

    def ack_clear(self) -> None:
        _cmd.upd_ack_clear(self)

    def state(self, state: str, *, error: str = "", **extra: Any) -> Rec:
        return _cmd.upd_state(self, state, error=error, **extra)

    # ── приём, ход, итог ────────────────────────────────────────────────────
    def take(self, msg: Rec) -> str:
        return _cmd.upd_in(self, msg)

    def current_ack(self) -> Rec:
        return _cmd.upd_current_ack(self)

    def busy(self) -> str:
        return _cmd.upd_busy(self)

    def accept(self, step: Any) -> Rec:
        return _cmd.upd_state(self, "accepted", step=step.tag)

    def apply(self, step: Any) -> None:
        _cmd.upd_apply(self, step)

    def settled(self) -> bool:
        """Сторож обновления снят (новый процесс отметился): ответ «done»
        только после этого — иначе фиксация набора опередила бы удержание."""
        return not self.p.host.guard_armed()

    def resume(self) -> str:
        return _cmd.upd_resume(self)

    def panel(self) -> Rec:
        return _cmd.upd_panel(self)

    def applied_note(self, pending: str, ok: bool) -> Any:
        return _cmd.update_applied_note(self, pending, ok)

    # ── проверки, фиксация и откат набора ───────────────────────────────────
    def plan(self, target: str = "", digest: str | None = None) -> tuple[Any, str, str]:
        return _plan.upd_plan(self, target, digest)

    def commit(self, msg: Rec) -> bool:
        return _plan.upd_commit(self, msg)

    def revert(self, msg: Rec) -> str:
        return _plan.upd_revert(self, msg)

    def revert_plan(self) -> tuple[Any, str, str]:
        """Понижение с GitHub на revert_to: проверки как у команды, цель — прежняя."""
        return _plan.upd_plan(self, target=str(self.cmd().get("revert_to") or ""), digest="")
