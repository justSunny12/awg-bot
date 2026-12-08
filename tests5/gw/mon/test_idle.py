"""Такт монитора в покое: каждый факт такта и снимка читается один раз — дальше идёт прочитанное.

Цена ошибки: второе чтение того же у службы хоста на каждом такте — шлюз в покое держит службу хоста занятой, а
экраны этого не показывают.
"""
from __future__ import annotations

from collections import Counter

from ._make import PUSH, mon_stand, tick, warm

# чтения такта у соседей, каждое из которых — факт службы хоста или его готовый итог
TICK_READS = ("gw.host.probe", "gw.host.observed", "gw.sshaccess.follow", "gw.lan.observe", "gw.svc.observe",
              "gw.own.observe", "health.hardware", "gw.channel.traffic")
PUSH_READS = ("gw.host.env", "gw.host.plumbing", "gw.host.link", "gw.cfg.prints", "health.boot",
              "updates.installed")


def test_an_idle_tick_reads_each_fact_once_and_hands_the_probe_on(tmp_path):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    host = len(scene.host.calls)
    tick(st, scene)
    got = Counter(scene.ops())
    assert {op: got[op] for op in TICK_READS} == {op: 1 for op in TICK_READS}, f"чтения такта: {dict(got)}"
    assert "gw.host.env" not in got, "такт перечитал строки юнита, которые обход уже прочёл"
    (probe,) = [a["probe"] for a in scene.args_of("gw.host", "observed")]
    assert [a["probe"] for a in scene.args_of("gw.lan", "observe")] == [probe]
    assert scene.args_of("gw.sshaccess", "follow") == [{"table": probe.table}]
    assert len(scene.host.calls) == host, "статика железа перечитана в пределах срока кэша"


def test_the_snapshot_reads_each_of_its_fields_once(tmp_path):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    st.tick(PUSH)
    got = Counter(scene.ops())
    assert {op: got[op] for op in PUSH_READS} == {op: 1 for op in PUSH_READS}, f"чтения снимка: {dict(got)}"
