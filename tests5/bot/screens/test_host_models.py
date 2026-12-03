"""Модели хоста пары без агентов: ответы операций пути сопряжения проходят кодек договора, провод решает рукопожатие
по состоянию обеих сторон, шлюз пары до подключения — без аплинка и метки выпуска."""
from __future__ import annotations

import tempfile
from typing import Any

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.keys import pubkey_of
from awgbot.core.fw.model import AcctDevice, HostSpec
from awgbot.core.iface.model import Peer
from awgbot.core.link.model import Conf, ConfLine, GwEnv, SlotLink, UplinkKeys
from awgbot.core.route.model import ProbeTarget
from awgbot.proto.types import Addr4, IfName, Net4, Port
from tests5.bot.screens.kit.host import Live, ServerHost
from tests5.bot.screens.kit.host_gw import LINK, UPLINK, WAN, GatewayHost
from tests5.bot.screens.kit.host_link import wg_key
from tests5.bot.screens.kit.host_wire import Wires, connect
from tests5.kit.clock import FakeClock
from tests5.kit.host import FakeHost, core_api
from tests5.kit.neighbour import check_wire, methods_of

SLOT = "awgs1"
SLOT_LINK = SlotLink(iface=IfName(SLOT), port=Port(51830), net=Net4("10.9.0.0/30"))
JOIN = "0123456789abcdef"
SPEC = HostSpec(ssh_port=Port(22), tunnel_nets4=(Net4("10.8.1.0/24"),), tunnel_ifs=(IfName("awg0"),))
TOKEN = "123456789:" + "DUMMY" * 5
UP_PRIV = wg_key(41)                                      # закрытый ключ аплинка шлюза (устройство слота)
UP_PUB = pubkey_of(UP_PRIV)
TABLE = 200                                               # таблица фичи маршрутизации
ACCESS = 0x10000                                          # метка доступа (вне битов слотов)
TARGETS = (ProbeTarget(host="example.org", port=Port(443)),)
ACCT_DEV = AcctDevice(id=3, addr=Addr4("10.8.1.3"))


def _conf(kind: str, priv: str, pub: str) -> Conf:
    allowed = "10.9.0.1/32" if kind == "link" else "0.0.0.0/0"
    return Conf(kind=kind, lines=(  # type: ignore[arg-type]
        ConfLine(section="Interface", index=0, key="PrivateKey", value=priv),
        ConfLine(section="Interface", index=0, key="Address", value="10.9.0.2/30"),
        ConfLine(section="Peer", index=0, key="PublicKey", value=pub),
        ConfLine(section="Peer", index=0, key="Endpoint", value="203.0.113.10:51830"),
        ConfLine(section="Peer", index=0, key="AllowedIPs", value=allowed)))


UP_CONF = _conf("uplink", UP_PRIV, wg_key(1))


def _call(host: FakeHost, op: str, *args: Any) -> Any:
    """Операция через подставную службу хоста (аргументы — кодеком), ответ — кодеком ответа договора."""
    module, _, name = op.partition(".")
    value = getattr(host.of(module, core_api(module)), name)(*args)
    check_wire("core", op, methods_of(core_api(module))[name], result=value, check_result=True)
    return value


class World:
    """Сервер со слотом и шлюз пары на одних часах, связанные проводами."""

    def __init__(self, *, wired: bool = True) -> None:
        self.clock = FakeClock()
        self.server = ServerHost(moment=self.clock.moment)
        self.gw = GatewayHost(moment=self.clock.moment, joined=False)
        self.srv, self.gwh = self.server.fake(), self.gw.fake()
        self.wires: Wires | None = connect(self.server, self.gw, SLOT, self.now) if wired else None

    def now(self) -> int:
        return int(self.clock.now().timestamp())

    def stage(self) -> Conf:
        """Сервер ставит слот; ответ — шлюзовая сторона на живых ключах (как в токене подключения)."""
        _call(self.srv, "link.slot_join", SLOT_LINK, "stage", JOIN)
        conf: Conf = _call(self.srv, "link.slot_side", IfName(SLOT), "live")
        return conf

    def hs(self) -> tuple[int | None, int | None]:
        """Рукопожатие линка глазами сервера (`iface.show`) и шлюза (`iface.handshake`)."""
        (peer,) = _call(self.srv, "iface.show", IfName(SLOT))
        return peer.handshake, _call(self.gwh, "iface.handshake", IfName(LINK)).at


def _token_fd() -> Any:
    tmp = tempfile.TemporaryFile()
    tmp.write(TOKEN.encode())
    tmp.flush()
    return tmp


# ── (1) каждая операция пути сопряжения отвечает по договору ────────────────
SERVER_OPS: list[tuple[str, tuple[Any, ...], tuple[tuple[str, tuple[Any, ...]], ...]]] = [
    ("link.slot_join", (SLOT_LINK, "stage", JOIN), ()),
    ("link.slot_join", (SLOT_LINK, "revert"), ()),
    ("link.slot_join", (SLOT_LINK, "drop"), (("stage", ()),)),
    ("link.slot_side", (IfName(SLOT), "live"), (("stage", ()),)),
    ("link.slot_side", (IfName(SLOT), "next"), (("stage", ()), ("link.slot_rekey", (SLOT_LINK, "stage")))),
    ("link.slot_rekey", (SLOT_LINK, "stage"), (("stage", ()),)),
    ("link.slot_rekey", (SLOT_LINK, "commit"), (("stage", ()), ("link.slot_rekey", (SLOT_LINK, "stage")))),
    ("link.slot_rekey", (SLOT_LINK, "commit"), (("stage", ()),)),
    ("link.slot_rekey", (SLOT_LINK, "revert"), (("stage", ()),)),
    ("link.slot_rekey", (SLOT_LINK, "drop"), (("stage", ()),)),
    ("fw.host_put", (SPEC,), ()), ("fw.host_state", (), ()), ("fw.host_set", ("tunnel_nets4",), ()),
    ("fw.host_accepted", (), ()), ("fw.host_render", (SPEC,), ()),
    ("route.default_devs", (), ()), ("host.fw_rivals", (), ()), ("dns.admin_state", (), ()),
    ("host.sshd_listening", (), ()), ("host.sshd_effective", (), ()), ("host.sshd_owner", (), ()),
    ("iface.heads", (), (("stage", ()),)),
    ("iface.show", (IfName(SLOT),), (("stage", ()),)),
    ("iface.peer_put", (IfName("awg0"), Peer(pub=UP_PUB, psk=None, ips=(Net4("10.8.1.9/32"),))), ()),
    ("iface.psk", (), ()), ("iface.params", (IfName("awg0"),), ()),
    ("unit.state", ("awg-agent.service",), ()),
    # политика слотов и таблица адресов в туннеле (`PolicyHost`)
    ("route.rule_put", (TABLE, ACCESS), ()),
    ("route.active_put", (TABLE, IfName(SLOT)), (("stage", ()),)),
    ("route.active_put", (TABLE, IfName(SLOT)), ()),
    ("route.slot_put", (TABLE, 1, IfName(SLOT), None), (("stage", ()),)),
    ("route.slot_put", (TABLE, 1, IfName(SLOT), None), ()),
    ("route.slot_drop", (TABLE, 1), (("route.slot_put", (TABLE, 1, IfName(SLOT), None)),)),
    ("route.slot_drop", (TABLE, 1), ()),
    ("route.clamp_add", (IfName(SLOT),), ()),
    ("route.policy_state", (), ()),
    ("route.policy_state", (), (("stage", ()), ("route.rule_put", (TABLE, ACCESS)),
                                ("route.active_put", (TABLE, IfName(SLOT))),
                                ("route.slot_put", (TABLE, 1, IfName(SLOT), None)))),
    ("route.probe", (TARGETS, 3, ACCESS), ()),
    ("route.probe", (TARGETS, 3, 1 << 1), (("route.slot_put", (TABLE, 1, IfName(SLOT), None)),)),
    ("route.lanmap_present", (), ()),
    ("route.lanmap_put", ((), Net4("10.200.0.0/16"), ()), ()),
    # таблица учёта трафика через шлюзы (`AcctHost`) и факты самопроверки обвязки
    ("fw.acct_get", (), ()),
    ("fw.acct_put", ((IfName(SLOT),), (Net4("10.8.1.0/24"),), (ACCT_DEV,)), ()),
    ("fw.acct_get", (), (("fw.acct_put", ((IfName(SLOT),), (Net4("10.8.1.0/24"),), (ACCT_DEV,))),)),
    ("route.facts", (IfName(SLOT), ("10.8.1.0/24",)), ()),
]

GW_OPS: list[tuple[str, tuple[Any, ...], tuple[tuple[str, tuple[Any, ...]], ...]]] = [
    ("link.gw_join", (_conf("link", wg_key(3), wg_key(2)), Port(51830)), ()),
    ("link.gw_link_get", ("link",), ()), ("link.gw_link_get", ("uplink",), ()),
    ("link.gw_link_get", ("uplink",), (("link.gw_uplink_begin", (UP_CONF, IfName(UPLINK), UplinkKeys(None, None), 5)),)),
    ("route.default_route", (), ()), ("route.link_routes", (IfName(WAN),), ()),
    ("link.gw_link_apply", (_conf("link", wg_key(3), wg_key(2)), (Net4("192.0.2.0/24"),), None), ()),
    ("link.gw_issued", (), ()), ("link.gw_issued_put", ("2026-11-05T14:05:00+03:00",), ()),
    ("link.gw_issued", (), (("link.gw_issued_put", ("2026-11-05T14:05:00+03:00",)),)),
    ("link.gw_join_finish", (Port(51830), GwEnv(client_subnet=Net4("10.8.1.0/24"))), ()),
    ("job.wait", ("0000000000000001", 10), (("link.gw_join_finish", (None, GwEnv())),)),
    ("iface.params", (IfName(LINK),), ()), ("link.gw_env", (), ()), ("unit.state", ("awg-link-gw.service",), ()),
    ("link.gw_env_put", (GwEnv(lan_mode=True, lan_subnets=(Net4("192.0.2.0/24"),), link_channel_port=Port(51830)),
                         ("resolver",)), (("link.gw_join_finish", (None, GwEnv())),)),   # юнит — после `install`
    ("link.gw_reassert", (), ()),
    ("iface.handshake", (IfName(LINK),), ()), ("iface.handshake", (IfName(UPLINK),), ()),
    ("iface.show", (IfName(LINK),), ()),
    ("link.gw_uplink_begin", (UP_CONF, IfName(UPLINK), UplinkKeys(pub=None, prev_pub=None), 5), ()),
    ("link.gw_uplink_end", (IfName(UPLINK), True, None),
     (("link.gw_uplink_begin", (UP_CONF, IfName(UPLINK), UplinkKeys(None, None), 5)),)),
    ("link.gw_uplink_end", (IfName(UPLINK), False, UplinkKeys(None, None)),
     (("link.gw_uplink_begin", (UP_CONF, IfName(UPLINK), UplinkKeys(None, None), 5)),)),
    ("link.gw_uplink_end", (IfName(UPLINK), True, None), ()),
    ("unit.adapter_put", ("telegram", "fd"), ()),
    ("unit.adapter_settle", ("telegram", True), (("unit.adapter_put", ("telegram", "fd")),)),
    ("unit.adapter_settle", ("telegram", False), ()),
]


def _args(args: tuple[Any, ...], keep: list[Any]) -> tuple[Any, ...]:
    """Дескриптор токена открывается на время вызова (`"fd"` в перечне)."""
    out = []
    for a in args:
        if a == "fd":
            keep.append(_token_fd())
            a = keep[-1].fileno()
        out.append(a)
    return tuple(out)


@pytest.mark.parametrize("op,args,pre", SERVER_OPS, ids=[f"{o}-{i}" for i, (o, _a, _p) in enumerate(SERVER_OPS)])
def test_server_op_answers_by_contract(op: str, args: tuple[Any, ...], pre: Any) -> None:
    w = World()
    for step, step_args in pre:
        w.stage() if step == "stage" else _call(w.srv, step, *step_args)
    _call(w.srv, op, *args)


@pytest.mark.parametrize("op,args,pre", GW_OPS, ids=[f"{o}-{i}" for i, (o, _a, _p) in enumerate(GW_OPS)])
def test_gateway_op_answers_by_contract(op: str, args: tuple[Any, ...], pre: Any) -> None:
    w, keep = World(), []
    for step, step_args in pre:
        _call(w.gwh, step, *_args(step_args, keep))
    _call(w.gwh, op, *_args(args, keep))
    for f in keep:
        f.close()


# ── (2) провод ──────────────────────────────────────────────────────────────
def test_paired_keys_handshake_now_on_both_sides() -> None:
    w = World()
    conf = w.stage()
    w.clock.shift(minutes=5)
    _call(w.gwh, "link.gw_join", conf, None)
    assert w.hs() == (w.now(), w.now())


def test_unpaired_keys_no_handshake() -> None:
    w = World()
    w.stage()
    _call(w.gwh, "link.gw_join", _conf("link", wg_key(3), wg_key(2)), None)
    assert w.hs() == (None, None)
    assert w.wires is not None
    w.wires.link.beat(w.now())
    assert w.hs() == (None, None), "непарные ключи рукопожались по такту мира"


def test_beat_moves_handshake_cut_holds_it_mend_releases() -> None:
    w = World()
    _call(w.gwh, "link.gw_join", w.stage(), None)
    assert w.wires is not None
    first = w.now()
    w.clock.shift(minutes=2)
    w.wires.link.beat(w.now())
    assert w.hs() == (w.now(), w.now())
    w.wires.link.cut()
    held = w.now()
    w.clock.shift(minutes=2)
    w.wires.link.beat(w.now())
    assert w.hs() == (held, held), "перерезанный провод рукопожался"
    w.wires.link.mend()
    w.wires.link.beat(w.now())
    assert w.hs() == (w.now(), w.now()) and w.now() > held > first


def test_kick_while_cut_leaves_no_handshake() -> None:
    w = World()
    conf = w.stage()
    assert w.wires is not None
    w.wires.link.cut()
    _call(w.gwh, "link.gw_join", conf, None)
    assert w.hs() == (None, None)


def test_server_link_down_no_handshake() -> None:
    w = World()
    conf = w.stage()
    w.server.links.slots[SLOT].up = False
    _call(w.gwh, "link.gw_join", conf, None)
    assert _call(w.gwh, "iface.handshake", IfName(LINK)).at is None


def test_without_wire_models_keep_their_fields() -> None:
    w = World(wired=False)
    conf = w.stage()
    w.server.links.slots[SLOT].handshake = 1_700_000_000
    w.gw.link_handshake = 1_700_000_100
    _call(w.gwh, "link.gw_join", conf, None)
    assert w.hs() == (1_700_000_000, 1_700_000_100)


# ── (3) смена ключей: рукопожатие — после фиксации на сервере ────────────────
def test_rekey_handshake_only_after_server_commit() -> None:
    w = World()
    _call(w.gwh, "link.gw_join", w.stage(), None)
    _call(w.srv, "link.slot_rekey", SLOT_LINK, "stage")
    nxt = _call(w.srv, "link.slot_side", IfName(SLOT), "next")
    before = w.now()
    assert w.hs() == (before, before)
    w.clock.shift(seconds=30)
    got = _call(w.gwh, "link.gw_link_apply", nxt, (), None)
    assert got.how == "restarted"
    # ядро помнит прежнее рукопожатие: оно стареет, а не пропадает и не становится новее
    assert w.hs() == (before, before), "новые ключи шлюза рукопожались со старыми ключами сервера"
    w.clock.shift(seconds=2)
    assert _call(w.srv, "link.slot_rekey", SLOT_LINK, "commit").how == "committed"
    assert w.hs() == (w.now(), w.now())


def test_same_conf_apply_keeps_handshake() -> None:
    w = World()
    conf = w.stage()
    _call(w.gwh, "link.gw_join", conf, None)
    at = w.now()
    w.clock.shift(minutes=1)
    assert _call(w.gwh, "link.gw_link_apply", conf, (), None).how == "unchanged"
    assert w.hs() == (at, at)


# ── (4) шлюз пары до подключения ─────────────────────────────────────────────
def test_unjoined_gateway_has_no_uplink_nor_issued_mark() -> None:
    w = World()
    assert _call(w.gwh, "link.gw_link_get", "uplink") is None
    # установщик шлюза конфига линка не кладёт: сессии канала до команды подключения не к кому идти
    assert _call(w.gwh, "link.gw_link_get", "link") is None
    assert _call(w.gwh, "link.gw_issued") is None
    assert IfName(UPLINK) not in _call(w.gwh, "iface.names")
    hs = _call(w.gwh, "iface.handshake", IfName(UPLINK))
    assert (hs.present, hs.at) == (False, None)
    st = _call(w.gwh, "link.gw_state")
    assert (st.uplink, st.uplink_if) == ("", None)
    with pytest.raises(HostRefused):
        _call(w.gwh, "iface.show", IfName(UPLINK))


def test_uplink_transaction_installs_and_commit_keeps() -> None:
    w = World()
    _call(w.gwh, "link.gw_join_finish", None, GwEnv())     # аплинк ставит документ после полной обвязки: юнит есть
    w.server.peers[UP_PUB] = Live(psk=None, address="10.8.1.9")
    keys = UplinkKeys(pub=UP_PUB, prev_pub=None)
    got = _call(w.gwh, "link.gw_uplink_begin", UP_CONF, IfName(UPLINK), keys, 5)
    assert got.how == "installed"
    assert _call(w.gwh, "link.gw_env").gateway_pubkey == UP_PUB
    assert _call(w.gwh, "iface.handshake", IfName(UPLINK)).at == w.now()
    assert w.server.peers[UP_PUB].handshake == w.now(), "сервер не видит рукопожатия аплинка у пира устройства"
    assert _call(w.gwh, "link.gw_uplink_end", IfName(UPLINK), True, None).how == "committed"
    assert _call(w.gwh, "link.gw_link_get", "uplink") == UP_CONF
    assert IfName(UPLINK) in _call(w.gwh, "iface.names")
    st = _call(w.gwh, "link.gw_state")
    assert (st.uplink_if, st.mark) == (IfName(UPLINK), "confirmed")
    assert _call(w.gwh, "link.gw_uplink_end", IfName(UPLINK), True, None).how == "unchanged"
    assert _call(w.gwh, "link.gw_uplink_begin", UP_CONF, IfName(UPLINK), keys, 5).how == "unchanged"


def test_uplink_unknown_key_no_handshake_and_revert_removes() -> None:
    w = World()
    _call(w.gwh, "link.gw_uplink_begin", UP_CONF, IfName(UPLINK), UplinkKeys(None, None), 5)
    assert _call(w.gwh, "iface.handshake", IfName(UPLINK)).at is None, "сервер не знает ключа, а аплинк рукопожался"
    assert _call(w.gwh, "link.gw_uplink_end", IfName(UPLINK), False, UplinkKeys(None, None)).how == "reverted"
    assert _call(w.gwh, "link.gw_link_get", "uplink") is None


def test_world_mark_survives_uplink() -> None:
    w = World()
    w.gw.mark = "unmarked"
    _call(w.gwh, "link.gw_uplink_begin", UP_CONF, IfName(UPLINK), UplinkKeys(None, None), 5)
    _call(w.gwh, "link.gw_uplink_end", IfName(UPLINK), True, None)
    assert _call(w.gwh, "link.gw_state").mark == "unmarked"


def test_issued_put_then_read() -> None:
    w = World()
    at = "2026-11-05T14:05:00+03:00"
    assert _call(w.gwh, "link.gw_issued_put", at) is True
    assert _call(w.gwh, "link.gw_issued_put", at) is False
    assert _call(w.gwh, "link.gw_issued") == at


def test_joined_gateway_keeps_standing_uplink() -> None:
    gw = GatewayHost(moment=FakeClock().moment)
    host = gw.fake()
    assert _call(host, "link.gw_link_get", "uplink") is not None
    assert _call(host, "iface.handshake", IfName(UPLINK)).present is True
    assert IfName(UPLINK) in _call(host, "iface.names")


# ── параметры юнита обвязки, обвязка заново, адаптер ────────────────────────
def test_env_put_writes_and_answers_previous() -> None:
    w = World()
    patch = GwEnv(lan_mode=True, lan_subnets=(Net4("198.51.100.0/24"),), link_channel_port=Port(51830))
    _call(w.gwh, "link.gw_join_finish", None, GwEnv())          # юнита обвязки нет до полной обвязки сопряжения
    got = _call(w.gwh, "link.gw_env_put", patch, ("admin_ips",))
    assert got.changed is True
    assert got.prev == GwEnv(lan_mode=False, lan_subnets=(), link_channel_port=None, admin_ips=())
    assert set(got.dropped) == {"lan_subnets", "link_channel_port", "admin_ips"}
    env = _call(w.gwh, "link.gw_env")
    assert (env.lan_mode, env.lan_subnets, env.link_channel_port, env.admin_ips) == (
        True, (Net4("198.51.100.0/24"),), Port(51830), None)
    assert _call(w.gwh, "link.gw_state").lan_mode is True
    again = _call(w.gwh, "link.gw_env_put", patch, ())
    assert again.changed is False and again.prev.lan_subnets == (Net4("198.51.100.0/24"),)


def test_env_carries_join_finish_params() -> None:
    w = World()
    _call(w.gwh, "link.gw_join_finish", Port(51830), GwEnv(resolver="10.8.1.1"))  # type: ignore[arg-type]
    assert _call(w.gwh, "link.gw_env").resolver == "10.8.1.1"


def test_reassert_counts() -> None:
    w = World()
    assert _call(w.gwh, "link.gw_reassert").how == "done"
    assert w.gw.join.reasserts == 1


def test_adapter_put_settle_lifecycle() -> None:
    w = World()
    with _token_fd() as f:
        assert _call(w.gwh, "unit.adapter_put", "telegram", f.fileno()).prev is False
    assert w.gw.join.adapter_token == TOKEN
    assert _call(w.gwh, "unit.adapter_settle", "telegram", True) == "kept"
    assert _call(w.gwh, "unit.adapter_settle", "telegram", True) == "idle"
    with _token_fd() as f:
        assert _call(w.gwh, "unit.adapter_put", "telegram", f.fileno()).prev is True
    assert _call(w.gwh, "unit.adapter_settle", "telegram", False) == "restored"
    assert w.gw.join.adapter_token == TOKEN


def test_adapter_refused_without_previous_turns_off() -> None:
    w = World()
    with _token_fd() as f:
        _call(w.gwh, "unit.adapter_put", "telegram", f.fileno())
    assert _call(w.gwh, "unit.adapter_settle", "telegram", False) == "off"
    assert w.gw.join.adapter_token is None


def test_adapter_bad_token_shape_refused() -> None:
    w = World()
    with tempfile.TemporaryFile() as f:
        f.write(b"DUMMY")
        f.flush()
        with pytest.raises(HostRefused) as e:
            _call(w.gwh, "unit.adapter_put", "telegram", f.fileno())
    assert (e.value.refusal.code, e.value.refusal.why) == ("invalid", "shape")
    assert w.gw.join.adapter_token is None


# ── (5) политика слотов: куда уходит зонд наружу ────────────────────────────
def _carrying(w: World) -> None:
    """Слот поставлен и рукопожался, политика доступа ведёт в его линк."""
    _call(w.gwh, "link.gw_join", w.stage(), None)
    _call(w.srv, "route.rule_put", TABLE, ACCESS)
    _call(w.srv, "route.active_put", TABLE, IfName(SLOT))
    _call(w.srv, "route.slot_put", TABLE, 1, IfName(SLOT), None)


def test_probe_goes_where_the_mark_leads_and_passes_through_a_paired_link() -> None:
    w = World()
    _carrying(w)
    assert _call(w.srv, "route.probe", TARGETS, 3, ACCESS).ok
    assert _call(w.srv, "route.probe", TARGETS, 3, 1 << 1).ok
    assert w.server.policy.probes == [(ACCESS, SLOT), (1 << 1, SLOT)]
    assert not _call(w.srv, "route.probe", TARGETS, 3, 1 << 2).ok, "бит чужого слота провёл зонд"


def test_probe_without_the_mark_rule_leads_nowhere() -> None:
    """Без правила метки зонд пошёл бы основной таблицей — модель не выдаёт его за путь через линк."""
    w = World()
    _call(w.gwh, "link.gw_join", w.stage(), None)
    _call(w.srv, "route.active_put", TABLE, IfName(SLOT))
    assert not _call(w.srv, "route.probe", TARGETS, 3, ACCESS).ok


def test_probe_fails_through_a_cut_wire_and_passes_after_mend() -> None:
    w = World()
    _carrying(w)
    assert w.wires is not None
    w.wires.link.cut()
    assert not _call(w.srv, "route.probe", TARGETS, 3, ACCESS).ok
    w.wires.link.mend()
    assert _call(w.srv, "route.probe", TARGETS, 3, ACCESS).ok


def test_policy_state_names_only_routes_into_links_that_are_up() -> None:
    w = World()
    _carrying(w)
    st = _call(w.srv, "route.policy_state")
    assert (st.rule, st.route, [(s.slot, s.route) for s in st.slots]) == (True, SLOT, [(1, SLOT)])
    w.server.links.slots[SLOT].up = False
    st = _call(w.srv, "route.policy_state")
    assert (st.route, [s.route for s in st.slots]) == (None, [None])
    assert _call(w.srv, "route.active_put", TABLE, IfName(SLOT)).missed[0].why == "no_link"


def test_no_access_route_is_taken_and_misses_nothing() -> None:
    """Маршрута нет (`active_put(table, None)`): как служба хоста — без пропущенных частей; иначе такт агента
    повторял бы снятие вечно."""
    w = World()
    _carrying(w)
    got = _call(w.srv, "route.active_put", TABLE, None)
    assert (w.server.policy.active, got.missed, got.changed) == (None, (), True)
    assert _call(w.srv, "route.policy_state").route is None
    assert not _call(w.srv, "route.probe", TARGETS, 3, ACCESS).ok, "метка ведёт в снятый маршрут"
    assert _call(w.srv, "route.active_put", TABLE, None).changed is False


def test_one_table_for_all_policy_edits_and_clamps_reach_the_transit_state() -> None:
    w = World()
    _call(w.srv, "route.rule_put", TABLE, ACCESS)
    with pytest.raises(HostRefused) as e:
        _call(w.srv, "route.slot_put", TABLE + 1, 1, IfName(SLOT), None)
    assert e.value.refusal.code == "invalid"
    assert _call(w.srv, "route.clamp_add", IfName(SLOT)) and not _call(w.srv, "route.clamp_add", IfName(SLOT))
    assert _call(w.srv, "route.state").clamps == (SLOT,)
