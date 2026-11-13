"""uplink.py — конфиг аплинка с сервера AWG на шлюзе: решение, ключи признания, наблюдение
«аплинк мёртв», транзакция под замком обвязки, восстановление после перезапуска,
аварийное правило на тике.

Тела — в `_uplink`, `_uplinktxn`, `_uplinkback`; здесь — исполнитель с прежними
именами и то, что прежде жило в памяти процесса у агента: начало окна «аплинк
мёртв», момент последней аварийной попытки, причина отказа отката и ожидание
замка обвязки текущей транзакции. Объект один на модуль документа — поток
канала и такт монитора видят одно наблюдение.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from awgbot.agent.gw._kit import Rec
from awgbot.agent.gw.cfg import _uplink, _uplinkback, _uplinktxn

if TYPE_CHECKING:
    from awgbot.agent.gw.cfg.ops import Cfg


class Uplink:
    def __init__(self, cfg: "Cfg") -> None:
        self._c = cfg
        self.dead_since: float | None = None          # монотонные часы: с какого замера аплинк без хендшейка
        self.emergency_at: float | None = None        # монотонные часы: последняя аварийная попытка
        self.back_why = ""                            # причина отказа последнего отката
        self.flock_wait = 0.0                         # сколько core ждёт замка обвязки на начале транзакции

    # ── что стоит и решение ─────────────────────────────────────────────────
    def print_(self, cached: bool = False) -> str:
        return _uplink.uplink_print(self._c, cached)

    @staticmethod
    def device_pub(text: str) -> str:
        return _uplink.device_pub(text)

    @staticmethod
    def fp(value: Rec) -> str:
        return _uplink.fp(value)

    def observe(self) -> bool:
        return _uplink.observe(self._c)

    def decide(self, value: Rec) -> tuple[str, str]:
        return _uplink.decide(self._c, value)

    def same_device(self, value: Rec) -> bool:
        return _uplink.same_device(self._c, value)

    # ── транзакция ──────────────────────────────────────────────────────────
    def tidy(self) -> None:
        _uplinktxn.tidy(self._c)

    def keys_only(self, value: Rec) -> Rec:
        return _uplinktxn.keys_only(self._c, value)

    def apply(self, value: Rec, flock_wait: float | None = None, fresh: bool = False) -> Rec:
        return _uplinktxn.apply(self._c, value, flock_wait, fresh)

    def drop_stale_before(self, iface: str) -> None:
        _uplinktxn.drop_stale_before(self._c, iface)

    def back(self, iface: str, txn: str) -> str:
        return _uplinkback.back(self._c, iface, txn)

    def mark_pending(self, txn: str) -> None:
        _uplinkback.mark_pending(self._c, txn)

    def probe(self, iface: str) -> bool:
        return _uplinkback.probe(self._c, iface)

    # ── тик и восстановление ────────────────────────────────────────────────
    def recover_locked(self) -> str:
        return _uplinkback.recover_locked(self._c)

    def recovered(self) -> _uplinkback.Recovered | None:
        return _uplinkback.recovered(self._c)

    def recover(self) -> str:
        return _uplinkback.recover(self._c)

    def unit_mark(self) -> None:
        _uplinkback.unit_mark(self._c)

    def tick(self) -> Rec:
        return _uplinkback.tick(self._c)

    @staticmethod
    def emergency_note(same_device: bool) -> str:
        return _uplinkback.emergency_note(same_device)

    @staticmethod
    def fail_note(res: Rec) -> str:
        return _uplinkback.fail_note(res)
