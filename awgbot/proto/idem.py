"""idem.py — исходы действий под ключом идемпотентности.

Повтор действия с тем же ключом получает прежний исход, а не исполняет его
второй раз. Исход — ответ провода или отказ кодом и данными (без исключения
и его стека). Хранилище делится на области по классам клиентов: один класс
не вытесняет исходы другого.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from typing import Any, Mapping, Protocol

from awgbot.proto import masks
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Request


@dataclass(frozen=True)
class Outcome:
    """Исход действия под ключом идемпотентности: ответ провода или отказ
    (код и данные — без исключения и его стека)."""
    result: Any = None
    error: tuple[str, dict[str, object]] | None = None

    def unwrap(self) -> Any:
        if self.error is not None:
            raise ApiError(*self.error)
        return self.result


class IdemStore(Protocol):
    def begin(self, scope: str, key: str, print_: str) -> Outcome | None:
        """Занять ключ в области класса клиента. Исход прежнего такого же
        запроса — вернуть; тот же ключ у другого запроса — `conflict`; запрос
        ещё исполняется — `busy{why: running}`, области некуда расти —
        `busy{why: in_flight}`."""
    def finish(self, scope: str, key: str, outcome: Outcome) -> None: ...
    def drop(self, scope: str, key: str) -> None: ...


class MemoryIdem:
    """Исходы последних ключей в памяти процесса, отдельно на класс клиента:
    один класс не вытесняет исходы другого. Агент на этапе модулей заменяет
    его таблицей: исход должен пережить перезапуск."""

    def __init__(self, *, ttl: float = 24 * 3600.0, limit: int = 256) -> None:
        """`limit` — ключей на класс клиента: все акторы класса делят его, это
        память процесса, а не учёт. Постоянное хранилище — таблица агента."""
        self._ttl, self._limit = ttl, limit
        self._lock = threading.Lock()
        self._scopes: dict[str, dict[str, tuple[str, Outcome | None, float]]] = {}

    def begin(self, scope: str, key: str, print_: str) -> Outcome | None:
        now = time.monotonic()
        with self._lock:
            items = self._scopes.setdefault(scope, {})
            found = items.get(key)
            if found is not None and (found[1] is None or now - found[2] <= self._ttl):
                if found[0] != print_:
                    raise ApiError("conflict", {"why": "idem"})
                if found[1] is None:
                    raise ApiError("busy", {"retry": True, "why": "running"})
                return found[1]
            if len(items) >= self._limit:
                self._evict(items, now)
            items[key] = (print_, None, now)
            return None

    def _evict(self, items: dict[str, tuple[str, Outcome | None, float]], now: float) -> None:
        """Освободить место: просроченные, затем старейшая четверть завершённых.
        Исполняющиеся не вытесняются никогда."""
        done = sorted((k for k, v in items.items() if v[1] is not None), key=lambda k: items[k][2])
        stale = [k for k in done if now - items[k][2] > self._ttl]
        for k in stale or done[: max(1, self._limit // 4)]:
            del items[k]
        if len(items) >= self._limit:
            raise ApiError("busy", {"retry": True, "why": "in_flight"})

    def finish(self, scope: str, key: str, outcome: Outcome) -> None:
        with self._lock:
            items = self._scopes.get(scope, {})
            found = items.get(key)
            if found is not None:
                items[key] = (found[0], outcome, found[2])

    def drop(self, scope: str, key: str) -> None:
        with self._lock:
            self._scopes.get(scope, {}).pop(key, None)


def fingerprint(req: Request, secret: Mapping[str, Any] | None = None) -> str:
    """Отпечаток запроса под ключом идемпотентности. Значения секретов (`WgPriv`, `Hidden()`) в него не
    входят: отпечаток хранится сутки, а хэш короткой фразы перебирается; `secret` — аргументы с секретом и их
    типы (`MethodCodec.secret_types`), пометкой заменяются только секретные листья. Повтор с другим секретом
    под тем же ключом получает прежний исход — как повтор, у которого совпало всё, что в отпечатке."""
    params = masks.printable(secret or {}, req.params)
    body = json.dumps([req.method, params], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()
