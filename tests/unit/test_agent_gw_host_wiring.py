"""Сборка модулей хоста шлюза агента и прежние миксины `GatewayServices` над ними.

Цена ошибки: модуль, собранный заново на каждый вызов у сервисов шлюза, — две
памяти процесса и два замка; шаг, которого нет у объекта сервисов, — модуль
падает на первом такте; прежнее имя, ставшее копией, — подмена в тесте или
сравнение с константой смотрят не туда; примесь на заглушке (сборщик
эталонов провода) без модуля — эталон не собирается.
"""
from __future__ import annotations

import inspect
import types

import pytest

from awgbot.agent.gw.host import _link, _ports as host_ports, _reassert
from awgbot.agent.gw.lan import _feeds, _ports as lan_ports
from awgbot.agent.gw.lan import keys as lan_keys
from awgbot.agent.gw.mon import _ports as mon_ports
from awgbot.agent.gw.mon import keys as mon_keys
from awgbot.agent.gw.own import _nudge, _ports as own_ports
from awgbot.agent.gw.own import keys as own_keys
from awgbot.agent.gw.svc import _ports as svc_ports
from awgbot.agent.gw.svc import keys as svc_keys
from awgbot.domain.gateway import GatewayServices, agentports_host, base
from awgbot.domain.gateway.monitor import MonitorMixin
from awgbot.domain.gateway.transit import TransitMixin

pytestmark = pytest.mark.unit

MODULES = ("host", "mon", "lan", "own", "svc")


@pytest.fixture()
def gw(db):
    return GatewayServices(db)


def test_each_module_is_built_once_per_services_and_the_mixins_use_it(gw):
    for name in MODULES:
        mod = getattr(gw.agent, name)
        assert mod is not None and agentports_host.module(gw, name) is mod
    assert gw.agent.mon.p.hooks is gw and gw.agent.own.p.db is gw.db


def test_the_memory_of_the_process_is_the_services_object(gw, monkeypatch):
    monkeypatch.setattr(gw, "tg_mark_missing", lambda info=None: [])
    monkeypatch.setattr(gw, "_unit_enabled", lambda: True)
    monkeypatch.setattr(base, "pathlib_read", lambda p: "1\n")
    gw.plumbing_checks()
    assert "_guard_info" in gw.__dict__ and "_uplink_state" in gw.__dict__


@pytest.mark.parametrize("hooks", [host_ports.Hooks, mon_ports.Hooks, lan_ports.Hooks, own_ports.Hooks,
                                   svc_ports.Hooks])
def test_every_step_a_module_calls_is_there_on_the_services(gw, hooks):
    names = [n for n in dir(hooks) if not n.startswith("__") and n not in dir(object) and not n.startswith("_abc")
             and n not in ("_is_protocol", "_is_runtime_protocol")]
    missing = [n for n in names if not hasattr(gw, n)]
    assert names and missing == [], missing


def test_former_names_are_the_same_objects():
    assert base._APPLY_LOCK is _reassert._APPLY_LOCK
    assert GatewayServices.BUSY_APPLYING is _reassert.BUSY_APPLYING
    assert GatewayServices.BUSY_ACTIVATING is _reassert.BUSY_ACTIVATING
    assert GatewayServices.STILL_APPLYING is _reassert.STILL_APPLYING
    assert GatewayServices._LAN_FEED_MAX is _feeds._LAN_FEED_MAX
    assert GatewayServices._NUDGE_AFTER_S is _nudge._NUDGE_AFTER_S
    assert GatewayServices._STATIC_TTL is _link._STATIC_TTL


@pytest.mark.parametrize("keys", [mon_keys, lan_keys, own_keys, svc_keys])
def test_the_state_keys_of_the_mixins_are_the_keys_of_the_modules(keys):
    named = {k: v for k, v in vars(keys).items() if k.startswith("_") and k.endswith("_KEY")}
    assert named and {k: getattr(GatewayServices, k) for k in named} == named


def test_a_mixin_on_a_stub_gets_a_module_over_the_stub_itself(monkeypatch):
    from awgbot.domain import gwsnapshot
    from awgbot.infra import gwguard
    status = types.SimpleNamespace(egress_ok=True)
    cls = type("_OnMon", (MonitorMixin,), {
        "cached_status": lambda s, age: status, "peer_nets_missing": lambda s, info: None, "_guard_info": None,
        "gateway_mark_status": lambda s: "confirmed", "bot_username": "gw_bot", "bot_name": "Шлюз",
        "cfg_fingerprints": lambda s: {"gen": 1}})
    monkeypatch.setattr(gwguard, "lan_mode", lambda: False)
    monkeypatch.setattr(gwsnapshot, "collect", lambda **kw: dict(kw))
    snap = cls().gw_snapshot()
    assert snap["agent_bot"] == {"username": "gw_bot", "name": "Шлюз"} and snap["egress_ok"] is True
    assert snap["rsv"] is None and snap["quo"] is None, "резерва у примеси нет — пусто, как прежде"


def test_a_bare_mixin_reads_the_base_it_was_given():
    class _Db:
        def __init__(self):
            self.state = {}

        def get_state(self, k):
            return self.state.get(k)

    obj = TransitMixin.__new__(TransitMixin)
    obj.db = _Db()
    assert obj.lan_feeds_applied_hash() == ""
    obj.db.state["gwlink_lists_hash"] = " ab "
    assert obj.lan_feeds_applied_hash() == "ab"


def test_the_mixins_carry_no_logic_of_their_own():
    from awgbot.domain.gateway import bundle, egress, link, monitor, ownlists, peersvc, tgmark, transit
    for mod in (bundle, egress, link, monitor, ownlists, peersvc, tgmark, transit):
        for name, fn in vars(mod).items():
            if not (isinstance(fn, type) and name.endswith("Mixin")):
                continue
            for meth, body in vars(fn).items():
                if inspect.isfunction(body):
                    src = inspect.getsource(body)
                    assert "module(self, " in src, f"{mod.__name__}.{name}.{meth} — не переходник"
