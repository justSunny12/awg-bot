"""Бот шлюза на новом токене говорит о себе событием очереди: выпуск на старте входа с ботом
(`runtime/main/gateway.py`, `_say_token_switched`), доставка при закрытых воротах интерфейса
(`bot/events/adapter.py`, `ungated`), отметка диалога колбэком доставки и действие после доставки
`gw.token_note_shown` (`agent/acks.py`, таблица шлюза).

Очередь — настоящая над временной базой и каталогом поставки; идентичность, бот и документ —
подставные.

Цена ошибки: событие ждёт за воротами, которые откроет только его же доставка, — человек не узнает,
что бот снова жив, и вопросы документа не откроются до /start; ворота пропускают и прочие события —
они уходят в «не доставить» и пропадают; метка «сказать» снята до доставки — сообщение не придёт
никогда; второе ждущее событие на каждом старте без связи — столько же сообщений разом, когда она
вернётся.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import SendMessage

from awgbot.agent import acks
from awgbot.agent.gw import attn as gw_attn
from awgbot.agent.kernel import tables
from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Events
from awgbot.bot import notifier
from awgbot.bot.events import adapter as ad
from awgbot.proto import events as ev
from awgbot.runtime.main import gateway as gw_main

pytestmark = pytest.mark.unit

TOKEN = "3333333333:DUMMY-token"
ADMIN = 7001
T0 = datetime(2026, 1, 15, 12, 0, tzinfo=STORE_TZ)
KIND = ev.evt_gateway_bot_token_switched


class Bot:
    """Бот: `mode` — что ответит Telegram: ok, refused (диалога нет), network (сеть молчит)."""

    def __init__(self) -> None:
        self.mode = "ok"
        self.sent: list[int] = []

    async def send_message(self, tg_id, text, reply_markup=None, disable_notification=False):
        if self.mode == "refused":
            raise RuntimeError("DUMMY: bot was blocked by the user")
        if self.mode == "network":
            raise TelegramNetworkError(method=SendMessage(chat_id=tg_id, text=text), message="DUMMY")
        self.sent.append(int(tg_id))
        return SimpleNamespace(message_id=len(self.sent))


class Cfg:
    """Документ шлюза: метка «сказать на новом боте» и выпуск висящих вопросов — по порядку вызовов."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.note = True

    def token_note_clear(self) -> None:
        self.note = False
        self.calls.append("clear")

    def announce(self, *, again: bool) -> list[str]:
        self.calls.append(f"announce:{again}")
        return []


class World:
    def __init__(self, path) -> None:
        self.kernel = Kernel(path, busy_timeout_ms=50)
        with self.kernel.tx(immediate=True):
            tables.ensure_services(self.kernel.conn())
            tables.ensure_state(self.kernel.conn())
        self.events = Events(self.kernel, clock=Clock(now=lambda: T0), strict=True)
        who = SimpleNamespace(id=1, bindings=[SimpleNamespace(provider="telegram", subject=str(ADMIN))])
        self.identity = SimpleNamespace(admin=lambda: who, get=lambda pid: who)
        self.attn = gw_attn.Attn(self.kernel, identity=self.identity, events=self.events, token=lambda: TOKEN)
        self.cfg = Cfg()
        acks.wire(self.events, acks.gateway(SimpleNamespace(mon=None, cfg=self.cfg)))
        self.services = SimpleNamespace(agent=SimpleNamespace(events=self.events, identity=self.identity))
        self.bot = Bot()
        self.adapter = ad.Adapter(self.bot, self.services, tz=lambda: STORE_TZ, gate=self.attn.own_channel,
                                  ungated=(KIND,), on_delivered=self.attn.mark)

    def state(self, seq: int) -> str:
        row = self.kernel.conn().execute("SELECT state FROM ev_outbox WHERE seq = ?", (seq,)).fetchone()
        return str(row[0])

    def other(self) -> int:
        return self.events.emit(ev.evt_backup_refused, "", {"reason": "DUMMY"})[0]

    async def settled(self) -> None:
        """Интерфейс назвал исход всего, что взял (исход приходит из нити уведомителя)."""
        for _ in range(300):
            if not self.adapter._inflight:
                return
            await asyncio.sleep(0.01)
        raise AssertionError("интерфейс не назвал исход доставки")


@pytest.fixture
def w(tmp_path, monkeypatch):
    monkeypatch.setattr(notifier, "_silent_now", lambda force: False)
    monkeypatch.setattr(notifier, "_BATCH_PACING_SECONDS", 0)
    world = World(tmp_path / "gw.db")
    yield world
    world.kernel.close()


# ── выпуск на старте ─────────────────────────────────────────────────────────

def test_the_start_issues_the_event_once_while_it_waits(w):
    gw_main._say_token_switched(w.events)
    gw_main._say_token_switched(w.events)                 # следующий старт без связи с Telegram
    waiting = [e for e in w.events.pending() if e.kind == KIND]
    assert len(waiting) == 1, "второе ждущее событие — второе сообщение, когда связь вернётся"
    assert (waiting[0].role, waiting[0].pid, waiting[0].variant, waiting[0].fields) == ("admin", 0, "", {})


def test_after_a_refusal_the_next_start_issues_it_again(w):
    gw_main._say_token_switched(w.events)
    [seq] = [e.seq for e in w.events.pending() if e.kind == KIND]
    assert w.events.ack("telegram", seq, "failed_other")
    gw_main._say_token_switched(w.events)
    assert [e.kind for e in w.events.pending()] == [KIND]


# ── ворота интерфейса ────────────────────────────────────────────────────────

async def test_behind_closed_gates_only_this_event_is_taken_and_its_delivery_opens_them(w):
    before = w.other()
    [seq] = w.events.emit(KIND)
    after = w.other()
    assert not w.attn.own_channel()
    assert await w.adapter.tick() == 1
    await w.settled()
    assert w.bot.sent == [ADMIN] and w.state(seq) == "acked"
    assert (w.state(before), w.state(after)) == ("new", "new"), "за закрытыми воротами взято чужое событие"
    assert w.attn.own_channel(), "доставка в новом боте не отметила диалог"
    assert await w.adapter.tick() == 2, "ворота открыты — остальные ждущие идут своим чередом"
    await w.settled()
    assert (w.state(before), w.state(after)) == ("acked", "acked")


async def test_without_the_list_closed_gates_take_nothing(w):
    adapter = ad.Adapter(w.bot, w.services, tz=lambda: STORE_TZ, gate=w.attn.own_channel,
                         on_delivered=w.attn.mark)
    [seq] = w.events.emit(KIND)
    assert await adapter.tick() == 0 and w.bot.sent == [] and w.state(seq) == "new"


async def test_a_refused_delivery_drops_the_event_and_marks_nothing(w):
    w.bot.mode = "refused"
    [seq] = w.events.emit(KIND)
    assert await w.adapter.tick() == 1
    await w.settled()
    assert w.state(seq) == "failed" and not w.attn.own_channel()
    assert w.cfg.calls == [] and w.cfg.note, "метка снята без доставки — сообщение не придёт никогда"


async def test_a_silent_network_keeps_the_event_waiting_and_a_later_delivery_says_it_once(w):
    w.bot.mode = "network"
    [seq] = w.events.emit(KIND)
    await w.adapter.tick()
    await w.settled()
    assert w.state(seq) == "new" and w.cfg.calls == [] and not w.attn.own_channel()
    w.bot.mode = "ok"
    assert await w.adapter.tick() == 1
    await w.settled()
    assert w.state(seq) == "acked" and w.bot.sent == [ADMIN]
    assert w.cfg.calls == ["clear", "announce:True"]
    assert await w.adapter.tick() == 0 and w.bot.sent == [ADMIN], "доставленное пришло второй раз"


# ── действие после доставки ──────────────────────────────────────────────────

def test_the_action_is_wired_only_with_the_document_module():
    assert "gw.token_note_shown" in acks.gateway(SimpleNamespace(mon=None, cfg=Cfg()))
    assert "gw.token_note_shown" not in acks.gateway(SimpleNamespace(mon=None, cfg=None))


def test_the_delivery_clears_the_mark_then_asks_again_for_this_bot(w):
    [seq] = w.events.emit(KIND)
    assert w.events.ack("telegram", seq)
    assert w.cfg.calls == ["clear", "announce:True"] and not w.cfg.note


@pytest.mark.parametrize("outcome", ["failed_network", "failed_other"])
def test_no_delivery_no_action(w, outcome):
    [seq] = w.events.emit(KIND)
    w.events.ack("telegram", seq, outcome)
    assert w.cfg.calls == [] and w.cfg.note


def test_a_terminal_acknowledgement_does_not_mark_a_dialog_in_the_bot(w):
    """Показ в терминале — тоже «сказано» (метка прочь, вопросы — снова), но диалога в боте он не доказывает."""
    [seq] = w.events.emit(KIND)
    assert w.events.ack("cli", seq)
    assert w.cfg.calls == ["clear", "announce:True"] and not w.attn.own_channel()
