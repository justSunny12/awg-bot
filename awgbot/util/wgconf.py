"""wgconf — разбор и рендер конфигов переехал в `awgbot/common/wgconf.py` (его
читают и core, и прежний процесс: один белый список `install/gw-wg-allow.list`).
Здесь — прежнее имя для импортов прежнего процесса и тестов и `pubkey_of`
(сторонняя криптобиблиотека: в `common` сторонних пакетов нет, а публичный
ключ из приватного нужен только прежнему процессу); уйдёт с `util/` на этапе 5."""
from __future__ import annotations

from awgbot.common.wgconf import (ALLOW_LIST, Allow, Conf, KINDS, SECTIONS, STAMP_RE, WgConfError, allow, allowed_ips_want, canonical, check_allowed_ips, check_keys, drop_keys, is_pubkey, norm, parse, render, set_value, split_list)

__all__ = ["ALLOW_LIST", "Allow", "Conf", "KINDS", "SECTIONS", "STAMP_RE", "WgConfError", "allow", "allowed_ips_want", "canonical", "check_allowed_ips", "check_keys", "drop_keys", "is_pubkey", "norm", "parse", "pubkey_of", "render", "set_value", "split_list"]


def pubkey_of(private_b64: str) -> str:
    """Публичный ключ WireGuard из приватного (X25519, как `awg pubkey`); не
    ключ — пусто. Без вызова awg: на ВПС и в тестах его может не быть."""
    import base64
    try:
        raw = base64.b64decode(str(private_b64 or "").strip(), validate=True)
        if len(raw) != 32:
            return ""
        from nacl.public import PrivateKey
        return base64.b64encode(bytes(PrivateKey(raw).public_key)).decode()
    except Exception:                                      # noqa: BLE001 — мусор на входе: «не ключ»
        return ""
