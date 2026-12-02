"""Строки очереди для тестов доставки: образцы полей по каталогу."""
from __future__ import annotations

import json
from typing import Any

from awgbot.agent.notify.eventq.model import Event
from awgbot.proto import events_load, events_types
from awgbot.proto.eventq import To

AT = "2026-11-05T14:05:00+03:00"


def sample_fields(kind: str, variant: str) -> dict[str, Any]:
    """Поля строки: образец вида каждого поля, поверх — образец записи каталога."""
    rec = events_load.catalog()[kind]
    out: dict[str, Any] = {}
    for name, tp in rec.resolved(variant).fields.items():
        bare = tp.rstrip("?")
        if events_types.known_type(bare):
            out[name] = events_types.sample_of(bare)
    try:
        out.update(dict(rec.sample() or {}))
    except Exception:                                       # noqa: BLE001 — образца записи может не быть
        pass
    return out


def event(kind: str, variant: str = "", role: str = "admin", fields: dict[str, Any] | None = None, *,
          actions: tuple[str, ...] | None = None, quiet: bool = False, flaw: str = "",
          participant: int | None = None) -> Event:
    if fields is None:
        fields = sample_fields(kind, variant) if kind in events_load.catalog() else {}
    if actions is None:
        rec = events_load.catalog().get(kind)
        actions = tuple(rec.resolved(variant).actions) if rec is not None else ()
    return Event(seq=1, eid=1, at=AT, kind=kind, variant=variant, to=To(role=role, participant=participant),
                 urgency="normal", fields=json.dumps(fields, ensure_ascii=False), actions=actions, quiet=quiet,
                 flaw=flaw)  # type: ignore[arg-type]
