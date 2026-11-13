"""События живого меню у интерфейса Telegram (`bot/events/live.py`) и выпуск висящих вопросов на
старте входов шлюза.

Живое меню — не слова шаблона: исход показа (открыто, показывать нечего, отказ сети или Telegram)
называется очереди так же, как у обычного события, а «показывать нечего» снимает нить, а не
выдаётся за доставку. Сводка после простоя живого меню не откроет — событие из неё вынимается.

Старт шлюза с ботом выпускает о висящих вопросах только то, о чём очередь ещё не говорила (меню
показанного вопроса заново не открывается), после смены токена — когда новый бот сказал о себе и
диалог с администратором в нём доказан; шлюз без бота — о каждом вопросе без ждущего события.

Цена ошибки: событие вопроса, ушедшее в сводку, — меню не откроется, а вопрос «доставлен»; отказ
сети, принятый за «не доставить», — вопрос пропал из очереди; меню вопросов после смены токена,
ждущее /start, — новый бот молчит о вопросах, которые прежний показать уже не мог.
"""
from __future__ import annotations

import asyncio

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError, TelegramRetryAfter
from aiogram.methods import SendMessage

from awgbot.bot.events import live
from awgbot.proto import events as ev
from awgbot.proto import events_load
from awgbot.proto.eventq import DELIVERED, FAILED_NETWORK, FAILED_OTHER, Digest, Event, To

pytestmark = pytest.mark.unit

KIND = ev.evt_gateway_question_pending
OTHER = ev.evt_gateway_link_keys_switched
_M = SendMessage(chat_id=1, text="x")


def _ev(seq: int, kind: str = KIND, mailed: str = "") -> Event:
    return Event(seq=seq, eid=seq, at="2026-11-13T10:00:00+00:00", kind=kind, variant="", role="admin", pid=0,
                 urgency="normal", fields={"section": "mail"} if kind == KIND else {}, mailed=mailed)


def _group(kind: str) -> str:
    return events_load.catalog()[kind].resolved("").digest


# ── исход показа ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("result, outcome", [
    (True, DELIVERED),
    (False, live.NOTHING),
    (TelegramNetworkError(method=_M, message="DUMMY"), FAILED_NETWORK),
    (TelegramRetryAfter(method=_M, message="DUMMY", retry_after=40), FAILED_NETWORK),
    (asyncio.TimeoutError(), FAILED_NETWORK),
    (TelegramBadRequest(method=_M, message="DUMMY"), FAILED_OTHER),
    (RuntimeError("DUMMY"), FAILED_OTHER),
])
async def test_the_outcome_of_a_live_menu(result, outcome):
    async def shown(e: Event) -> bool:
        if isinstance(result, BaseException):
            raise result
        return bool(result)
    assert await live.show(shown, _ev(1)) == outcome


# ── сводка ───────────────────────────────────────────────────────────────────

def _groups(rows: list[Event]) -> dict[str, int]:
    out: dict[str, int] = {}
    for e in rows:
        out[_group(e.kind)] = out.get(_group(e.kind), 0) + 1
    return out


def test_a_live_event_leaves_the_digest_and_goes_alone():
    rows = [_ev(1, OTHER), _ev(2, KIND, mailed="2026-11-13T10:01:00+00:00"), _ev(3, OTHER)]
    d = Digest(To("admin"), _groups(rows), (1, 2, 3), mailed=1)
    out, taken = live.unfold([d], rows, {KIND: None})          # type: ignore[dict-item]
    assert [e.seq for e in taken] == [2]
    assert out == [Digest(To("admin"), _groups([rows[0], rows[2]]), (1, 3), 0)]


def test_a_digest_of_live_events_only_is_not_sent():
    rows = [_ev(4), _ev(5)]
    out, taken = live.unfold([Digest(To("admin"), {_group(KIND): 2}, (4, 5))], rows, {KIND: None})  # type: ignore[dict-item]
    assert out == [] and [e.seq for e in taken] == [4, 5]


def test_a_digest_without_live_events_stays_as_is():
    d = Digest(To("admin"), {_group(OTHER): 2}, (1, 3))
    assert live.unfold([d], [_ev(1, OTHER), _ev(3, OTHER)], {KIND: None}) == ([d], [])  # type: ignore[dict-item]


# ── старт входов шлюза ───────────────────────────────────────────────────────

@pytest.fixture()
def start(monkeypatch, tmp_path):
    from awgbot.agent.gw import attn
    from tests.unit.test_gateway_token_start import _Start
    s = _Start(monkeypatch, tmp_path)
    real = attn.Attn.mark

    def mark(self, account):
        s.events.append(("mark", int(account)))
        return real(self, account)
    monkeypatch.setattr(attn.Attn, "mark", mark)
    return s


async def test_a_regular_start_announces_what_the_queue_has_not_told(start):
    await start.run_to_polling()
    assert "announce" in start.events and "question" not in start.events, start.events
    assert not [e for e in start.events if isinstance(e, tuple) and e[0] == "mark"]


async def test_after_the_token_switch_the_dialog_is_marked_before_the_questions(start):
    from awgbot.common import config
    start.note_pending()
    await start.run_to_polling()
    i = start.events.index(("mark", int(config.ADMIN_ID)))
    assert start.events[i + 1] == "question", start.events
    assert "announce" not in start.events, "обычный выпуск на старте с невысказанной сменой токена"


async def test_an_undelivered_switch_note_announces_nothing(start):
    start.note_pending()
    start.notify_ok = False
    await start.run_to_polling()
    assert "announce" not in start.events and "question" not in start.events, start.events


async def test_a_botless_start_announces_every_question_without_a_waiting_event(monkeypatch, tmp_path):
    from awgbot.domain.gateway import GatewayServices
    from tests.unit.test_gw_nobot_entry import _Run
    seen: list[bool] = []
    monkeypatch.setattr(GatewayServices, "cfg_announce_questions", lambda self, again=False: seen.append(again) or [])
    async with _Run(monkeypatch, tmp_path):
        pass
    assert seen == [True]


# ── такт интерфейса: событие из сводки — живым меню ──────────────────────────

class _Queue:
    """Очередь глазами интерфейса: одна сводка из обычного события и вопроса."""

    def __init__(self, rows: list[Event]):
        self.rows = rows
        self.acks: list[tuple[int, str]] = []

    def pull(self, channel, since=0, limit=50, **kw):
        from awgbot.proto.eventq import Batch
        return Batch((), (Digest(To("admin"), _groups(self.rows), tuple(e.seq for e in self.rows)),))

    def pending(self, roles=None):
        return list(self.rows)

    def ack(self, channel, seq, outcome=DELIVERED):
        self.acks.append((seq, outcome))
        return True


async def test_the_adapter_opens_a_live_menu_out_of_a_digest(monkeypatch):
    import types
    from datetime import timezone

    from awgbot.bot import notifier
    from awgbot.bot.events.adapter import Adapter
    from tests.conftest import FakeBot
    monkeypatch.setattr(notifier, "_BATCH_PACING_SECONDS", 0)
    q = _Queue([_ev(1, OTHER), _ev(2, KIND), _ev(3, OTHER)])
    services = types.SimpleNamespace(agent=types.SimpleNamespace(
        events=q, identity=types.SimpleNamespace(admin=lambda: None)))
    shown: list[int] = []

    async def question(e: Event) -> bool:
        shown.append(e.seq)
        return True
    bot = FakeBot()
    adapter = Adapter(bot, services, tz=lambda: timezone.utc, live={KIND: question})
    await adapter.tick()
    for _ in range(500):
        if not adapter._inflight:
            break
        await asyncio.sleep(0.01)
    assert shown == [2]
    assert sorted(q.acks) == [(1, DELIVERED), (2, DELIVERED), (3, DELIVERED)]
    assert len([r for r in bot.records if r[0] == "send_message"]) == 1, "сводка не ушла одним сообщением"
