"""pairtoken — приглашение в пару серверов переехало в `awgbot/common/pairtoken.py`
(только стандартная библиотека и общий кадр токенов `common/tokenwire`). Здесь —
прежнее имя для импортов прежнего процесса и тестов: те же объекты, не копии;
уйдёт вместе с `util/`."""
from __future__ import annotations

from awgbot.common.pairtoken import FORMAT, PREFIX, PairToken, TokenError, decode, encode, find
from awgbot.common.pairtoken import _DAMAGED, _FIXED  # noqa: F401

__all__ = ["FORMAT", "PREFIX", "PairToken", "TokenError", "decode", "encode", "find"]
