"""Условная маршрутизация: дифф перед записью (аудит, п.1).

Реконсиляция идёт каждый тик монитора. Состояние таблицы транзита читается
одним запросом (имена всех наборов и состав только наборов устройств), и
пишется только расхождение: тот же состав, тот же набор, те же правила — ни
одного обращения к core или ни одной операции ядра. Таблица — у core
(`core_inproc`: core в том же процессе над подставным ядром); как core
сверяет ядро с образом по строению и что считает расхождением — в
tests/unit/test_core_route_table.py и test_core_route_ops.py.

Цена ошибки: лишняя запись каждый такт — переставленная таблица раз в минуту;
пропущенная — устройство выключенного профиля продолжает метиться.
"""
from __future__ import annotations

import pytest

from awgbot.common import config
from awgbot.infra import coreclient, routing
from awgbot.infra.routing import backend, sets
from awgbot.core.os.host import Done
from tests.corekit import NFT_LOAD, ROUTE_LIST

LEARNED, OWNED = sets.LEARNED, sets.OWNED


@pytest.fixture
def core(core_inproc, monkeypatch):
    monkeypatch.setattr(config, "GUEST", False)
    return core_inproc


def _loads(core):
    return [e.stdin.decode("ascii") for e in core.host.events if e.kind == "run" and e.argv == NFT_LOAD]


def _layout():
    """Сверка бота: общий набор на всех, свой — у профиля 2 с личным списком."""
    routing.ensure_set("vpn_base", LEARNED)
    routing.replace_members("rt_src", OWNED, ["10.8.1.5", "10.8.1.6"])
    routing.ensure_set("vpn_u2", LEARNED)
    routing.replace_members("rt_src_u2", OWNED, ["10.8.1.5"])
    routing.rebuild_chain([("rt_src", "vpn_base"), ("rt_src_u2", "vpn_u2")])


# ── replace_members / ensure_set ─────────────────────────────────────────────

def test_ensure_set_known_from_the_snapshot_asks_nobody(core):
    """`exists=True` — вызывающий уже видел набор в снимке: ни одного обращения
    к core (сверка идёт каждый такт)."""
    routing.ensure_set("vpn_base", LEARNED, exists=True)
    routing.ensure_set("rt_src", OWNED, exists=True)
    assert core.calls == [], core.calls


def test_replace_members_with_the_same_current_asks_nobody(core):
    routing.replace_members("rt_src", OWNED, ["10.8.1.6", "10.8.1.5"], current={"10.8.1.5", "10.8.1.6"})
    assert core.calls == [], "состав тот же — обращение к core не нужно"


def test_replace_members_with_another_current_writes(core):
    routing.replace_members("rt_src", OWNED, ["10.8.1.5"], current={"10.8.1.5", "10.8.1.6"})
    assert core.route.members("rt_src") == ["10.8.1.5"]


def test_empty_membership_is_written_and_the_set_stays(core):
    """Профиль выключен: желаемый состав пуст, в ядре — адреса. Это расхождение
    — его обязаны записать (иначе режим не выключится), а набор остаётся (на
    него ссылается правило)."""
    routing.replace_members("rt_src", OWNED, ["10.8.1.5"])
    routing.replace_members("rt_src", OWNED, [], current={"10.8.1.5"})
    assert core.route.sets == {"rt_src": []}, core.route.sets


def test_without_a_snapshot_the_membership_is_written_and_a_repeat_changes_nothing(core):
    """Снимка нет — пишем безусловно; тот же состав core таблицу не трогает."""
    routing.replace_members("rt_src", OWNED, ["10.8.1.5"])
    n = len(_loads(core))
    routing.replace_members("rt_src", OWNED, ["10.8.1.5"])
    assert len(_loads(core)) == n, "тот же состав переставил таблицу"


# ── снимок ───────────────────────────────────────────────────────────────────

def test_snapshot_with_only_names_every_set_and_reads_only_the_named(core):
    """Вычитывать тысячи адресов наборов назначений каждый такт ради имён
    незачем: с `only` — имена всех наборов, состав только названных (набор,
    которого нет, в снимок не попадает)."""
    _layout()
    core.route.learn("vpn_base", "198.51.100.7")
    asked = []
    real = coreclient.route

    class Spy:
        def __getattr__(self, name):
            fn = getattr(real(), name)
            if name == "members":
                return lambda names: asked.append(tuple(names)) or fn(names)
            return fn
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(backend.coreclient, "route", lambda: Spy())
        snap = routing.snapshot_sets(only=["rt_src", "rt_src_u9"])
    assert snap == {"vpn_base": set(), "rt_src": {"10.8.1.5", "10.8.1.6"}, "vpn_u2": set(),
                    "rt_src_u2": set()}, snap
    assert asked == [("rt_src",)], f"прочитаны составы не только названных наборов: {asked}"


def test_snapshot_on_a_refusal_is_none(core):
    """Не прочитали — `None`: вызывающий пишет всё безусловно, а не сверяет с пустым."""
    _layout()
    core.host.on(ROUTE_LIST, Done(2, "", "Error: Could not process rule: Operation not permitted"))
    assert routing.snapshot_sets() is None
    assert routing.snapshot_sets(only=["rt_src"]) is None


# ── rebuild_chain ────────────────────────────────────────────────────────────

def test_rebuild_chain_puts_the_rules_and_a_repeat_changes_nothing(core):
    _layout()
    assert core.route.rules("rt_marking") == [("mark", "rt_src", "vpn_base", 1), ("mark", "rt_src_u2", "vpn_u2", 1)]
    n = len(_loads(core))
    routing.rebuild_chain([("rt_src", "vpn_base"), ("rt_src_u2", "vpn_u2")])
    assert len(_loads(core)) == n, "те же правила переставили таблицу"


def test_rebuild_chain_order_matters(core):
    """Те же правила в другом порядке — правка: порядок в цепочке определяет,
    чьё правило сработает первым."""
    _layout()
    n = len(_loads(core))
    routing.rebuild_chain([("rt_src_u2", "vpn_u2"), ("rt_src", "vpn_base")])
    assert len(_loads(core)) == n + 1
    assert core.route.rules("rt_marking")[0][1:3] == ("rt_src_u2", "vpn_u2")


def test_rebuild_chain_with_other_rules_rewrites_them(core):
    """Профиль убрал личный список — его правила нет: одна операция, правило снято."""
    _layout()
    n = len(_loads(core))
    routing.rebuild_chain([("rt_src", "vpn_base")])
    assert len(_loads(core)) == n + 1
    assert core.route.rules("rt_marking") == [("mark", "rt_src", "vpn_base", 1)]


# ── services: снимок доезжает до replace_members ─────────────────────────────

def test_routing_apply_passes_live_snapshot(services, make_active_client, fake_routing, monkeypatch):
    c = make_active_client()
    services.routing_add_domains(c.id, "bank.com")           # профиль известен → есть src-набор
    seen: list[dict] = []
    orig = routing.replace_members
    monkeypatch.setattr(routing.sets, "replace_members",
                        lambda name, kind, members, current=None: (seen.append({"name": name, "current": current}), orig(name, kind, members, current))[1])
    monkeypatch.setattr(routing.sets, "snapshot_sets", lambda only=None: {routing.src_set(c.id): {"10.0.0.1"}})
    services.reconcile_routing()
    assert any(s["name"] == routing.src_set(c.id) and s["current"] == {"10.0.0.1"} for s in seen)
    seen.clear()
    monkeypatch.setattr(routing.sets, "snapshot_sets", lambda only=None: None)   # снимок не прочитался
    services.reconcile_routing()
    assert all(s["current"] is None for s in seen), "без снимка — безусловная перезапись, как раньше"
