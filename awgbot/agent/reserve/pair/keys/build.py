"""build.py — сборка ключей пары (`pair/keys`): `Keys` и чистые ящики `Boxes`.

    keys = pair.keys.build.build(kernel, state, host, store, clock, guest_k=None)
    boxes = pair.keys.build.boxes()

Аргументы `build` — по договору: `kernel` — `kernel.db.Kernel` рабочей базы (транзакции «прочитал — изменил —
записал» и чтение-снимок); `state` — `kernel.state.State` таблицы `st_reserve` (ключи `rsv_keys`, `rsv_code`) над
тем же ядром; `host` — `pair.api.PairHost` (зовётся только `keys(iface)`); `store` — `pair.store.api.PairStore`
(зовётся только `link()`); `clock` — `kernel.clock.Clock` (момент отметки `Exposure`); `guest_k` — у сборки
гостевого экземпляра источник `K` из его хранилища (у сервера — `None`: `K` из `rsv_keys`). Ответ исполняет
`pair.keys.api.Keys`; `boxes()` — `pair.keys.api.Boxes` (без аргументов: ящики чистые).

Шов сверх договора (необязательный, ключевой): `rand(n) -> bytes` — случайность для `M`, `K`, прямой кода,
многочлена кворума и нонсов ящиков и конвертов (по умолчанию `secrets.token_bytes`); подставная даёт повторяемые
ключи, форма записей от неё не зависит.

Что нужно знать сверх договора:
- запись с курсором вызывающего (`init`, `renew`, `new_k`, `drop`) — вложенная транзакция ядра того же потока:
  ложится с фиксацией вызывающего, после её отката чтения отдают прежнее; без курсора — своя транзакция с замком
  записи с первой строки. Замок не взят или запись не легла — `KeysError("store")`; следующий вызов пишет как прежде;
- `execute(op, key)`: исход — `Event("effect:keys", KeysDone)`; повтор того же ключа (и после перезапуска процесса)
  — прежний исход без записи: исходы последних 32 ключей помнятся в `rsv_keys` той же записью, что и само действие;
  без ключей (пары нет) — исход с `renewed=False` и нулевыми поколениями, не исключение;
- `rsv_code` в копию не идёт: без этой записи (сервер восстановлен из копии) `code()` пусто, `code_box()` — `None`,
  а `renew(…)` заводит новую прямую кода при любом `code`;
- ключи событий не выпускают;
- `channel_key()`: ключ канала пары `wire.keys.pair_key` от общего ключа линка, нет его — от закрытого ключа своей
  стороны; `link_print()` — 16 знаков hex (8 байт SHA-256 с персонализацией от закрытого и общего ключей линка);
  есть ли линк — решает только `store.link()`; любой отказ службы хоста (`HostRefused`, в том числе «линк
  неизвестен») или ключ не base64 — `KeysError("link")`;
- форма записей — строгая: незнакомое поле — `KeysError("store")` при чтении.
"""
from __future__ import annotations

import secrets
from typing import Callable

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.pair.api import PairHost
from awgbot.agent.reserve.pair.keys import api
from awgbot.agent.reserve.pair.keys.boxes import Boxes
from awgbot.agent.reserve.pair.keys.crypto import Rand
from awgbot.agent.reserve.pair.keys.keys import Keys
from awgbot.agent.reserve.pair.store.api import PairStore


def build(kernel: Kernel, state: State, host: PairHost, store: PairStore, clock: Clock, *,
          guest_k: Callable[[], bytes | None] | None, rand: Rand = secrets.token_bytes) -> api.Keys:
    return Keys(kernel, state, host, store, clock, guest_k=guest_k, rand=rand)


def boxes() -> api.Boxes:
    return Boxes()


__all__ = ["boxes", "build"]
