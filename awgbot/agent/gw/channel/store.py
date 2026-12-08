"""store.py — хранилище модуля gw.channel: ключи состояния `st_gw_channel`.

- `server` — что сервер сказал о себе последним `role` (JSON: `role`, `standby`, `slot_name`, `version`, `bot`,
  `bot_name`, `lan_virtual`) и `turn` — счёт открытий обычной сессии и просьб сервера о снимке: каждое такое событие
  — запись, и коммит модуля будит такт `gw.mon` (`wake=("gw.channel",)`), который кладёт свежий снимок; живёт между
  сессиями и перезапусками;
- `queue` — слова, которые обязаны дойти (JSON: `n` — последний выданный номер, `items` — `{n, kind, body}` по
  порядку постановки); запись снимается, когда слово ушло в сессию;
- `retry` — поломки доставок на шлюзе (JSON: доставка → `{broken, since}`);
- `relay` — запись намерения принятой передачи копии серверу (JSON: `id` — номер передачи, `at` — момент приёма):
  пишется до постановки частей, снимается одной транзакцией с событием исхода; переживает перезапуск агента — тогда
  её доводит такт на старте. Байт копии в ней нет. В `data` не входит: такт монитора её записью не будится.

Все четыре — счётчики установки, не данные: реплики и копии у шлюза нет. Чтение-изменение-запись — в транзакции с
замком записи с первой строки: очередь пишут поток сессии (снятие ушедшего) и операции (постановка, сброс).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import ContextManager, Final, Mapping

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto import owners

OWNER: Final = "agent.gw.channel"
MODULE: Final = "gw.channel"
SERVER: Final = "server"
QUEUE: Final = "queue"
RETRY: Final = "retry"
RELAY: Final = "relay"


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


@dataclass(frozen=True)
class Queued:
    """Слово очереди: номер постановки, вид, тело (уже по словарю)."""
    n: int
    kind: str
    body: Mapping[str, Json]


def _turn_of(stored: Mapping[str, Json]) -> int:
    got = stored.get("turn")
    return got if isinstance(got, int) and not isinstance(got, bool) else 0


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False, clock: Clock | None = None) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict, clock=clock)

    def tx(self) -> ContextManager[object]:
        return self._kernel.tx(immediate=True, owner=MODULE)

    def _json(self, key: str) -> dict[str, Json]:
        raw = self._state.get(key)
        if not raw:
            return {}
        try:
            got = json.loads(raw)
        except ValueError:
            return {}
        return got if isinstance(got, dict) else {}

    def _put(self, key: str, value: Mapping[str, Json]) -> None:
        self._state.put(key, json.dumps(dict(value), ensure_ascii=False, sort_keys=True) if value else "",
                        skip_same=True)

    # ── что сервер сказал о себе ─────────────────────────────────────────────
    def server(self) -> dict[str, Json]:
        return self._json(SERVER)

    def server_put(self, facts: Mapping[str, Json], *, turn: bool = False) -> None:
        """Что сервер сказал о себе; `turn` — это открытие обычной сессии (счёт растёт: запись будет всегда)."""
        with self.tx():
            n = _turn_of(self._json(SERVER))
            self._put(SERVER, {**facts, "turn": n + 1 if turn else n})

    def turn(self) -> None:
        """Сервер попросил снимок: счёт растёт — коммит модуля будит такт снимка."""
        with self.tx():
            cur = self._json(SERVER)
            self._put(SERVER, {**cur, "turn": _turn_of(cur) + 1})

    # ── очередь слов, которые обязаны дойти ──────────────────────────────────
    def _queue(self) -> tuple[int, list[Queued]]:
        raw = self._json(QUEUE)
        last = raw.get("n")
        items: list[Queued] = []
        got = raw.get("items")
        for one in got if isinstance(got, list) else []:
            if not isinstance(one, dict):
                continue
            n, kind, body = one.get("n"), one.get("kind"), one.get("body")
            if isinstance(n, int) and not isinstance(n, bool) and isinstance(kind, str) and isinstance(body, dict):
                items.append(Queued(n=n, kind=kind, body=body))
        top = max([q.n for q in items] + [last if isinstance(last, int) and not isinstance(last, bool) else 0])
        return top, items

    def _queue_put(self, last: int, items: list[Queued]) -> None:
        self._put(QUEUE, {"n": last, "items": [{"n": q.n, "kind": q.kind, "body": dict(q.body)} for q in items]}
                  if items else {})

    def queue_add(self, kind: str, body: Mapping[str, Json], per_kind: int) -> None:
        """В конец; слов этого вида больше `per_kind` — старшие вытесняются."""
        with self.tx():
            last, items = self._queue()
            items.append(Queued(n=last + 1, kind=kind, body=dict(body)))
            same = [q for q in items if q.kind == kind]
            drop = {q.n for q in same[:max(0, len(same) - per_kind)]}
            self._queue_put(last + 1, [q for q in items if q.n not in drop])

    def queue_head(self) -> Queued | None:
        _last, items = self._queue()
        return items[0] if items else None

    def queue_pop(self, n: int) -> None:
        """Слово с номером `n` ушло — снять (вытесненное или сброшенное тем временем — ничего)."""
        with self.tx():
            last, items = self._queue()
            left = [q for q in items if q.n != n]
            if len(left) != len(items):
                self._queue_put(last, left)

    def queue_clear(self) -> int:
        with self.tx():
            _last, items = self._queue()
            if items:
                self._put(QUEUE, {})
            return len(items)

    # ── поломки доставок ─────────────────────────────────────────────────────
    def retry(self) -> dict[str, Json]:
        return self._json(RETRY)

    def retry_put(self, value: Mapping[str, Json]) -> None:
        self._put(RETRY, value)

    # ── запись намерения передачи копии ─────────────────────────────────────
    def relay(self) -> tuple[str, dict[str, Json]]:
        """Запись как она есть (для сверки «всё ещё та») и разобранной; нет — `("", {})`."""
        raw = self._state.get(RELAY) or ""
        return raw, self._json(RELAY) if raw else {}

    def relay_put(self, tid: str, at: str) -> str:
        """Записать (в транзакции вызывающего); ответ — записанное значение."""
        self._put(RELAY, {"id": tid, "at": at})
        return self._state.get(RELAY) or ""

    def relay_drop(self, was: str) -> bool:
        """Снять, только если запись всё ещё `was` (в транзакции вызывающего): иначе её уже сняли или заменили."""
        if (self._state.get(RELAY) or "") != was:
            return False
        self._put(RELAY, {})
        return True


__all__ = ["MODULE", "OWNER", "QUEUE", "Queued", "RELAY", "RETRY", "SERVER", "Store", "table_of"]
