"""`tools/restorefiles.py` — разбор вывода входа слияния от root кодом с пределами.

Свойства: перечень файлов агента — закрытый, только `agent/<файл>` одного уровня, те же, что едут в копию;
архив — только обычные файлы с именами раскладки (ссылки, жёсткие ссылки, FIFO, устройства, каталоги, имя с
переводом строки или обходом, повтор имени — отказ), предел на член (как у входа) и на сумму, итог слияния —
последним; файлы ложатся в новый каталог 0700 по одному разу; конфиг или сторона шлюза с хуками awg-quick в
любой записи, которую принимает их разбор, — отказ кодом 3.
"""
from __future__ import annotations

import io
import json
import os
import tarfile

import pytest

from awgbot.agent.backups import merging
from awgbot.agent.backups.model import conf_names
from tools import restorefiles as rf

pytestmark = pytest.mark.unit

CONF = b"[Interface]\nPrivateKey = DUMMY\nAddress = 10.8.1.1/24\n\n[Peer]\nPublicKey = DUMMY\nAllowedIPs = 10.8.1.2/32\n"
MERGE = json.dumps({"blocked": []}).encode()


def _tar(members: list[tarfile.TarInfo | tuple[str, bytes]], *, merge: bool = True) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for m in [*members, *([("restore-merge.json", MERGE)] if merge else [])]:
            if isinstance(m, tarfile.TarInfo):
                tar.addfile(m)
                continue
            info = tarfile.TarInfo(m[0])
            info.size = len(m[1])
            tar.addfile(info, io.BytesIO(m[1]))
    return buf.getvalue()


def _special(name: str, kind: bytes, link: str = "") -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.type, info.linkname = kind, link
    return info


def test_the_agent_names_are_the_closed_list_of_the_copy():
    got = rf.names()
    assert got == sorted(conf_names()) and "agent/secrets.env" not in got and "agent/network.yaml" in got
    assert all(n.startswith("agent/") and n.count("/") == 1 for n in got), got


def test_a_good_archive_lays_regular_files_into_a_new_private_directory(tmp_path):
    got = rf.members(io.BytesIO(_tar([("awg/awg0.conf", CONF), ("root/gw-pi4.conf", CONF),
                                      ("bot/display.yaml", b"DUMMY: copy\n")])))
    into = tmp_path / "host"
    rf.lay(got, str(into))
    assert (into / "awg/awg0.conf").read_bytes() == CONF and (into / "restore-merge.json").read_bytes() == MERGE
    assert into.stat().st_mode & 0o777 == 0o700 and (into / "awg/awg0.conf").stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        rf.lay(got, str(into))


@pytest.mark.parametrize("member", [
    _special("bot/display.yaml", tarfile.SYMTYPE, "/etc/shadow"),
    _special("bot/display.yaml", tarfile.LNKTYPE, "/etc/shadow"),
    _special("awg/awg0.conf", tarfile.FIFOTYPE),
    _special("awg/awg0.conf", tarfile.CHRTYPE),
    _special("awg/awg0.conf", tarfile.BLKTYPE),
    _special("awg", tarfile.DIRTYPE),
], ids=["symlink", "hardlink", "fifo", "chr", "blk", "dir"])
def test_anything_but_a_regular_file_is_refused(member):
    with pytest.raises(rf.Bad):
        rf.members(io.BytesIO(_tar([member])))


@pytest.mark.parametrize("name", ["awg/awg0.conf\n", "awg/../x.conf", "awg/..conf", "awg/sub/awg0.conf",
                                  "root/awg0.conf", "agent/network.yaml", "/awg/awg0.conf", "bot/token.env",
                                  "awg/" + "a" * 16 + ".conf"])
def test_a_name_outside_the_layout_is_refused(name):
    with pytest.raises(rf.Bad):
        rf.members(io.BytesIO(_tar([(name, CONF)])))


def test_a_repeated_name_and_a_merge_not_last_are_refused():
    with pytest.raises(rf.Bad):
        rf.members(io.BytesIO(_tar([("awg/awg0.conf", CONF), ("awg/awg0.conf", CONF)])))
    with pytest.raises(rf.Bad):
        rf.members(io.BytesIO(_tar([("restore-merge.json", MERGE), ("awg/awg0.conf", CONF)], merge=False)))
    with pytest.raises(rf.Bad):
        rf.members(io.BytesIO(_tar([], merge=False)))


def test_a_huge_member_and_a_huge_sum_are_refused(monkeypatch):
    assert rf.MEMBER_MAX == merging.MEMBER_MAX
    with pytest.raises(rf.Bad):
        rf.members(io.BytesIO(_tar([("bot/display.yaml", b"x" * (rf.MEMBER_MAX + 1))])))
    monkeypatch.setattr(rf, "TOTAL_MAX", 2 * len(CONF))
    with pytest.raises(rf.Bad):
        rf.members(io.BytesIO(_tar([("awg/a.conf", CONF), ("awg/b.conf", CONF), ("awg/c.conf", CONF)])))


@pytest.mark.parametrize("line", ["PostUp = DUMMY", "  PostUp = DUMMY", "\tPostUp = DUMMY", "postup = DUMMY",
                                  "POSTDOWN = DUMMY", "PostUp\t= DUMMY", "PreUp=DUMMY", "PreDown =DUMMY",
                                  "SaveConfig = true", "PostUp # DUMMY = x"])
@pytest.mark.parametrize("name", ["awg/awg0.conf", "root/gw-pi4.conf"])
def test_a_config_with_hooks_in_any_form_is_hooked(line, name):
    conf = CONF.replace(b"Address", line.encode() + b"\nAddress")
    with pytest.raises(rf.Hooked):
        rf.members(io.BytesIO(_tar([(name, conf)])))


@pytest.mark.parametrize("line", [b"Post\0Up = x", b"\xe2\x80\x83PostUp = x", "SaveConfİg = true".encode(),
                                  b" PostUp", b"PostUp = x\0", b"\xc2\xa0PostUp=x"],
                         ids=["nul", "em-space", "dotted-i", "lead-space", "nul-in-value", "nbsp"])
@pytest.mark.parametrize("name", ["awg/awg0.conf", "root/gw-pi4.conf"])
def test_a_nul_or_a_key_outside_printable_ascii_is_hooked(line, name):
    """Нуль-байт где угодно и знак вне печатного ASCII в ключе строки: разбор awg-quick прочёл бы такую строку
    иначе, чем сверка хуков, — отказ тем же кодом, что у хука."""
    conf = CONF.replace(b"Address", line + b"\nAddress")
    with pytest.raises(rf.Hooked):
        rf.members(io.BytesIO(_tar([(name, conf)])))


@pytest.mark.parametrize("line", ["# Устройство «Анна»", "PublicKey = DUMMY # телефон", "Description = ключ\x7f",
                                  "Address = 10.8.1.1/24\r", "\tAllowedIPs\v= 10.8.1.2/32"])
def test_values_and_comments_are_not_looked_at(line):
    conf = CONF.replace(b"Address", line.encode() + b"\nAddress")
    got = rf.members(io.BytesIO(_tar([("awg/awg0.conf", conf)])))
    assert got[0] == ("awg/awg0.conf", conf)


def test_an_archive_bigger_than_the_sum_of_the_limits_is_refused_before_parsing(tmp_path, monkeypatch):
    big = tmp_path / "big.tar"
    big.write_bytes(_tar([("awg/awg0.conf", CONF)]))
    monkeypatch.setattr(rf, "MEMBERS_MAX", 1)
    monkeypatch.setattr(rf, "TOTAL_MAX", big.stat().st_size - rf.MEMBER_FRAME - 1)
    monkeypatch.setattr(rf, "members", lambda src: pytest.fail("архив разобран, хотя больше суммы пределов"))
    assert rf.main(["unpack", "--tar", str(big), "--into", str(tmp_path / "h")]) == 1
    assert not (tmp_path / "h").exists()


@pytest.mark.parametrize("text", ["# PostUp = DUMMY", "PublicKey = PostUp", "PostUpx = DUMMY"])
def test_text_that_awg_quick_does_not_read_as_a_hook_is_not_one(text):
    assert rf.hooks(text) == []


def test_main_codes(tmp_path):
    good, bad, hooked = tmp_path / "good.tar", tmp_path / "bad.tar", tmp_path / "hooked.tar"
    good.write_bytes(_tar([("awg/awg0.conf", CONF)]))
    bad.write_bytes(_tar([_special("bot/display.yaml", tarfile.SYMTYPE, "/etc/shadow")]))
    hooked.write_bytes(_tar([("awg/awg0.conf", CONF + b"[Interface]\nPostUp = DUMMY\n")]))
    link = tmp_path / "link.tar"
    os.symlink(good, link)
    assert rf.main(["unpack", "--tar", str(good), "--into", str(tmp_path / "h1")]) == 0
    assert rf.main(["unpack", "--tar", str(bad), "--into", str(tmp_path / "h2")]) == 1
    assert rf.main(["unpack", "--tar", str(link), "--into", str(tmp_path / "h3")]) == 2
    assert rf.main(["unpack", "--tar", str(hooked), "--into", str(tmp_path / "h4")]) == 3
    assert rf.main(["unpack", "--tar", str(good)]) == 2
    assert not (tmp_path / "h2").exists() and not (tmp_path / "h4").exists()


def test_links_name_the_slot_links_and_the_moving_windows(tmp_path):
    path = tmp_path / "restore-merge.json"
    path.write_text(json.dumps({"slots": [{"slot": 1, "link_if": "awg-gw1"}, {"slot": 2, "link_if": "bad name"}],
                                "windows": ["awg1", "../x", 7]}), encoding="utf-8")
    assert rf.links(str(path)) == ["awg-gw1", "awg1"]
    path.write_text(json.dumps({"slots": [{"slot": 1, "link_if": "awg-gw1"}]}), encoding="utf-8")
    assert rf.links(str(path)) == ["awg-gw1"]
