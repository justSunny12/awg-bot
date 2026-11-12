"""Гостевой экземпляр не от root — сторона службы хоста.

Хранилище и диск гостя принадлежат его пользователю, а служба хоста работает
от root. Поэтому:
- закладка файла в чужой каталог (`Host.place`) не идёт по ссылке ни на месте
  файла, ни на месте каталога пути; владелец и права у результата — названные,
  с первого байта; предел и вид источника — как у приёма дескриптора;
- файл гостю при живом госте (`zone.guest_put`) — только из закрытого перечня
  имён, в своём каталоге, в пределе и с правами, названными службой хоста;
  классы вызывающих — агент и процесс открытия;
- запуск процесса открытия монтирует хранилище заново пустым (прежний гость
  мог оставить в нём ссылки, а процесс открытия заполняет его от root), но
  только при неработающем госте; работает или не узнать — отказ, ничего не
  тронуто;
- сертификат вебхука и конфиги клонов ложатся закладкой с владельцем-гостем;
  в каталогах гостя служба хоста не пишет по имени пути (сторож по коду);
- общий ключ сервера, который гость читает для конфигов новых устройств,
  ложится в хранилище, когда он один у всех пиров клона.

Цена ошибки: запись root по пути, который гость подменил ссылкой, — запись
его текста в любой файл хоста; монтирование поверх работающего гостя —
гостевой экземпляр без базы посреди обслуживания.
"""
from __future__ import annotations

import ast
import os
import stat
import tempfile
from pathlib import Path

import pytest

from awgbot.core.iface.model import Opt
from awgbot.core.os.host import Done, LinuxHost
from awgbot.core.os.jobs import Jobs
from awgbot.core.os.programs import AWG_BOT
from awgbot.core.zone import api as zone_api
from awgbot.core.zone import ops as Z
from awgbot.core.zone.model import Clone, ClonePeer, ZoneNets
from awgbot.core.zone.ops import Zone
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.types import Fd
from tests.archkit import ROOT
from tests.corekit import SCRIPTS, FakeHost, File, OpenUnit, core_over

pytestmark = pytest.mark.unit

SCRIPT = SCRIPTS + "reserve-zone-setup.sh"
NETS = ZoneNets("169.254.77.0/30", "169.254.77.4/30", "169.254.77.8/30", "169.254.96.0/19", 100)   # type: ignore[arg-type]
KEY = "A" * 43 + "="
PUB1, PUB2 = "C" * 43 + "=", "E" * 43 + "="
PSK1, PSK2 = "D" * 43 + "=", "F" * 43 + "="
ME = (os.getuid(), os.getgid())
_real_guest_ids = Z.guest_ids                   # настоящий поиск — до автоподмены conftest


# ── закладка на настоящих файлах ────────────────────────────────────────────

@pytest.fixture()
def tree(tmp_path):
    guest = tmp_path / "guest"
    guest.mkdir()
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "secret").write_bytes(b"host")
    return guest, victim


def test_a_link_in_place_of_the_file_is_replaced_not_followed(tree):
    guest, victim = tree
    (guest / "tg_take").symlink_to(victim / "secret")
    assert LinuxHost().place(str(guest), "tg_take", b"1", mode=0o600, owner=ME) == 1
    assert (victim / "secret").read_bytes() == b"host", "запись прошла по ссылке"
    assert not (guest / "tg_take").is_symlink() and (guest / "tg_take").read_bytes() == b"1"


def test_a_link_in_place_of_a_directory_on_the_path_is_refused(tree):
    guest, victim = tree
    (guest / "awg").symlink_to(victim)
    with pytest.raises(OSError):
        LinuxHost().place(str(guest / "awg"), "secret", b"guest", mode=0o600, owner=ME)
    assert (victim / "secret").read_bytes() == b"host"
    assert sorted(p.name for p in victim.iterdir()) == ["secret"], "временный файл остался у цели ссылки"


def test_the_result_has_the_named_owner_and_mode_and_nothing_is_left_beside(tree):
    guest, _victim = tree
    old = os.umask(0o077)
    try:
        LinuxHost().place(str(guest), "tg_pool.json", b"{}", mode=0o644, owner=ME)
    finally:
        os.umask(old)
    st = os.lstat(guest / "tg_pool.json")
    assert (st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode)) == (*ME, 0o644)
    assert sorted(p.name for p in guest.iterdir()) == ["tg_pool.json"]


def test_a_source_by_descriptor_is_copied_and_a_long_one_leaves_the_old_file(tree):
    guest, _victim = tree
    (guest / "rep.bin").write_bytes(b"old")
    with tempfile.TemporaryFile() as f:
        f.write(b"x" * 10)
        f.flush()
        assert LinuxHost().place(str(guest), "rep.bin", f.fileno(), mode=0o600, owner=None, limit=10) == 10
        assert (guest / "rep.bin").read_bytes() == b"x" * 10
        f.write(b"y")
        f.flush()
        with pytest.raises(ApiError) as ei:
            LinuxHost().place(str(guest), "rep.bin", f.fileno(), mode=0o600, owner=None, limit=10)
    assert ei.value.name == "limit" and (guest / "rep.bin").read_bytes() == b"x" * 10
    assert sorted(p.name for p in guest.iterdir()) == ["rep.bin"]


@pytest.mark.parametrize("name", ["", ".", "..", "a/b"])
def test_the_name_is_one_path_element(tree, name):
    with pytest.raises(ValueError):
        LinuxHost().place(str(tree[0]), name, b"", mode=0o600, owner=None)


# ── файл гостю: zone.guest_put ──────────────────────────────────────────────

def _zone(host=None):
    host = host or FakeHost(scripts=(SCRIPTS,), helpers=(AWG_BOT,))
    return host, Zone(host, Jobs(), scripts=SCRIPTS, links_dir="/var/lib/awg-test/links",
                      state=Path("/var/lib/awg-core"), ids=lambda: (1234, 4321))


def _fd(data: bytes):
    f = tempfile.TemporaryFile()
    f.write(data)
    f.flush()
    return f


@pytest.mark.parametrize("name, folder, mode", [("rep.bin", Z.VAR_DIR, 0o600), ("tg_pool.json", Z.RUN_DIR, 0o644),
                                                ("tg_take", Z.RUN_DIR, 0o600)])
def test_each_listed_file_lands_in_its_directory_with_its_mode_and_the_guest_owner(name, folder, mode):
    host, zone = _zone()
    with _fd(b"DUMMY") as f:
        zone.guest_put(name, Fd(os.dup(f.fileno())))      # дескриптор — экземпляр службы: она его закрывает
    [ev] = [e for e in host.events if e.kind == "place"]
    assert (ev.path, ev.mode, ev.owner, ev.data) == (f"{folder}/{name}", mode, (1234, 4321), b"DUMMY")


def test_a_name_out_of_the_list_is_refused_and_nothing_lands():
    host, zone = _zone()
    with _fd(b"x") as f:
        with pytest.raises(ApiError) as ei:
            zone.guest_put("env", Fd(os.dup(f.fileno())))   # type: ignore[arg-type]
    assert ei.value.name == "invalid" and not [e for e in host.events if e.kind == "place"]


def test_a_mark_longer_than_its_limit_is_refused():
    host, zone = _zone()
    with _fd(b"1" * (Z.GUEST_FILES["tg_take"][1] + 1)) as f:
        with pytest.raises(ApiError) as ei:
            zone.guest_put("tg_take", Fd(os.dup(f.fileno())))
    assert ei.value.name == "limit" and f"{Z.RUN_DIR}/tg_take" not in host.files


def test_a_link_on_the_path_is_a_write_refusal():
    host, zone = _zone()
    host.links[Z.RUN_DIR] = "/etc"
    with _fd(b"1") as f:
        with pytest.raises(ApiError) as ei:
            zone.guest_put("tg_take", Fd(os.dup(f.fileno())))
    assert (ei.value.name, ei.value.data.get("why")) == ("failed", "write")


def test_no_guest_user_is_a_refusal_by_word(monkeypatch):
    import pwd

    def missing(name):
        raise KeyError(name)
    monkeypatch.setattr(pwd, "getpwnam", missing)
    with pytest.raises(ApiError) as ei:
        _real_guest_ids()
    assert (ei.value.name, ei.value.data.get("why")) == ("failed", "user")


def test_the_guest_user_is_looked_up_by_its_name(monkeypatch):
    import pwd
    asked = []
    monkeypatch.setattr(pwd, "getpwnam", lambda name: asked.append(name) or pwd.struct_passwd(
        ("x", "x", 990, 991, "", "/nonexistent", "/usr/sbin/nologin")))
    assert _real_guest_ids() == (990, 991) and asked == [Z.GUEST_USER]


def _link(tmp_path, host, client):
    built = core_over(host, str(tmp_path / "desired"), scripts=SCRIPTS)
    ip = InProc(built.dispatcher, client=client, part=client, via="core")
    ip.hello()
    return ip


@pytest.mark.parametrize("client, allowed", [("agent", True), ("open", True), ("cli", False), ("guest", False)])
def test_the_agent_and_the_opening_process_may_put_a_file_others_may_not(tmp_path, client, allowed):
    host = FakeHost(scripts=(SCRIPTS,))
    zone = remote(zone_api.Api, "zone", _link(tmp_path, host, client))
    with _fd(b"1") as f:
        if allowed:
            zone.guest_put("tg_take", Fd(f.fileno()))
            assert host.files[f"{Z.RUN_DIR}/tg_take"].data == b"1"
        else:
            with pytest.raises(RemoteError) as ei:
                zone.guest_put("tg_take", Fd(f.fileno()))
            assert ei.value.name == "unknown_op"


# ── хранилище пустым перед процессом открытия ───────────────────────────────

def _opening():
    host = FakeHost(scripts=(SCRIPTS,), helpers=(AWG_BOT,))
    host.files[AWG_BOT] = File(b"", 0o755)
    unit = OpenUnit(host)
    _host, zone = _zone(host)
    return host, unit, zone


def test_with_the_guest_stopped_the_store_is_mounted_anew_before_the_unit():
    host, unit, zone = _opening()
    zone.open_start('{"a": 1}', False, 0, 70 * 1024 * 1024, 0)
    runs = [e for e in host.events if e.kind == "run"]
    fresh = [i for i, e in enumerate(runs) if e.argv[:2] == (SCRIPT, "--store-fresh")]
    launch = [i for i, e in enumerate(runs) if e.argv[0] == "systemd-run"]
    assert len(fresh) == 1 and len(launch) == 1 and fresh[0] < launch[0], [e.argv[:2] for e in runs]
    env = runs[fresh[0]].env
    # размер — как у агента перед запуском: по базе (16 + 3 × 70 МБ)
    assert env["GUEST_STORE_MB"] == "226" and env["RSV_RUN"] == Z.RUN_DIR and env["RSV_VAR"] == Z.VAR_DIR


@pytest.mark.parametrize("state", ["active", "activating", "deactivating", "reloading", ""])
def test_a_working_or_unknown_guest_is_busy_and_nothing_is_touched(state):
    host, unit, zone = _opening()
    unit.guest = state
    with pytest.raises(ApiError) as ei:
        zone.open_start('{"a": 1}', False, 0, 0, 0)
    assert (ei.value.name, ei.value.data.get("why")) == ("busy", "guest")
    runs = [e.argv for e in host.events if e.kind == "run"]
    assert not [a for a in runs if a[0] in (SCRIPT, "systemd-run")], runs
    assert not unit.launches


def test_systemd_not_answering_about_the_guest_is_busy_too():
    host, unit, zone = _opening()
    host.on(("systemctl", "is-active", "awg-bot-guest.service"), ApiError("failed", {"cmd": "systemctl"}))
    with pytest.raises(ApiError) as ei:
        zone.open_start('{"a": 1}', False, 0, 0, 0)
    assert ei.value.name == "busy" and not unit.launches


def test_a_store_that_did_not_mount_anew_stops_the_launch():
    host, unit, zone = _opening()
    host.on((SCRIPT, "--store-fresh"), Done(1, "ОШИБКА", ""))
    with pytest.raises(ApiError) as ei:
        zone.open_start('{"a": 1}', False, 0, 0, 0)
    assert ei.value.name == "failed" and not unit.launches


# ── сертификат, конфиги клонов, общий ключ ──────────────────────────────────

def test_the_webhook_certificate_lands_by_placement_with_the_guest_owner():
    host, _unit, zone = _opening()

    def openssl(argv, stdin):
        host.files[argv[argv.index("-keyout") + 1]] = File(b"DUMMY-KEY", 0o644)
        host.files[argv[argv.index("-out") + 1]] = File(b"DUMMY-CERT", 0o644)
        return Done(0, "", "")
    host.on(("openssl",), openssl)
    zone.webhook_cert("203.0.113.20")
    placed = {e.path: (e.mode, e.owner) for e in host.events if e.kind == "place"}
    assert placed == {f"{Z.RUN_DIR}/webhook.key": (0o600, (1234, 4321)),
                      f"{Z.RUN_DIR}/webhook.crt": (0o644, (1234, 4321))}, placed


def _clone(peers):
    return Clone("awg0", "10.8.1.1/24", 51820, KEY, 1376, (Opt("Jc", "4"),), tuple(peers))   # type: ignore[arg-type]


def _take(zone, clone):
    started = zone.take(NETS, clone, (), ("10.8.1.1",), (), (), None, None, None, 0, 0)
    return zone._jobs.wait(started.job, 5)


def test_one_preshared_key_of_all_peers_lands_as_the_shared_key():
    host, zone = _zone()
    host.on((SCRIPT,), Done(0, "take: ok", ""))
    got = _take(zone, _clone([ClonePeer(PUB1, PSK1, "10.8.1.2"), ClonePeer(PUB2, PSK1, "10.8.1.3"),
                              ClonePeer("G" * 43 + "=", None, "10.8.1.4")]))
    assert got.ok, got
    path = f"{Z.RUN_DIR}/awg/{Z.PSK_NAME}"
    assert host.files[path].data == f"{PSK1}\n".encode() and host.files[path].mode == 0o600
    assert PSK1 not in str([e.argv for e in host.events if e.kind == "run"])


@pytest.mark.parametrize("peers", [[ClonePeer(PUB1, PSK1, "10.8.1.2"), ClonePeer(PUB2, PSK2, "10.8.1.3")],
                                   [ClonePeer(PUB1, None, "10.8.1.2")], []], ids=["different", "none", "no-peers"])
def test_no_single_preshared_key_is_not_guessed(peers):
    host, zone = _zone()
    host.on((SCRIPT,), Done(0, "take: ok", ""))
    assert _take(zone, _clone(peers)).ok
    assert f"{Z.RUN_DIR}/awg/{Z.PSK_NAME}" not in host.files


# ── сторож: служба хоста не пишет в каталоги гостя по имени пути ─────────────

GUEST_PATH_WORDS = ("RUN_DIR", "VAR_DIR", "self._run", "self._var", "key", "crt", "folder")


def test_the_zone_module_writes_into_the_guest_directories_only_by_placement():
    """`Host.write` и обёртка `_write` у модуля зоны — только по путям службы хоста
    (вход процесса открытия, его stderr, конфиг зонда); в хранилище и на диск гостя —
    `place`. Сторож видит запись: на образце с путём хранилища он падает."""
    def offenders(src: str) -> list[str]:
        out = []
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("write", "_write") \
                    and node.args:
                arg = ast.unparse(node.args[0])
                if any(w in arg for w in GUEST_PATH_WORDS):
                    out.append(arg)
        return out
    found = {p.name: offenders(p.read_text(encoding="utf-8")) for p in (ROOT / "awgbot/core/zone").glob("*.py")}
    assert not any(found.values()), found
    assert offenders('self._host.write(f"{RUN_DIR}/awg/x.conf", b"", mode=0o600)') == ['f\'{RUN_DIR}/awg/x.conf\'']


def test_the_guest_user_is_recorded_in_the_owners_registry_under_the_zone_and_named_once():
    from awgbot.proto import owners
    owners.load.cache_clear()
    rec = owners.load().find("user", Z.GUEST_USER)
    assert rec is not None and rec.owner == "core.zone"
    script = (ROOT / "install/reserve-zone-setup.sh").read_text(encoding="utf-8")
    assert f'GUEST_USER="{Z.GUEST_USER}"' in script
    users = {r.name for r in owners.load().of_kind("user")}
    assert users == {Z.GUEST_USER}, users
