"""E2E: добор веток роутера пользователя — выдача qr/file из меню, приостановка
(отмена), передача другу, добавление устройства другу, активация по команде
/code.

Тексты и кнопки этих экранов (и выдача QR/файла с главной при одном
устройстве) — в эталоне tests/screens/client.txt; здесь — БД и память
диалога.
"""
import re
import types

import pytest

from awgbot.bot.handlers import client as ch
from awgbot.bot.callbacks import DeviceCB, PauseCB
from tests.botagent import Thin
from tests.conftest import FakeCallback, FakeMessage, FakeState

pytestmark = pytest.mark.e2e


def _cb(bot, uid):
    nav = FakeMessage(chat_id=uid, user_id=uid, bot=bot)
    return FakeCallback(message=nav, user_id=uid, bot=bot), nav


def _fresh(services, client):
    return services.db.get_client(client.id)


async def test_device_transfer_ask_changes_nothing(services, fake_bot, make_active_client):
    """Вопрос «Передать другу?» только спрашивает: код друга появляется лишь
    после «👤 Передать»."""
    client = make_active_client(tg_id=5102)
    dc = services.add_device(client.id, "d")
    cl = _fresh(services, client)
    cb, nav = _cb(fake_bot, 5102)
    await Thin(services, 5102, cl)(ch.device_transfer_ask, cb, DeviceCB(action="transfer", device_id=dc.device_id))
    assert services.db.get_device(dc.device_id).friend_status is None, "вопрос ничего не передаёт"


async def test_device_add_friend_creates_device_only_after_limit(
        services, fake_bot, make_active_client):
    """Другу: «👤 Это для друга» ставит флаг в диалоге; после имени устройства
    ещё нет — оно появляется только с выбранным пресетом лимита, сразу с
    ожиданием друга. Созданное до выбора лимита ушло бы без ограничения."""
    from awgbot.bot.callbacks import PresetCB
    G = 1024 ** 3
    client = make_active_client(tg_id=5103, device_limit=3, traffic_limit=100 * G)
    cl = _fresh(services, client)
    st = FakeState()
    cb, nav = _cb(fake_bot, 5103)
    thin = Thin(services, 5103, cl)
    await thin(ch.device_add_start, cb, DeviceCB(action="add"), state=st)
    await thin(ch.device_add_for_whom, cb, DeviceCB(action="add_friend"), state=st)
    assert (await st.get_data()).get("for_friend") is True

    typed = FakeMessage(text="Планшет", chat_id=5103, user_id=5103, bot=fake_bot)
    await thin(ch.device_add_name, typed, state=st)
    assert services.db.list_devices(client.id) == [], "устройство создано до выбора лимита"

    cb2, nav2 = _cb(fake_bot, 5103)
    await thin(ch.device_add_limit_preset, cb2, PresetCB(kind="devlimit", ref=0, val=50), state=st)
    dev = services.db.list_devices(client.id)[0]
    assert dev.name == "Планшет" and dev.traffic_limit == 50 * G and dev.friend_status == "pending"
    # код из базы не прочитать (там хэш) — его несёт приглашение в чате
    codes = [m.group(1) for rec in fake_bot.records if rec[0] == "answer"
             and (m := re.search(r"/code ([A-Za-z0-9]+)</code>", str(rec[2] or "")))]
    assert codes, "приглашению нечего нести — кода друга нет"
    assert services.db.get_device_by_friend_code(codes[-1]).id == dev.id, "код приглашения не ведёт к устройству"


async def test_a_repeated_limit_preset_creates_one_device(services, fake_bot, make_active_client, monkeypatch):
    """Двойное нажатие пресета лимита другу (aiogram ведёт колбэки параллельно):
    устройство одно, повтор — всплывашка «кнопка устарела». Без одноразового
    маркера оба колбэка проходили фильтр состояния и создавали два устройства."""
    import asyncio
    import time
    from awgbot.bot import ui
    from awgbot.bot.callbacks import PresetCB
    from awgbot.bot.states import AddDevice
    client = make_active_client(tg_id=5107, device_limit=3)
    cl = _fresh(services, client)
    st = FakeState()
    await st.set_state(AddDevice.traffic)
    await st.update_data(for_friend=True, dev_name="Планшет", ctx_kind="main")
    slow = services.agent.traffic.month

    def month(profile):
        time.sleep(0.05)                                   # второе нажатие успевает в это окно
        return slow(profile)
    monkeypatch.setattr(services.agent.traffic, "month", month)
    cbs = [_cb(fake_bot, 5107)[0] for _ in range(2)]
    thin = Thin(services, 5107, cl)
    await asyncio.gather(*(thin(ch.device_add_limit_preset, cb, PresetCB(kind="devlimit", ref=0, val=50), state=st)
                           for cb in cbs))
    assert len(services.db.list_devices(client.id)) == 1, "повтор пресета создал второе устройство"
    toasts = [a[0] for cb in cbs for a in cb.answers if a[0]]
    assert toasts == [ui.Toast.stale], toasts


async def test_a_preset_over_the_profile_limit_can_be_chosen_again(services, fake_bot, make_active_client):
    """Пресет выше лимита профиля — отказ всплывашкой, маркер снят: следующий
    пресет создаёт устройство, а не отвечает «кнопка устарела»."""
    from awgbot.bot.callbacks import PresetCB
    from awgbot.bot.states import AddDevice
    client = make_active_client(tg_id=5108, device_limit=3, traffic_limit=20 * 1024 ** 3)
    cl = _fresh(services, client)
    st = FakeState()
    await st.set_state(AddDevice.traffic)
    await st.update_data(for_friend=True, dev_name="Планшет", ctx_kind="main")
    cb, _ = _cb(fake_bot, 5108)
    thin = Thin(services, 5108, cl)
    await thin(ch.device_add_limit_preset, cb, PresetCB(kind="devlimit", ref=0, val=50), state=st)
    assert services.db.list_devices(client.id) == [] and cb.answers[-1][1] is True
    cb2, _ = _cb(fake_bot, 5108)
    await thin(ch.device_add_limit_preset, cb2, PresetCB(kind="devlimit", ref=0, val=10), state=st)
    assert len(services.db.list_devices(client.id)) == 1


async def test_device_add_friend_other_limit_refuses_above_profile(services, fake_bot, make_active_client):
    """«✏️ Другое» больше лимита профиля не примет: устройства нет."""
    from awgbot.bot.callbacks import PresetCB
    client = make_active_client(tg_id=5106, device_limit=3, traffic_limit=100 * 1024 ** 3)
    cl = _fresh(services, client)
    st = FakeState()
    await st.set_state(__import__("awgbot.bot.states", fromlist=["AddDevice"]).AddDevice.traffic)
    await st.update_data(for_friend=True, dev_name="Планшет", ctx_kind="main")
    cb, nav = _cb(fake_bot, 5106)
    thin = Thin(services, 5106, cl)
    await thin(ch.device_add_limit_preset, cb, PresetCB(kind="devlimit", ref=0, val=-1), state=st)
    typed = FakeMessage(text="101", chat_id=5106, user_id=5106, bot=fake_bot)
    await thin(ch.device_add_traffic, typed, state=st)
    assert services.db.list_devices(client.id) == []


async def test_pause_cancel_does_not_pause(services, fake_bot, make_active_client):
    """«⬅️ Отмена» в выборе паузы подписку не приостанавливает."""
    client = make_active_client(tg_id=5104, period_kind="year")
    cl = _fresh(services, client)
    cb, nav = _cb(fake_bot, 5104)
    await Thin(services, 5104, cl)(ch.pause_cancel, cb, PauseCB(action="cancel", ref=client.id), state=FakeState())
    assert not _fresh(services, client).is_paused


async def test_code_activation_binds_friend_device(services, fake_bot, make_active_client):
    """/code с кодом друга закрепляет устройство за пришедшим."""
    owner = make_active_client(tg_id=5105)
    dc = services.add_device(owner.id, "d")
    code = services.make_device_friendly(dc.device_id)
    st = FakeState()
    m = FakeMessage(text=f"/code {code}", chat_id=95105, user_id=95105, bot=fake_bot)
    cmd = types.SimpleNamespace(args=code)
    await Thin(services, 95105, role="activation")(ch.code_activation, m, cmd, services, state=st)
    assert services.db.get_device(dc.device_id).friend_tg_id == 95105
