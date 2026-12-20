"""Файлы, окружение и настройки 4.2.0 — чтением: что лежит, то и прочитано, отсутствие, пустота и поломка различимы.

Цена ошибки: прочитанное уезжает в настройки и секреты 5.0.0. Ссылка, по которой прошли от root, увезла бы чужой файл;
поломка, принятая за отсутствие, — умолчания вместо настроек; значение в тексте отказа — пароль в журнале установщика.
"""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

import pytest

from awgbot.upgrade42.catalog import files as listed
from awgbot.upgrade42.errors import SourceError
from awgbot.upgrade42.source import conf, env, files
from awgbot.upgrade42.source.files import Tree
from tests5.upgrade42.conftest import DB420, SETS, role_of

ENV = "/etc/awg-bot/env"
APP = f"{conf.DIR}/app.yaml"


@pytest.fixture
def put(tmp_path):
    """Файл установки под временным корнем; тело — текстом или байтами."""
    def write(path: str, body: str | bytes = "") -> Path:
        at = tmp_path / path.lstrip("/")
        at.parent.mkdir(parents=True, exist_ok=True)
        at.write_bytes(body if isinstance(body, bytes) else body.encode())
        return at
    return write


@pytest.fixture
def tree(tmp_path) -> Tree:
    return Tree(tmp_path)


def _refusal(call, *args) -> SourceError:
    with pytest.raises(SourceError) as e:
        call(*args)
    assert e.value.__suppress_context__ and e.value.__cause__ is None
    return e.value


# ── файлы ───────────────────────────────────────────────────────────────────

def test_absent_empty_and_written_are_three_different_answers(tree, put):
    assert tree.text(ENV) is None and tree.raw(ENV) is None and tree.json(ENV) is None and tree.names("/etc") is None
    put(ENV)
    assert tree.text(ENV) == "" and tree.raw(ENV) == b""
    put(ENV, "A=é\n")
    assert tree.text(ENV) == "A=é\n"
    assert tree.names("/etc/awg-bot") == {"env": "file"}


def test_a_file_gone_while_the_directory_is_read_is_not_there(tree, put, monkeypatch):
    for name in ("a", "b"):
        put(f"/d/{name}")
    real = os.scandir

    class Gone:
        def __init__(self, entry):
            self.name, self._entry = entry.name, entry

        def stat(self, **kw):
            if self.name == "a":
                raise FileNotFoundError
            return self._entry.stat(**kw)

    class Scan:
        def __init__(self, fd):
            self._found = real(fd)

        def __enter__(self):
            return map(Gone, self._found)

        def __exit__(self, *_):
            self._found.close()
    with monkeypatch.context() as m:
        m.setattr(files.os, "scandir", Scan)
        assert tree.names("/d") == {"b": "file"}


def test_a_link_is_never_followed(tree, put, tmp_path):
    put("/secret/shadow", "DUMMYSECRET")
    put("/etc/awg-bot/x")
    for at, to in (("env", tmp_path / "secret" / "shadow"), ("conf", tmp_path / "secret"), ("gone", tmp_path / "no")):
        (tmp_path / "etc" / "awg-bot" / at).symlink_to(to)
    for path in (ENV, "/etc/awg-bot/conf/shadow", "/etc/awg-bot/gone"):
        assert _refusal(tree.text, path).what == path
    assert _refusal(tree.names, "/etc/awg-bot/conf").why == "unreadable"
    assert tree.names("/etc/awg-bot") == {"conf": "link", "env": "link", "gone": "link", "x": "file"}


def test_what_is_not_a_plain_file_is_a_refusal(tree, put, tmp_path):
    put("/etc/awg-bot/x")
    os.mkfifo(tmp_path / "etc" / "awg-bot" / "pipe")
    for path in ("/etc/awg-bot", "/etc/awg-bot/pipe", "/etc/awg-bot/x/deeper"):
        assert _refusal(tree.raw, path).why == "unreadable"
    assert tree.names("/etc/awg-bot") == {"pipe": "other", "x": "file"}
    assert _refusal(tree.names, "/etc/awg-bot/x").why == "unreadable"


@pytest.mark.skipif(os.geteuid() == 0, reason="root читает и закрытое")
def test_a_closed_file_is_not_an_absent_one(tree, put):
    put(ENV, "A=1").chmod(0)
    assert _refusal(tree.text, ENV).code == "EACCES"


def test_a_file_beyond_the_limit_is_a_refusal(tree, put, monkeypatch):
    monkeypatch.setattr(files, "MAX", 8)
    put(ENV, "x" * 8)
    assert tree.text(ENV) == "x" * 8
    put(ENV, "x" * 9)
    assert _refusal(tree.text, ENV).code == "too_big"


@pytest.mark.parametrize("path", ["etc/awg-bot", "/etc/../etc/awg-bot", "/etc//awg-bot", "/etc/./awg-bot", "/", ""])
def test_a_crooked_path_is_an_error_of_the_program(tree, path):
    with pytest.raises(ValueError):
        tree.raw(path)


def test_a_broken_body_is_a_refusal_without_the_body(tree, put):
    put(ENV, b"A=DUMMYSECRET\xff")
    e = _refusal(tree.text, ENV)
    assert e.code == "encoding" and "DUMMY" not in str(e)
    put("/a.json", '{"k": "DUMMYSECRET"')
    e = _refusal(tree.json, "/a.json")
    assert e.code == "json" and "DUMMY" not in str(e)
    put("/b.json", '{"k": ["DUMMY", 1, null]}')
    assert tree.json("/b.json") == {"k": ["DUMMY", 1, None]}


# ── окружение ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", SETS)
def test_the_environment_of_an_installation_is_read_whole(name):
    got = env.read(Tree(DB420.resolve()), f"/{name}/env")
    assert {"BOT_TOKEN", "ADMIN_ID"} <= set(got.names) and not got.broken and not got.odd
    assert "DUMMY" in got.get("BOT_TOKEN") and "DUMMY" not in repr(got)


@pytest.mark.parametrize("line, value", [
    ("A=1", "1"), ("  A=1  ", "1"), ("A = 1", "1"), ('A="1 2"', "1 2"), ("A='1'", "1"), ("A=", ""), ('A=""', ""),
    ("A=b=c", "b=c"), ("A=$HOME", "$HOME"), ("A=$(touch x)", "$(touch x)"), ("A=`id`", "`id`"), ("A=1 # два", "1 # два"),
    ("A=1\r", "1"),
])
def test_a_line_is_taken_and_never_executed(line, value, monkeypatch):
    monkeypatch.setenv("HOME", "/подстановка")
    got = env.parse(f"# A=0\n; A=0\n\n{line}\n")
    assert (got.get("A"), got.broken, got.odd) == (value, frozenset(), ())


@pytest.mark.parametrize("text", ['A="1', "A=1'", r"A=1\ 2", "A=1\\\nB=2", 'A="1"2"', "A=1\nA=2", "A=1\nA=2\nA=1",
                                  "A=1\x0b2", "A='1\"'"])
def test_a_value_the_readers_would_read_differently_is_broken(text):
    got = env.parse(text)
    assert got.get("A") is None and got.broken == {"A"} and "A" in got.names


def test_the_same_line_twice_is_one_value():
    assert env.parse("A=1\nA='1'").get("A") == "1"


def test_a_line_that_is_not_an_assignment_is_only_its_number():
    got = env.parse("DUMMYSECRET\nexport A=DUMMYSECRET\n1A=DUMMYSECRET\n=DUMMYSECRET\nB=1")
    assert got.odd == (1, 2, 3, 4) and got.names == ("B",)
    assert "DUMMY" not in repr(got)


def test_no_environment_is_not_an_empty_one(tree, put):
    assert env.read(tree) is None
    put(ENV)
    assert env.read(tree).names == ()


# ── настройки ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", SETS)
def test_the_settings_of_an_installation_are_read_whole(name):
    got = conf.read(Tree(DB420.resolve()), f"/{name}/conf")
    assert len(got.files) == 12 and len(got.leaves) >= 148
    assert got.get("app.role") == ("gateway" if role_of(name) == "gateway" else None)
    assert all(got.get(leaf) == value and got.has(leaf) for leaf, value in got.leaves.items())


def test_values_are_those_the_old_code_worked_with(tree, put):
    """Правила YAML 1.1: их знал читатель 4.2.0."""
    put(APP, "a: on\nb: 'on'\nc: 23:30\nd: 010\ne: 2026-12-19\nf: 1e3\ng: ~\nh:\ni: {}\nj: []\nk: {l: [1, x]}\n")
    assert conf.read(tree).leaves == {
        "app.a": True, "app.b": "on", "app.c": 1410, "app.d": 8, "app.e": date(2026, 12, 19), "app.f": "1e3",
        "app.g": None, "app.h": None, "app.i": {}, "app.j": [], "app.k.l": [1, "x"]}


def test_absent_and_empty_settings_differ(tree, put):
    assert conf.read(tree) is None
    put(APP, "# только слова\n")
    got = conf.read(tree)
    assert got.files == ("app",) and got.leaves == {} and got.has("app") and not got.has("app.role")
    put(APP, "role:\nrouting: {table: 0}\n")
    got = conf.read(tree)
    assert got.has("app.role") and got.get("app.role") is None and not got.has("app.role.x")
    assert got.get("app.routing") == {"table": 0} and got.get("app.routing.table") == 0 and not got.has("limits")


def test_only_settings_files_are_settings(tree, put):
    for name in ("app.yaml", "app.yaml.tmp", "app.yml", ".app.yaml", "own.yaml"):
        put(f"{conf.DIR}/{name}", f"from: {name}\n")
    assert conf.read(tree).leaves == {"app.from": "app.yaml", "own.from": "own.yaml"}


@pytest.mark.parametrize("body, code", [
    ("a: 1\nb: 2\na: 3\n", "line 3"),
    ("a:\n  b: DUMMYSECRET\n  'b': DUMMYSECRET\n", "line 3"),
    ("a: [{b: 1, b: 1}]\n", "line 1"),
    ("a.b: 1\n", "line 1"), ("on: 1\n", "line 1"), ("1: 1\n", "line 1"), ("'': 1\n", "line 1"),
    ("a: 'DUMMYSECRET\n", "line 2"), ("a: !!python/object/apply:os.getcwd []\n", "line 1"),
    ("- a\n", "not_mapping"), ("[]\n", "not_mapping"), ("0\n", "not_mapping"), ("DUMMYSECRET\n", "not_mapping"), ("a: \x01\n", "yaml"), ("a: !!bool DUMMY\n", "yaml"), ("a: !!timestamp DUMMY\n", "yaml"),
    ("a.yaml: 1\n", "key"), ("a: {app.yaml: 1}\n", "key"), ("a: [{b.yaml.x: 1}]\n", "line 1"), ("a: 2026-13-41\n", "yaml"),
])
def test_a_crooked_file_is_a_refusal_with_its_line_and_not_its_text(tree, put, body, code):
    put(APP, body)
    e = _refusal(conf.read, tree)
    assert (e.what, e.code) == (APP, code) and "DUMMY" not in str(e)


def test_the_mark_the_old_code_left_itself_is_one_leaf(tree, put):
    """`moved_from: {app.yaml: …}` пишет сама 4.2.0: человек этого файла не трогал."""
    put(f"{conf.DIR}/reserve.yaml", "enabled: no\nmoved_from:\n  app.yaml: {enabled: 1a2b}\n")
    got = conf.read(tree)
    assert got.leaves == {"reserve.enabled": False, "reserve.moved_from": {"app.yaml": {"enabled": "1a2b"}}}


def test_a_value_the_readers_differ_on_is_a_refusal_when_it_is_needed():
    got = env.parse("A=1\nB=1\nB=2\n")
    assert got.sure("/f", "A") == "1" and got.sure("/f", "C") is None
    assert _refusal(got.sure, "/f", "B").code == "B"


def test_an_override_of_a_merged_section_is_not_a_repeat(tree, put):
    put(APP, "base: &b {x: 1, y: 2}\nuse:\n  <<: *b\n  x: 3\n")
    assert conf.read(tree).get("app.use") == {"x": 3, "y": 2}


# ── опись файлов ────────────────────────────────────────────────────────────

def test_known_files_are_not_named_and_unknown_are(tree, put, tmp_path):
    for path in (ENV, APP, f"{conf.DIR}/app.yaml.tmp", "/var/lib/awg-bot/bot.db-wal", "/var/lib/awg-bot/backups/any/x",
                 "/var/lib/awg-bot/lan-feeds.json", "/etc/awg-gw/guard.nft", "/var/lib/awg-gw/own.nft"):
        put(path)
    assert listed.unknown(tree, "server") == ()
    assert listed.unknown(tree, "gateway") == ("/var/lib/awg-bot/backups/", "/var/lib/awg-bot/lan-feeds.json")
    for path in ("/etc/awg-bot/agent/x", "/etc/awg-bot/conf/own.yaml", "/var/lib/awg-bot/bot.db-old",
                 "/var/lib/awg-bot/quorum", "/etc/awg-gw/own.nft"):
        put(path)
    (tmp_path / "var/lib/awg-bot/installed-digest").symlink_to("/etc/passwd")
    assert listed.unknown(tree, "server") == (
        "/etc/awg-bot/agent/", "/etc/awg-bot/conf/own.yaml", "/var/lib/awg-bot/bot.db-old",
        "/var/lib/awg-bot/installed-digest", "/var/lib/awg-bot/quorum")
    assert "/etc/awg-gw/own.nft" in listed.unknown(tree, "gateway")


@pytest.mark.parametrize("name", ["update-running", "update-guard", "update-hold", "update-ok", "update-rolled-back",
                                  "update-guard.lock", ".restore-prune", "restore-done.json", "restore-failed.json",
                                  "installed-digest", "bot.db-shm", ".env.a1b2.tmp",
                                  "routing-tun_domains.lst", "routing-home_domains.lst", "routing-domains.lst",
                                  "routing-subnets.lst"])
def test_marks_of_moves_are_known_by_name(tree, put, name):
    """О ходе судит свой признак допуска: вторым, «незнакомым», файлом метка не становится. Кэши списков — тоже
    свои: два последних остались от прежних выпусков, 4.2.0 их не убирает."""
    put(f"/var/lib/awg-bot/{name}")
    assert listed.unknown(tree, "server") == ()


@pytest.mark.parametrize("path", ["/var/lib/awg-gw/lists.lock", "/var/lib/awg-gw/lists.status.tmp",
                                  "/var/lib/awg-gw/lan.nft.tmp", "/var/lib/awg-gw/migrated/x",
                                  "/etc/awg-gw/firewall.env.bak", "/etc/awg-gw/.link.txn.x1.tmp",
                                  "/etc/awg-gw/guard.nft.tmp", "/var/lib/awg-gw/vpn-feed.src.tmp",
                                  "/var/lib/awg-gw/lan_vpn4.nft.a1", "/var/lib/awg-gw/dnsmasq.Ab12Cd"])
def test_working_files_of_a_gateway_are_known(tree, put, path):
    put(path)
    assert listed.unknown(tree, "gateway") == ()


@pytest.mark.parametrize("name", [".snap-12.db", "rsv-snap-12.db", "bot.db.restore-old"])
def test_abandoned_copies_of_the_base_are_named(tree, put, name):
    """В них секреты: человек должен узнать, что они лежат."""
    put(f"/var/lib/awg-bot/{name}")
    assert listed.unknown(tree, "server") == (f"/var/lib/awg-bot/{name}",)


def test_a_host_without_an_installation_has_nothing_unknown(tree):
    assert listed.unknown(tree, "gateway") == ()
