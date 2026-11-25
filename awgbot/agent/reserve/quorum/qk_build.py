"""qk_build.py — сборка стороны ключей кворума.

    side = build_qk(engine, kernel, state, keys, session, store, slots, clock, mono)

`engine` — движок автоматов: сборка регистрирует в нём исполнителя действий `QKeysSync` и `QKeysDrop` (больше стороне
от движка ничего не нужно); `kernel` — ядро рабочей базы; `state` — шов состояния таблицы `st_reserve` над тем же
ядром (ключ `rsv_qkeys`); `keys` — ключи пары (`shares`, `code_box`, `info`, `marked`, `mark`); `session` — слова
второму серверу (`say`); `store` — строка пары (своя линия — по роли); `slots` — `channel_touch`; `clock` — момент
отметки «сказано»; `mono` — монотонные секунды срока повтора. Потоков и тактов сборка не открывает: `tick`,
`session_new`, `unpaired`, `ok_in`, `gw_snap`, `point` зовёт общая сборка кворума.
"""
from __future__ import annotations

from typing import Callable

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.table import Call, Event
from awgbot.agent.reserve.pair.keys.api import Keys
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.quorum.model import QKeysDrop, QKeysSync
from awgbot.agent.reserve.quorum.qk_side import QkSide
from awgbot.agent.reserve.session.api import Session
from awgbot.agent.slots import api as slots_api


def build_qk(engine: Engine, kernel: Kernel, state: State, keys: Keys, session: Session, store: PairStore,
             slots: slots_api.Api, clock: Clock, mono: Callable[[], float]) -> QkSide:
    side = QkSide(kernel, state, keys, session, store, slots, clock, mono)

    def run(effect: object, key: str) -> Event:
        op = effect.op if isinstance(effect, Call) else effect   # движок отдаёт действие целиком — `Call(op)`
        if not isinstance(op, (QKeysSync, QKeysDrop)):
            raise TypeError(f"не действие ключа кворума: {type(op).__name__}")
        return side.execute(op, key)

    engine.executor(QKeysSync, run)
    engine.executor(QKeysDrop, run)
    return side


__all__ = ["build_qk"]
