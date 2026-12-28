"""Служба хоста стенда за сокетом: ответ модели через настоящий клиент агента (`HostClient.connect`) тот же, что у
подставной службы хоста в процессе; отказы модели приходят той же `HostRefusal`; пробел модели — отказ и строка
журнала пробелов; дескриптор поставки доходит до установщика; ответ не по договору — отказ, а не значение."""
from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import os
import tempfile
from pathlib import Path
from typing import Any, Callable, Iterator

import pytest

from awgbot.agent.kernel.host import HostClient, HostRefused
from awgbot.core.os.base import Role
from awgbot.core.fw.model import GwLocal, HostSpec
from awgbot.core.iface.model import Peer
from awgbot.core.route.model import HostParams
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import HostRefusal
from awgbot.proto.types import Addr4, IfName, Net4, Port, WgKey
from tests5.bot.screens.kit import host as srv_kit
from tests5.bot.screens.kit import host_acct, host_gw, host_gw_join, host_gw_update, host_ifaces, host_link
from tests5.bot.screens.kit import host_route
from tests5.bot.screens.kit.agent import _missing
from tests5.bot.screens.kit.host_gw_update import Installer, archive
from tests5.bot.screens.kit.hostsock import serve, served_of
from tests5.bot.screens.test_host_models import (ACCESS, GW_OPS, JOIN, SERVER_OPS, SLOT, SLOT_LINK, TABLE,
                                                 UP_PUB)
from tests5.kit.clock import FakeClock
from tests5.kit.host import FakeHost, core_api
from tests5.kit.script import Unprogrammed

IFACE = IfName(srv_kit.IFACE)
SHA = hashlib.sha256(archive("1.3.0")).hexdigest()
ARCHIVE = "archive"                                       # на месте аргумента — дескриптор архива поставки 1.3.0
PEER = Peer(pub=WgKey(UP_PUB), psk=None, ips=(Net4("10.8.1.9/32"),))
PARAMS = HostParams(subnet=Net4("10.8.1.0/24"), dns1="10.8.1.1", dns2=None, admin_dns=Addr4("10.8.1.1"), iface=IFACE)
STAGE = ("link.slot_join", (SLOT_LINK, "stage", JOIN))
DEFINE = ("iface.define", (IfName("awg1"), "10.8.2", None))
PROVISION = ("route.provision", ("25",))
APPLY = ("update.apply", (ARCHIVE, "", "s1", SHA))


def _down(model: Any) -> None:
    model.up = False                                      # интерфейса сервера в ядре нет: `iface.show` — отказ


def _smart(model: Any) -> None:
    model.root_dev, model.smart_verdict = "mmcblk0", "OK"


def _silent(model: Any) -> None:
    model.silent.add("link.gw_state")


Step = Any                                                 # («модуль.операция», аргументы) либо правка модели
Case = tuple[str, tuple[Any, ...], tuple[Step, ...]]

# установщик роли (`host_gw_update.Installer`) — один класс у сервера и шлюза
UPDATE: list[Case] = [("update.state", (), ()), APPLY + ((),),
                      ("update.apply", (ARCHIVE, "", "s1", "0" * 64), ()),
                      ("update.apply", (ARCHIVE, "", "s2", SHA), (APPLY,)),
                      ("update.alive", (), ()), ("update.commit", (), ()), ("update.revert_ready", (), ()),
                      ("update.revert", (), (APPLY,)), ("update.revert", (), ())]

SERVER: list[Case] = [*UPDATE, *((op, args, tuple(STAGE if p[0] == "stage" else p for p in pre)) for op, args, pre in SERVER_OPS),
                      ("host.metrics", (), ()), ("host.boot", (), ()),
                      ("iface.show", (IFACE,), ()), ("iface.show", (IFACE,), (_down,)),
                      ("iface.peer_put", (IFACE, PEER), (("iface.peer_put", (IFACE, PEER)),)),
                      ("iface.peer_del", (IFACE, WgKey(UP_PUB)), (("iface.peer_put", (IFACE, PEER)),)),
                      ("iface.peer_renew", (IFACE, WgKey(UP_PUB)), (("iface.peer_put", (IFACE, PEER)),)),
                      ("iface.addrs", (IFACE,), ()), ("iface.allowed", (IFACE,), (("iface.peer_put", (IFACE, PEER)),)),
                      ("iface.live_addrs", (IFACE,), ()), ("iface.addrs_all", (), ()),
                      ("fw.drop_put", ((Addr4("198.51.100.7"),), 3), ()),
                      ("fw.drop_get", (), (("fw.drop_put", ((Addr4("198.51.100.7"),), 3)),)),
                      ("route.host_put", (PARAMS,), ()), PROVISION + ((),),
                      ("route.provision_result", ("0000000000000001",), (PROVISION,)),
                      ("job.wait", ("0000000000000001", 10), (PROVISION,)),
                      ("route.state", (), ()), ("route.hooks_put", ((Net4("10.8.1.0/24"),),), ()),
                      ("route.rules_put", ((), ACCESS), ()), ("route.domains_put", ((),), ()),
                      ("route.dst_ensure", ("vpn_dst",), ()),
                      ("route.src_put", ("vpn_src", (Addr4("10.8.1.5"),)), ()),
                      ("route.set_del", ("vpn_src",), (("route.src_put", ("vpn_src", (Addr4("10.8.1.5"),))),)),
                      ("route.slot_put", (TABLE + 1, 1, IfName(SLOT), None), (("route.rule_put", (TABLE, ACCESS)),)),
                      ("dns.users_state", (), ()),
                      ("link.slot_put", (SLOT_LINK, "reassert"), (STAGE,)),
                      ("link.slot_put", (SLOT_LINK, "adopt"), ()),          # конфига линка нет — исход «отказ»
                      ("link.slot_reset", (SLOT_LINK,), (STAGE,)), ("link.slot_rollback", (SLOT_LINK,), (STAGE,)),
                      ("link.slot_ping", (IfName(SLOT), 3), (STAGE,)),
                      ("host.awg_gen", (), ()), ("job.running", (), ()), DEFINE + ((),),
                      ("iface.define_result", ("0000000000000001",), (DEFINE,)),
                      ("unit.iface_state", (IfName("awg1"),), (DEFINE,)),
                      ("iface.params", (IfName("awg1"),), (DEFINE,))]

GATEWAY: list[Case] = [*GW_OPS,
                       ("host.boot", (), ()), ("host.metrics", (), ()), ("host.throttled", (), ()),
                       ("host.kernels", (), ()), ("host.awg_module", (), ()), ("host.awg_gen", (), ()),
                       ("host.sshd_owner", (), ()), ("host.sshd_listening", (), ()), ("host.sshd_effective", (), ()),
                       ("host.omv_firewall_rules", (), ()), ("host.smart", ("mmcblk0",), (_smart,)),
                       ("link.gw_state", (), ()), ("link.gw_state", (), (_silent,)),
                       ("fw.gw_table", (), ()), ("fw.gw_forward", (), ()), ("fw.gw_local", (), ()),
                       ("fw.gw_set_put", ("ssh_allow4", ("198.51.100.0/24",)), ()),
                       ("fw.gw_local_put", (GwLocal(ssh_filter=True, ssh_allow=()),), ()),
                       ("route.link_routes6", (IfName(host_gw.WAN),), ()),
                       ("route.gw_policy", (TABLE, ACCESS, IfName(host_gw.UPLINK)), ()),
                       ("iface.names", (), ()), ("iface.live_addrs", (IfName(host_gw.LINK),), ()),
                       ("iface.addrs_all", (), ()),
                       ("lan.lists_state", (), ()), ("lan.resolver_bind", (), ()), ("lan.domain_print", (), ()), ("lan.domain_list", (), ()),
                       ("fw.gw_lan_table", (), ()), ("dns.upstreams", (), ()), ("dns.mdns_ready", (), ()),
                       ("dns.mdns_browse", ("_smb._tcp",), ()), *UPDATE]

# операции, на которые модели отвечают (сервер — модель с линками, политикой, учётом и интерфейсами переезда;
# шлюз — модель с сопряжением; у обоих — установщик): перечень случаев обязан их покрыть
SERVER_ANSWERS = {*srv_kit.ANSWERS, *srv_kit.AFTER_START, *host_link.LINK_ANSWERS, *host_route.ROUTE_ANSWERS,
                  *host_acct.ACCT_ANSWERS, *host_ifaces.IFACES_ANSWERS, *host_gw_update.UPDATE_ANSWERS}
GATEWAY_ANSWERS = {*host_gw.ANSWERS, *host_gw_join.JOIN_ANSWERS, *host_gw_update.UPDATE_ANSWERS}


def _server(clock: FakeClock, data: Path) -> tuple[Any, FakeHost]:
    model = srv_kit.ServerHost(moment=clock.moment)
    fake = model.fake()
    for op, method in srv_kit.AFTER_START.items():
        fake.answer_with(op, getattr(model, method))
    Installer(data=data).attach(fake)
    return model, fake


def _gateway(clock: FakeClock, data: Path) -> tuple[Any, FakeHost]:
    model = host_gw.GatewayHost(moment=clock.moment, joined=False)
    fake = model.fake()
    Installer(data=data).attach(fake)
    return model, fake


@pytest.fixture
def opened() -> Iterator[list[Any]]:
    keep: list[Any] = []
    yield keep
    for f in keep:
        f.close()


def _file(body: bytes, keep: list[Any]) -> int:
    f = tempfile.TemporaryFile()
    f.write(body)
    f.flush()
    keep.append(f)
    return f.fileno()


def _args(args: tuple[Any, ...], keep: list[Any]) -> tuple[Any, ...]:
    """Дескриптор архива поставки (`ARCHIVE`) — свой на каждый вызов."""
    return tuple(_file(archive("1.3.0"), keep) if a == ARCHIVE else a for a in args)


def _op(host: Any, op: str, args: tuple[Any, ...]) -> Any:
    module, _, name = op.partition(".")
    return getattr(host.of(module, core_api(module)), name)(*args)


def _outcome(call: Callable[[], Any]) -> tuple[str, Any]:
    try:
        return "ok", call()
    except HostRefused as e:
        return "refused", e.refusal


def _as_client(refusal: HostRefusal) -> HostRefusal:
    """Отказ модели глазами клиента ядра: путь он сохраняет только у `failed` (`kernel.host.errors.refusal`)."""
    return refusal if refusal.code == "failed" else dataclasses.replace(refusal, path="")


def _journal(fake: FakeHost) -> list[tuple[str, dict[str, Any]]]:
    """Вызовы модели; дескрипторы — номер в своём процессе, их значение не сравнивается."""
    out = []
    for c in fake.calls:
        module, _, name = c.op.partition(".")
        fn = getattr(core_api(module), name)
        fds = MethodCodec(fn, owner=module).fd_params
        out.append((c.op, {k: (None if k in fds else v) for k, v in c.args.items()}))
    return out


async def _served(fake: FakeHost, sockdir: str, role: Role) -> tuple[Any, HostClient]:
    path = os.path.join(sockdir, "core.sock")
    server = serve(fake, path, role)
    await server.start()
    return server, HostClient.connect(path)


async def _same_over_socket(build: Callable[[FakeClock, Path], tuple[Any, FakeHost]], role: Role, op: str,
                            args: tuple[Any, ...], pre: tuple[Step, ...], sockdir: str, tmp_path: Path,
                            keep: list[Any]) -> None:
    clock = FakeClock()
    near_model, near = build(clock, tmp_path / "near")
    far_model, far = build(clock, tmp_path / "far")
    server, client = await _served(far, sockdir, role)
    try:
        for step in pre:
            if callable(step):
                step(near_model)
                step(far_model)
                continue
            assert _outcome(lambda: _op(near, step[0], _args(step[1], keep)))[0] == "ok", step
            await asyncio.to_thread(_op, client, step[0], _args(step[1], keep))
        want = _outcome(lambda: _op(near, op, _args(args, keep)))
        got = await asyncio.to_thread(_outcome, lambda: _op(client, op, _args(args, keep)))
    finally:
        client.close()
        await server.close()
    if want[0] == "refused":
        want = ("refused", _as_client(want[1]))
    assert got == want
    assert _journal(far) == _journal(near), "модель получила по сокету не те аргументы"


def test_cases_cover_every_answered_op() -> None:
    assert SERVER_ANSWERS - {op for op, _a, _p in SERVER} == set()
    assert GATEWAY_ANSWERS - {op for op, _a, _p in GATEWAY} == set()


@pytest.mark.parametrize("op,args,pre", SERVER, ids=[f"{o}-{i}" for i, (o, _a, _p) in enumerate(SERVER)])
async def test_server_op_over_socket_answers_as_in_process(op: str, args: tuple[Any, ...], pre: tuple[Step, ...],
                                                            sockdir: str, tmp_path: Path, opened: list[Any]) -> None:
    await _same_over_socket(_server, "server", op, args, pre, sockdir, tmp_path, opened)


@pytest.mark.parametrize("op,args,pre", GATEWAY, ids=[f"{o}-{i}" for i, (o, _a, _p) in enumerate(GATEWAY)])
async def test_gateway_op_over_socket_answers_as_in_process(op: str, args: tuple[Any, ...], pre: tuple[Step, ...],
                                                             sockdir: str, tmp_path: Path, opened: list[Any]) -> None:
    await _same_over_socket(_gateway, "gateway", op, args, pre, sockdir, tmp_path, opened)


async def test_model_refusal_arrives_as_the_same_host_refusal(sockdir: str) -> None:
    fake = FakeHost()
    fake.refuse("host.sshd_listening", "failed", why="exit", detail="DUMMY", path="/etc/ssh/sshd_config")
    fake.refuse("update.state", "busy", why="update")
    server, client = await _served(fake, sockdir, "server")
    try:
        for op, want in (("host.sshd_listening", HostRefusal(op="host.sshd_listening", code="failed", why="exit",
                                                             detail="DUMMY", path="/etc/ssh/sshd_config")),
                         ("update.state", HostRefusal(op="update.state", code="busy", why="update"))):
            got = await asyncio.to_thread(_outcome, lambda: _op(client, op, ()))
            assert got == ("refused", want)
    finally:
        client.close()
        await server.close()


async def test_unanswered_op_is_refused_and_journalled_before_the_refusal(sockdir: str) -> None:
    fake = FakeHost().answer("host.omv_firewall_rules", 0)
    missed = _missing(fake)
    with pytest.raises(Unprogrammed):
        _op(fake, "host.boot", ())                        # в процессе — провал с именем операции
    assert missed == ["host.boot"]
    server, client = await _served(fake, sockdir, "gateway")
    try:
        code, refusal = await asyncio.to_thread(_outcome, lambda: _op(client, "host.boot", ()))
        assert (code, refusal.op, refusal.code, refusal.why) == ("refused", "host.boot", "unavailable", "internal")
        assert missed == ["host.boot", "host.boot"]
        # служба хоста жива: следующая операция с ответом идёт как обычно
        assert await asyncio.to_thread(_op, client, "host.omv_firewall_rules", ()) == 0
    finally:
        client.close()
        await server.close()


async def test_update_archive_reaches_the_installer_by_descriptor(sockdir: str, tmp_path: Path,
                                                                  opened: list[Any]) -> None:
    fake = FakeHost()
    installer = Installer(data=tmp_path / "data")
    installer.attach(fake)
    server, client = await _served(fake, sockdir, "server")
    try:
        fd = _file(archive("1.3.0"), opened)
        got = await asyncio.to_thread(_op, client, "update.apply", (fd, "", "s1", SHA))
        assert (got.version, got.sha256, got.signed) == ("1.3.0", SHA, False)
        assert installer.taken == [("1.3.0", "s1")]
        assert (await asyncio.to_thread(_op, client, "update.state", ())).busy is True
        os.fstat(fd)                                      # свой дескриптор у агента остаётся открытым
    finally:
        client.close()
        await server.close()


@pytest.mark.parametrize("op,answer", [("iface.psk", lambda: 42), ("update.state", lambda: "busy"),
                                       ("host.sshd_listening", lambda: (Port(22), "ssh"))],
                         ids=["int-for-key", "str-for-dataclass", "bad-element"])
async def test_answer_off_contract_is_a_refusal_not_a_value(op: str, answer: Callable[[], Any],
                                                            sockdir: str) -> None:
    fake = FakeHost().answer_with(op, answer)
    assert _op(fake, op, ()) == answer()                  # в процессе ответ модели не сверяется
    server, client = await _served(fake, sockdir, "server")
    try:
        code, refusal = await asyncio.to_thread(_outcome, lambda: _op(client, op, ()))
    finally:
        client.close()
        await server.close()
    assert (code, refusal.code, refusal.why) == ("refused", "unavailable", "internal")


def _role_ops(role: Role) -> set[str]:
    return {f"{m}.{name}" for m in {op.partition(".")[0] for op in SERVER_ANSWERS | GATEWAY_ANSWERS}
            for name in served_of(m)[role]}


def test_host_models_answer_only_the_operations_of_their_role() -> None:
    """Модель хоста отвечает только операциям своей роли: ответ на операцию другой роли через сокет недостижим, и
    сценарий, который на него опирается, проверял бы то, чего у службы хоста этой роли нет."""
    assert SERVER_ANSWERS - _role_ops("server") == set()
    assert GATEWAY_ANSWERS - _role_ops("gateway") == set()


@pytest.mark.parametrize("role,op,args", [("server", "link.gw_state", ()), ("gateway", "fw.host_put", (HostSpec(ssh_port=22),))],
                         ids=["server-gw_state", "gateway-host_put"])
async def test_op_of_the_other_role_is_unknown_to_the_host_service(role: Role, op: str, args: tuple[Any, ...],
                                                                   sockdir: str) -> None:
    """Операции другой роли у службы хоста стенда нет: роль получает `unavailable{why: unknown_op}`, модель не
    зовётся, хотя ответ на неё задан."""
    fake = FakeHost().answer_with(op, lambda **_kw: None)
    server, client = await _served(fake, sockdir, role)
    try:
        code, refusal = await asyncio.to_thread(_outcome, lambda: _op(client, op, args))
    finally:
        client.close()
        await server.close()
    assert (code, refusal.op, refusal.code, refusal.why) == ("refused", op, "unavailable", "unknown_op")
    assert fake.calls == []

