"""upd.py — команда набора обновлений на агенте шлюза: проверки, ступень,
ход и ответ серверу (`upd_ack`).

Тела — у модуля команды обновления агента шлюза (`agent/gw/upd/`), порты —
`agentports_upd.py`; здесь прежние имена методов и чисел и метка этого
процесса (её подменяют тесты: порт читает её отсюда в момент вызова).
"""
from __future__ import annotations

import logging
import secrets

from awgbot.agent.gw.upd._cmd import (ACTIVE, APPLY_MAX_S, BUSY_WAIT_S, FAILED,  # noqa: F401 — прежние имена
                                      GW_UPD_ACK_KEY as ACK_KEY, GW_UPD_KEY as CMD_KEY, SPAWN_GRACE_S)
from awgbot.domain.gateway.agentmods import gw

log = logging.getLogger("awgbot.gateway")


class GatewayUpdMixin:
    """Команда обновления с сервера AWG."""

    # ── состояние ────────────────────────────────────────────────────────────

    def upd_cmd(self) -> dict:
        return gw(self).upd.cmd()

    def _upd_save(self, cmd: dict) -> None:
        gw(self).upd.save(cmd)

    def upd_ack_pending(self) -> dict:
        return gw(self).upd.ack_pending()

    def upd_ack_clear(self) -> None:
        gw(self).upd.ack_clear()

    def _upd_state(self, state: str, *, error: str = "", **extra) -> dict:
        """Записать итог шага и ответ серверу (уйдёт первой же сессией)."""
        return gw(self).upd.state(state, error=error, **extra)

    # ── приём команды ───────────────────────────────────────────────────────

    def upd_in(self, msg: dict) -> str:
        """`upd` с сервера: «new» — принята к проверке; «same» — та же команда;
        «busy» — идёт другая команда (ответ refused записан); «bad» — мусор."""
        return gw(self).upd.take(msg)

    def upd_current_ack(self) -> dict:
        """Ответ на повтор той же команды: отложенный или по текущему состоянию."""
        return gw(self).upd.current_ack()

    def upd_busy(self) -> str:
        """Чем агент занят так, что обновляться сейчас нельзя, или пусто."""
        return gw(self).upd.busy()

    # ── проверки и ступень ──────────────────────────────────────────────────

    def upd_plan(self, target: str = "", digest=None):
        """(ступень, исход, причина): исход «step» — ставить ступень; «done» —
        уже на цели; «refused» / «failed» — с причиной. Ходит на GitHub."""
        return gw(self).upd.plan(target, digest)

    def upd_accept(self, step) -> dict:
        return gw(self).upd.accept(step)

    def upd_apply(self, step) -> None:
        """Скачать и поставить ступень (апдейтер вне cgroup); отказ — UpdateError."""
        gw(self).upd.apply(step)

    # ── новый процесс: довести команду ──────────────────────────────────────

    def upd_settled(self) -> bool:
        """Сторож обновления снят (новый процесс отметился)."""
        return gw(self).upd.settled()

    def upd_resume(self) -> str:
        """Первое слово сервера в новом процессе: что с командой."""
        return gw(self).upd.resume()

    # ── фиксация и откат набора ─────────────────────────────────────────────

    def upd_commit(self, msg: dict) -> bool:
        """`upd_commit`: набор зафиксирован — удержанное прежнее прочь."""
        return gw(self).upd.commit(msg)

    def upd_revert(self, msg: dict) -> str:
        """`upd_revert {to}`: «local» / «remote» / «same» / «done» / «bad»."""
        return gw(self).upd.revert(msg)

    def upd_revert_plan(self):
        """Понижение с GitHub на revert_to: проверки как у команды, цель — прежняя."""
        return gw(self).upd.revert_plan()

    # ── строки панели и итог после перезапуска ─────────────────────────────

    def upd_panel(self) -> dict:
        """Для панели: {"state": "updating"|"failed", "target", "prev", "error"} или пусто."""
        return gw(self).upd.panel()

    def update_applied_note(self, pending: str, ok: bool):
        """Итог своего обновления после перезапуска (selfupdate/core): по команде
        сервера — одна строка без звука на цели, промежуточная ступень и
        неудача — молча; иначе — обычный итог (DEFAULT_NOTE)."""
        return gw(self).upd.applied_note(pending, ok)


_PROC = secrets.token_hex(4)     # этот процесс агента: его апдейтер ещё не мог перезапустить
