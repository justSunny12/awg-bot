"""Свой канал шлюза к администратору и счётчик ждущих без него (`awgbot/agent/gw/attn.py`), ворота
интерфейса событий и отметка по доставке (`awgbot/bot/events/adapter.py`).

Очередь — настоящая над временной базой и каталогом поставки; идентичность и бот — подставные.

Цена ошибки: интерфейс берёт события, пока администратор не открыл бота шлюза, — каждое уходит в
«не доставить» и пропадает (его нет ни в письме, ни в терминале, ни в счётчике на сервере);
отметка, переживающая смену бота или аккаунтов, держит шлюз «со своим каналом», которого нет;
переход к своему каналу теряет ждущие события или доставляет их дважды.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from awgbot.agent.gw import attn as gw_attn
from awgbot.agent.kernel import state, tables
from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Events
from awgbot.bot import notifier
from awgbot.bot.events import adapter as ad
from awgbot.proto import events as ev
from awgbot.runtime import eventmail

pytestmark = pytest.mark.unit

TOKEN_A = "1111111111:DUMMY-token-a"
TOKEN_B = "2222222222:DUMMY-token-b"
BOT_A, BOT_B = "telegram:1111111111", "telegram:2222222222"
ADMIN_A, ADMIN_B, OTHER = 7001, 7002, 7301
T0 = datetime(2026, 1, 15, 12, 0, tzinfo=STORE_TZ)
TZ = STORE_TZ


def _who(*accounts: int) -> SimpleNamespace:
    bindings = [SimpleNamespace(provider="telegram", subject=str(a)) for a in accounts]
    return SimpleNamespace(id=1, bindings=bindings + [SimpleNamespace(provider="cli", subject="root")])


class Bot:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []

    async def send_message(self, tg_id, text, reply_markup=None, disable_notification=False):
        self.sent.append((int(tg_id), text))
        return SimpleNamespace(message_id=len(self.sent))


class World:
    def __init__(self, path) -> None:
        self.kernel = Kernel(path, busy_timeout_ms=50)
        with self.kernel.tx(immediate=True):
            tables.ensure_services(self.kernel.conn())
            tables.ensure_state(self.kernel.conn())
        self.t = T0
        self.events = Events(self.kernel, clock=Clock(now=lambda: self.t), strict=True)
        self.token = TOKEN_A
        self.who: SimpleNamespace | None = _who(ADMIN_A, ADMIN_B)
        self.pushed = 0
        self.identity = SimpleNamespace(admin=lambda: self.who, get=lambda pid: self.who)
        self.attn = gw_attn.Attn(self.kernel, identity=self.identity, events=self.events,
                                 token=lambda: self.token, push=self._push)
        self.services = SimpleNamespace(agent=SimpleNamespace(events=self.events, identity=self.identity))
        self.bot = Bot()
        self.adapter = ad.Adapter(self.bot, self.services, tz=lambda: TZ, gate=self.attn.own_channel,
                                  on_delivered=self.attn.mark)

    def _push(self) -> None:
        self.pushed += 1

    def raw(self, key: str) -> str | None:
        with self.kernel.tx():
            return state.get(self.kernel.conn(), key)

    def put(self, key: str, value: str) -> None:
        with self.kernel.tx():
            state.put(self.kernel.conn(), key, value)

    def marks(self) -> dict:
        return json.loads(self.raw(gw_attn.KEY) or "{}")

    def refused(self) -> int:
        return self.events.emit(ev.evt_backup_refused, "", {"reason": "DUMMY"})[0]

    def states(self, seqs) -> list[str]:
        con = self.kernel.conn()
        return [str(con.execute("SELECT state FROM ev_outbox WHERE seq = ?", (s,)).fetchone()[0]) for s in seqs]


@pytest.fixture
def w(tmp_path, monkeypatch):
    monkeypatch.setattr(notifier, "_silent_now", lambda force: False)
    monkeypatch.setattr(notifier, "_BATCH_PACING_SECONDS", 0)
    world = World(tmp_path / "gw.db")
    yield world
    world.kernel.close()


async def _all(w, seqs, want: str) -> None:
    for _ in range(300):
        if w.states(seqs) == [want] * len(seqs) and not w.adapter._inflight:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"события в состояниях {w.states(seqs)}, ждали {want}")


# ── отметка ──────────────────────────────────────────────────────────────────

def test_the_own_channel_opens_only_with_a_mark_of_this_bot_for_a_current_account(w):
    assert not w.attn.own_channel()
    assert w.attn.mark(OTHER) and not w.attn.own_channel(), "аккаунт не администратора канал не открыл"
    assert w.attn.mark(ADMIN_B) and w.attn.own_channel()
    assert w.attn.mark(ADMIN_B) is False, "та же отметка второй раз"
    assert w.marks() == {BOT_A: [OTHER, ADMIN_B]}


def test_another_bot_no_bot_and_other_accounts_close_it_without_taking_the_mark_off(w):
    w.attn.mark(ADMIN_A)
    w.token = TOKEN_B
    assert not w.attn.own_channel(), "отметка прежнего бота открыла канал новому"
    w.token = ""
    assert not w.attn.own_channel() and w.attn.mark(ADMIN_A) is False, "без бота отметки нет"
    w.token = TOKEN_A
    assert w.attn.own_channel(), "тот же бот снова — его отметка жива"
    w.who = _who(OTHER)
    assert not w.attn.own_channel(), "привязки администратора сменились — канала нет"
    w.who = None
    assert not w.attn.own_channel()
    w.who = _who(OTHER)
    assert w.attn.mark(OTHER) and w.attn.own_channel()
    assert w.marks() == {BOT_A: [ADMIN_A, OTHER]}


def test_the_mark_keeps_only_the_latest_bots_and_accounts(w):
    for n in range(gw_attn.BOTS_MAX + 2):
        w.token = f"{900 + n}:DUMMY"
        w.attn.mark(ADMIN_A)
    assert list(w.marks()) == [f"telegram:{900 + n}" for n in range(2, gw_attn.BOTS_MAX + 2)]
    for a in range(gw_attn.ACCOUNTS_MAX + 3):
        w.attn.mark(100 + a)
    got = w.marks()[f"telegram:{900 + gw_attn.BOTS_MAX + 1}"]
    assert len(got) == gw_attn.ACCOUNTS_MAX and got[-1] == 100 + gw_attn.ACCOUNTS_MAX + 2


def test_after_a_refused_write_lock_the_mark_commits_as_before(w, tmp_path):
    w.put(gw_attn.FIRST_PANEL_KEY, "1")
    holder = Kernel(tmp_path / "gw.db", busy_timeout_ms=50)
    try:
        with holder.tx(immediate=True):
            holder.conn().execute("SELECT 1")
            with pytest.raises(sqlite3.OperationalError):
                w.attn.mark(ADMIN_A)
            with pytest.raises(sqlite3.OperationalError):
                w.attn.adopt()
        assert w.attn.mark(ADMIN_B), "после отказа замка отметка не записана"
        assert w.attn.adopt() and w.raw(gw_attn.FIRST_PANEL_KEY) == ""
        with holder.tx():
            seen = json.loads(state.get(holder.conn(), gw_attn.KEY) or "{}")
        assert seen == {BOT_A: [ADMIN_B, ADMIN_A]}, "отметка не закоммичена — другое соединение её не видит"
    finally:
        holder.close()


@pytest.mark.parametrize("token, number", [(TOKEN_A, "1111111111"), ("", ""), ("no-colon", ""), ("12a:x", ""),
                                           (" 42:DUMMY ", "42")])
def test_the_bot_number_is_the_head_of_the_token(token, number):
    assert gw_attn.bot_number(token) == number


def test_the_prior_first_panel_mark_moves_to_this_bot_and_the_main_account(w):
    w.put(gw_attn.FIRST_PANEL_KEY, "1")
    assert w.attn.adopt()
    assert w.raw(gw_attn.FIRST_PANEL_KEY) == "" and w.marks() == {BOT_A: [ADMIN_A]} and w.attn.own_channel()
    assert w.attn.adopt() is False, "перенос второй раз"


@pytest.mark.parametrize("case", ["no-bot", "no-account", "no-admin", "no-mark"])
def test_without_a_bot_or_an_account_the_prior_mark_stays(w, case):
    w.put(gw_attn.FIRST_PANEL_KEY, "" if case == "no-mark" else "1")
    w.token = "" if case == "no-bot" else w.token
    w.who = None if case == "no-admin" else (_who() if case == "no-account" else w.who)
    assert w.attn.adopt() is False
    assert w.raw(gw_attn.FIRST_PANEL_KEY) == ("" if case == "no-mark" else "1") and w.marks() == {}


# ── счётчик ──────────────────────────────────────────────────────────────────

def test_the_count_goes_to_the_snapshot_only_without_an_own_channel(w):
    assert w.attn.field() == 0
    w.refused()
    w.refused()
    w.events.emit(ev.evt_gateway_link_down, "loud", {})
    assert w.attn.field() == 3
    w.t = T0 + timedelta(hours=25)
    assert w.attn.field() == 1, "срок вышел — уже не ждёт человека"
    w.attn.mark(ADMIN_A)
    assert w.attn.field() is None, "свой канал — поля нет вовсе, а не ноль"


def test_the_count_is_capped_at_what_the_server_takes(w):
    attn = gw_attn.Attn(w.kernel, identity=w.identity, events=SimpleNamespace(waiting_count=lambda role="admin": 5000),
                        token=lambda: "")
    assert attn.field() == gw_attn.ATTN_MAX == 999


class _Q:
    def __init__(self) -> None:
        self.done = 2

    def recent(self, last=20, area="", before=0):
        return ["recent", last, area, before]

    def pending(self, area=""):
        return ["pending", area]

    def ack(self, seqs):
        return self.done


def test_a_shown_pending_list_sends_the_snapshot_now_only_when_the_count_is_in_it(w):
    q = _Q()
    shown = gw_attn.Shown(q, w.attn)
    assert shown.recent(5, "gateway", 3) == ["recent", 5, "gateway", 3] and shown.pending("x") == ["pending", "x"]
    assert shown.ack([1, 2]) == 2 and w.pushed == 1
    q.done = 0
    assert shown.ack([1]) == 0 and w.pushed == 1, "ничего не подтверждено — число то же"
    q.done = 1
    w.attn.mark(ADMIN_A)
    assert shown.ack([3]) == 1 and w.pushed == 1, "свой канал — поля в снимке нет"


def test_a_failed_snapshot_push_does_not_undo_the_shown_list(w):
    def boom() -> None:
        raise RuntimeError("DUMMY")
    attn = gw_attn.Attn(w.kernel, identity=w.identity, events=w.events, token=lambda: TOKEN_A, push=boom)
    assert gw_attn.Shown(_Q(), attn).ack([1, 2]) == 2


# ── ворота интерфейса ────────────────────────────────────────────────────────

async def test_events_wait_until_the_administrator_is_activated_and_then_come_once(w):
    seqs = [w.refused() for _ in range(3)]
    assert await w.adapter.tick() == 0 and w.bot.sent == []
    assert w.states(seqs) == ["new"] * 3, "не активированный бот взял события"
    w.attn.mark(ADMIN_A)
    assert await w.adapter.tick() == 3
    await _all(w, seqs, "acked")
    assert sorted(a for a, _ in w.bot.sent) == [ADMIN_A] * 3 + [ADMIN_B] * 3
    assert await w.adapter.tick() == 0 and len(w.bot.sent) == 6, "доставленное пришло второй раз"


async def test_after_a_long_wait_the_events_come_as_one_digest(w):
    seqs = [w.refused() for _ in range(12)]
    w.t = T0 + timedelta(minutes=3)
    assert await w.adapter.tick() == 0
    w.attn.mark(ADMIN_A)
    assert await w.adapter.tick() == 1
    await _all(w, seqs, "acked")
    assert sorted(a for a, _ in w.bot.sent) == [ADMIN_A, ADMIN_B], "сводка — одним сообщением на аккаунт"
    assert await w.adapter.tick() == 0


async def test_a_delivery_to_an_account_of_the_administrator_marks_it(w):
    w.attn.mark(ADMIN_A)
    seq = w.refused()
    await w.adapter.tick()
    await _all(w, [seq], "acked")
    assert w.marks() == {BOT_A: [ADMIN_A, ADMIN_B]}


async def test_a_failing_mark_does_not_lose_the_delivery(w, monkeypatch):
    w.attn.mark(ADMIN_A)

    def boom(account: int) -> bool:
        raise RuntimeError("DUMMY")
    monkeypatch.setattr(w.adapter, "_on_delivered", boom)
    seq = w.refused()
    await w.adapter.tick()
    await _all(w, [seq], "acked")


def test_without_an_own_channel_the_queue_mails_at_once_and_arms_the_series_at_the_issue(w):
    """Пока администратор не активирован — как у шлюза без бота; активирован — как со своим каналом."""
    mailed, armed = [], []
    w.events.own_channel_by(w.attn.own_channel, eager=eventmail.NOBOT_EAGER)
    w.events.mail_by(lambda e: mailed.append(e.seq) or True)
    w.events.on_ack("gw.streak_armed", lambda e: armed.append(e.seq))
    first, = w.events.emit(ev.evt_gateway_link_down, "loud", {})
    assert armed == [first] and w.events.escalate() == 1 and mailed == [first]
    w.attn.mark(ADMIN_A)
    assert w.events.ack("telegram", first) and armed == [first, first]
    second, = w.events.emit(ev.evt_gateway_link_down, "loud", {})
    assert armed == [first, first] and w.events.escalate() == 0, "со своим каналом письмо ждёт срока эскалации"
    assert mailed == [first] and w.states([second]) == ["new"]
