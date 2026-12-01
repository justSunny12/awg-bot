"""Снимки событий на экране «весь список» (`bot/lists/kinds/snap.py`, `bot/lists/snapshot.py`): производитель
снимка пишет его и отдаёт параметр `/start`; вид `snap` открывает снимок только из своего чата; вытесненный и
протухший называют причину; «назад» ведёт на экран-источник, без него — на главную роли смотрящего; без имени
бота снимка нет вовсе. Хранилище — на временной базе, часы — переданные.

Слова «больше нет» и «больше не хранится» сверяются с исходником тега `v4.2.0` — читаются из тега.

Цена ошибки: снимок открывается чужим чатом (список адресов уходит не тому человеку); человек не понимает,
почему список пропал; запись без имени бота занимает место среди 50 снимков чата, а ссылки на неё нет.
"""
from __future__ import annotations

import ast
import html
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from awgbot.bot import lists
from awgbot.bot.callbacks import FriendCB, Menu
from awgbot.bot.lists import kinds, snapshot
from awgbot.bot.roles import GATEWAY, MAIN
from awgbot.bot.store import expiry, open_store, snaps
from awgbot.render import links
from awgbot.render import lists as words
from awgbot.render.clock import Clock
from tests5.kit.arch import ROOT

UTC3 = timezone(timedelta(hours=3))
NOW = datetime(2026, 11, 5, 14, 5, tzinfo=UTC3)
CLOCK = Clock(tz=UTC3, now=NOW)
CH, OTHER = 7, 8
BACK = "set:fw:open::"
DAYS = expiry.TTL_S // 86400


@pytest.fixture
def db(tmp_path):
    d = open_store(tmp_path / "ui")
    yield d
    d.close()


def count(db) -> int:
    with db.read() as cur:
        return int(cur.execute("SELECT count(*) FROM ui_snap").fetchone()[0])


def put(db, chat: int = CH, rows=("<code>192.0.2.1</code>", "<code>192.0.2.2</code>"), back: str = BACK, *,
        now: datetime = NOW, **kw) -> str:
    return snapshot.keep(db, "alpha_bot", chat, "🌐 Addresses", list(rows), back, now=now, tz=UTC3, **kw)


def key_of(param: str) -> str:
    link = links.parse(param)
    assert link is not None and link.kind == "snap" and link.key, param
    return link.key


async def show(db, key: str, chat: int = CH, *, role: str = "admin", br=MAIN, clock: Clock = CLOCK):
    got = await lists.render("snap", role=role, br=br, key=key, chat=chat, db=db, clock=clock)
    assert got is not None
    text, markup = got
    return text, [b.callback_data for row in markup.inline_keyboard for b in row]


# ── производитель ───────────────────────────────────────────────────────────

def test_without_the_bot_name_no_snap_is_written(db):
    assert snapshot.keep(db, "", CH, "T", ["a", "b"], now=NOW, tz=UTC3) == ""
    assert count(db) == 0


def test_keep_gives_the_start_parameter_of_the_snap(db):
    key = key_of(put(db))
    got = snaps.get(db, key, CH, now=NOW)
    assert isinstance(got, snaps.Snap) and got.back == BACK and got.n == 2


def test_the_tail_row_says_what_the_source_left_out(db):
    got = snaps.get(db, key_of(put(db, rows=["a", "b"], missing=3)), CH, now=NOW)
    assert isinstance(got, snaps.Snap) and got.n == 2
    assert got.rows == ("a", "b", words.snap_tail(3, 3, False))
    noted = snaps.get(db, key_of(put(db, rows=["a"], missing=1, tail_note="NOTE")), CH, now=NOW)
    assert isinstance(noted, snaps.Snap) and noted.rows[-1] == words.snap_tail(1, 1, False, "NOTE")


def test_rows_of_are_escaped_code_rows_and_keep_rows_writes_only_what_did_not_fit(db):
    assert snapshot.rows_of(["a<b>&", 5]) == [f"<code>{html.escape('a<b>&')}</code>", "<code>5</code>"]
    rows = snapshot.rows_of(["192.0.2.1", "192.0.2.2"])
    assert snapshot.keep_rows(db, "alpha_bot", CH, "T", rows, BACK, 2, now=NOW, tz=UTC3) == ""
    assert count(db) == 0
    assert key_of(snapshot.keep_rows(db, "alpha_bot", CH, "T", rows, BACK, 1, now=NOW, tz=UTC3))


# ── вид snap ────────────────────────────────────────────────────────────────

def test_the_snap_kind_is_there_for_every_word_of_both_installs():
    assert kinds.snap.KIND.name == "snap"
    for br in (MAIN, GATEWAY):
        for word in ("admin", "client", "invited"):
            assert lists.kind_for("snap", word, br) is kinds.snap.KIND


async def test_a_snap_opens_in_its_chat_with_its_rows_the_moment_and_the_way_back_to_the_source(db):
    key = key_of(put(db))
    text, data = await show(db, key)
    assert "<code>192.0.2.1</code>\n<code>192.0.2.2</code>" in text
    head = text.split("\n", 1)[0]
    assert head.endswith(words.snap_at(CLOCK, expiry.iso(NOW))) and words.NOW not in head
    assert data == [BACK]


async def test_a_snap_opens_on_the_gateway_install_too(db):
    text, _data = await show(db, key_of(put(db)), br=GATEWAY, role="client")
    assert "<code>192.0.2.1</code>" in text


async def test_another_chat_sees_no_such_list(db):
    key = key_of(put(db))
    text, data = await show(db, key, chat=OTHER)
    assert text == words.SNAP_GONE and data == [Menu(action="main").pack()]


@pytest.mark.parametrize("key", ["", "zzzzzzzzzz"])
async def test_an_unknown_key_sees_no_such_list(db, key):
    text, _data = await show(db, key)
    assert text == words.SNAP_GONE


async def test_without_a_source_the_way_back_is_the_main_of_the_viewer(db):
    key = key_of(put(db, back=""))
    _text, data = await show(db, key, role="invited")
    assert data == [FriendCB(action="refresh").pack()]
    _text, data = await show(db, key, role="admin", br=GATEWAY)
    assert data == [GATEWAY.cb.menu().pack()]


async def test_an_evicted_snap_names_the_per_chat_limit(db):
    first = key_of(put(db))
    for i in range(snaps.PER_CHAT):
        put(db, now=NOW + timedelta(seconds=i + 1))
    text, _data = await show(db, first)
    assert text == words.snap_stale(words.when(CLOCK, expiry.iso(NOW)), "evicted", snaps.PER_CHAT, DAYS)


async def test_an_expired_snap_names_the_days_it_was_kept(db):
    key = key_of(put(db))
    later = Clock(tz=UTC3, now=NOW + timedelta(days=DAYS + 2))
    text, _data = await show(db, key, clock=later)
    assert text == words.snap_stale(words.when(later, expiry.iso(NOW)), "expired", snaps.PER_CHAT, DAYS)
    assert text != words.snap_stale(words.when(later, expiry.iso(NOW)), "evicted", snaps.PER_CHAT, DAYS)


# ── слова — те же, что у выпущенного бота ───────────────────────────────────

def _tag_function_strings(name: str) -> tuple[str, list[str]]:
    done = subprocess.run(["git", "show", "v4.2.0:awgbot/bot/texts/lists.py"], cwd=ROOT, capture_output=True,
                          text=True, timeout=10, check=False)
    if done.returncode != 0:
        pytest.skip("нет исходника тега v4.2.0")
    tree = ast.parse(done.stdout)
    gone = next(n.value.value for n in tree.body if isinstance(n, ast.Assign)
                and getattr(n.targets[0], "id", "") == "SNAP_GONE" and isinstance(n.value, ast.Constant))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    parts = [c.value for j in ast.walk(fn) if isinstance(j, ast.JoinedStr)
             for c in j.values if isinstance(c, ast.Constant) and isinstance(c.value, str)]
    return gone, parts


def test_the_gone_and_stale_words_are_those_of_the_released_bot():
    gone, parts = _tag_function_strings("snap_stale")
    assert words.SNAP_GONE == gone
    texts = [words.snap_stale("01.11 10:00 (UTC+3)", why, 50, 30) for why in ("evicted", "expired")]
    texts.append(words.snap_stale("", "expired", 50, 30))
    for part in parts:
        assert any(part in t for t in texts), part
