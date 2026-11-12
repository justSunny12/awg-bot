"""own.py — свои списки, общие для всех шлюзов: канон, слияние правок, ответы, строка карточки.

Тело — у модуля канала агента (`agent/slots/own/_own.py`, ответы шлюза —
`agent/slots/chan/_acks.py`); здесь прежние имена методов и ключей.
"""
from __future__ import annotations

import secrets  # noqa: F401  — прежнее имя: тесты подменяют `own.secrets.token_hex` (поколение канона)

from .common import chan


class OwnListsMixin:
    # ── свои списки, общие для всех шлюзов ──
    _GWLINK_OWN_KEY = "gwlink_own_lists"     # канон: {"gen", "ver", "items": {домен: [вид, слот, время]}}
    _GWLINK_OWN_UPTO_KEY = "gwlink_own_upto" # «<run> <n>» — последнее разобранное событие слота
    _GWLINK_OWN_ACK_KEY = "gwlink_own_ack"   # ответ слота на канон: {ok, hash, n, at, error}
    _GWLINK_OWN_REJ_KEY = "gwlink_own_rej"   # что из последнего пакета слота отвергнуто: [[домен, причина]]
    _GWLINK_OWN_CAP_KEY = "gwlink_own_cap"   # «1»/«0» — назвал ли агент own_hash в hello (знает ли синхронизацию)

    def gwlink_own_hello_in(self, slot_id: int, capable: bool) -> None:
        chan(self).own_hello_in(slot_id, capable)

    def gwlink_own_canon(self) -> dict:
        return chan(self).own_canon()

    def _gwlink_own_upto(self, slot_id: int) -> list:
        return chan(self).own_upto(slot_id)

    def gwlink_own_in(self, slot_id: int, run: str, events) -> bool:
        """События слота → канон. True — канон изменился."""
        return chan(self).own_in(slot_id, run, events)

    def gwlink_own_for(self, gw) -> tuple[str, dict]:
        """(отпечаток для слота, тело own_set)."""
        return chan(self).own_for(gw)

    def gwlink_own_ack_in(self, slot_id: int, body: dict) -> None:
        chan(self).own_ack_in(slot_id, body)

    def gwlink_hello_ack_in(self, key: str, slot_id: int, digest: str) -> None:
        """Агент назвал в hello отпечаток, совпавший с каноном: это подтверждение."""
        chan(self).hello_ack_in(key, slot_id, digest)

    def gwlink_own_hello_ack(self, slot_id: int, digest: str) -> None:
        chan(self).own_hello_ack(slot_id, digest)

    def gwlink_peer_services_hello_ack(self, slot_id: int, digest: str) -> None:
        chan(self).peer_services_hello_ack(slot_id, digest)

    def gwlink_own_ack(self, slot_id: int) -> dict:
        return chan(self).own_ack(slot_id)

    def gwlink_own_card(self, gw) -> dict:
        """Строка карточки слота: числа канона и что с ним на шлюзе."""
        return chan(self).own_card(gw)
