"""events — события агента: договор выпуска, очередь и доставка.

- `log.py` — договор выпуска (`Emitter`) и выпуск без очереди (`LogEmitter`);
- `items.py` — адресат, строка очереди, пачка подписчику, исходы доставки;
- `outbox.py` — таблица очереди `ev_outbox`: весь её SQL;
- `queue.py` — выпуск по каталогу событий, нити и «один раз», подписка,
  подтверждение с действием «после доставки», сводка после простоя, письмо.
"""
from __future__ import annotations

from .log import KIND_MAX, Emitted, Emitter, LogEmitter, shape_problem
from .items import (ACKED, DELIVERED, EXPIRED, FAILED, FAILED_NETWORK, FAILED_OTHER, NEW, OUTCOMES, REPLACED, Batch,
                    Digest, Event, To)
from .queue import EmitError, Events, strict_by_default

__all__ = ["ACKED", "DELIVERED", "EXPIRED", "FAILED", "FAILED_NETWORK", "FAILED_OTHER", "KIND_MAX", "NEW", "OUTCOMES",
           "REPLACED", "Batch", "Digest", "EmitError", "Emitted", "Emitter", "Event", "Events", "LogEmitter", "To",
           "shape_problem", "strict_by_default"]
