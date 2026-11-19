"""build.py — сборка ключей пары (`pair/keys`): `Keys` и чистые ящики `Boxes`.

    keys = pair.keys.build.build(state, host, store, events, clock, guest_k=None,
                                 pkg_m_gen=lambda: …, dns_auto=lambda: …)
    boxes = pair.keys.build.boxes()

Аргументы `build` — по договору: `state` — `kernel.state.State` таблицы `st_reserve` (ключ `rsv_keys`); `host` —
`pair.api.PairHost` (зовётся только `keys(iface)`); `store` — `pair.store.api.PairStore` (только `link()` и
`peer_name()`); `events` — выпуск событий ядра (`kernel.events.Emitter`); `clock` — `kernel.clock.Clock`
(момент отметки `Exposure`); `guest_k` — у сборки гостевого экземпляра источник `K` из его хранилища (у сервера —
`None`: `K` из `rsv_keys`). Ответ исполняет `pair.keys.api.Keys`; `boxes()` — `pair.keys.api.Boxes`.

Швы сверх договора (все необязательные, ключевые):
- `rand(n) -> bytes` — случайность: `M`, `K`, прямая кода, многочлен кворума и нонсы ящиков и конвертов (по
  умолчанию `secrets.token_bytes`); подставная даёт повторяемые ключи, форма записи от неё не зависит;
- `pkg_m_gen() -> int` — поколение `M` второй стороны из принятого у меня пакета (`package.received().m_gen`, нет
  пакета — 0): по нему действие `KeysExposed` ставит отметку `st.exposed`. Не задан — 0: действие отметки не
  ставит (исход `exposed` без смены поколения);
- `dns_auto() -> bool` — запись DNS сейчас меняется автоматически (провайдер записи задан): после нового поколения
  по `KeysForeign` — событие `evt_reserveSwitch_dns_token_rotation_needed{peer}`. Не задан — события нет.

Что нужно знать сверх договора:
- запись с курсором вызывающего (`init`, `renew`, `new_k`, `drop`) ложится в его транзакцию потока: шов
  состояния вкладывается в уже открытую транзакцию ядра; после её отката чтения отдают прежнее;
- `execute(op, key)`: исход — `Event("effect:keys", KeysDone)`; повтор того же ключа — прежний исход без записи
  (помнятся исходы последних 32 ключей — в той же строке `rsv_keys`, той же записью, что и само действие); без
  ключей (пары нет) — исход с `renewed=False` и нулевыми поколениями, не исключение; `KeysNewK` — `renewed=True`
  (сменилось поколение `K`); `KeysExposed` — всегда `renewed=False`; событие о токене DNS — после записи;
- `KeysForeign(own_go, by_code)`: `own_go` — «`go` отдавал я сам»; новое поколение — при `own_go=False` или при
  отметке `Exposure` текущего поколения; новый код — при `by_code` или отметке «по коду»; иначе ничего;
- `renew(code=False)` прямую кода и момент показа кода не трогает (ящик кода — вокруг нового `M`); с `code=True`
  — новая прямая, поколение кода +1, момент показа пуст;
- `exposed_in(st.exposed)` ставит отметку с причиной `foreign_open` («по коду» раньше «по точкам»);
- `channel_key()`: ключ канала пары `wire.keys.pair_key` от общего ключа линка, нет его — от закрытого ключа своей
  стороны; `link_print()` — 16 знаков hex (8 байт SHA-256 с персонализацией от закрытого и общего ключей линка);
  отказ службы хоста (`HostRefused`) или ключ не base64 — `KeysError("link")`;
- форма `rsv_keys` — строгая: незнакомое поле — `KeysError("store")` при чтении; отказ записи — `KeysError("store")`.
"""
from __future__ import annotations

import secrets
from typing import Callable

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.pair.api import PairHost
from awgbot.agent.reserve.pair.keys import api
from awgbot.agent.reserve.pair.keys.boxes import Boxes
from awgbot.agent.reserve.pair.keys.crypto import Rand
from awgbot.agent.reserve.pair.keys.keys import Keys
from awgbot.agent.reserve.pair.store.api import PairStore


def build(state: State, host: PairHost, store: PairStore, events: Emitter, clock: Clock, *,
          guest_k: Callable[[], bytes | None] | None, rand: Rand = secrets.token_bytes,
          pkg_m_gen: Callable[[], int] | None = None, dns_auto: Callable[[], bool] | None = None) -> api.Keys:
    return Keys(state, host, store, events, clock, guest_k=guest_k, rand=rand, pkg_m_gen=pkg_m_gen,
                dns_auto=dns_auto)


def boxes() -> api.Boxes:
    return Boxes()


__all__ = ["boxes", "build"]
