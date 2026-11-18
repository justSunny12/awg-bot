"""Чтения каталога чужого владельца без чтения файла (`Host.used_in`, `Host.head_in`) и учётные
записи хоста под корнем (`core/os/users.py`).

Цена ошибки: занятое место, посчитанное длиной, — разреженный файл гостя «весит» гигабайты, и
потолок памяти юнита гостя ставится по выдуманному; длина, прочитанная чтением файла, — служба
хоста тянет в память гигабайты; ссылка, пройденная при замере или чтении начала, — root
сообщает о чужом файле; пользователь, найденный в базе машины стенда, а не в `/etc/passwd`
его корня, — смена владельца в тестах идёт на чужого, а на хосте пользователь «есть», которого
скрипт зоны ещё не завёл.
"""
from __future__ import annotations

import os

import pytest

from awgbot.core.os import users
from awgbot.core.os.host import LinuxHost
from awgbot.core.os.zonehost import ZoneHost

DIR = "/var/lib/awg-bot-guest"


@pytest.fixture()
def host(core_system):
    core_system.dir(DIR, 0o750)
    return LinuxHost(root=str(core_system.root))


def test_the_place_of_a_sparse_file_is_what_is_written_not_its_length(core_system, host):
    real = core_system.file(f"{DIR}/rep.bin", b"DUMMY" * 2000, 0o600)
    os.truncate(real, 1 << 30)
    got = host.used_in(DIR, "rep.bin", ceil=1 << 40)
    assert 0 < got < 1 << 30, got
    assert got <= os.stat(real).st_blocks * 512


def test_the_place_never_exceeds_the_length_nor_the_ceiling(core_system, host):
    core_system.file(f"{DIR}/a", b"x", 0o600)
    assert host.used_in(DIR, "a", ceil=1 << 40) == 1, "занятое — не больше длины"
    core_system.file(f"{DIR}/b", b"x" * 100_000, 0o600)
    assert host.used_in(DIR, "b", ceil=4096) == 4096


def test_the_head_is_the_first_bytes_and_a_short_file_whole(core_system, host):
    core_system.file(f"{DIR}/rep.bin", b"AWGS\x02" + b"\x00" * 100, 0o600)
    assert host.head_in(DIR, "rep.bin", 5) == b"AWGS\x02"
    core_system.file(f"{DIR}/short", b"AW", 0o600)
    assert host.head_in(DIR, "short", 13) == b"AW"


@pytest.mark.parametrize("op", ["used_in", "head_in"])
def test_a_missing_file_is_file_not_found(host, op):
    with pytest.raises(FileNotFoundError):
        _call(host, op, DIR, "nothing")


@pytest.mark.parametrize("op", ["used_in", "head_in"])
def test_a_link_in_place_of_the_file_is_refused_not_followed(core_system, host, op):
    core_system.file("/etc/victim", b"DUMMY secret\n", 0o600)
    core_system.link(f"{DIR}/rep.bin", "/etc/victim")
    with pytest.raises(OSError) as e:
        _call(host, op, DIR, "rep.bin")
    assert not isinstance(e.value, FileNotFoundError)


@pytest.mark.parametrize("op", ["used_in", "head_in"])
def test_a_link_on_the_path_is_refused(core_system, host, op):
    core_system.file("/etc/victim-dir/rep.bin", b"DUMMY secret\n", 0o600)
    core_system.remove(DIR)
    core_system.link(DIR, "/etc/victim-dir")
    with pytest.raises(OSError):
        _call(host, op, DIR, "rep.bin")


@pytest.mark.parametrize("op", ["used_in", "head_in"])
def test_not_a_regular_file_is_refused(core_system, host, op):
    core_system.dir(f"{DIR}/rep.bin")
    with pytest.raises(OSError) as e:
        _call(host, op, DIR, "rep.bin")
    assert not isinstance(e.value, FileNotFoundError)


def test_the_host_of_the_zone_reads_the_same_way(core_system, core_zone, tmp_path):
    """Хост гостевой зоны отдаёт те же чтения — над файлами процесса гостя."""
    folder = tmp_path / "guest-disk"
    folder.mkdir()
    (folder / "rep.bin").write_bytes(b"AWGS\x02" + b"\x00" * 8)
    zone = ZoneHost(core_zone)
    assert zone.head_in(str(folder), "rep.bin", 4) == b"AWGS"
    assert zone.used_in(str(folder), "rep.bin", ceil=1 << 20) == 13


def _call(host, op, folder, name):
    if op == "used_in":
        return host.used_in(folder, name, ceil=1 << 40)
    return host.head_in(folder, name, 16)


# ── учётные записи под корнем ────────────────────────────────────────────────
def test_a_user_of_a_stand_is_a_line_of_its_passwd(core_system):
    core_system.file("/etc/passwd", "root:x:0:0:root:/root:/bin/bash\n"
                                    "awg-guest:x:4242:4343::/var/lib/awg-bot-guest:/usr/sbin/nologin\n")
    assert users.ids("awg-guest", root=str(core_system.root)) == (4242, 4343)


@pytest.mark.parametrize("text", ["root:x:0:0:root:/root:/bin/bash\n", "awg-guest:x:abc:1::/:/bin/false\n",
                                  "awg-guestx:x:5:5::/:/bin/false\n", ""])
def test_a_user_absent_from_the_passwd_of_the_stand_is_none(core_system, text):
    core_system.file("/etc/passwd", text)
    assert users.ids("awg-guest", root=str(core_system.root)) is None


def test_a_stand_without_a_passwd_has_no_users(core_system):
    core_system.remove("/etc/passwd")
    assert users.ids("root", root=str(core_system.root)) is None


def test_the_host_itself_answers_by_its_user_base():
    import pwd
    me = pwd.getpwuid(os.getuid())
    assert users.ids(me.pw_name) == (me.pw_uid, me.pw_gid)
    assert users.ids("awg-no-such-user-DUMMY") is None
