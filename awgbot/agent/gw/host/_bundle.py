"""_bundle.py — метка выпуска файла конфигурации, токен пометки, статус пометки.

Метку выпуска применённого файла первого применения (ISSUED_AT) хранят база
агента и обвязка; её двигает и смена ключей линка: прежние файлы несут
прежние ключи, и скрипт обвязки откажет им при ручном запуске.
"""
from __future__ import annotations

from pathlib import PurePath
from typing import TYPE_CHECKING

from awgbot.agent.gw.host.keys import _BUNDLE_ISSUED_KEY, log

if TYPE_CHECKING:
    from awgbot.agent.gw.host.ops import Host


def bundle_issued_applied(h: "Host") -> int:
    """Метка выпуска применённого — старшая из базы агента и файла обвязки
    (его пишет и скрипт обвязки, когда файл запускают руками)."""
    try:
        on_disk = int((h.p.files.read(f"{h.p.guard.GW_ETC}/issued_at") or "").strip() or 0)
    except (OSError, ValueError):
        on_disk = 0
    return max(int(h.p.db.get_state(_BUNDLE_ISSUED_KEY) or 0), on_disk)


def bundle_issued_raise(h: "Host", ts: int) -> None:
    """Применённое — не старее ts: файл, выпущенный раньше, отвергнет
    скрипт обвязки при ручном запуске. Двигается после смены ключей линка
    (прежние файлы несут прежние ключи)."""
    ts = int(ts)
    if ts <= h.p.hooks.bundle_issued_applied():
        return
    h.p.db.set_state(_BUNDLE_ISSUED_KEY, str(ts))
    try:
        h.p.files.write_private(str(PurePath(h.p.guard.GW_ETC) / "issued_at"), f"{ts}\n")
    except OSError as e:
        log.warning("gateway: метка выпуска не записана в обвязку: %s", e)


def gateway_claim_if_needed(h: "Host") -> str | None:
    """Токен пометки для канала, если шлюз в основном боте не помечен; иначе
    None. Без побочных эффектов: статус — последний, что записал скрипт
    обвязки, ключ аплинка — с машины. Ручная пересылка остаётся как была:
    канал лишь избавляет человека от копирования сообщения между чатами."""
    if h.p.hooks.gateway_mark_status() not in ("unmarked", "foreign", "unconfirmed"):
        return None
    _iface, pub = h.p.guard.uplink_pubkey()
    if not pub:
        return None
    try:
        return h.p.hooks.gateway_claim_message(pub)
    except (OSError, ValueError) as e:
        log.warning("gateway: claim для канала не собран: %s", e)
        return None


def gateway_mark_status(h: "Host") -> str:
    """Помечен ли шлюз: решение скрипта обвязки при последнем прогоне
    (gateway.status — пишется каждым применением и реассертом). Файла нет
    или значение непонятное — честный «?»: запись в базе клал только итог
    применения снятого файла перевыпуска, и она застыла."""
    live = (h.p.guard.script_status().get("GW_STATUS") or "").strip()
    return str(live) if live in ("unmarked", "confirmed", "foreign", "unconfirmed") else "?"
