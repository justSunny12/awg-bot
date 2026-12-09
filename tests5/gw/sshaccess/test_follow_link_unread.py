"""Адрес линка, которого обход не прочитал, — «не узнать», а не «/30 линка нет»: набор `tunnel_ssh4` не трогается.

Цена ошибки: служба хоста в такте не ответила на чтение линка — из набора туннеля на такт пропадают адреса /30
линка, и SSH через туннель с них закрыт.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.gw.host.model import NamedSet

from ._make import NEW_CHAINS, Scene, fw, gw_ssh_stand, nets, table, walk

INSIDE = "10.8.0.7"                     # адрес списка в подсети пользователей сервера
IN_LINK = "10.99.0.1"                   # адрес списка в /30 линка


@pytest.mark.parametrize("how", ["show", "addrs"])
def test_an_unread_link_address_leaves_the_tunnel_set_alone(tmp_path, how):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22, "ssh_allow": (INSIDE, IN_LINK)}))
    tab = table(ports=(22,))
    held = tuple(NamedSet(name=n.name, items=(INSIDE, IN_LINK) if n.name == "tunnel_ssh4" else ()) for n in tab.sets)
    probe = scene.probe(replace(tab, sets=held))
    st.api.follow(probe)
    assert scene.set_puts("tunnel_ssh4") == [], "набор туннеля переписан без перемен"
    if how == "show":
        link = replace(probe.link, up=False, alive=False, handshake="unknown", addr=None)
    else:
        link = replace(probe.link, addr=None, addr_unread=True)
    st.api.follow(replace(probe, link=link))
    assert scene.set_puts("tunnel_ssh4") == [], "адрес линка «не узнать» принят за «/30 линка нет»"
    st.api.follow(replace(probe, link=replace(probe.link, addr=None)))
    assert nets(scene.set_puts("tunnel_ssh4")[-1]) == nets([INSIDE]), "адреса линка нет — /30 должен уйти"


@pytest.mark.parametrize("how", ["show", "addrs"])
def test_turning_the_filter_on_with_the_link_unread_by_the_last_walk_leaves_the_tunnel_set_alone(tmp_path, how):
    """Вне такта (включение фильтра из чата) — то же правило по линку последнего обхода."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22, "ssh_filter": False,
                                                      "ssh_allow": (INSIDE, IN_LINK)}))
    walk(st, scene, NEW_CHAINS)
    scene.sets["tunnel_ssh4"] = (INSIDE, IN_LINK)
    link = scene.gw_host.link()
    if how == "show":
        link = replace(link, up=False, alive=False, handshake="unknown", addr=None)
    else:
        link = replace(link, addr=None, addr_unread=True)
    scene.gw_host.reset("link").answer_with("link", lambda: link)
    before = len(scene.set_puts("tunnel_ssh4"))
    fw(st).enable()
    assert scene.file.get("ssh_filter") is True
    assert scene.set_puts("tunnel_ssh4")[before:] == [], "адрес линка «не узнать» принят за «/30 линка нет»"
