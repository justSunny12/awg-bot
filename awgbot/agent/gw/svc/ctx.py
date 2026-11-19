"""ctx.py — общее исполнителей модуля gw.svc: соседи, хранилище, часы, замок записей и память обзора.

Свои серверы и записи соседей — недоверенные данные: свои — из обзора сети, чужие — с сервера; и те, и другие
проходят одну чистку провода (`wire.gwchan.services.clean`: форма записи и адрес из названных подсетей).
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.svc._host import Host
from awgbot.agent.gw.svc.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.wire.gwchan.services import Service


@dataclass
class Ctx:
    host: Host
    gwhost: gwhost_api.Api
    channel: channel_api.Api
    store: Store
    clock: Clock
    lock: threading.RLock = field(default_factory=threading.RLock)
    misses: dict[tuple[str, int], int] = field(default_factory=dict)   # (адрес, порт) → обзоров подряд без сервиса


def rows(raw: object) -> list[dict[str, object]]:
    return [r for r in raw if isinstance(r, dict)] if isinstance(raw, list) else []


def service_rec(s: Service) -> dict[str, object]:
    return {"t": s.t, "n": s.n, "h": s.h, "p": s.p, "a": s.a}


__all__ = ["Ctx", "rows", "service_rec"]
