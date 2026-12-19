"""Файлы 5.0.0 рядом с базой: роль, токен, фиды, свои списки — и как их кладут.

Цена ошибки: бот без токена; каталог AWG, из которого служба хоста ничего не прочтёт; токен, открытый всем на чтение.
"""
from __future__ import annotations

import json
import os

import pytest

from awgbot.upgrade42.errors import MoveError, SourceError
from awgbot.upgrade42.move.files import Out, put
from awgbot.upgrade42.rules import files
from awgbot.upgrade42.source import env
from awgbot.upgrade42.source.files import Tree

from .conftest import AT

TOKEN = "1234567890:" + "DUMMY" * 7
H = "ab" * 32


@pytest.fixture
def old(tmp_path):
    """Файлы 4.2.0: путь → содержимое; отдаёт дерево."""
    (tmp_path / "old").mkdir()

    def lay(found: dict[str, str]) -> Tree:
        for path, body in found.items():
            at = tmp_path / "old" / path.lstrip("/")
            at.parent.mkdir(parents=True, exist_ok=True)
            at.write_text(body, encoding="utf-8")
        return Tree(tmp_path / "old")
    return lay


# ── служба хоста и бот ──────────────────────────────────────────────────────

def test_the_host_service_learns_the_role_and_the_directory():
    got = files.core("gateway", "/etc/amnezia/amneziawg")
    assert (got.path, got.owner, got.mode) == ("/etc/awg-bot/core/core.env", "root", 0o600)
    assert got.body == b"AWG_CORE_ROLE=gateway\nAWG_CORE_AWG_DIR=/etc/amnezia/amneziawg\n"


@pytest.mark.parametrize("bad", ["", "etc", "/a b", "/a/../b", "/a\nX=1", "/a$x"])
def test_a_directory_the_installer_would_refuse_is_a_refusal(bad):
    with pytest.raises(MoveError):
        files.core("server", bad)


def test_the_token_is_one_line_of_its_own_file():
    got = files.bot(env.parse(f"ADMIN_ID=1\nBOT_TOKEN='{TOKEN}'\n"))
    assert (got.path, got.body, got.owner, got.mode) == ("/etc/awg-bot/core/bot.env", f"BOT_TOKEN={TOKEN}\n".encode(), "root", 0o600)
    assert TOKEN not in repr(got)


@pytest.mark.parametrize("text, refusal", [("", MoveError), ("BOT_TOKEN=\n", MoveError), ("BOT_TOKEN=DUMMY\n", MoveError),
                                           (f"BOT_TOKEN={TOKEN}\nBOT_TOKEN={TOKEN}x\n", SourceError)])
def test_no_token_is_a_refusal_that_does_not_show_it(text, refusal):
    with pytest.raises(refusal) as e:
        files.bot(env.parse(text))
    assert "BOT_TOKEN" in str(e.value) and "DUMMY" not in str(e.value)


# ── состояние AWG ───────────────────────────────────────────────────────────

STATE = "AWG_GENERATION_APPLIED=1\nAWG_MODULE_TAG_BUILT=v1.0\nAWG_GENERATION_TARGET=2\n"


def test_a_stale_aim_of_a_move_is_the_generation_in_place(old):
    got = files.awg_state(old({files.AWG_STATE: STATE}), window=False)
    assert got is not None and got.body.decode() == STATE.replace("TARGET=2", "TARGET=1")


@pytest.mark.parametrize("text, window", [(STATE, True), (STATE.replace("TARGET=2", "TARGET=1"), False),
                                          ("AWG_GENERATION_APPLIED=1\n", False), ("AWG_GENERATION_TARGET=2\n", False), (None, False)])
def test_otherwise_the_state_stays_as_it_was(old, text, window):
    assert files.awg_state(old({} if text is None else {files.AWG_STATE: text}), window) is None


# ── фиды и свои списки ──────────────────────────────────────────────────────

FEEDS = {"hash": H, "domains": "a.example\n", "nets": "", "fetched_at": "2026-11-05T12:31:16+00:00"}


def test_feeds_keep_their_text_and_get_a_moment(old):
    got = files.feeds(old({files.FEEDS: json.dumps(FEEDS)}), AT)
    assert got is not None and (got.path, got.owner) == ("/var/lib/awg-bot/lan-feeds.json", "agent")
    assert json.loads(got.body) == {"hash": H, "domains": "a.example\n", "nets": "", "at": "2026-11-05T15:31:16+03:00"}


@pytest.mark.parametrize("text", [None, "", "[]", "{", "{}", json.dumps({**FEEDS, "fetched_at": "x"}), json.dumps({**FEEDS, "hash": "x"}),
                                  json.dumps({**FEEDS, "domains": None}), json.dumps({**FEEDS, "fetched_at": 5})])
def test_crooked_feeds_are_collected_anew(old, text):
    assert files.feeds(old({} if text is None else {files.FEEDS: text}), AT) is None


@pytest.mark.parametrize("feeds, want", [(True, {"gwlink_lan_feeds_at", "gwlink_lan_feeds_checked"}), (False, set())])
def test_without_feeds_nothing_says_they_are_fresh(base420, edit, move_all, ask, feeds, want):
    old = base420("gateways")
    edit(old, *(f"INSERT OR REPLACE INTO server_state VALUES ('{k}', '1793881871')" for k in ("gwlink_lan_feeds_at", "gwlink_lan_feeds_checked")))
    new = move_all(old, feeds=feeds)
    assert {r[0] for r in ask(new, "SELECT key FROM st_routing UNION SELECT key FROM st_slots") if "lan_feeds" in r[0]} - {"gwlink_lan_feeds_miss"} == want


def test_own_lists_go_where_the_product_reads_them_byte_for_byte(old):
    tree = old({"/etc/dnsmasq.d/awg-gw-vpn-user.conf": "nftset=/a/x\n", "/etc/dnsmasq.d/awg-gw-ru-user.conf": "",
                "/etc/dnsmasq.d/awg-gw-vpn-feed.conf": "nftset=/b/x\n"})
    assert files.own_lists(tree) == (Out("/etc/awg-gw/dns/conf.d/awg-gw-vpn-user.conf", b"nftset=/a/x\n", "root", 0o644),
                                     Out("/etc/awg-gw/dns/conf.d/awg-gw-ru-user.conf", b"", "root", 0o644))
    assert files.own_lists(Tree(tree._root / "etc")) == ()


# ── конфиги линка ───────────────────────────────────────────────────────────

SIDE = "# Линк до ВПС\n#\n  # отступ\n[Interface]\nPrivateKey = DUMMY\n\n[Peer]\nAllowedIPs = 10.8.1.0/24\n"
STAMP = "# awg-bot: контракт линка 1\n"


@pytest.mark.parametrize("head", ["", STAMP])
def test_a_link_loses_the_words_to_a_human_and_keeps_the_stamp(old, head):
    path = files.SIDE.format("awglink2")
    (got,) = files.links(old({path: head + SIDE}), (path, "/root/gw-none.conf"))
    assert (got.path, got.owner, got.mode) == ("/root/gw-awglink2.conf", "root", 0o600)
    assert got.body.decode() == head + SIDE[SIDE.index("[Interface]"):]


@pytest.mark.parametrize("text", [SIDE[SIDE.index("[Interface]"):], STAMP + "[Interface]\nPrivateKey = DUMMY", ""])
def test_a_link_without_words_stays_as_it_was(old, text):
    assert files.links(old({"/root/gw-awglink.conf": text}), ("/root/gw-awglink.conf",)) == ()


# ── запись ──────────────────────────────────────────────────────────────────

def test_files_lie_closed_whatever_the_mask(tmp_path):
    was = os.umask(0)
    try:
        put(tmp_path, [Out("/etc/x/one", b"1"), Out("/etc/x/two", b"2", mode=0o644)])
    finally:
        os.umask(was)
    assert [(tmp_path / p).stat().st_mode & 0o777 for p in ("etc", "etc/x", "etc/x/one", "etc/x/two")] == [0o700, 0o700, 0o600, 0o644]
    assert (tmp_path / "etc/x/one").read_bytes() == b"1"


def test_a_file_already_there_is_a_refusal_and_stays(tmp_path):
    (tmp_path / "one").write_bytes(b"old")
    with pytest.raises(MoveError) as e:
        put(tmp_path, [Out("/one", b"new")])
    assert e.value.why == "exists" and (tmp_path / "one").read_bytes() == b"old"


def test_a_disk_that_refuses_is_named_without_the_body(tmp_path):
    (tmp_path / "etc").write_bytes(b"")
    with pytest.raises(MoveError) as e:
        put(tmp_path, [Out("/etc/x", b"DUMMY")])
    assert e.value.what == "/etc/x" and "DUMMY" not in str(e.value)
