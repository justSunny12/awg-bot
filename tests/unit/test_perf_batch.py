"""Пачка оптимизаций: навигация одной транзакцией, кэш доступа, пакетное
удаление, структурное сравнение правил, параллельная рассылка, снимок панели."""
from __future__ import annotations

import asyncio

from awgbot.bot.agent import who
from tests import botagent
from tests.botagent import forget_access
from tests.conftest import FakeMessage


followed_cache = botagent.followed_cache


# ── nav_touch: одна транзакция вместо трёх хопов ─────────────────────────────

def test_nav_touch_sets_active_and_history_and_returns_previous(services):
    db = services.db
    assert db.nav_touch(7, 100) is None
    assert db.get_nav_message_id(7) == 100
    assert db.nav_touch(7, 101) == 100
    assert db.get_nav_message_id(7) == 101
    assert db.nav_touch(7, 101) == 101, "повтор того же id — история не дублируется"
    assert db.pop_nav_history(7) == [100, 101]


def test_nav_touch_history_is_capped(services):
    db = services.db
    for mid in range(1, 40):
        db.nav_touch(9, mid)
    ids = db.pop_nav_history(9)
    assert len(ids) == db._NAV_HISTORY_CAP and ids[-1] == 39


# ── кэш «кто это» в middleware: TTL + сброс любой записью ───────────────────

def test_who_cache_hit_then_dropped_by_db_commit(services, followed_cache):
    cache = followed_cache
    cache.put(42, "client", "obj")
    assert cache.get(42) == ("client", "obj", None)
    services.db.set_state("perf_probe", "1")          # любая транзакция сбрасывает кэш
    assert cache.get(42) is None


def test_who_cache_expires(monkeypatch):
    cache = who.Cache()
    t = [1000.0]
    monkeypatch.setattr(who.time, "monotonic", lambda: t[0])
    cache.put(1, "invited", "c", "d")
    assert cache.get(1) == ("invited", "c", "d")
    t[0] += who.TTL_SECONDS + 1
    assert cache.get(1) is None


async def test_middleware_uses_cache_for_client(services, monkeypatch):
    from tests.botagent import access_of
    forget_access()
    created = services.create_client("Кэш", 3, "month")
    services.activate_client(created.invite_code, 555)
    c = services.db.get_client(created.client_id)
    calls = []
    orig = services.agent.access.whoami
    monkeypatch.setattr(services.agent.access, "whoami", lambda: (calls.append(555), orig())[1])
    looked = []
    orig_get = services.db.get_client
    monkeypatch.setattr(services.db, "get_client", lambda cid: (looked.append(cid), orig_get(cid))[1])
    mw = access_of(services)
    seen = []

    async def handler(event, data):
        seen.append((data["role"], data["client"].id))
    msg = FakeMessage(chat_id=555, user_id=555, text="hi")
    await mw(handler, msg, {"event_from_user": msg.from_user})
    first = list(looked)
    await mw(handler, msg, {"event_from_user": msg.from_user})
    assert seen == [("client", c.id)] * 2
    assert calls == [555], "второй апдейт — из кэша, без обхода агента"
    assert first and looked == first, "второй апдейт — из кэша, без БД"


async def test_middleware_negative_cache_for_strangers(services, monkeypatch):
    """Посторонний: второе сообщение подряд — без единого запроса в БД, а
    /start по-прежнему проходит к активации."""
    from tests.botagent import access_of
    forget_access()
    calls = []
    orig = services.agent.access.whoami
    monkeypatch.setattr(services.agent.access, "whoami", lambda: (calls.append("whoami"), orig())[1])
    mw = access_of(services)
    seen = []

    async def handler(event, data):
        seen.append(data["role"])
    from aiogram.types import Chat, Message, User
    user = User.model_construct(id=9001, is_bot=False, first_name="U")
    for text in ("привет", "ещё", "/start"):
        msg = Message.model_construct(message_id=1, text=text,
                                      chat=Chat.model_construct(id=9001, type="private"))
        await mw(handler, msg, {"event_from_user": user})
    assert seen == ["activation"], "чужой текст — молчание, /start — активация"
    assert calls == ["whoami"], "агент — один раз на TTL"


# ── пакетное удаление с откатом на поштучное ─────────────────────────────────

async def test_delete_many_batches_and_falls_back(fake_bot):
    from awgbot.bot.handlers.common import delete_many
    await delete_many(fake_bot, 1, [10, 11, 12])
    assert ("delete_messages", 1, [10, 11, 12]) in fake_bot.records

    class Bot(type(fake_bot)):
        async def delete_messages(self, chat_id, message_ids, **kw):
            raise RuntimeError("one id is stale")
    b = Bot()
    await delete_many(b, 1, [10, 11])
    assert [r for r in b.records if r[0] == "delete_message"] == [
        ("delete_message", 1, 10), ("delete_message", 1, 11)]


async def test_delete_many_empty_is_noop(fake_bot):
    from awgbot.bot.handlers.common import delete_many
    await delete_many(fake_bot, 1, [])
    assert fake_bot.records == []


# ── рассылка: параллельно, с окном и пейсингом ──────────────────────────────

async def test_broadcast_runs_in_parallel_window(monkeypatch):
    from awgbot.bot import notifier
    inflight = [0]; peak = [0]

    async def fake_send(bot, tg_id, text, photos):
        inflight[0] += 1; peak[0] = max(peak[0], inflight[0])
        await asyncio.sleep(0.01)
        inflight[0] -= 1
        if tg_id == 3:
            raise RuntimeError("blocked")
    monkeypatch.setattr(notifier, "send_announcement", fake_send)
    monkeypatch.setattr(notifier, "_BATCH_PACING_SECONDS", 0)
    ok, failed = await notifier.broadcast(object(), list(range(1, 13)), "t", [])
    assert (ok, failed) == (11, [3])
    assert 1 < peak[0] <= notifier._PARALLEL


async def test_broadcast_pace_is_shared_by_the_whole_window(monkeypatch):
    """Темп — на всю пачку, а не на каждый слот окна: старты отправок не
    ближе интервала друг к другу, сколько бы слотов ни было."""
    from awgbot.bot import notifier
    starts = []

    async def fake_send(bot, tg_id, text, photos):
        starts.append(asyncio.get_running_loop().time())
        await asyncio.sleep(0.03)
    monkeypatch.setattr(notifier, "send_announcement", fake_send)
    monkeypatch.setattr(notifier, "_BATCH_PACING_SECONDS", 0.02)
    t0 = asyncio.get_running_loop().time()
    await notifier.broadcast(object(), list(range(1, 13)), "t", [])
    # k-й по порядку старт — не раньше k интервалов от начала: проснуться
    # раньше своего места задача не может, а поздно проснувшаяся (нагрузка
    # на машине) порядок не ломает — проверяется темп, а не точность сна
    starts = sorted(s - t0 for s in starts)
    assert len(starts) == 12
    assert all(s >= k * 0.02 - 0.002 for k, s in enumerate(starts)), starts


async def test_send_notifications_reads_quiet_hours_once(monkeypatch):
    from awgbot.bot import notifier
    from types import SimpleNamespace as N
    reads = []
    monkeypatch.setattr(notifier, "_silent_now", lambda force: (reads.append(force), False)[1])
    sent = []

    async def fake_send(bot, tg_id, text, markup, silent, critical=False, on_sent=None):
        sent.append(tg_id)
    monkeypatch.setattr(notifier, "_send", fake_send)
    monkeypatch.setattr(notifier, "_BATCH_PACING_SECONDS", 0)
    await notifier.send_notifications(object(), [N(tg_id=i, text="x") for i in range(1, 8)])
    assert sorted(sent) == list(range(1, 8))
    assert reads == [False], "тихие часы посчитаны один раз на батч"


# ── панель: один снимок, одним хопом ─────────────────────────────────────────

def test_admin_panel_snapshot_carries_everything_the_panel_needs(services):
    snap = services.admin_panel_snapshot()
    for key in ("st", "ac", "routing_ok", "mig", "expiring", "unassigned",
                "has_dev", "can_issue", "rt_visible", "rt_on", "rf"):
        assert key in snap
    assert "traffic_rx" in snap["st"]
    # РФ-часть потребления — из того же снимка (только state, без exec)
    assert {"rx", "tx", "error", "show"} <= set(snap["rf"])


def test_client_card_data_none_for_missing(services):
    assert services.client_card_data(999999) is None
    c = services.create_client("Карта", 3, "month")
    d = services.client_card_data(c.client_id)
    assert d["client"].id == c.client_id and d["devices"] == [] and d["online"] is False
    assert d["progress"] is None
