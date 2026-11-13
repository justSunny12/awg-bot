"""tokenwire — общий кадр строковых токенов переехал в `awgbot/common/tokenwire.py`
(только стандартная библиотека; его возьмут модули агента, которым util
недоступен). Здесь — прежнее имя для импортов прежнего процесса и тестов: те же
объекты, не копии; уйдёт вместе с `util/`."""
from __future__ import annotations

from awgbot.common.tokenwire import (DAMAGED, FORMAT, HOST_RE, NEWER, NOT_OURS, OBF_LEN, SUM, TokenError, find,
                                     host_ok, obfuscation, pack_host, pack_obf, unpack_host, unpack_obf, unwrap,
                                     version_bytes, version_str, wrap)
from awgbot.common.tokenwire import _B64, _sum  # noqa: F401

__all__ = ["DAMAGED", "NEWER", "NOT_OURS", "FORMAT", "HOST_RE", "OBF_LEN", "SUM", "TokenError", "find", "host_ok",
           "obfuscation", "pack_host", "pack_obf", "unpack_host", "unpack_obf", "unwrap", "version_bytes", "version_str", "wrap"]
