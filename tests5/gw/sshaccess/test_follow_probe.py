"""Шаг такта берёт строки юнита, пир линка и обвязку из обхода `gw.host`, а не своими чтениями.

Цена ошибки: шаг SSH-доступа каждым тактом перечитывает строки юнита и пир линка — три лишних обращения к службе хоста
в покое; обход не прочитал строки юнита, а шаг счёл подсети туннеля пустыми — набор `tunnel_ssh4` пустеет, и
администратор теряет SSH из туннеля.
"""
from __future__ import annotations

from dataclasses import replace

from awgbot.agent.gw.host.model import LinkPeer, NamedSet

from ._make import CLIENT_SUBNET, SERVER, Scene, gw_ssh_stand, nets, table

INSIDE = "10.8.0.7"                     # адрес списка внутри подсети пользователей сервера (туннель)
PEER_ADDR = "198.51.100.5"              # адрес второй стороны линка в ядре — не тот, что в конфиге


def _scene() -> Scene:
    return Scene(file={"ssh_port": 22, "ssh_allow": (INSIDE,)})


def _reads(scene: Scene) -> dict[str, int]:
    return {op: len(scene.gw_host.calls_of(op)) for op in ("env", "link_peer", "link", "plumbing")}


def test_the_step_reads_neither_the_unit_lines_nor_the_link_peer(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, _scene())
    probe = scene.probe(table(ports=(22,)))
    before = _reads(scene)
    st.api.follow(probe)
    assert _reads(scene) == before, "шаг такта перечитал то, что обход уже прочёл"
    assert nets(scene.set_puts("tunnel_ssh4")[-1]) == nets([INSIDE])


def test_the_server_set_is_the_peer_of_the_walk_and_the_config_host_without_a_peer(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, _scene())
    probe = scene.probe(table(ports=(22,)))
    peer = LinkPeer(pub=probe.peer.pub, addr=PEER_ADDR, port=51820, handshake=None, alive=True)  # type: ignore[arg-type,union-attr]
    st.api.follow(replace(probe, peer=peer))
    assert nets(scene.set_puts("server4")[-1]) == nets([PEER_ADDR])
    st.api.follow(replace(probe, peer=None))
    assert nets(scene.set_puts("server4")[-1]) == nets([SERVER])


def test_unit_lines_not_read_by_the_walk_leave_the_tunnel_set_alone(tmp_path):
    """«Не узнать» — не «подсетей туннеля нет»: набор держит прежнее, остальные сверяются как обычно."""
    st, scene, _ = gw_ssh_stand(tmp_path, _scene())
    tab = table(ports=(22,))
    held = tuple(NamedSet(name=n.name, items=(INSIDE,) if n.name == "tunnel_ssh4" else ()) for n in tab.sets)
    st.api.follow(replace(scene.probe(replace(tab, sets=held)), env=None))
    assert scene.set_puts("tunnel_ssh4") == [], "подсети туннеля «не узнать» приняты за «нет»"
    assert scene.set_puts("ssh_allow4") and scene.set_puts("server4")
    assert CLIENT_SUBNET not in str(scene.set_puts("ssh_allow4"))
