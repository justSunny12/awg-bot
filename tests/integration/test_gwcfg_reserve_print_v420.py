"""Сервер сравнивает раздел reserve со снимком агента 4.2.0 (domain/services/
gwchannel/cfg.py: gwcfg_diff): агент 4.2.0 кладёт в отпечаток всё, кроме имени
второго сервера (`peer_name`), — такой отпечаток при том же разделе —
совпадение, а не расхождение; отпечаток с иным содержимым — по-прежнему
расхождение; агент новой версии (с именем) — совпадение по полному отпечатку.

Цена ошибки: карточка шлюза 4.2.0 держит «расходится с выданной … применятся
сами» вечно, хотя шлюз документ применил; ослабленное сравнение, принявшее за
совпадение раздел с другим конфигом линка, — линк к резерву на прежних ключах.
"""
from __future__ import annotations

import pytest

from awgbot.domain import gwcfg

from tests.integration import test_gwcfg_delivery as _d
from awgbot.domain.services.gwchannel.common import chan

pytestmark = pytest.mark.integration
host, slot = _d.host, _d.slot
__all__ = ["host", "slot"]

_CONF = ("[Interface]\nAddress = 10.99.97.2/30\nPrivateKey = DUMMY-priv\nTable = off\n\n"
         "[Peer]\nPublicKey = DUMMY-pub\nPresharedKey = DUMMY-psk\nAllowedIPs = 10.99.97.1/32\n"
         "Endpoint = 198.51.100.7:45001\nPersistentKeepalive = 25\n")


def _section(**over) -> dict:
    sec = {"self": "203.0.113.10", "name": "Alpha", "peer_name": "Beta", "slot": 1, "state": "idle", "move": 2,
           "record": "vpn-a.example.org", "peer_host": "198.51.100.7", "chan": 8791, "tg": False, "link": {"conf": _CONF}}
    sec.update(over)
    return sec


def _doc(services, slot, sec: dict) -> dict:
    doc = services.gwcfg_doc(slot)
    return {**doc, "sections": {**doc["sections"], "reserve": sec}, "prints": {**doc["prints"], "reserve": gwcfg.reserve_print(sec)}}


def test_the_v420_agent_print_without_the_peer_name_is_not_a_difference(services, slot):
    sec = _section()
    doc = _doc(services, slot, sec)
    old = gwcfg.reserve_print({**sec, "peer_name": ""})
    assert old != doc["prints"]["reserve"], "условие: отпечатки агента 4.2.0 и сервера разные"
    assert "reserve" not in chan(services).cfg.diff(slot, doc, _d._have(services, reserve=old))


def test_the_full_print_of_the_new_agent_is_not_a_difference(services, slot):
    doc = _doc(services, slot, _section())
    assert "reserve" not in chan(services).cfg.diff(slot, doc, _d._have(services, reserve=doc["prints"]["reserve"]))


def test_another_section_on_the_gateway_is_still_a_difference(services, slot):
    doc = _doc(services, slot, _section(move=3))
    stale = gwcfg.reserve_print({**_section(move=2), "peer_name": ""})
    assert "reserve" in chan(services).cfg.diff(slot, doc, _d._have(services, reserve=stale)), \
        "раздел другого номера переезда принят за совпадение"
