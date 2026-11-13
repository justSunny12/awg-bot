"""Старт агента шлюза и токен бота (runtime/main/gateway.py, run_gateway): отозванный
токен не роняет агента — он живёт без Telegram (канал до сервера AWG,
планировщик) и ждёт новый токен каналом; после перезапуска на токене с
сервера — одно сообщение «🤖 Бот шлюза на новом токене…» и вопросы из того же
документа, которые прежний бот показать не мог.

Цена ошибки: агент, упавший на отозванном токене, — шлюз без канала, и новый
токен довезти нечем: только визит к машине; поллинг на мёртвом токене — цикл
отказов в журнале; сообщение о смене, снятое до доставки, — человек так и не
узнает, что бот снова жив; показанное повторно — шум на каждом старте (в том
числе доставленное поздней попыткой: отметку снимает факт доставки, а не
выпуск).

Сборка роли настоящая до конца run_gateway, вместе с очередью событий и её
интерфейсом Telegram: сообщение о смене — событие очереди, его доставляет
интерфейс (бот в новом токене администратором ещё не открыт — ворота
закрыты, это событие их минует). Подменены: Telegram (двойник aiogram.Bot из
теста имени бота агента, с отправкой), диспетчер (поллинг ждёт исхода
доставки и останавливает сборку), планировщик, клиент канала, выпуск вопросов
документа и всё, что на старте ходит в Telegram или на хост.
"""
from __future__ import annotations

import asyncio
import types

import pytest
from aiogram.exceptions import TelegramNetworkError, TelegramUnauthorizedError
from aiogram.methods import GetMe, SendMessage

from awgbot.agent.gw.cfg import ops as cfg_ops
from awgbot.bot import notifier
from awgbot.bot.events import adapter as adapter_mod
from awgbot.infra.db import Database
from awgbot.proto import events as ev
from awgbot.render.gateway import own as own_words
from awgbot.runtime import main
from tests import eventkit
from tests.unit.test_gateway_agent_bot import _Agent

pytestmark = pytest.mark.unit


class _Stop(Exception):
    """Поллинг запущен — сборка дошла до конца."""


class _Start:
    """Весь старт агента до поллинга. notify_ok — что ответит Telegram на отправку
    интерфейса событий: True — дошло, False — сеть молчит (событие ждёт следующей
    попытки), "refused" — Telegram отказал (диалога нет: событие снято); events — по
    порядку: ("notify", текст) — попытка отправки в чат, ("direct", текст) —
    прямая отправка мимо очереди, "question", "announce", "channel", "polling".
    at_polling — что сделать, когда сборка дошла до поллинга (по умолчанию —
    дождаться исхода доставки)."""

    def __init__(self, monkeypatch, tmp_path):
        self.agent = _Agent(monkeypatch, tmp_path)
        self.tmp = tmp_path
        self.notify_ok: object = True
        self.events: list = []
        self.adapter = None
        self.at_polling = self.settled
        st = self

        async def notify_one(bot, chat_id, text, *a, **k):
            st.events.append(("direct", text))
            return object()

        def announce(cfg, *, again=False):
            # висящие вопросы — событиями: после смены токена (again) — «question», на обычном старте —
            # «announce» (доставленное там не повторяется)
            st.events.append("question" if again else "announce")
            return []

        async def noop(*a, **k):
            return None

        bot_cls = main.Bot

        class _Bot(bot_cls):
            async def send_message(self, chat_id, text, *a, **k):
                st.events.append(("notify", text))       # попытка отправки — дошла она или нет
                if st.notify_ok == "refused":
                    raise RuntimeError("DUMMY: bot was blocked by the user")
                if not st.notify_ok:
                    raise TelegramNetworkError(method=SendMessage(chat_id=chat_id, text=text), message="DUMMY")
                return types.SimpleNamespace(message_id=1, chat=types.SimpleNamespace(id=chat_id))

        class _Adapter(adapter_mod.Adapter):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                st.adapter = self

            async def run(self):
                return None                               # такты ведёт тест: два такта разом не нужны

        class _Dp:
            def resolve_used_update_types(self):
                return []

            async def start_polling(self, *a, **k):
                st.events.append("polling")
                await st.at_polling()
                raise _Stop

        class _Watcher:
            def __init__(self, *a, **k):
                pass

            def start(self):
                pass

            def stop(self):
                pass

        class _Sched:
            def shutdown(self, wait=False):
                pass

        from awgbot.bot.handlers import gateway as gh
        from awgbot.runtime import linkclient, poolprobe, preflight, scheduler
        monkeypatch.setattr(notifier, "set_email_fallback", lambda fn: None)
        monkeypatch.setattr(notifier, "notify_one", notify_one)
        monkeypatch.setattr(notifier, "_silent_now", lambda force: False)
        monkeypatch.setattr(notifier, "_BATCH_PACING_SECONDS", 0)
        monkeypatch.setattr(main, "Bot", _Bot)
        monkeypatch.setattr(adapter_mod, "Adapter", _Adapter)
        monkeypatch.setattr(main, "ConfWatcher", _Watcher)
        monkeypatch.setattr(main, "make_dispatcher", lambda *a, **k: _Dp())
        monkeypatch.setattr(main, "_menu_command", noop)
        monkeypatch.setattr(main, "_announce_reboot", noop)
        monkeypatch.setattr(main, "report_update_result", noop)
        monkeypatch.setattr(preflight, "collect_warnings_gateway", lambda s: [])
        monkeypatch.setattr(poolprobe, "run", noop)
        monkeypatch.setattr(gh, "restore_panel_after_restart", noop)
        monkeypatch.setattr(gh, "send_first_panel", noop)
        monkeypatch.setattr(cfg_ops.Cfg, "announce", announce)
        monkeypatch.setattr(scheduler, "setup_gateway_scheduler", lambda s, b: _Sched())
        monkeypatch.setattr(linkclient, "ensure", lambda s: st.events.append("channel"))
        monkeypatch.setattr(linkclient, "shutdown", noop)

    def note_pending(self) -> None:
        """В БД агента — метка «перезапущен на токене с сервера» (как после
        применения раздела token)."""
        d = Database(str(self.tmp / "gw.db"))
        d.init_schema()
        d.set_state("cfg_token_note", "1")
        d.close()

    def pending_now(self) -> bool:
        """Метка в БД агента — свежим подключением (сборка закрывает своё)."""
        d = Database(str(self.tmp / "gw.db"))
        try:
            return bool(d.get_state("cfg_token_note"))
        finally:
            d.close()

    def waiting(self) -> list:
        """Ждущие события «бот на новом токене» в очереди собранного агента."""
        return eventkit.queued(self.agent.services, ev.evt_gateway_bot_token_switched)

    async def settled(self) -> None:
        """Такт интерфейса событий и исход всего, что он взял (исход приходит из нити уведомителя)."""
        assert self.adapter is not None, "интерфейс событий не собран"
        await self.adapter.tick()
        for _ in range(300):
            if not self.adapter._inflight:
                return
            await asyncio.sleep(0.01)
        raise AssertionError("интерфейс событий не назвал исход доставки")

    async def run_to_polling(self):
        with pytest.raises(_Stop):
            await main.run_gateway()

    @property
    def notes(self) -> list[str]:
        return [e[1] for e in self.events if isinstance(e, tuple) and e[0] == "notify"]

    @property
    def direct(self) -> list[str]:
        return [e[1] for e in self.events if isinstance(e, tuple) and e[0] == "direct"]


@pytest.fixture()
def start(monkeypatch, tmp_path):
    s = _Start(monkeypatch, tmp_path)
    return s


async def test_a_revoked_token_keeps_the_channel_and_skips_polling(start):
    """getMe ответил 401: канал до сервера поднят (новый токен приедет им),
    поллинга нет — агент ждёт; о смене токена не говорит даже при метке —
    говорить нечем."""
    start.agent.me = TelegramUnauthorizedError(method=GetMe(), message="Unauthorized")
    start.note_pending()
    task = asyncio.ensure_future(main.run_gateway())
    for _ in range(200):                               # до подъёма канала, не дольше 10 с: под нагрузкой старт небыстр
        done, _ = await asyncio.wait({task}, timeout=0.05)
        if done or "channel" in start.events:
            break
    done, _ = await asyncio.wait({task}, timeout=0.3)  # поллинг, начнись он, начался бы сразу за каналом
    try:
        assert not done, f"агент с отозванным токеном завершился: {task.exception() if done else ''}"
        assert "channel" in start.events, "канал до сервера не поднят — новый токен довезти нечем"
        assert "polling" not in start.events, "поллинг на отозванном токене"
        assert own_words.TOKEN_SWITCHED not in start.notes
        assert start.pending_now(), "метка снята, хотя сказать было нечем"
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_a_live_token_polls(start):
    await start.run_to_polling()
    assert start.events[-2:] == ["channel", "polling"], start.events


async def test_after_the_switch_the_new_bot_says_so_once_and_asks(start):
    """Первый старт на токене с сервера: одно сообщение GW_TOKEN_SWITCHED,
    метка снята, диалог в новом боте отмечен, затем вопросы документа;
    следующий старт молчит."""
    start.note_pending()
    seen: dict = {}

    async def delivered():
        await start.settled()
        seen["own"] = start.agent.services.agent.attn.own_channel()
    start.at_polling = delivered
    await start.run_to_polling()
    assert start.notes.count(own_words.TOKEN_SWITCHED) == 1, start.events
    assert not start.direct, f"сообщение мимо очереди: {start.direct}"
    i = start.events.index(("notify", own_words.TOKEN_SWITCHED))
    assert "question" in start.events[i + 1:], "вопросы документа не показаны новым ботом"
    assert seen["own"], "доставка в новом боте не отметила диалог с администратором"
    assert not start.pending_now()
    start.events.clear()
    start.agent.getme_calls = 0
    start.at_polling = start.settled
    await start.run_to_polling()
    assert own_words.TOKEN_SWITCHED not in start.notes, "сообщение о смене повторилось на следующем старте"


async def test_an_undelivered_switch_note_stays_for_the_next_start(start):
    """Сообщение не дошло (Telegram ещё недоступен) — метка остаётся,
    вопросы не показываются: скажем при следующем старте — одним сообщением,
    а не по одному за каждый старт без связи."""
    start.note_pending()
    start.notify_ok = False
    await start.run_to_polling()
    assert start.notes.count(own_words.TOKEN_SWITCHED) == 1
    assert "question" not in start.events
    assert start.pending_now(), "недоставленное сообщение сняло метку"
    start.events.clear()
    start.agent.getme_calls = 0
    start.notify_ok = True
    await start.run_to_polling()
    assert start.notes.count(own_words.TOKEN_SWITCHED) == 1, start.events
    assert "question" in start.events and not start.pending_now()


async def test_a_refused_switch_note_waits_for_the_next_start(start):
    """Telegram отказал (администратор новый бот ещё не открывал) — событие
    снято, метка остаётся, вопросов нет; следующий старт говорит снова."""
    start.note_pending()
    start.notify_ok = "refused"
    await start.run_to_polling()
    assert start.notes.count(own_words.TOKEN_SWITCHED) == 1 and "question" not in start.events
    assert start.pending_now(), "отвергнутое сообщение сняло метку"
    start.events.clear()
    start.agent.getme_calls = 0
    start.notify_ok = True
    await start.run_to_polling()
    assert start.notes.count(own_words.TOKEN_SWITCHED) == 1 and "question" in start.events
    assert not start.pending_now()


async def test_no_switch_note_without_the_mark(start):
    await start.run_to_polling()
    assert own_words.TOKEN_SWITCHED not in start.notes and "question" not in start.events


async def test_a_switch_note_delivered_by_a_later_attempt_clears_the_mark(start):
    """Первая попытка не дошла, сообщение дошло следующей — отметка снята и
    вопросы показаны по факту доставки; следующий старт молчит (отметку
    снимает доставка, а не выпуск и не возврат отправки)."""
    start.note_pending()
    start.notify_ok = False
    seen: dict = {}

    async def later():
        await start.settled()
        seen["first"] = (start.notes.count(own_words.TOKEN_SWITCHED), "question" in start.events,
                         start.pending_now())
        start.notify_ok = True
        await start.settled()                            # следующая попытка дошла
    start.at_polling = later
    await start.run_to_polling()
    assert seen["first"] == (1, False, True), "до доставки метку снимать нельзя"
    assert start.notes.count(own_words.TOKEN_SWITCHED) == 2
    assert not start.pending_now(), "доставленное поздней попыткой не сняло метку"
    assert start.events[-1] == "question", "вопросы документа не показаны после доставки"
    start.events.clear()
    start.agent.getme_calls = 0
    start.at_polling = start.settled
    await start.run_to_polling()
    assert own_words.TOKEN_SWITCHED not in start.notes, "сообщение о смене повторилось на следующем старте"
