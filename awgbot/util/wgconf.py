"""wgconf — разбор и рендер конфигов переехал в `awgbot/common/wgconf.py` (его
читают и core, и прежний процесс: один белый список `install/gw-wg-allow.list`).
Здесь — прежнее имя для импортов прежнего процесса и тестов и `pubkey_of`
(сторонняя криптобиблиотека: в `common` сторонних пакетов нет) — это
`pubkey_or_empty` ядра агента `awgbot/agent/kernel/keys.py`, тот же объект;
уйдёт с `util/` на этапе 5."""
from __future__ import annotations

from awgbot.common.wgconf import (ALLOW_LIST, Allow, Conf, KINDS, SECTIONS, STAMP_RE, WgConfError, allow, allowed_ips_want, canonical, check_allowed_ips, check_keys, drop_keys, is_pubkey, norm, parse, render, set_value, split_list)
from awgbot.agent.kernel.keys import pubkey_or_empty as pubkey_of

__all__ = ["ALLOW_LIST", "Allow", "Conf", "KINDS", "SECTIONS", "STAMP_RE", "WgConfError", "allow", "allowed_ips_want", "canonical", "check_allowed_ips", "check_keys", "drop_keys", "is_pubkey", "norm", "parse", "pubkey_of", "render", "set_value", "split_list"]

