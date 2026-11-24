"""timing.py — форма цифр времени кворума: как они едут в `st.quo.tm` и разделе `quorum` документа шлюза
(голосующие считают теми же цифрами, что лидер). Умолчаний, связки и чтения настроек здесь нет — `agent/quorum.model.Timing`.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Mapping


@dataclass(frozen=True)
class TimingDigits:
    probe_seconds: int
    yes_window_seconds: int
    down_seconds: int
    up_seconds: int
    unfence_seconds: int
    ask_repeat_seconds: int
    vote_seconds: int
    pledge_seconds: int
    pause_seconds: int
    tie_seconds: int
    tie_clear_seconds: int

    def to_dict(self) -> dict[str, int]:
        return {f.name: int(getattr(self, f.name)) for f in fields(self)}

    @classmethod
    def from_dict(cls, d: Mapping[str, object]) -> "TimingDigits | None":
        """Нет ключа, лишний ключ или не целое — `None` (раздел без цифр: шлюз с таким разделом не голосует —
        умолчаний вместо цифр лидера нет)."""
        names = tuple(f.name for f in fields(cls))
        if set(d) != set(names):
            return None
        vals: dict[str, int] = {}
        for name in names:
            v = d[name]
            if isinstance(v, bool) or not isinstance(v, int):
                return None
            vals[name] = v
        return cls(**vals)


__all__ = ["TimingDigits"]
