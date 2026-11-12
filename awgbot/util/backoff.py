"""backoff — разброс сроков сетевых задач переехал в `awgbot/common/backoff.py`
(только стандартная библиотека: его берёт и кворум в common). Здесь — прежнее
имя для импортов прежнего процесса и тестов: те же объекты, не копии; уйдёт
вместе с `util/`.

`random` — тот же модуль стандартной библиотеки, что у `common/backoff`:
тесты подменяют `backoff.random.uniform` через это имя, и подмена доходит до
`jitter` на новом месте."""
from __future__ import annotations

import random  # noqa: F401

from awgbot.common.backoff import RECONNECT_S, backoff_delay, jitter

__all__ = ["RECONNECT_S", "jitter", "backoff_delay"]
