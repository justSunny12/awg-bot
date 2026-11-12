"""settings.py — сверка выдаваемого с установленным по снимку канала.

Тело — у модуля канала агента (`agent/slots/snapshot/_drift.py`); здесь прежние
имена методов.
"""
from __future__ import annotations

from .common import chan


class SettingsMixin:
    # ── сверка выданного с установленным ─────────────────────────────────────

    def gwlink_config_drift_items(self, gw, cut: bool = True) -> list[tuple[str, str, str, str]]:
        """Чем установленное на шлюзе расходится с тем, что сервер выдал: (ключ,
        человеческое имя, у сервера, на шлюзе); снимка нет — пусто."""
        return chan(self).drift_items(gw, cut)

    def gwlink_issued_env(self, gw) -> dict:
        """Что сервер выдал бы слоту сейчас — по ключам юнита обвязки, нормализовано."""
        return chan(self).issued_env(gw)
