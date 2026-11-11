"""joinsas — код подтверждения сопряжения и ключ сопряжения переехали в
`awgbot/agent/kernel/joinsas.py` (PyNaCl — поэтому в ядро агента, а не в
common). Здесь — прежнее имя для импортов прежнего процесса и тестов: те же
объекты, не копии; уйдёт вместе с `util/`."""
from __future__ import annotations

from awgbot.agent.kernel.joinsas import (ALPHABET, LENGTH, PAIR_KEY_TAG, PAIR_SAS_TAG, code, new_pair, normalize,
                                         pair_key, same, seal, shared, show, unseal)
from awgbot.agent.kernel.joinsas import _DROP, _FIX, _KEY_TAG, _SAS_TAG  # noqa: F401

__all__ = ["ALPHABET", "LENGTH", "PAIR_KEY_TAG", "PAIR_SAS_TAG", "code", "new_pair", "normalize", "pair_key",
           "same", "seal", "shared", "show", "unseal"]
