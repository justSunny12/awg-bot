"""pairproto — словарь сообщений канала пары и гостевого канала переехал в
`awgbot/common/pairproto.py` (только стандартная библиотека: его разбирают обе
роли), ключи подписи каналов — в `awgbot/agent/kernel/chankeys.py` (PyNaCl).
Здесь — прежнее имя для импортов прежнего процесса и тестов: те же объекты, не
копии; уйдёт вместе с `util/`.

Нарезка шифротекста на части (`chunks`) осталась здесь: тесты подменяют потолки
`MAX_BLOB` и `MAX_CHUNKS` на этом модуле, и нарезка читает их из его глобалов в
момент вызова — так подмена доходит и до неё, и до вызывающих, читающих
`pairproto.MAX_CHUNKS`. Значения потолков — те же объекты, что в common."""
from __future__ import annotations

from awgbot.agent.kernel.chankeys import guest_key, pair_key
from awgbot.agent.kernel.chankeys import _GUEST_TAG, _PAIR_TAG  # noqa: F401
from awgbot.common.pairproto import (ACCEPTOR, BOTH, CHUNK_BYTES, DEFAULT_PAIR_PORT, GATEWAY, GUEST_EXTRA, GUEST_EXTRA_KINDS,
                                     GUEST_KINDS,
                                     GUEST_PROTO, INVITER, JRN_KINDS, MAX_BLOB, MAX_CHUNKS, MAX_HOST, MAX_LINE,
                                     MAX_LIST, MAX_NAME, MAX_REASON, OPTIONAL, PAIR_KINDS, PAIR_OPTIONAL, PAIR_PROTO,
                                     RESERVE, UNKNOWN_LOG_MAX, ProtocolError, UnknownKind, check, first_unknown, kinds_for,
                                     pair_hosts)
from awgbot.common.pairproto import _B, _D, _I, _L, _S, _SIDES  # noqa: F401

__all__ = ["ACCEPTOR", "BOTH", "CHUNK_BYTES", "DEFAULT_PAIR_PORT", "GATEWAY", "GUEST_EXTRA", "GUEST_EXTRA_KINDS",
           "GUEST_KINDS", "GUEST_PROTO",
           "INVITER", "JRN_KINDS", "MAX_BLOB", "MAX_CHUNKS", "MAX_HOST", "MAX_LINE", "MAX_LIST", "MAX_NAME",
           "MAX_REASON", "OPTIONAL", "PAIR_KINDS", "PAIR_OPTIONAL", "PAIR_PROTO", "RESERVE", "UNKNOWN_LOG_MAX", "ProtocolError",
           "UnknownKind", "check", "chunks", "first_unknown", "guest_key", "kinds_for", "pair_hosts", "pair_key"]


def chunks(blob_hex: str) -> list[str]:
    """Шифротекст (hex) частями по CHUNK знаков; больше MAX_CHUNKS — ProtocolError."""
    parts = [blob_hex[i:i + MAX_BLOB] for i in range(0, len(blob_hex), MAX_BLOB)] or [""]
    if len(parts) > MAX_CHUNKS:
        raise ProtocolError("тело длиннее предела частей")
    return parts
