"""Договор шлюза под экраны бота шлюза (awgbot/agent/gw/{api,model,ops}.py, agent/gw/ssh/,
awgbot/agent/serve.py `BOT_ACTS`, политика) — с провода класса `bot` над настоящим агентом шлюза.

- снимок панели проходит кодек (дробей нет) и равен виду прежнего снимка: свежий снимок такта
  — без проб; старше двух тактов — живой; `fresh` — статика и пробы живьём;
- SSH-доступ: раздел и адреса — чтениями; смена порта, адреса, фильтр — действиями бота от
  `telegram:<номер>` в журнале действий, повтор под тем же ключом не исполняется второй раз;
  отказы — кодом с данными (чужой владелец — с полями экрана), не фразой;
- свои списки: правка — действием (счётчики в снимке панели сразу), сверка и отправка серверу —
  отдельным действием, хвост итога — только когда он правда;
- что шлюз знает о сервере, строка обновления (с ботом сервера только у неудачи), рецепт
  роутера, перезапуск AWG;
- операции экранов — только администратору шлюза, в чате бота шлюза и терминале: пользователю
  `denied{role}`, ключу API администратора — `denied{via}`; части нет в сборке — `failed{off}`.

Цена ошибки: дробь в снимке — панель шлюза не открывается вовсе; действие мимо журнала — кто
сменил порт SSH, не найти; повтор нажатия, исполненный второй раз, — второй рестарт sshd и
«порт уже выбран» о своём же нажатии; хвост «синхронизируются с другими шлюзами», когда других
нет, — ложь человеку; экран шлюза, открытый не администратору, — посторонний меняет вход на шлюз.
"""
from __future__ import annotations

import datetime

import pytest

from awgbot.agent import serve
from awgbot.agent.access.policy import POLICY
from awgbot.agent.gw import _views
from awgbot.agent.gw import ops as gw_ops
from awgbot.agent.gw.api import Api as GwApi
from awgbot.agent.gw.model import Channel, Done, LanResult, Link, OwnItem, Router, UpdPanel
from awgbot.bot.agent import AgentClient, ApiError, scope
from awgbot.common import config
from awgbot.domain.gateway.base import GwCheck, GwStatus
from awgbot.infra import gwguard, sshd
from awgbot.proto.ops import kind_of, ops_of
from awgbot.runtime import linkclient
from awgbot.util import timeutil
from tests.accessstand import SESSION, AccessStand, op
from tests.unit.test_gateway_ssh import host, svc

__all__ = ["host", "svc"]

pytestmark = pytest.mark.integration

SCREEN_OPS = ("status", "ssh_screen", "ssh_allow", "ssh_port_busy", "ssh_port_change", "ssh_allow_add",
              "ssh_allow_remove", "ssh_filter_put", "lan", "router", "own", "link", "channel", "upd_panel",
              "lan_domains", "own_sync", "restart_awg")
BOT_SCREEN_ACTS = {"gw.ssh_port_change", "gw.ssh_allow_add", "gw.ssh_allow_remove", "gw.ssh_filter_put",
                   "gw.lan_domains", "gw.own_sync", "gw.restart_awg"}


@pytest.fixture()
def admin(svc):
    """Администратор шлюза — участник с ролью, как после старта службы."""
    svc.db.admin_sync(config.ADMIN_ID)
    return f"telegram:{config.ADMIN_ID}"


@pytest.fixture()
def agent(svc):
    return AgentClient.connect(serve.inproc(svc.agent))


def _journal(svc) -> list[tuple[str, str, str]]:
    with svc.agent.kernel.tx() as cur:
        return [tuple(r) for r in cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY id")]


def _snapshot(ts: str) -> GwStatus:
    return GwStatus(link_up=True, handshake_age=12.25, checks=[GwCheck("линк", True, "")], temp=48.5, cpu=7.1,
                    ram=20.2, ram_free_mb=1000, ram_used_mb=500, ram_total_mb=1500, disk_free_gb=9.9,
                    disks=[[1.5, 30.0, "/"]], smart="OK", uptime_seconds=60, hostname="gw1", server_name="Alpha",
                    module_version="1.0", lan={"iface": "eth0", "addr": "192.0.2.10", "own_vpn": 1},
                    ssh={"port": 22, "owner": "", "filter": False, "allow": 0, "sshd_down": False,
                         "new_plumbing": True}, ts=ts)


# ── снимок панели ────────────────────────────────────────────────────────────

async def test_a_fresh_tick_snapshot_is_the_panel_without_probes_and_passes_the_codec(svc, admin, agent, monkeypatch):
    st = _snapshot(timeutil.to_iso(timeutil.now()))
    svc.db.set_state("gw_status", st.to_json())
    monkeypatch.setattr(svc, "snapshot", lambda: pytest.fail("свежий снимок такта — без проб"))
    with scope(admin, None):
        got = await agent.gw.status()
    assert got == _views.status(GwStatus.from_json(st.to_json()))
    assert (got.cpu_deci, got.temp_milli, got.handshake_age_ms, got.lan.own_vpn) == (71, 48500, 12250, 1)


async def test_an_old_snapshot_and_a_fresh_request_go_live(svc, admin, agent, monkeypatch):
    old = _snapshot(timeutil.to_iso(timeutil.now() - datetime.timedelta(hours=1)))
    svc.db.set_state("gw_status", old.to_json())
    live = _snapshot("")
    calls: list[str] = []
    monkeypatch.setattr(svc, "snapshot", lambda: calls.append("snapshot") or live)
    monkeypatch.setattr(svc, "invalidate_static", lambda: calls.append("static"))
    with scope(admin, None):
        stale = await agent.gw.status()
        fresh = await agent.gw.status(True)
    assert stale == fresh == _views.status(live)
    assert calls == ["snapshot", "static", "snapshot"], calls


# ── SSH-доступ ───────────────────────────────────────────────────────────────

async def test_the_ssh_section_and_addresses_are_reads_of_the_module(svc, host, admin, agent):
    gwguard.write_env(SSH_ALLOW="198.51.100.4", SSH_FILTER="1")
    with scope(admin, None):
        scr = await agent.gw.ssh_screen()
        allow = await agent.gw.ssh_allow()
        busy = await agent.gw.ssh_port_busy(8443)
    assert scr == _views.ssh_screen(svc.ssh_screen())
    assert (scr.allow, scr.filter, allow, busy) == (["198.51.100.4"], True, ["198.51.100.4"], "nginx")


async def test_the_port_change_from_the_chat_is_journaled_and_not_repeated_under_its_key(svc, host, admin, agent):
    with scope(admin, "k-port"):
        first = await agent.gw.ssh_port_change(2222)
    with scope(admin, "k-port"):
        again = await agent.gw.ssh_port_change(2222)
    assert first == again == 22
    assert gwguard.read_env()["SSH_PORT"] == "2222" and host.acts.count(("sshd", 2222)) == 1, host.acts
    assert svc.db.get_state("gw_ssh_port_seen") == "2222"
    assert _journal(svc) == [(admin, "gw.ssh_port_change", "ok")]


async def test_a_foreign_owner_refuses_by_code_with_the_fields_of_the_screen(svc, host, admin, agent):
    host.owner = sshd.SshdOwner("omv", "OMV: Службы → SSH", 2222, "", ["/etc/ssh/sshd_config"])
    with scope(admin, "k-omv"), pytest.raises(ApiError) as e:
        await agent.gw.ssh_port_change(2222)
    assert e.value.name == "failed" and e.value.data == {
        "why": "foreign_owner", "kind": "omv", "where": "OMV: Службы → SSH", "port": 2222, "detail": "",
        "files": ["/etc/ssh/sshd_config"], "listening": 22}
    assert ("sshd", 2222) not in host.acts and "SSH_PORT" not in gwguard.read_env()


@pytest.mark.parametrize("port, data", [(22, {"why": "same", "port": 22}),
                                        (8443, {"why": "busy", "port": 8443, "by": "nginx"})],
                         ids=["same", "busy"])
async def test_the_port_change_refusals_are_codes_with_data(host, admin, agent, port, data):
    with scope(admin, f"k-{port}"), pytest.raises(ApiError) as e:
        await agent.gw.ssh_port_change(port)
    assert (e.value.name, e.value.data) == ("failed", data)


async def test_addresses_and_the_filter_are_actions_of_the_bot(svc, host, admin, agent):
    with scope(admin, "k-add"):
        after = await agent.gw.ssh_allow_add("home2.dyn.example, 203.0.113.7")
    with scope(admin, "k-on"):
        await agent.gw.ssh_filter_put(True)
    with scope(admin, "k-rm"):
        left = await agent.gw.ssh_allow_remove("203.0.113.7")
    with scope(admin, "k-off"):
        await agent.gw.ssh_filter_put(False)
    assert after == ["home2.dyn.example", "203.0.113.7"] and left == ["home2.dyn.example"]
    assert gwguard.read_env()["SSH_FILTER"] == "0" and host.acts.count(("reassert",)) == 2
    assert [o for _a, o, _r in _journal(svc)] == ["gw.ssh_allow_add", "gw.ssh_filter_put", "gw.ssh_allow_remove",
                                                  "gw.ssh_filter_put"]
    with scope(admin, "k-v6"), pytest.raises(ApiError) as e:
        await agent.gw.ssh_allow_add("2001:db8::1")
    assert e.value.data == {"why": "ipv6", "token": "2001:db8::1"}


async def test_the_filter_on_old_plumbing_and_a_timeout_are_codes(svc, host, admin, agent, monkeypatch):
    host.chains.discard("ssh_in")
    with scope(admin, "k-old"), pytest.raises(ApiError) as e:
        await agent.gw.ssh_filter_put(True)
    assert e.value.data == {"why": "old_plumbing"}
    host.chains.add("ssh_in")
    monkeypatch.setattr(gwguard, "reassert",
                        lambda: gwguard.Ran(False, f"юнит обвязки {gwguard.TIMEOUT_MARK} 90 с", why=gwguard.TIMEOUT))
    with scope(admin, "k-slow"), pytest.raises(ApiError) as e:
        await agent.gw.ssh_filter_put(True)
    assert e.value.data == {"why": "timeout", "on": True} and gwguard.read_env()["SSH_FILTER"] == "1"


# ── VPN-транзит и свои списки ────────────────────────────────────────────────

async def test_own_domains_and_the_router_recipe_are_reads(svc, admin, agent, monkeypatch):
    monkeypatch.setattr(gwguard, "run_lan_domain", lambda cmd, domains, **kw: (True, "vpn a.example\nru b.example\n"))
    monkeypatch.setattr(gwguard, "unit_env", lambda key: {"LAN_SUBNETS": "192.0.2.0/24 198.51.100.0/24"}.get(key, ""))
    monkeypatch.setattr(gwguard, "script_status", lambda: {"LAN_ADDR": "192.0.2.10"})
    with scope(admin, None):
        items = await agent.gw.lan()
        router = await agent.gw.router()
    assert sorted(items, key=lambda i: i.domain) == [OwnItem("vpn", "a.example"), OwnItem("ru", "b.example")]
    assert router == Router(net="192.0.2.0/24", addr="192.0.2.10")


async def test_an_own_list_edit_refreshes_the_panel_counts_at_once(svc, admin, agent, monkeypatch):
    seen: list = []
    monkeypatch.setattr(gwguard, "run_lan_domain", lambda cmd, domains, **kw: seen.append((cmd, list(domains)))
                        or (True, "a.example: добавлен"))
    monkeypatch.setattr(svc, "lan_own_counts_refresh", lambda: seen.append("counts"))
    with scope(admin, "k-lan"):
        got = await agent.gw.lan_domains("add", ["a.example"])
    assert got == LanResult(ok=True, out="a.example: добавлен")
    assert seen == [("add", ["a.example"]), "counts"]
    assert _journal(svc) == [(admin, "gw.lan_domains", "ok")]


@pytest.mark.parametrize("active, changed, standby, online, want", [
    (False, True, None, True, ""),
    (True, False, None, True, ""),
    (True, True, False, True, ""),
    (True, True, None, False, "offline"),
    (True, True, True, True, "online"),
], ids=["off", "nothing_new", "no_other_gateway", "offline", "online"])
async def test_the_sync_tail_is_said_only_when_it_is_true(svc, admin, agent, monkeypatch, active, changed, standby,
                                                          online, want):
    reconciled: list[int] = []
    monkeypatch.setattr(svc.agent.own, "own_active", lambda: active)
    monkeypatch.setattr(svc, "own_reconcile", lambda: reconciled.append(1) or changed)
    monkeypatch.setattr(svc.agent.report, "link_standby_known", lambda: standby)
    monkeypatch.setattr(linkclient, "online", lambda: online)
    with scope(admin, "k-sync"):
        got = await agent.gw.own_sync()
    assert got == want
    assert reconciled == ([1] if active else []), "сверка — только при включённой синхронизации"


async def test_own_state_is_the_view_of_the_module(svc, admin, agent, monkeypatch):
    info = {"active": True, "state": "failed", "pending": 2, "err": "DUMMY", "rej": [], "synced": False}
    monkeypatch.setattr(svc.agent.own, "own_status", lambda: (info, []))
    with scope(admin, None):
        got = await agent.gw.own()
    assert got == _views.own_state(info) and (got.state, got.pending, got.err) == ("failed", 2, "DUMMY")


# ── сервер глазами шлюза, обновление, перезапуск ─────────────────────────────

async def test_the_link_view_carries_what_the_gateway_knows_of_the_server(svc, admin, agent, monkeypatch):
    r = svc.agent.report
    monkeypatch.setattr(r, "link_server_bot", lambda: {"username": "srvbot"})
    monkeypatch.setattr(r, "link_standby_known", lambda: None)
    monkeypatch.setattr(r, "link_slot_name", lambda: "Шлюз-1")
    monkeypatch.setattr(r, "lan_virtual", lambda: ["10.240.1.0/24"])
    monkeypatch.setattr(r, "carries_traffic", lambda: True)
    with scope(admin, None):
        got = await agent.gw.link()
    assert got == Link(server_bot={"username": "srvbot"}, standby_known=None, slot_name="Шлюз-1",
                       lan_virtual=["10.240.1.0/24"], carries_traffic=True)


@pytest.mark.parametrize("online, want", [(True, Channel(online=True, role="standby")),
                                          (False, Channel(online=False, role=""))], ids=["online", "offline"])
async def test_the_channel_is_the_session_and_the_role_only_while_it_is_open(svc, admin, agent, monkeypatch,
                                                                             online, want):
    monkeypatch.setattr(linkclient, "online", lambda: online)
    monkeypatch.setattr(svc.agent.report, "link_role", lambda: "standby")
    with scope(admin, None):
        assert await agent.gw.channel() == want


async def test_the_update_line_names_the_server_bot_only_when_the_update_failed(svc, admin, agent, monkeypatch):
    monkeypatch.setattr(svc.agent.report, "link_server_bot", lambda: {"username": "srvbot"})
    monkeypatch.setattr(svc.agent.upd, "panel", lambda: {"state": "failed", "target": "v4.9.0", "prev": "v4.2.0",
                                                         "error": "DUMMY", "how": "rolled_back", "why": "",
                                                         "tries": 1})
    with scope(admin, None):
        failed = await agent.gw.upd_panel()
    monkeypatch.setattr(svc.agent.upd, "panel", lambda: {"state": "updating", "target": "v4.9.0"})
    with scope(admin, None):
        going = await agent.gw.upd_panel()
    assert failed.server_bot == {"username": "srvbot"} and failed.how == "rolled_back"
    assert going == UpdPanel(state="updating", target="v4.9.0")


async def test_the_awg_restart_is_an_action_of_the_bot(svc, admin, agent, monkeypatch):
    monkeypatch.setattr(svc, "restart_link", lambda: (False, "DUMMY: не поднялся"))
    with scope(admin, "k-awg"):
        got = await agent.gw.restart_awg()
    assert got == Done(ok=False, detail="DUMMY: не поднялся")
    assert _journal(svc) == [(admin, "gw.restart_awg", "ok")]


def test_without_a_part_its_operations_refuse_and_the_update_line_is_empty(svc):
    a = svc.agent
    gw = gw_ops.Gw(clock=a.clock, cfg=a.cfg, keep=a.keep, host=a.host, mon=a.mon)
    assert gw.upd_panel() == UpdPanel(state="")
    for call in (gw.ssh_screen, gw.lan, gw.own, gw.link, gw.own_sync):
        with pytest.raises(Exception) as e:
            call()
        assert getattr(e.value, "data", None) == {"why": "off"}, call


# ── права ────────────────────────────────────────────────────────────────────

def test_the_screen_operations_are_in_the_contract_and_the_acts_are_open_to_the_bot_only():
    names = ops_of(GwApi, "gw")
    assert set(SCREEN_OPS) <= set(names)
    acts = {f"gw.{n}" for n in SCREEN_OPS if kind_of(names[n]) == "act"}
    assert acts == BOT_SCREEN_ACTS
    assert acts <= serve.BOT_ACTS and not acts & serve.GW_ACTS, "действия экранов терминалу шлюза не открывались"


@pytest.fixture(scope="module")
def stand(tmp_path_factory):
    s = AccessStand(tmp_path_factory.mktemp("gwscreens") / "a.db")
    yield s
    s.close()


WHO = {"admin_tg": None, "admin_cli": None, "key_admin": "via", "user": "role", "holder": "role",
       "peer_admin": "role", "stranger": "role", "key_user": "role", "guest": "role", "nobody": "role"}


@pytest.mark.parametrize("name", [f"gw.{n}" for n in SCREEN_OPS])
@pytest.mark.parametrize("kind", sorted(WHO))
def test_each_screen_operation_is_for_the_gateway_administrator_in_its_chat_and_terminal(stand, name, kind):
    assert name in POLICY
    try:
        stand.access.authorize(SESSION, stand.people.actors[kind], op(name))
        got = None
    except Exception as e:                                # noqa: BLE001
        got = e.data["why"]
    assert got == WHO[kind], (name, kind)


async def test_a_user_of_the_gateway_bot_is_refused_by_role(svc, host, agent):
    with scope("telegram:999", "k-x"), pytest.raises(ApiError) as e:
        await agent.gw.ssh_port_change(2222)
    assert (e.value.name, e.value.data) == ("denied", {"why": "role"})
    assert ("sshd", 2222) not in host.acts and "SSH_PORT" not in gwguard.read_env()

