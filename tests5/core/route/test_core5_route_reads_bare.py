"""Чтения таблицы транзита без элементов наборов: строение — каждым тактом (`nft -t`), состав наборов
устройств и снимок наученного — тактом снимка (`LEARNED_EVERY_S`), одним чтением с элементами; `state` —
без размеров, размеры — `sizes` по случаю; `members` и `sizes` при немногих именах читают только их.

Цена ошибки: чтение с элементами каждым тактом и каждой правкой — сотни тысяч адресов наборов назначений
раз в минуту; вид без элементов, сверенный по составу наборов устройств, — таблица переставляется каждым
тактом; снимок с такого вида — наученное резолвером затёрто пустыми наборами, после перезагрузки транзит
идёт мимо шлюза; строение, которое без элементов не сверяется, — снесённый набор устройств не
возвращается до такта снимка.
"""
from __future__ import annotations

import pytest

from awgbot.core.route import ops
from awgbot.core.route.model import Members, Rule, SetSize

from tests5.core.route import _make
from tests5.core.route._make import MARK
from tests5.kit.core.system import CORE_STATE

DEV1, DEV2 = "10.8.1.2", "10.8.1.3"
LEARNED = ("203.0.113.5", "203.0.113.6")
NEVER = 1e12                                  # такт снимка не наступает
ALWAYS = 0.0                                  # каждый такт — такт снимка


@pytest.fixture()
def k(core_system):
    nft, _ip = _make.host(core_system)
    return nft


def _reads(system, since: int = 0) -> list[tuple[str, ...]]:
    """Чтения `nft … list …` после `since`-го запуска программы: аргументы."""
    return [tuple(c.argv) for c in system.calls("nft")[since:] if "list" in c.argv]


def _mark(system) -> int:
    return len(system.calls("nft"))


def _full(core_as, k):
    """Образ со всеми частями строения: наборы назначений и устройств (и без правил), правило,
    рубильник, подрезка."""
    agent = core_as("agent")
    agent.call("route.dst_ensure", name="vpn_base")
    agent.call("route.dst_ensure", name="vpn_x")
    agent.call("route.src_put", name="u_7", addrs=(DEV1,))
    agent.call("route.src_put", name="u_8", addrs=(DEV2,))
    agent.call("route.rules_put", rules=(Rule("u_7", "vpn_base"),), mark=MARK)
    agent.call("route.hooks_put", subnets=("10.8.1.0/24",))
    agent.call("route.clamp_add", link="awggw1")
    return _make.transit(k, "vpn_base")


# ── такт ─────────────────────────────────────────────────────────────────────
def test_a_tick_between_snapshots_reads_without_elements_and_a_snapshot_tick_with_them(core_system, core_as,
                                                                                         core_tick, k, monkeypatch):
    _full(core_as, k)
    monkeypatch.setattr(ops, "LEARNED_EVERY_S", NEVER)
    since = _mark(core_system)
    core_tick()
    got = [r for r in _reads(core_system, since) if "table" in r]
    assert got and all("-t" in r for r in got), got
    monkeypatch.setattr(ops, "LEARNED_EVERY_S", ALWAYS)
    since = _mark(core_system)
    core_tick()
    got = [r for r in _reads(core_system, since) if "table" in r]
    assert got and all("-t" not in r for r in got), got


# ── правки и старт ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("op, args", [
    ("route.src_put", {"name": "u_9", "addrs": (DEV1,)}),
    ("route.dst_ensure", {"name": "vpn_y"}),
    ("route.rules_put", {"rules": (Rule("u_7", "vpn_base"), Rule("u_8", "vpn_x")), "mark": MARK}),
])
def test_edits_read_the_table_without_elements(core_system, core_as, k, op, args):
    _full(core_as, k)
    since = _mark(core_system)
    assert core_as("agent").call(op, **args) is True
    got = _reads(core_system, since)
    assert got and all("-t" in r for r in got), got


def test_the_start_reads_the_table_without_elements(core_system, core_env, core_as, k):
    _full(core_as, k)
    k.reboot()
    since = _mark(core_system)
    lazy, again = _make.restarted(core_env)
    try:
        again.call("route.policy_state")
        got = _reads(core_system, since)
        assert got and all("-t" in r for r in got), got
        assert again.call("route.members", names=("u_7",)) == (Members("u_7", (DEV1,)),)
    finally:
        lazy.close()


# ── строение возвращается тактом без элементов ───────────────────────────────
@pytest.mark.parametrize("break_", [
    "drop table",
    "delete set {t} vpn_x",
    "delete set {t} u_8",
    "flush chain {t} rt_marking",
    "add rule {t} rt_marking ip saddr @u_8 ip daddr @vpn_x meta mark set meta mark or 0x1",
    "flush chain {t} prerouting",
    "flush chain {t} forward",
], ids=["no-table", "no-dst-set", "no-src-set", "rule-missing", "rule-extra", "switch", "clamp"])
def test_the_structure_comes_back_on_a_tick_without_elements(core_system, core_as, core_tick, k, monkeypatch, break_):
    key = _full(core_as, k)
    cli = core_as("cli")
    before = cli.call("route.state")
    if break_ == "drop table":
        k.drop_table(key)
    else:
        k.load(break_.format(t=key) + "\n")
    assert cli.call("route.state") != before, "поломка не дошла до ядра"
    monkeypatch.setattr(ops, "LEARNED_EVERY_S", NEVER)
    since = _mark(core_system)
    core_tick()
    assert all("-t" in r for r in _reads(core_system, since) if "table" in r)
    assert cli.call("route.state") == before


# ── состав наборов устройств — тактом снимка ─────────────────────────────────
def test_a_device_set_edited_by_hand_comes_back_on_the_snapshot_tick_only(core_system, core_as, core_tick, k,
                                                                          monkeypatch):
    key = _full(core_as, k)
    monkeypatch.setattr(ops, "LEARNED_EVERY_S", NEVER)
    changes = k.changes()
    core_tick()
    assert k.changes() == changes, "такт без элементов и без расхождения переставил таблицу"
    k.edit_set(key, "u_7", [DEV2])
    changes = k.changes()
    core_tick()
    assert k.set_elems(key, "u_7") == [DEV2] and k.changes() == changes
    monkeypatch.setattr(ops, "LEARNED_EVERY_S", ALWAYS)
    core_tick()
    assert k.set_elems(key, "u_7") == [DEV1], "такт снимка не вернул состав набора устройств"
    changes = k.changes()
    core_tick()
    assert k.changes() == changes, "такт снимка без расхождения переставил таблицу"


# ── снимок наученного — только с элементами ──────────────────────────────────
def _snapshot(system) -> bytes:
    [data] = [d for p, d in system.tree(CORE_STATE).items() if p.endswith("route-learned.json")]
    return data


def test_ticks_without_elements_never_write_the_snapshot_of_learned_addresses(core_system, core_as, core_tick, k,
                                                                             monkeypatch):
    key = _full(core_as, k)
    k.edit_set(key, "vpn_base", LEARNED)
    monkeypatch.setattr(ops, "LEARNED_EVERY_S", ALWAYS)
    core_tick()
    saved = _snapshot(core_system)
    assert all(a.encode() in saved for a in LEARNED), saved
    monkeypatch.setattr(ops, "LEARNED_EVERY_S", NEVER)
    for _ in range(3):
        core_tick()
    assert _snapshot(core_system) == saved, "снимок переписан с такта без элементов"


# ── state и sizes ────────────────────────────────────────────────────────────
def test_state_has_no_sizes_and_reads_without_elements_and_sizes_names_what_it_finds(core_system, core_as, k):
    key = _full(core_as, k)
    k.edit_set(key, "vpn_base", LEARNED)
    agent = core_as("agent")
    since = _mark(core_system)
    got = agent.call("route.state")
    assert {s.name: s.learned for s in got.sets} == {"vpn_base": True, "vpn_x": True, "u_7": False, "u_8": False}
    assert not hasattr(got.sets[0], "count")
    reads = _reads(core_system, since)
    assert reads and all("-t" in r for r in reads), reads
    assert agent.call("route.sizes", names=("vpn_base", "nope", "u_7")) == \
        (SetSize("vpn_base", 2), SetSize("u_7", 1))
    k.fail("list")
    assert agent.refused("route.sizes", names=("vpn_base",)).name == "failed"


# ── members и sizes: названные наборы или таблица ────────────────────────────
@pytest.mark.parametrize("op", ["route.members", "route.sizes"])
def test_few_names_read_only_their_sets_and_many_read_the_table(core_system, core_as, k, op):
    _full(core_as, k)
    agent = core_as("agent")
    since = _mark(core_system)
    few = agent.call(op, names=("u_7", "vpn_base"))
    reads = _reads(core_system, since)
    assert reads and all("table" not in r for r in reads), reads
    assert sorted(r[-1] for r in reads) == ["u_7", "vpn_base"], reads
    many = tuple(f"u_{n}" for n in range(ops.NAMED_READS + 1))
    since = _mark(core_system)
    got = agent.call(op, names=many)
    reads = _reads(core_system, since)
    assert len(reads) == 1 and "table" in reads[0] and "-t" not in reads[0], reads
    assert [x.name for x in got] == ["u_7", "u_8"] and [x.name for x in few] == ["u_7", "vpn_base"]


def test_the_snapshot_is_never_written_from_a_view_without_elements_whoever_asks():
    """Сам `_save` отказывается писать снимок с вида без элементов — не только такт, что его так не зовёт."""
    from awgbot.core.route.table import Image, View
    route = ops.Route.__new__(ops.Route)
    kept = {"at": 1.0, "sets": {"vpn_base": list(LEARNED)}}
    route._returned, route._learned, route._kept, route._saved_at = True, None, dict(kept), 0.0
    route._clock = lambda: 2.0
    route._save(Image(dst=("vpn_base",)), View({"vpn_base": ()}, 0, (), (), bare=True))
    assert route._kept == kept and route._saved_at == 0.0, route._kept
