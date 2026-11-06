"""Пиры-зонды кворума и второй адрес интерфейса: порядок.

Адреса пиров-зондов лежат в сети ответчика (второй строки `Address` awg0), а
core кладёт пиру только адрес из сетей самого интерфейса. Поэтому адрес
ответчика ставится ДО пиров-зондов, а снимается ПОСЛЕ них; отказ постановки
адреса остальной проход не срывает (лишние зонды сняты, добавление пробуется,
исключение наружу не уходит).

Цена ошибки: адрес после пиров — на чистом awg0 core отказывает каждому
пиру-зонду, и до следующего такта (а после перезапуска — каждый раз) ни один
шлюз не голосует; адрес, снятый раньше пиров, оставляет в конфиге пиров вне
сетей интерфейса. Исключение из прохода роняет такт кворума целиком.

Хост — подмены `_reserve_quorum_common` (настоящие add_peer/remove_peer
через core); вызовы четырёх функций интерфейса записываются поверх настоящих.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.infra import awg
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_quorum_common as qc

pytestmark = pytest.mark.integration
rsv = rc.rsv
quo = qc.quo

NAMES = ("ensure_second_address", "drop_second_address", "add_peer", "remove_peer")


def _record(monkeypatch, *, fail: str = "") -> list[str]:
    """Журнал вызовов поверх настоящих функций; `fail` — какая отказывает."""
    calls: list[str] = []
    for name in NAMES:
        real = getattr(awg, name)

        def wrap(*a, _real=real, _name=name, **k):
            calls.append(_name)
            if _name == fail:
                raise awg.AwgError(f"{_name}: отказ для теста")
            return _real(*a, **k)
        monkeypatch.setattr(awg, name, wrap)
    return calls


def test_the_responder_address_goes_before_any_probe_peer(quo, monkeypatch):
    calls = _record(monkeypatch)
    m = quo.reserve_quorum_refresh()
    quo.reserve_probes_refresh(m)
    quo.reserve_probe_peers_sync(m)
    assert "add_peer" in calls, f"сценарий не тот: пиров-зондов не добавлялось: {calls}"
    assert calls.index("ensure_second_address") < calls.index("add_peer"), \
        f"адрес ответчика поставлен после пиров-зондов: {calls}"
    assert "drop_second_address" not in calls, calls


def test_on_a_clean_interface_every_probe_peer_lands(quo):
    """Чистый awg0 (адреса ответчика нет): все пиры-зонды встают за один
    проход — core принял их, потому что сеть ответчика уже на интерфейсе."""
    assert quo.awg_host.addresses() == ["10.8.1.1/24"], "сценарий не тот: адрес ответчика уже стоит"
    m = quo.reserve_quorum_refresh()
    quo.reserve_probes_refresh(m)
    quo.reserve_probe_peers_sync(m)
    nodes = quo.reserve_probes()["a"]["nodes"]
    peers = quo.awg_host.peers()
    missing = [n for n, rec in nodes.items() if rec.get("pub") and rec["pub"] not in peers]
    assert missing == [], f"пиры-зонды не встали за первый проход: {missing}"


def test_without_members_the_address_goes_after_every_probe_peer(quo, monkeypatch):
    m = quo.reserve_quorum_refresh()
    quo.reserve_probes_refresh(m)
    quo.reserve_probe_peers_sync(m)
    calls = _record(monkeypatch)
    quo.reserve_probe_peers_sync(None)
    assert calls.count("remove_peer") >= 1 and "drop_second_address" in calls, calls
    last_remove = len(calls) - 1 - calls[::-1].index("remove_peer")
    assert last_remove < calls.index("drop_second_address"), f"адрес ответчика снят раньше пиров-зондов: {calls}"
    assert "ensure_second_address" not in calls and "add_peer" not in calls, calls
    assert quo.awg_host.addresses() == ["10.8.1.1/24"], quo.awg_host.addresses()


def test_a_failed_address_does_not_break_the_pass(quo, monkeypatch, caplog):
    """Адрес не встал — проход идёт дальше: лишний пир-зонд снят, добавление
    каждого нужного пробуется (core откажет — это предупреждение, а не
    исключение из такта), отказ адреса — строка журнала."""
    m = quo.reserve_quorum_refresh()
    quo.reserve_probes_refresh(m)
    want = [rec["pub"] for rec in quo.reserve_probes()["a"]["nodes"].values() if rec.get("pub")]
    calls = _record(monkeypatch, fail="ensure_second_address")
    with caplog.at_level(logging.WARNING):
        quo.reserve_probe_peers_sync(m)                    # не бросает
    assert calls.count("add_peer") == len(want), f"добавление пиров-зондов сорвано отказом адреса: {calls}"
    assert "второй адрес интерфейса" in caplog.text, caplog.text
    assert quo.awg_host.addresses() == ["10.8.1.1/24"]
    peers = quo.awg_host.peers()
    assert qc.USER1_PUB in peers and qc.USER2_PUB in peers, "пользователи тронуты"


def test_a_failed_address_does_not_keep_a_stale_probe(quo, monkeypatch):
    m = quo.reserve_quorum_refresh()
    quo.reserve_probes_refresh(m)
    quo.reserve_probe_peers_sync(m)
    from awgbot.util import wgkeys
    stale = wgkeys.keypair()[1]
    quo.awg_host.text = quo.awg_host.text + f"\n[Peer]\nPublicKey = {stale}\nAllowedIPs = 169.254.88.9/32\n"
    _record(monkeypatch, fail="ensure_second_address")
    quo.reserve_probe_peers_sync(m)
    assert stale not in quo.awg_host.peers(), "лишний пир-зонд остался, когда адрес не встал"
