"""Имя, которое резолвер не принимает вовсе (метка длиннее 63 знаков или пустая), и хост сервера без секретного
конфига линка.

Цена ошибки: такое имя в списке входа (правленном руками или принятом прежде) бросает отказ кодека имён мимо
обработчиков — замер монитора срывается каждым тактом, наборы не пишутся; принятое при вводе — то же навсегда. Хост
сервера, ради которого читается секретный конфиг линка, — ключи по проводу агент ↔ служба хоста на каждом такте.
"""
from __future__ import annotations

import ipaddress
import socket
from dataclasses import replace

import pytest

from awgbot.agent.gw.sshaccess.names import Dns
from awgbot.proto.errors import ApiError

from ._make import SERVER, Names, Scene, fw, gw_ssh_stand, nets, table

LONG = "a" * 64 + ".example.org"
EMPTY_LABEL = "a..example.org"


class CodecNames(Names):
    """Резолвер как настоящий: имя с меткой не по форме — отказ кодека имён (`UnicodeError`), а не `OSError`."""

    def resolve(self, name: str) -> list[str]:
        if any(len(label) > 63 or not label for label in name.rstrip(".").split(".")):
            self.asked.append(name)
            name.encode("idna")                            # тот же отказ, что у системного резолвера
        return super().resolve(name)


def test_the_system_dns_turns_a_codec_refusal_into_an_unresolved_name():
    def lookup(name: str) -> list[tuple[object, ...]]:
        name.encode("idna")                                 # как `socket.getaddrinfo`: кодек имён — до запроса в сеть
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("198.51.100.1", 0))]
    with pytest.raises(OSError):
        Dns(timeout=5, lookup=lookup).resolve(LONG)


@pytest.mark.parametrize("bad", [LONG, EMPTY_LABEL])
def test_a_bad_name_in_the_list_is_an_unresolved_name_and_the_walk_goes_on(tmp_path, bad):
    scene = Scene(file={"ssh_port": 22, "ssh_filter": True, "ssh_allow": (bad, "ok.example.org"),
                        "ssh_allow_resolved": ("198.51.100.9",)})
    names = CodecNames()
    names.answers["ok.example.org"] = ["198.51.100.11"]
    st, scene, _ = gw_ssh_stand(tmp_path, scene, names=names)
    st.api.follow(scene.probe(table(ports=(22,), ssh_filter=True, chains=("input", "tunnel_in", "ssh_in"))))
    puts = scene.set_puts("ssh_allow4")
    assert puts, "замер сорвался — набор списка не поставлен"
    assert ipaddress.ip_network("198.51.100.11/32") in nets(puts[-1])
    got = fw(st).resolved()
    assert bad in got.unresolved, "имя не по форме кодека не названо неразрешившимся"


@pytest.mark.parametrize("bad", [LONG, EMPTY_LABEL, ".example.org"])
def test_a_bad_name_is_refused_at_input_as_out_of_shape(tmp_path, bad):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}))
    with pytest.raises(ApiError) as e:
        fw(st).allow_add([bad])
    assert (e.value.name, e.value.data.get("why"), e.value.data.get("shape")) == ("failed", "entry", "host")
    assert scene.local_puts() == []


def test_a_name_with_63_letter_labels_and_a_root_dot_is_accepted(tmp_path):
    st, _, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}))
    name = "b" * 63 + ".example.org."
    added = fw(st).allow_add([name])
    assert name in added.entries


# ── хост сервера: запас — несекретное поле обхода ──────────────────────────

def _no_peer_addr(scene: Scene) -> None:
    scene.gw_host.reset("link_peer").answer("link_peer", None)


def test_without_a_live_peer_the_server_host_comes_from_the_walk_not_from_the_secret_conf(tmp_path):
    scene = Scene(file={"ssh_port": 22})
    _no_peer_addr(scene)
    scene.link_host = "198.51.100.77"
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    st.api.follow(scene.probe(table(ports=(22,))))
    assert nets(scene.set_puts("server4")[-1]) == nets(["198.51.100.77"])
    assert scene.gw_host.calls_of("link_conf") == [], "хост сервера взят из секретного конфига линка"


def test_a_server_name_from_the_walk_is_resolved(tmp_path):
    scene = Scene(file={"ssh_port": 22})
    _no_peer_addr(scene)
    scene.link_host = "vpn.example.org"
    names = Names()
    names.answers["vpn.example.org"] = ["198.51.100.78"]
    st, scene, _ = gw_ssh_stand(tmp_path, scene, names=names)
    st.api.follow(scene.probe(table(ports=(22,))))
    assert nets(scene.set_puts("server4")[-1]) == nets(["198.51.100.78"])


def test_an_unread_walk_leaves_the_server_set_alone(tmp_path):
    scene = Scene(file={"ssh_port": 22})
    _no_peer_addr(scene)
    scene.link_host = None
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    st.api.follow(scene.probe(table(ports=(22,))))
    assert scene.set_puts("server4") == [], "непрочитанный хост сервера переписал набор"


def test_a_live_peer_still_wins(tmp_path):
    scene = Scene(file={"ssh_port": 22})
    scene.link_host = "198.51.100.79"
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    st.api.follow(scene.probe(table(ports=(22,))))
    assert nets(scene.set_puts("server4")[-1]) == nets([SERVER])


def test_an_unresolved_server_name_leaves_the_server_set_alone(tmp_path):
    """DNS молчит, памяти ответов нет: «не узнать» — не «адресов нет», сервер остаётся в наборе."""
    scene = Scene(file={"ssh_port": 22})
    _no_peer_addr(scene)
    scene.link_host = "vpn.example.org"
    st, scene, _ = gw_ssh_stand(tmp_path, scene, names=Names())
    held = table(ports=(22,))
    held = replace(held, sets=tuple(replace(s, items=("198.51.100.78",)) if s.name == "server4" else s
                                    for s in held.sets))
    st.api.follow(scene.probe(held))
    assert scene.set_puts("server4") == [], "молчащий DNS опустошил набор сервера"
