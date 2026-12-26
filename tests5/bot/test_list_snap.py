"""Снимки событий (`bot/lists/snapshot.py`, `bot/lists/snap.py`, `bot/lists/source.py`): производитель снимка пишет
его и отдаёт параметр `/start`; экран открывает снимок только из своего чата; вытесненный и протухший называют причину;
путь называет экран-источник, если бот его разбирает сейчас (свои сайты, экран шлюза, пока шлюз есть), панель — роли
смотрящего; строки «`запись` — причина» — таблицей, прочие — абзацем; ссылки строк на экраны бота — дверями; без имени
бота снимка нет вовсе. Хранилище — на временной базе, часы — переданные, агент — подставной список шлюзов.

Цена ошибки: снимок открывается чужим чатом (список адресов уходит не тому человеку); человек не понимает,
почему список пропал; шаг пути ведёт в «кнопка устарела» или к снятому шлюзу; ссылка строки открывает экран
командой в чате вместо двери; запись без имени бота занимает место среди 50 снимков чата, а ссылки на неё нет.
"""
from __future__ import annotations

import html
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from awgbot.bot.callbacks import GoCB, GwSlotCB, RoutingCB
from awgbot.bot.keyboards import bar
from awgbot.bot.keyboards.gateways import terms as gw
from awgbot.bot.lists import snap, snapshot
from awgbot.bot.middleware import ADMIN, CLIENT, INVITED
from awgbot.bot.place import Place
from awgbot.bot.store import expiry, open_store, snaps
from awgbot.proto.errors import RemoteError
from awgbot.render import links
from awgbot.render import lists as words
from awgbot.render.clock import Clock
from awgbot.render.textfmt import rich

UTC3 = timezone(timedelta(hours=3))
NOW = datetime(2026, 11, 5, 14, 5, tzinfo=UTC3)
CLOCK = Clock(tz=UTC3, now=NOW)
CH, OTHER = 7, 8
BACK = RoutingCB(action="sites", ref=5).pack()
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


# ── экран снимка ─────────────────────────────────────────────────────────────

class Slots:
    """Подставной список шлюзов агента: `got` — ответ или отказ; `calls` — сколько раз спросили."""

    def __init__(self, got: Any) -> None:
        self.got, self.calls = got, 0

    def of(self, api: type, module: str, **_: Any) -> "Slots":
        assert module == "slots"
        return self

    async def list(self) -> Any:
        self.calls += 1
        if isinstance(self.got, BaseException):
            raise self.got
        return self.got


GW3 = [SimpleNamespace(id=3, name="gw<1>")]


async def show(db, key: str, chat: int = CH, *, role: str = ADMIN, clock: Clock = CLOCK, link: Any = None,
               own: int | None = None):
    who = SimpleNamespace(profile=own)
    got = await snap.render(key, role=role, place=Place(chat), db=db, clock=clock, link=link, who=who)
    assert got is not None
    return got


def path_of(text: str) -> str:
    return text.split("</p>", 1)[0]


def same(markup, role: str, section: str, gateways: bool) -> bool:
    return markup.inline_keyboard == bar.bar(role, section, gateways=gateways, at_root=False).inline_keyboard


def test_the_snap_is_there_for_every_role_with_a_panel_and_only_for_it():
    assert all(snap.known("snap", role) for role in (ADMIN, CLIENT, INVITED))
    assert not snap.known("snap", "activation") and not snap.known("gwnets", ADMIN)


async def test_a_snap_shows_its_rows_count_moment_and_the_way_to_the_source(db):
    key = key_of(put(db, back=BACK))
    text, markup = await show(db, key, role=CLIENT)
    assert "<code>192.0.2.1</code><br><code>192.0.2.2</code>" in text
    assert words.snap_head("🌐 Addresses", 2, words.when(CLOCK, expiry.iso(NOW))) in text
    assert f'data="{BACK}"' in path_of(text) and f'data="{bar.steps(CLIENT)[0].data}"' in path_of(text)
    assert same(markup, CLIENT, "home", False)


async def test_sites_of_another_profile_mark_profiles_in_the_panel(db):
    key = key_of(put(db, back=BACK))
    _text, mine = await show(db, key, link=Slots(GW3), own=5)
    _text, other = await show(db, key, link=Slots(GW3), own=9)
    assert same(mine, ADMIN, "home", True) and same(other, ADMIN, "profiles", True)


@pytest.mark.parametrize("action, last", [(gw.SETUP, True), (gw.CARD, False)])
async def test_a_gateway_screen_is_named_by_the_gateway_and_marks_gateways(db, action, last):
    back = GwSlotCB(action=action, slot=3).pack()
    key = key_of(put(db, back=back))
    text, markup = await show(db, key, link=Slots(GW3))
    path = path_of(text)
    assert "gw&lt;1&gt;" in path and f'data="{gw.at(gw.CARD, 3).pack()}"' in path and f'data="{back}"' in path
    assert path.count("<tg-button") == (3 if last else 2)
    assert same(markup, ADMIN, "gateways", True)


@pytest.mark.parametrize("back, slots", [
    (GwSlotCB(action=gw.SETUP, slot=4).pack(), GW3),                          # шлюз сняли
    (GwSlotCB(action="remove_ask", slot=3).pack(), GW3),                      # не экран
    ("set:fw:open::", GW3),                                                   # прежний выпуск: никто не разбирает
    ("zz:broken", GW3),
])
async def test_a_source_the_bot_does_not_open_now_gives_no_step(db, back, slots):
    key = key_of(put(db, back=back))
    text, markup = await show(db, key, link=Slots(slots))
    assert path_of(text).count("<tg-button") == 1 and back not in text
    assert same(markup, ADMIN, "home", True)


async def test_a_gateway_source_is_not_offered_to_a_client_and_his_snap_reads_no_gateways(db):
    key = key_of(put(db, back=GwSlotCB(action=gw.SETUP, slot=3).pack()))
    slots = Slots(GW3)
    text, _markup = await show(db, key, role=CLIENT, link=slots)
    assert path_of(text).count("<tg-button") == 1 and slots.calls == 0


async def test_a_silent_agent_leaves_the_snap_with_a_panel_without_gateways(db):
    key = key_of(put(db, back=GwSlotCB(action=gw.SETUP, slot=3).pack()))
    text, markup = await show(db, key, link=Slots(RemoteError("unavailable", {})))
    assert "<code>192.0.2.1</code>" in text and path_of(text).count("<tg-button") == 1
    assert same(markup, ADMIN, "home", False)


async def test_code_and_reason_rows_are_a_table_and_the_tail_is_a_row_of_it(db):
    rows = ["<code>a..ru</code> — why one", "<code>b..ru</code> — why two"]
    key = key_of(put(db, rows=rows, missing=3))
    text, _markup = await show(db, key)
    assert '<td><code>a..ru</code></td><td align="right">why one</td>' in text
    assert f"<tr><td>{words.snap_tail(3, 3, False)}</td></tr>" in text


async def test_other_rows_are_lines_of_a_paragraph_and_a_newline_does_not_break_them(db):
    key = key_of(put(db, rows=["<code>a</code> — why", "plain\nrow", "<code>c</code> — why"]))
    text, _markup = await show(db, key)
    assert "<table" not in text and "plain<br>row" in text


async def test_links_of_rows_to_screens_of_the_bot_become_doors_and_others_stay(db):
    rows = ['profile <a href="https://t.me/alpha_bot?start=cl-6-n">Name &lt;0&gt;</a>',
            '<a href="https://t.me/alpha_bot?start=nosuchword">x</a> <a href="tg://user?id=5">p</a>']
    key = key_of(put(db, rows=rows))
    text, _markup = await show(db, key)
    assert f'data="{GoCB(to="cl-6").pack()}"' in text and "Name &lt;0&gt;</tg-button>" in text
    assert "?start=cl-6" not in text
    assert 'href="https://t.me/alpha_bot?start=nosuchword"' in text and 'href="tg://user?id=5"' in text


@pytest.mark.parametrize("role", [ADMIN, CLIENT, INVITED])
async def test_another_chat_sees_no_such_list_with_the_path_and_the_panel_of_the_viewer(db, role):
    key = key_of(put(db))
    text, markup = await show(db, key, chat=OTHER, role=role)
    assert words.SNAP_GONE in text and rich.STEP in path_of(text) and "192.0.2.1" not in text
    assert same(markup, role, "home", False)


@pytest.mark.parametrize("key", ["", "zzzzzzzzzz"])
async def test_an_unknown_key_sees_no_such_list(db, key):
    text, _markup = await show(db, key)
    assert words.SNAP_GONE in text


async def test_an_evicted_snap_names_the_per_chat_limit(db):
    first = key_of(put(db))
    for i in range(snaps.PER_CHAT):
        put(db, now=NOW + timedelta(seconds=i + 1))
    text, _markup = await show(db, first)
    assert words.snap_stale(words.when(CLOCK, expiry.iso(NOW)), "evicted", snaps.PER_CHAT, DAYS) in text


async def test_an_expired_snap_names_the_days_it_was_kept(db):
    key = key_of(put(db))
    later = Clock(tz=UTC3, now=NOW + timedelta(days=DAYS + 2))
    text, _markup = await show(db, key, clock=later)
    assert words.snap_stale(words.when(later, expiry.iso(NOW)), "expired", snaps.PER_CHAT, DAYS) in text
    assert words.snap_stale(words.when(later, expiry.iso(NOW)), "evicted", snaps.PER_CHAT, DAYS) not in text
