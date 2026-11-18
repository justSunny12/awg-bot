"""members.py — форма состава линии: как он едет в `qmem` и в разделе `quorum` документа шлюза.
Правила состава (кто голосует, порог) — `agent/quorum.model.Members`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from awgbot.agent.wire.quorum.nodes import Node, Side


@dataclass(frozen=True)
class MembersForm:
    l: Side
    g: int                                # поколение состава (≥ 1)
    members: tuple[Node, ...]             # серверы обеих линий и шлюзы своей стороны, по порядку

    @classmethod
    def from_dict(cls, d: Mapping[str, object]) -> "MembersForm":
        """Не по форме (поле, узел, повтор, чужая сторона шлюза) — `ValueError`."""

    def to_dict(self) -> dict[str, object]: ...


__all__ = ["MembersForm"]
