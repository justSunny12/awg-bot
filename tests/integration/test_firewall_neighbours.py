"""Соседи действий фильтра входа над прежним слоем: операция модуля сама зовёт
доставку каналом шлюзам и «SMB в туннеле» — и вызванная мимо прежней обёртки
(как её позовёт провод), и через прежние имена из чата. Соседи зовутся мимо
актора действия, как их звала обёртка, — после него.

Цена ошибки: экран, переведённый на провод, правит список входа, а шлюзы узнают о
новом адресе администратора только тактом; фильтр выключили по проводу, а записи
«SMB в туннеле» остались видны всем пользователям; сосед, позванный от имени
нажавшего, проверяет права, которых у обёртки не спрашивали.
"""
from __future__ import annotations

import pytest

from awgbot.infra import nftguard

pytestmark = pytest.mark.integration

A, B = "203.0.113.7", "198.51.100.9"


@pytest.fixture()
def fw(services, monkeypatch):
    """Служба хоста — на уровне порта модуля; настройки — в памяти; соседи — записью вызова
    вместе с актором, от имени которого их позвали."""
    from awgbot.common import settings
    from awgbot.core.fw.model import HostPut, HostState
    from awgbot.domain.services import agentports_firewall, agentwire
    store = {"app.firewall.enabled": False, "app.firewall.ssh_allow": []}
    seen: list = []
    monkeypatch.setattr(settings, "get", lambda k, d=None: store.get(k, d))
    monkeypatch.setattr(settings, "get_bool", lambda k, d=False: bool(store.get(k, d)))
    monkeypatch.setattr(settings, "set_value", lambda k, v: store.__setitem__(k, v) or [k])
    monkeypatch.setattr(nftguard, "enabled", lambda: bool(store["app.firewall.enabled"]))
    monkeypatch.setattr(nftguard, "wan_ifaces", lambda: [])
    monkeypatch.setattr(nftguard, "_resolve", lambda name: [])
    monkeypatch.setattr(agentports_firewall._Core, "host_put", lambda self, spec: HostPut(changed=True,
                                                                                         try_ended=False))
    monkeypatch.setattr(agentports_firewall._Core, "host_state", lambda self: HostState(
        table=True, accepted=True, in_file=True, nat=True, try_left=0))
    monkeypatch.setattr(services, "channel_touch", lambda: seen.append(("touch", agentwire.actor())))
    monkeypatch.setattr(services, "_smb_tunnel_follow", lambda: seen.append(("smb", agentwire.actor())))
    return store, seen


def test_a_list_change_called_past_the_wrapper_tells_the_gateways(services, fw):
    store, seen = fw
    store["app.firewall.enabled"], store["app.firewall.ssh_allow"] = True, [A]
    services.agent.firewall.allow_add([B])
    assert seen == [("touch", None)]
    seen.clear()
    from awgbot.domain.services import agentwire
    with agentwire.acting("telegram:1"):
        services.agent.firewall.allow_remove([B])
    assert seen == [("touch", None)], "сосед позван от имени нажавшего"


def test_the_chat_wrappers_tell_the_gateways_once(services, fw):
    store, seen = fw
    store["app.firewall.enabled"] = True
    services.firewall_allow_add(f"{A} {B}")
    assert seen == [("touch", None)]
    seen.clear()
    services.firewall_allow_remove(B)
    assert seen == [("touch", None)], "слово шлюзам ушло не один раз"
    seen.clear()
    services.firewall_allow_remove("192.0.2.1")         # такого адреса нет — шлюзам то, что есть
    assert seen == [("touch", None)]


def test_enable_and_disable_follow_the_filter_by_themselves(services, fw):
    store, seen = fw
    store["app.firewall.ssh_allow"] = [A]
    services.agent.firewall.enable()
    assert seen == [("smb", None)]
    seen.clear()
    services.firewall_disable()
    assert seen == [("smb", None)]
    seen.clear()
    services.firewall_enable()
    assert seen == [("smb", None)], "«SMB в туннеле» за фильтром подтянут не один раз"
