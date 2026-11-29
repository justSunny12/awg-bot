"""`awg-bot first-device`: конфигурация устройства администратора в терминал против договоров `people`, `users`,
`devices`, `configs` — проводом (кадр, классы клиентов из правил операций, кодек) к подставным исполнителям; правила
доступа для `cli:root` — на собранной роли сервера; отказ на шлюзе — обёрткой `awg-bot.sh` до агента.

Цена ошибки: после назначения администратора аварийная команда отказывает ровно тогда, когда бот недоступен; файл с
ключами ложится чужим правам или проходит ссылку на чужой файл; в узком окне QR ломается, а ссылки нет; на шлюзе
команда зовёт агента, у которого первого устройства нет.
"""
from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

from awgbot.agent import serve
from awgbot.agent.access.model import rule_of
from awgbot.agent.configs import api as configs_api
from awgbot.agent.configs.model import Config
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.idem import DbIdem
from awgbot.agent.people import api as people_api
from awgbot.agent.people.model import Bootstrap
from awgbot.agent.serve import ACTORS, CLASSES, VIA_CLASSES
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import ops_of
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.types import Page
from tests5.kit.shell import core_funcs, core_globals, etc_globals, flat, put_core_env, sh_func
from tests5.roles._make import assemble
from tools import agentcli
from tools import first_device as cli

pytestmark = pytest.mark.unit

SOCK = "/nonexistent/awg-agent/agent.sock"
QR_MARK = "\033[47;30m"                            # строка QR полублоками — чёрное на белом
WIDE, NARROW = 200, 20


def _dev(n: int, *, keyed: bool = True, gateway: bool = False, name: str = "") -> Device:
    return Device(id=n, profile=7, holder=None, name=name, address=f"10.8.1.{n + 1}", iface="awg0", keyed=keyed,
                  gateway=gateway, foreign=False, handover=False, pair=None, twin_of=None, visible=True,
                  created_at="2026-11-29T00:00:00+00:00")


def _cfg(n: int) -> Config:
    return Config(device=n, conf=f"[Interface]\nPrivateKey = DUMMY{n}\n", vpn=f"vpn://DUMMY{n}")


class People(people_api.Api):
    def __init__(self, boot: Bootstrap | None, why: str = "admin_exists") -> None:
        self.boot, self.why, self.calls = boot, why, 0

    def admin_bootstrap(self) -> Bootstrap:
        self.calls += 1
        if self.boot is None:
            raise ApiError("failed", {"why": self.why})
        return self.boot


class Users(users_api.Api):
    def __init__(self, prof: Profile | None) -> None:
        self.prof = prof

    def admin(self) -> Profile | None:
        return self.prof


class Devices(devices_api.Api):
    def __init__(self, pages: list[list[Device]]) -> None:
        self.pages = pages

    def list(self, profile: int, after: int = 0, limit: int = 50) -> Page[Device]:
        nxt = after + 1 if after + 1 < len(self.pages) else None
        return Page(items=tuple(self.pages[after]) if self.pages else (), next=nxt)


class Configs(configs_api.Api):
    def __init__(self, refuse: dict[int, str] | None = None) -> None:
        self.refuse = refuse or {}
        self.asked: list[int] = []

    def of_device(self, device: int) -> Config:
        self.asked.append(device)
        if device in self.refuse:
            raise ApiError("failed", {"why": self.refuse[device]})
        return _cfg(device)


def _clients(api: type, module: str, only: set[str]) -> dict[str, frozenset[str]]:
    """Классы клиентов операций из правил, как их выводит диспетчер агента (см. `test_firewall_cli._clients`)."""
    out: dict[str, frozenset[str]] = {}
    for name, fn in ops_of(api, module).items():
        if name not in only:
            continue
        r = rule_of(fn)
        if r is None or not (r.roles or r.anyone):
            out[f"{module}.{name}"] = frozenset()
        elif r.via:
            out[f"{module}.{name}"] = frozenset().union(*(VIA_CLASSES[v] for v in r.via))
        else:
            out[f"{module}.{name}"] = CLASSES
    return out


PROFILE = Profile(id=7, name="", kind="owner", service=False, admin=True, state="active", participant=1,
                  device_limit=5, created_at="2026-11-29T00:00:00+00:00")


class Agent:
    def __init__(self, boot: Bootstrap | None = None, *, why: str = "admin_exists", prof: Profile | None = PROFILE,
                 pages: list[list[Device]] | None = None, refuse: dict[int, str] | None = None) -> None:
        self.people, self.users = People(boot, why), Users(prof)
        self.devices, self.configs = Devices(pages or []), Configs(refuse)

    def caller(self) -> agentcli.Keyed:
        disp = Dispatcher(classes=CLASSES, primary=frozenset({"cli"}), actor_rules=ACTORS)
        for module, api, impl, only in (("people", people_api.Api, self.people, {"admin_bootstrap"}),
                                         ("users", users_api.Api, self.users, {"admin"}),
                                         ("devices", devices_api.Api, self.devices, {"list"}),
                                         ("configs", configs_api.Api, self.configs, {"of_device"})):
            disp.add(module, api, impl, clients=_clients(api, module, only), only=frozenset(only))
        return agentcli.Keyed(InProc(disp, client="cli", part="cli", via="agent"), SOCK, sleep=lambda _s: None)


class Gone:
    via = "agent"

    def call(self, method, params=None, **_kw):
        raise RemoteError("unavailable", {"why": "connect"}, via="agent")


def _run(capsys, tmp_path: Path, agent: Agent | None, *argv: str, width: int = WIDE):
    caller = agent.caller() if agent is not None else agentcli.Keyed(Gone(), SOCK)  # type: ignore[arg-type]
    out = tmp_path / "first-device.conf"
    rc = cli.main(list(argv), caller=caller, width=width, out=out)
    got = capsys.readouterr()
    return rc, got.out, got.err, out


BOOT = Bootstrap(profile=7, device=_dev(1))


# ── до назначения: первое устройство ────────────────────────────────────────

def test_before_the_admin_the_first_device_is_shown_and_saved(capsys, tmp_path):
    agent = Agent(BOOT)
    rc, out, err, path = _run(capsys, tmp_path, agent)
    assert rc == agentcli.RC_OK and not err
    assert _cfg(1).vpn in out and path.read_text(encoding="utf-8") == _cfg(1).conf
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert agent.configs.asked == [1]


def test_a_repeat_shows_the_same(capsys, tmp_path):
    agent = Agent(BOOT)
    first = _run(capsys, tmp_path, agent)
    again = _run(capsys, tmp_path, agent)
    assert first[:2] == again[:2] and agent.people.calls == 2
    assert again[3].read_text(encoding="utf-8") == _cfg(1).conf


# ── после назначения: устройство администратора ─────────────────────────────

@pytest.mark.parametrize("why", ["admin_exists", "issued"])
def test_after_the_admin_the_first_admin_device_with_a_config_is_shown(capsys, tmp_path, why):
    pages = [[_dev(2, keyed=False), _dev(3, gateway=True)], [_dev(4), _dev(5), _dev(6)]]
    agent = Agent(None, why=why, pages=pages, refuse={4: "no_key"})
    rc, out, _err, path = _run(capsys, tmp_path, agent)
    assert rc == agentcli.RC_OK
    assert agent.configs.asked == [4, 5], "устройство без ключа или в слоте спрошено, или поиск не остановился"
    assert _cfg(5).vpn in out and path.read_text(encoding="utf-8") == _cfg(5).conf


def test_the_first_device_and_an_admin_device_are_told_apart(capsys, tmp_path):
    boot = _run(capsys, tmp_path, Agent(Bootstrap(profile=7, device=_dev(5))))[1]
    later = _run(capsys, tmp_path, Agent(None, pages=[[_dev(5)]]))[1]
    assert _cfg(5).vpn in boot and _cfg(5).vpn in later and boot != later


@pytest.mark.parametrize("pages", [[], [[_dev(2, keyed=False), _dev(3, gateway=True)]]], ids=["none", "no-config"])
def test_no_admin_device_with_a_config_is_refused(capsys, tmp_path, pages):
    agent = Agent(None, pages=pages)
    rc, out, err, path = _run(capsys, tmp_path, agent)
    assert rc == agentcli.RC_REFUSED and err and not out and not path.exists()
    assert agent.configs.asked == []


def test_no_admin_profile_is_refused(capsys, tmp_path):
    rc, _out, err, _path = _run(capsys, tmp_path, Agent(None, prof=None))
    assert rc == agentcli.RC_REFUSED and err


def test_another_refusal_of_the_bootstrap_is_a_refusal_without_a_fallback(capsys, tmp_path):
    agent = Agent(None, why="unavailable_peer", pages=[[_dev(5)]])
    rc, _out, err, _path = _run(capsys, tmp_path, agent)
    assert rc == agentcli.RC_REFUSED and "unavailable_peer" in err and agent.configs.asked == []


# ── файл ────────────────────────────────────────────────────────────────────

def test_a_link_in_place_of_the_file_is_replaced_not_followed(capsys, tmp_path):
    victim = tmp_path / "victim"
    victim.write_text("чужое\n", encoding="utf-8")
    os.symlink(victim, tmp_path / "first-device.conf")
    rc, _out, _err, path = _run(capsys, tmp_path, Agent(BOOT))
    assert rc == agentcli.RC_OK
    assert victim.read_text(encoding="utf-8") == "чужое\n"
    assert not path.is_symlink() and path.read_text(encoding="utf-8") == _cfg(1).conf
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_a_file_that_cannot_be_written_leaves_the_link_on_screen(capsys, tmp_path):
    (tmp_path / "first-device.conf").mkdir()
    rc, out, _err, path = _run(capsys, tmp_path, Agent(BOOT))
    assert rc == agentcli.RC_OK and _cfg(1).vpn in out and str(path) not in out
    assert [p.name for p in tmp_path.iterdir()] == ["first-device.conf"], "временный файл остался"


# ── QR ──────────────────────────────────────────────────────────────────────

def test_a_wide_window_gets_the_qr(capsys, tmp_path):
    pytest.importorskip("qrcode")
    out = _run(capsys, tmp_path, Agent(BOOT))[1]
    assert QR_MARK in out


@pytest.mark.parametrize(("argv", "width"), [((), NARROW), (("--no-qr",), WIDE)], ids=["narrow", "no-qr"])
def test_without_the_qr_the_link_is_still_there(capsys, tmp_path, argv, width):
    rc, out, _err, _path = _run(capsys, tmp_path, Agent(BOOT), *argv, width=width)
    assert rc == agentcli.RC_OK and QR_MARK not in out and _cfg(1).vpn in out


# ── агент и разбор ──────────────────────────────────────────────────────────

def test_without_the_agent_it_is_absent(capsys, tmp_path):
    rc, out, err, path = _run(capsys, tmp_path, None)
    assert rc == agentcli.RC_ABSENT and err and not out and not path.exists()


def test_an_extra_argument_is_usage_before_the_agent(capsys, tmp_path):
    agent = Agent(BOOT)
    rc, _out, err, _path = _run(capsys, tmp_path, agent, "--all")
    assert rc == agentcli.RC_USAGE and err and agent.people.calls == 0


# ── правила доступа на собранной роли ───────────────────────────────────────

def _link(tmp_path, monkeypatch) -> tuple[InProc, object]:
    rig = assemble(tmp_path, monkeypatch, role="server")
    found = serve.dispatcher(rig.assembled, idem=DbIdem(rig.kernel),
                             log=ActionLog(rig.kernel, target_of=rig.assembled.guard.target_of))
    client = InProc(found, client="cli", part="cli", via=serve.PART)
    client.hello()
    return client, rig


def _passes(client: InProc, op: str, params: dict) -> None:
    try:
        client.call(op, params, actor=agentcli.ACTOR)
    except RemoteError as e:                     # служба хоста в сборке не отвечает — это уже не правило доступа
        assert e.name not in ("denied", "unknown_op"), (op, e.name, e.data)


def test_the_terminal_reaches_every_operation_of_the_command(tmp_path, monkeypatch):
    client, rig = _link(tmp_path, monkeypatch)
    _passes(client, "people.admin_bootstrap", {})                       # до назначения — правилом `unclaimed`
    rig.assembled.of("identity").api.admin_ensure()                     # type: ignore[attr-defined]
    rig.assembled.of("users").api.admin_ensure()                        # type: ignore[attr-defined]
    prof = rig.assembled.of("users").api.admin()                        # type: ignore[attr-defined]
    _passes(client, "users.admin", {})
    _passes(client, "devices.list", {"profile": prof.id})
    _passes(client, "configs.of_device", {"device": 1})


# ── обёртка: на шлюзе команды нет ───────────────────────────────────────────

@pytest.mark.parametrize("role", ["gateway", "server"])
def test_on_a_gateway_the_wrapper_refuses_before_the_agent(tmp_path, role):
    put_core_env(tmp_path / "etc", role)
    log = tmp_path / "tool.log"
    src = flat()
    prog = "\n".join([
        "set -euo pipefail", core_globals(tmp_path), etc_globals(tmp_path, etc=tmp_path / "etc"),
        "VERB=first-device", 'die() { echo "DIE $*" >&2; exit 1; }', "require_root() { :; }",
        f'cli_tool() {{ echo "$*" >> "{log}"; }}', core_funcs(src),
        *(sh_func(src, n) for n in ("install_role", "is_gateway_role", "server_tool", "cmd_first_device")),
        "cmd_first_device --no-qr"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"})
    if role == "gateway":
        assert r.returncode == 1 and "DIE" in r.stderr and not log.exists()
    else:
        assert r.returncode == 0, r.stderr
        assert log.read_text(encoding="utf-8").splitlines() == ["first_device --no-qr"]
