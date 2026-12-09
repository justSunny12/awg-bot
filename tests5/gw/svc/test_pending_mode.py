"""Отложенные записи соседей в шаге такта берут режим VPN-транзита из обхода `gw.host`, а не своим чтением; в покое
при открытом канале шаг не ходит к службе хоста дважды.

Цена ошибки: пока помощника записей соседей нет, каждый такт — лишнее чтение строк юнита; строки, которых обход не
прочитал, принятые за «транзит выключен», — отложенные записи сервера теряются, и соседи не видны до новой рассылки.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import replace

from ._make import Scene, handler, peer_svc, record, refusal, svc_stand


def _env_reads(scene: Scene) -> int:
    return len(scene.gw_host.calls_of("env"))


def _pending(tmp_path):
    """Записи соседей отложены (помощника нет), затем помощник появился."""
    scene = Scene()
    scene.refuse("lan.services_put", "unavailable", "script")
    st, scene, part = svc_stand(tmp_path, scene)
    handler(part, "peer_svc")(peer_svc(record("192.168.60.10")))
    scene.allow("lan.services_put")
    return st, scene


def test_pending_records_take_the_mode_of_the_walk(tmp_path):
    st, scene = _pending(tmp_path)
    p = scene.probe()
    scene.gw_host.reset("env").raises("env", refusal("link.gw_env", "unavailable", "connect"))
    before, puts = _env_reads(scene), len(scene.puts())
    st.api.observe(p)
    assert len(scene.puts()) == puts + 1, "помощник появился — отложенные записи не легли"
    assert _env_reads(scene) == before, "отложенные записи перечитали строки юнита, которые обход уже прочёл"


def test_pending_records_wait_when_the_walk_did_not_read_the_mode(tmp_path):
    st, scene = _pending(tmp_path)
    p = scene.probe()
    before, puts = _env_reads(scene), len(scene.puts())
    st.api.observe(replace(p, env=None))
    assert len(scene.puts()) == puts and _env_reads(scene) == before, "«не узнать» — а записи тронуты"
    st.api.observe(p)
    assert len(scene.puts()) == puts + 1, "отложенные записи потеряны после «не узнать»"


def test_pending_records_are_dropped_when_the_walk_says_the_transit_is_off(tmp_path):
    st, scene = _pending(tmp_path)
    p = scene.probe()
    assert p.env is not None
    before, puts = _env_reads(scene), len(scene.puts())
    st.api.observe(replace(p, env=replace(p.env, lan_mode=False)))
    assert _env_reads(scene) == before, "шаг перечитал строки юнита"
    st.api.observe(p)
    assert len(scene.puts()) == puts, "транзит выключен — отложенные записи должны были уйти"


def test_at_rest_with_the_channel_open_the_step_reads_each_thing_at_most_once(tmp_path):
    st, scene, _ = svc_stand(tmp_path, Scene(online=True))
    p = scene.probe()
    host, env = len(scene.ops()), _env_reads(scene)
    st.api.observe(p)
    got = Counter(scene.ops()[host:])
    assert _env_reads(scene) == env, "шаг такта перечитал строки юнита"
    assert all(n == 1 for n in got.values()), f"повтор чтения службы хоста: {dict(got)}"
