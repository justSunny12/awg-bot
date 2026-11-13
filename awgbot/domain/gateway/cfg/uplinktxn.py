"""uplinktxn.py — транзакция конфига аплинка: замок обвязки, журнал, ключи признания, --uplink, проба, итог; восстановление после перезапуска; аварийное правило на тике.

Тела — у модуля документа агента шлюза (`agent/gw/cfg/_uplinktxn.py`,
`_uplinkback.py`); здесь прежние имена методов и чисел (паузу повтора итога
`COMMIT_RETRY_S` тесты подменяют здесь — модуль читает её отсюда в момент
вызова) и пути файлов транзакции для портов модуля.
"""
from __future__ import annotations

from awgbot.agent.gw.cfg import _uplinktxn
from awgbot.agent.gw.cfg._uplinkback import EMERGENCY_RETRY_SECONDS  # noqa: F401 — прежнее имя
from awgbot.agent.gw.cfg._uplinktxn import (COMMIT_TRIES, FRESH_UPLINK_IF, LOCK_WAIT_HUMAN,  # noqa: F401
                                            UPLINK_FRESH_SECONDS, UPLINK_PROBE_SECONDS)
from awgbot.domain.gateway.agentmods import gw

COMMIT_RETRY_S = _uplinktxn.COMMIT_RETRY_S      # с паузой (её подменяют тесты)


class CfgUplinkTxnMixin:
    """Новый конфиг аплинка — одной транзакцией под замком обвязки, который на
    всё её время держит core; журнал есть, а транзакции нет (агент
    перезапустился посреди) — тот же откат на ближайшем тике."""

    def _cfg_uplink_paths(self) -> tuple[str, str]:
        from awgbot.infra import gwguard
        return f"{gwguard.GW_ETC}/uplink.next", f"{gwguard.GW_ETC}/uplink.txn"

    # ── транзакция ───────────────────────────────────────────────────────────

    def cfg_uplink_apply(self, value: dict, flock_wait: float | None = None, fresh: bool = False) -> dict:
        """Новый конфиг аплинка одной транзакцией. Возвращает {"ok", "error",
        "state"}: applied | refused | reverted | revert_failed | busy.
        flock_wait — сколько ждать замка обвязки (тик — 0). fresh — первый
        аплинк шлюза, подключённого командой."""
        return gw(self).cfg.uplink.apply(value, flock_wait, fresh)

    # ── тик: восстановление и аварийное правило ──────────────────────────────

    def cfg_uplink_tick(self) -> dict:
        """Такт агента: восстановление прерванной транзакции, замер аплинка и
        аварийное правило для висящего вопроса. {"answer": ответ серверу или
        None}; итоги человеку — событиями модуля."""
        return gw(self).cfg.uplink.tick()
