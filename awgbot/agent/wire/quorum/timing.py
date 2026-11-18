"""timing.py — форма цифр времени кворума: как они едут в `st.quo.tm` и разделе `quorum` документа шлюза
(голосующие считают теми же цифрами, что лидер). Умолчаний, связки и чтения настроек здесь нет — `agent/quorum.model.Timing`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class TimingDigits:
    probe_seconds: int
    no_seconds: int
    yes_window_seconds: int
    down_seconds: int
    up_seconds: int
    unfence_seconds: int
    ask_repeat_seconds: int
    grace_seconds: int
    pause_seconds: int
    tie_clear_seconds: int
    pledge_minutes: int
    tie_minutes: int
    rf_block_minutes: int

    def to_dict(self) -> dict[str, int]: ...

    @classmethod
    def from_dict(cls, d: Mapping[str, object]) -> "TimingDigits | None":
        """Нет ключа, лишний ключ или не целое — `None` (раздел без цифр)."""


__all__ = ["TimingDigits"]
