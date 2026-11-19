"""build.py — сборка хранилища строки пары и месячного итога трафика через второй сервер (`pair/store`).

    store = pair.store.build.build(kernel)

`kernel` — `kernel.db.Kernel` рабочей базы; ответ исполняет `pair.store.api.PairStore`. Шагов старта, тактов,
событий и портов нет. Таблицы подпакета — `pair.store.schema.TABLES` (их собирает схема модуля резерва вместе
с прочими таблицами резерва); база без них (роль без резерва) читается как «пары нет».

Что нужно знать сверх договора:
- записи строки пары (`peer_new`, `peer_put`, `peer_drop`) — только курсором открытой транзакции вызывающего
  (`with kernel.tx(...) as cur`); после отката этой транзакции чтения отдают прежнее. Своей транзакции они не
  открывают и ничего не фиксируют сами;
- `month_put(None, …)` открывает свою транзакцию под именем модуля `reserve`; с курсором — пишет в транзакцию
  вызывающего. Повтор того же месяца и направления заменяет строку;
- моменты (`Peer.created`, `MonthRow.at`) ставит запрос часами хоста — подставные часы ядра на них не действуют;
  форма — момент хранения со смещением пояса хранения (`kernel.clock.STORE_TZ`), как у `Clock.moment`;
- `addrs()`: принявший — первый хост /30, пригласивший — второй (`wire.pair.words.pair_hosts`); `cidr` не /30
  IPv4 — `None`.
"""
from __future__ import annotations

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.pair.store.store import Store


def build(kernel: Kernel) -> PairStore:
    return Store(kernel)


__all__ = ["build"]
