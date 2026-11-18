"""members.py — форма состава линии: как он едет в `qmem` и в разделе `quorum` документа шлюза.
Правила состава (кто голосует, порог) — `agent/quorum.model.Members`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from awgbot.agent.wire.quorum.nodes import Node, Side, is_server, other_side, parse_node


@dataclass(frozen=True)
class MembersForm:
    l: Side
    g: int                                # поколение состава (≥ 1)
    members: tuple[Node, ...]             # серверы обеих линий и шлюзы своей стороны, по порядку

    @classmethod
    def from_dict(cls, d: Mapping[str, object]) -> "MembersForm":
        """Не по форме (поле, узел, повтор, чужая сторона шлюза) — `ValueError`."""
        l, g, members = d.get("l"), d.get("g"), d.get("members")
        if l not in ("a", "b") or isinstance(g, bool) or not isinstance(g, int) or g < 1:
            raise ValueError("form")
        if not isinstance(members, (list, tuple)) or any(not isinstance(m, str) for m in members):
            raise ValueError("form")
        side: Side = l
        seen: set[str] = set()
        for n in members:
            node_side, _ = parse_node(n)
            if n in seen:
                raise ValueError("repeat")
            if not is_server(n) and node_side != side:
                raise ValueError("side")
            seen.add(n)
        if side not in seen or other_side(side) not in seen:
            raise ValueError("servers")             # в составе — оба сервера
        return cls(side, g, tuple(str(m) for m in members))

    def to_dict(self) -> dict[str, object]:
        return {"l": self.l, "g": int(self.g), "members": list(self.members)}


__all__ = ["MembersForm"]
