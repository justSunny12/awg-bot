"""Файлы хоста с ключами — у службы хоста: открытое конфигов AWG (`iface.heads`,
`iface.open_text`), общий ключ (`iface.psk`), выданная шлюзовая сторона линка
(`files.side`) и выгрузки копии, пакета и канала пары (`files.export`).

Хост — подставной (`FakeHost`), вызовы — через диспетчер core тем классом
клиента, который назван: права класса проверяет та же сборка, что на хосте.

Цена ошибки:
- непрочитанный конфиг пропущен молча — таблица файервола хоста собирается без
  порта его интерфейса или линка и закрывает вход всем;
- закрытый или общий ключ в открытом ответе — ключ уходит соседу, которому
  нужны только порт и адреса;
- имя от соседа собрало путь вне каталога — служба хоста отдала чужой файл;
- выгрузка без непрочитанного файла — копия выглядит полной, а линков в ней нет;
- операции с ключами открыты гостю, процессу открытия резерва или терминалу.
"""
from __future__ import annotations

import base64
import errno
import io
import os
import tarfile

import pytest

from awgbot.core.files import api as files_api
from awgbot.core.files.ops import SIDE_DIR
from awgbot.core.iface import api as iface_api
from awgbot.core.iface.model import CONFS, JOIN_STAMP, OPEN_TEXT
from awgbot.core.iface.ops import AWG_DIR, PSK_NAME
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of
from awgbot.proto.transport.inproc import InProc
from tests.corekit import FakeHost, File, core_over

pytestmark = pytest.mark.unit

PRIV = base64.b64encode(b"\xab" * 32).decode()
PSK = base64.b64encode(b"\xcd" * 32).decode()
PUB = base64.b64encode(b"\x12" * 32).decode()
SERVER = (f"[Interface]\nPrivateKey = {PRIV}\nAddress = 10.8.1.1/24\nAddress = 169.254.88.1/26\n"
          f"ListenPort = 43125\nJc = 4\n\n[Peer]\nPublicKey = {PUB}\nPresharedKey = {PSK}\nAllowedIPs = 10.8.1.2/32\n")
LINK = (f"{JOIN_STAMP}DUMMY\n[Interface]\nPrivateKey = {PRIV}\nAddress = 10.99.99.1/30\nListenPort = 443\n"
        f"Table = off\n\n[Peer]\nPublicKey = {PUB}\nPresharedKey = {PSK}\nAllowedIPs = 10.99.99.2/32\n")
SIDE = f"[Interface]\nPrivateKey = {PRIV}\nAddress = 10.99.99.2/30\n\n[Peer]\nPublicKey = {PUB}\n"


class Host(FakeHost):
    """Подставной хост, у которого названные файлы есть, но не читаются (`EACCES`)."""

    def __init__(self):
        super().__init__()
        self.unreadable: set[str] = set()

    def read(self, path, *, limit=1 << 20):
        if path in self.unreadable:
            raise PermissionError(errno.EACCES, "Permission denied", path)
        return super().read(path, limit=limit)


class Env:
    def __init__(self):
        self.host = Host()
        self.core = core_over(self.host)

    def put(self, path, text):
        self.host.files[path] = File(text.encode(), 0o600)

    def conf(self, name, text):
        self.put(f"{AWG_DIR}/{name}.conf", text)

    def iface(self, cls="agent"):
        return remote(iface_api.Api, "iface", self._link(cls))

    def files(self, cls="agent"):
        return remote(files_api.Api, "files", self._link(cls))

    def _link(self, cls):
        ip = InProc(self.core.dispatcher, client=cls, part=cls, via="core")
        ip.hello()
        return ip


@pytest.fixture
def env():
    return Env()


def refusal(call, *args):
    with pytest.raises(RemoteError) as ei:
        call(*args)
    return ei.value


def members(fd):
    with os.fdopen(fd, "rb") as src, tarfile.open(fileobj=src, mode="r:") as tar:
        return [(m.name, m.mode, tar.extractfile(m).read()) for m in tar]


# ── договор ──────────────────────────────────────────────────────────────────
def test_the_new_operations_are_reads():
    iface = ops_of(iface_api.Api, "iface")
    files = ops_of(files_api.Api, "files")
    assert {n: kind_of(iface[n]) for n in ("heads", "open_text", "psk")} == dict.fromkeys(("heads", "open_text", "psk"), "read")
    assert {n: kind_of(f) for n, f in files.items()} == {"side": "read", "export": "read"}


@pytest.mark.parametrize("cls", ["guest", "open", "cli"])
def test_key_bearing_reads_are_the_agents_only(env, cls):
    """Гость, процесс открытия резерва и терминал ни открытого конфигов, ни ключей не получают."""
    env.conf("awg0", SERVER)
    env.put(f"{SIDE_DIR}/gw-awglink.conf", SIDE)
    for call, args in ((env.iface(cls).heads, ()), (env.iface(cls).open_text, ("awg0", "live")),
                       (env.iface(cls).psk, ()), (env.files(cls).side, ("awglink", "live")),
                       (env.files(cls).export, ("backup", "awg0", (), None))):
        assert refusal(call, *args).name == "unknown_op", call          # чужому классу операции не видно


# ── открытое конфигов ────────────────────────────────────────────────────────
def test_heads_give_the_facts_of_every_interface_config_without_keys(env):
    env.conf("awg0", SERVER)
    env.conf("awglink", LINK)
    env.put(f"{AWG_DIR}/awg0.conf.bak", SERVER)                  # не конфиг интерфейса
    env.put(f"{AWG_DIR}/{PSK_NAME}", PSK + "\n")
    env.put(f"{AWG_DIR}/bad name.conf", "ListenPort = 1\n")      # имя не по форме интерфейса
    got = env.iface().heads()
    assert [h.name for h in got] == ["awg0", "awglink"]
    srv, link = got
    assert (srv.port, srv.table_off, srv.joining, srv.addrs) == (43125, False, False, ("10.8.1.1/24", "169.254.88.1/26"))
    assert (link.port, link.table_off, link.joining, link.addrs) == (443, True, True, ("10.99.99.1/30",))
    assert PRIV not in repr(got) and PSK not in repr(got)


def test_heads_of_an_absent_directory_are_empty(env):
    assert env.iface().heads() == ()


def test_an_unreadable_config_fails_the_heads_instead_of_dropping_out(env):
    env.conf("awg0", SERVER)
    env.conf("awglink", LINK)
    env.host.unreadable.add(f"{AWG_DIR}/awglink.conf")
    e = refusal(env.iface().heads)
    assert (e.name, e.data.get("why"), e.data.get("iface"), e.data.get("os")) == ("failed", "read", "awglink", "EACCES")
    assert AWG_DIR not in repr(e.data)


def test_more_configs_than_the_limit_is_a_refusal_not_a_cut(env):
    for n in range(CONFS + 1):
        env.conf(f"awg{n}", "ListenPort = 1\n")
    assert refusal(env.iface().heads).name == "limit"


@pytest.mark.parametrize("line", ["PrivateKey = {k}", "  privatekey={k}", "#PrivateKey = {k}", "PresharedKey = {k}",
                                  "\t# PresharedKey =\t{k}"])
def test_open_text_drops_key_values_and_keeps_everything_else(env, line):
    text = SERVER.replace(f"PrivateKey = {PRIV}", line.format(k=PRIV)).replace("\n", "\r\n", 1)
    env.conf("awg0", text)
    got = env.iface().open_text("awg0", "live")
    assert PRIV not in got and PSK not in got
    assert got.count("\n") == text.count("\n") and got.splitlines()[1:] != []
    assert ([ln for ln in got.splitlines() if "key" not in ln.lower()]
            == [ln for ln in text.splitlines() if "key" not in ln.lower()])
    assert f"PublicKey = {PUB}" in got, "открытый ключ пира — открытое"


def test_open_text_of_the_next_keys_and_its_refusals(env):
    env.put(f"{AWG_DIR}/awglink.conf.next", LINK)
    assert env.iface().open_text("awglink", "next").startswith(JOIN_STAMP)
    assert refusal(env.iface().open_text, "awglink", "live").data.get("why") == "unknown"
    env.host.unreadable.add(f"{AWG_DIR}/awglink.conf.next")
    e = refusal(env.iface().open_text, "awglink", "next")
    assert (e.name, e.data.get("why"), e.data.get("os")) == ("failed", "read", "EACCES")
    env.conf("big", "#" * (OPEN_TEXT + 1))
    assert refusal(env.iface().open_text, "big", "live").name == "limit"


def raw_refusal(env, method, params):
    """Отказ службы хоста на аргумент, который заглушка клиента и не отправила бы: провод — как есть."""
    ip = env._link("agent")
    with pytest.raises(ApiError) as ei:
        ip.call(method, params)
    return ei.value


@pytest.mark.parametrize("name", ["../root/gw-awglink", "awg0/x", ".awg0", "a" * 16])
def test_a_name_off_the_interface_shape_never_becomes_a_path(env, name):
    env.put("/root/gw-awglink.conf", SIDE)
    env.conf("awg0", SERVER)
    assert raw_refusal(env, "iface.open_text", {"iface": name, "stage": "live"}).name == "invalid"
    assert raw_refusal(env, "files.side", {"link": name, "stage": "live"}).name == "invalid"
    assert raw_refusal(env, "files.export", {"kind": "backup", "main": name, "links": [], "extra": None}).name == "invalid"
    assert raw_refusal(env, "files.export", {"kind": "backup", "main": "awg0", "links": [name], "extra": None}).name \
        == "invalid"
    assert env.host.events == [], "до хоста дело не дошло"


def test_the_shared_key_is_given_stripped_and_its_absence_is_said(env):
    assert refusal(env.iface().psk).data.get("why") == "unknown"
    env.put(f"{AWG_DIR}/{PSK_NAME}", f"  {PSK}\n")
    assert env.iface().psk() == PSK
    env.host.unreadable.add(f"{AWG_DIR}/{PSK_NAME}")
    assert refusal(env.iface().psk).data.get("os") == "EACCES"


# ── шлюзовая сторона линка ───────────────────────────────────────────────────
def test_the_gateway_side_is_given_whole_from_its_own_directory(env):
    env.put(f"{SIDE_DIR}/gw-awglink.conf", SIDE)
    env.put(f"{SIDE_DIR}/gw-awglink.conf.next", SIDE.replace("10.99.99.2", "10.99.99.6"))
    assert env.files().side("awglink", "live") == SIDE, "ключ шлюза едет шлюзу — сторона целиком"
    assert "10.99.99.6" in env.files().side("awglink", "next")
    assert refusal(env.files().side, "awglink2", "live").data.get("why") == "unknown"
    env.host.unreadable.add(f"{SIDE_DIR}/gw-awglink.conf")
    e = refusal(env.files().side, "awglink", "live")
    assert (e.name, e.data.get("why"), e.data.get("os")) == ("failed", "read", "EACCES")
    assert SIDE_DIR not in repr(e.data)


# ── выгрузки ─────────────────────────────────────────────────────────────────
def test_the_backup_export_keeps_the_copy_order_and_skips_what_is_absent(env):
    env.conf("awg0", SERVER)
    env.conf("awglink", LINK)
    env.put(f"{SIDE_DIR}/gw-awglink.conf", SIDE)
    env.conf("awglink2", LINK)                                   # сторона шлюза не выдана
    env.conf("awgpair", LINK)
    got = members(env.files().export("backup", "awg0", ("awglink", "awglink2"), "awgpair"))
    assert [(n, mode) for n, mode, _ in got] == [("awg/awg0.conf", 0o600), ("root/gw-awglink.conf", 0o600),
                                                 ("awg/awglink.conf", 0o600), ("awg/awglink2.conf", 0o600),
                                                 ("awg/awgpair.conf", 0o600)]
    assert got[0][2] == SERVER.encode() and got[1][2] == SIDE.encode(), "файлы — байт в байт, с ключами"
    assert members(env.files().export("backup", "awg9", (), None)) == []


def test_an_unreadable_file_fails_the_whole_export(env):
    env.conf("awg0", SERVER)
    env.put(f"{SIDE_DIR}/gw-awglink.conf", SIDE)
    env.host.unreadable.add(f"{SIDE_DIR}/gw-awglink.conf")
    e = refusal(env.files().export, "backup", "awg0", ("awglink",), None)
    assert (e.name, e.data.get("why"), e.data.get("os")) == ("failed", "read", "EACCES")


def test_the_package_needs_the_server_config_and_takes_the_second_if_there(env):
    assert refusal(env.files().export, "package", "awg0", (), "awg1").data.get("why") == "unknown"
    env.conf("awg0", SERVER)
    assert [n for n, _, _ in members(env.files().export("package", "awg0", (), "awg1"))] == ["awg/awg0.conf"]
    env.conf("awg1", SERVER)
    assert [n for n, _, _ in members(env.files().export("package", "awg0", (), "awg1"))] == ["awg/awg0.conf",
                                                                                            "awg/awg1.conf"]


def test_the_pair_export_is_the_pair_config_or_nothing(env):
    assert members(env.files().export("pair", "awgpair", (), None)) == []
    env.conf("awgpair", LINK)
    assert members(env.files().export("pair", "awgpair", (), None)) == [("awg/awgpair.conf", 0o600, LINK.encode())]


@pytest.mark.parametrize("args", [("package", "awg0", ("awglink",), None), ("pair", "awgpair", ("awglink",), None),
                                  ("pair", "awgpair", (), "awg1")])
def test_an_export_with_what_its_set_does_not_take_is_refused(env, args):
    env.conf("awg0", SERVER)
    assert refusal(env.files().export, *args).name == "invalid"


def test_an_export_of_a_set_off_the_list_is_refused_on_the_wire(env):
    env.conf("awg0", SERVER)
    assert raw_refusal(env, "files.export", {"kind": "all", "main": "awg0", "links": [], "extra": None}).name == "invalid"


def test_the_export_is_an_unnamed_file_read_from_its_start(env):
    env.conf("awgpair", LINK)
    fd = env.files().export("pair", "awgpair", (), None)
    try:
        assert os.lseek(fd, 0, os.SEEK_CUR) == 0
        with tarfile.open(fileobj=io.BytesIO(os.read(fd, 1 << 16)), mode="r:") as tar:
            assert tar.getnames() == ["awg/awgpair.conf"]
    finally:
        os.close(fd)
