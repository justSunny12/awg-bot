"""wgkeys — ключи и обфускация AmneziaWG переехали в `awgbot/agent/kernel/keys.py`
(их зовут и модули агента, которым util недоступен; PyNaCl в common не берут).
Здесь — прежнее имя для импортов прежнего процесса и тестов: те же объекты, не
копии; уйдёт вместе с `util/`."""
from __future__ import annotations

from awgbot.agent.kernel.keys import OBF_KEYS, keypair, obfuscation, psk, pubkey_of

__all__ = ["OBF_KEYS", "keypair", "obfuscation", "psk", "pubkey_of"]
