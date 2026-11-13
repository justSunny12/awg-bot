"""E2E: полный роутер пользователя (handlers/client/) — меню, устройства, выдача
конфигов, добавление/удаление, карточка устройства без ключа, самоблок,
пауза подписки, отсрочка.

Экраны этих веток — в эталоне tests/screens/client.txt (в том числе чужое
существующее устройство, старые кнопки у пира без ключа, тихая пауза
администратора, РФ-байты, отказы ввода дней паузы и чужой отсрочки); здесь —
БД, память диалога и чистка чата.
"""
import pytest

from awgbot.bot.handlers import client as ch
from awgbot.bot.callbacks import BlockCB, DelDeviceCB, DeviceCB, GraceCB, PauseCB, PresetCB
from awgbot.agent.blocks import ClientBlock, DeviceBlock
from tests.botagent import Thin
from tests.conftest import FakeCallback, FakeMessage, FakeState

pytestmark = pytest.mark.e2e
G = 1024 ** 3


def _cb(bot, uid):
    nav = FakeMessage(chat_id=uid, user_id=uid, bot=bot)
    return FakeCallback(message=nav, user_id=uid, bot=bot), nav


def _fresh(services, client):
    return services.db.get_client(client.id)


async def test_gen_from_card_removes_the_menu_under_the_link(
        services, fake_bot, make_active_client):
    """Меню под кнопкой выдачи убрано — живым становится сообщение со ссылкой
    (текст и кнопка — в эталоне)."""
    client = make_active_client(tg_id=5004)
    dc = services.add_device(client.id, "iPhone")
    cl = _fresh(services, client)
    cb, nav = _cb(fake_bot, 5004)
    await Thin(services, 5004, cl)(ch.device_gen, cb, DeviceCB(action="gen_link", device_id=dc.device_id))
    assert nav.deleted, "меню не должно висеть над ссылкой"


async def test_edit_device_traffic_flow(services, fake_bot, make_active_client):
    """Лимит устройства: «✏️ Другое» помнит устройство в диалоге, мусор не
    применяется, число записывается и диалог закрывается. Экраны — в эталоне."""
    client = make_active_client(tg_id=5006)                 # профиль без лимита
    dc = services.add_device(client.id, "d")
    cl = _fresh(services, client)
    st = FakeState()
    thin = Thin(services, 5006, cl)
    cb, nav = _cb(fake_bot, 5006)
    await thin(ch.client_edit_device_traffic, cb, DeviceCB(action="edit_traffic", device_id=dc.device_id), state=st)
    cb, nav = _cb(fake_bot, 5006)
    await thin(ch.device_limit_preset, cb, PresetCB(kind="devlimit", ref=dc.device_id, val=-1), state=st)
    assert (await st.get_data())["dev_ref"] == dc.device_id
    m_bad = FakeMessage(text="abc", chat_id=5006, user_id=5006, bot=fake_bot)
    await thin(ch.client_edit_traffic_apply, m_bad, state=st)
    assert services.db.get_device(dc.device_id).traffic_limit == 0
    m_ok = FakeMessage(text="10", chat_id=5006, user_id=5006, bot=fake_bot)
    await thin(ch.client_edit_traffic_apply, m_ok, state=st)
    assert services.db.get_device(dc.device_id).traffic_limit == 10 * G
    assert await st.get_state() is None


async def test_device_limit_preset_applies_at_once_and_refuses_above_profile(services, fake_bot, make_active_client):
    """Пресет — сразу; выше лимита профиля (старая кнопка) — отказ, лимит не
    тронут. Экраны и всплывашка — в эталоне."""
    client = make_active_client(tg_id=5011, traffic_limit=50 * G)
    dc = services.add_device(client.id, "d")
    cl = _fresh(services, client)
    thin = Thin(services, 5011, cl)
    cb, nav = _cb(fake_bot, 5011)
    await thin(ch.device_limit_preset, cb, PresetCB(kind="devlimit", ref=dc.device_id, val=10), state=FakeState())
    assert services.db.get_device(dc.device_id).traffic_limit == 10 * G
    cb, nav = _cb(fake_bot, 5011)
    await thin(ch.device_limit_preset, cb, PresetCB(kind="devlimit", ref=dc.device_id, val=100), state=FakeState())
    assert services.db.get_device(dc.device_id).traffic_limit == 10 * G, "лимит выше профиля принят"


async def test_transfer_puts_the_device_into_pending(services, fake_bot, make_active_client):
    """«👤 Передать» ставит устройство в ожидание друга."""
    client = make_active_client(tg_id=5007)
    dc = services.add_device(client.id, "d")
    cl = _fresh(services, client)
    cb, nav = _cb(fake_bot, 5007)
    await Thin(services, 5007, cl)(ch.device_transfer_do, cb, DeviceCB(action="transfer_yes", device_id=dc.device_id))
    assert services.db.get_device(dc.device_id).friend_status == "pending"


async def test_add_device_for_friend_flow(services, fake_bot, make_active_client):
    """Своё число при создании другу — лимит устройства, и оно ждёт друга."""
    client = make_active_client(tg_id=5013, device_limit=3)
    cl = _fresh(services, client)
    st = FakeState()
    await st.update_data(for_friend=True, dev_name="ДругНоут")
    m_tr = FakeMessage(text="5", chat_id=5013, user_id=5013, bot=fake_bot)
    await Thin(services, 5013, cl)(ch.device_add_traffic, m_tr, state=st)
    dev = [d for d in services.db.list_devices(client.id) if d.name == "ДругНоут"][0]
    assert dev.friend_status == "pending" and dev.traffic_limit == 5 * G


async def test_delete_device_flow(services, fake_bot, make_active_client):
    """Вопрос ничего не удаляет; подтверждение стирает устройство из БД."""
    client = make_active_client(tg_id=5014)
    services.add_device(client.id, "a")
    d2 = services.add_device(client.id, "b")
    cl = _fresh(services, client)
    cb, nav = _cb(fake_bot, 5014)
    await ch.device_delete_ask(cb, DelDeviceCB(device_id=d2.device_id, stage="ask"), cl, services)
    assert services.db.get_device(d2.device_id) is not None, "вопрос удалил устройство"
    cb2, nav2 = _cb(fake_bot, 5014)
    await ch.device_delete_confirm(cb2, DelDeviceCB(device_id=d2.device_id, stage="confirm"), cl, services)
    assert services.db.get_device(d2.device_id) is None


async def test_client_block_unblock_own_device(services, fake_bot, make_active_client):
    """Свой блок ставит и снимает бит USER (экраны — в эталоне)."""
    client = make_active_client(tg_id=5015)
    dc = services.add_device(client.id, "d")
    cl = _fresh(services, client)
    cb, nav = _cb(fake_bot, 5015)
    await ch.client_block_device(cb, BlockCB(target="dev", action="menu_block", ref=dc.device_id), cl, services)
    assert int(services.db.get_device(dc.device_id).block_reason) & int(DeviceBlock.USER)
    cb2, nav2 = _cb(fake_bot, 5015)
    await ch.client_unblock_device(cb2, BlockCB(target="dev", action="menu_unblock", ref=dc.device_id), cl, services)
    assert int(services.db.get_device(dc.device_id).block_reason) & int(DeviceBlock.USER) == 0


async def test_pause_full_cycle(services, fake_bot, make_active_client):
    """Пауза одним экраном: экран дней паузу не ставит, выбор дней ставит
    сразу, снятие — без вопроса. Экраны, итоги и всплывашки — в эталоне."""
    client = make_active_client(tg_id=5017, period_kind="year")
    services.add_device(client.id, "d")
    cl = _fresh(services, client)
    cb, nav = _cb(fake_bot, 5017)
    thin = Thin(services, 5017, cl)
    await thin(ch.pause_ask, cb, PauseCB(action="ask", ref=client.id), state=FakeState())
    assert not _fresh(services, client).is_paused, "экран паузы уже поставил паузу"
    cb2, nav2 = _cb(fake_bot, 5017)
    await thin(ch.pause_pick, cb2, PauseCB(action="pick", ref=client.id, days=7), services=services, state=FakeState())
    fresh = _fresh(services, client)
    assert fresh.is_paused and int(fresh.pause_reserved_days) == 7
    cl2 = _fresh(services, client)
    cb3, nav3 = _cb(fake_bot, 5017)
    await Thin(services, 5017, cl2)(ch.pause_resume, cb3, PauseCB(action="resume", ref=client.id), services=services)
    assert not _fresh(services, client).is_paused, "снятие ждёт подтверждения"


async def test_pause_other_accepts_a_number_in_range_only(services, fake_bot, make_active_client):
    """Своё число дней: границы диапазона и не-число паузу не ставят; число
    в диапазоне — ставит. Строка отказа — снимки cl.pause.other.bad*."""
    client = make_active_client(tg_id=5023, period_kind="year")
    cl = _fresh(services, client)
    st = FakeState()
    cb, nav = _cb(fake_bot, 5023)
    thin = Thin(services, 5023, cl)
    await thin(ch.pause_other, cb, PauseCB(action="other", ref=client.id), state=st)
    for bad in ("0", "29", "abc"):
        m = FakeMessage(text=bad, chat_id=5023, user_id=5023, bot=fake_bot)
        await thin(ch.pause_other_apply, m, services=services, state=st)
    assert not _fresh(services, client).is_paused
    m = FakeMessage(text="3", chat_id=5023, user_id=5023, bot=fake_bot)
    await thin(ch.pause_other_apply, m, services=services, state=st)
    assert int(_fresh(services, client).pause_reserved_days) == 3


async def test_resume_guard_blocks_non_user_pause(services, fake_bot, make_active_client):
    """Паузу администратора пользователь не снимает: она остаётся (отказ — в эталоне)."""
    client = make_active_client(tg_id=5019, period_kind="year")
    services.enter_admin_pause(client.id, 0)
    services._client_set_block(client.id, ClientBlock.PAUSED)
    cl = _fresh(services, client)
    cb, nav = _cb(fake_bot, 5019)
    await Thin(services, 5019, cl)(ch.pause_resume, cb, PauseCB(action="resume", ref=client.id), services=services)
    assert _fresh(services, client).is_paused


async def test_grace_take_happy_and_stale_ref(services, fake_bot, make_active_client):
    """Кнопка отсрочки с чужим номером профиля отсрочку не даёт; своя —
    записана в профиль. Отказ всплывашкой — снимок cl.grace.foreign."""
    client = make_active_client(tg_id=5020, period_kind="year")
    cl = _fresh(services, client)
    cb, nav = _cb(fake_bot, 5020)
    thin = Thin(services, 5020, cl)
    await thin(ch.grace_take, cb, GraceCB(action="take", ref=999999))
    assert _fresh(services, client).grace_used == 0, "отсрочка по чужому номеру записана"
    cb2, nav2 = _cb(fake_bot, 5020)
    await thin(ch.grace_take, cb2, GraceCB(action="take", ref=client.id))
    assert _fresh(services, client).grace_used == 1


async def test_client_renames_own_device(services, fake_bot, make_active_client, monkeypatch):
    """Пользователь переименовывает СВОЁ устройство: имя в БД, приглашение и ввод
    убраны из чата. Итог на карточке — в эталоне."""
    cl = make_active_client(tg_id=7001, name="Клиент")
    dc = services.add_device(cl.id, "Старое")
    cb, nav = _cb(fake_bot, cl.tg_id)
    st = FakeState()
    thin = Thin(services, cl.tg_id, cl)
    await thin(ch.client_device_edit_name_start, cb, DeviceCB(action="edit_name", device_id=dc.device_id), state=st)
    msg = FakeMessage(text="Новое", chat_id=cl.tg_id, user_id=cl.tg_id, bot=fake_bot)
    await thin(ch.client_device_edit_name_apply, msg, state=st)
    assert services.db.get_device(dc.device_id).name == "Новое"
    deleted = {r[2] for r in fake_bot.records if r[0] == "delete_message"}
    assert {nav.message_id, msg.message_id} <= deleted, "приглашение или ввод остались в чате"


async def test_client_cannot_rename_foreign_device(services, fake_bot, make_active_client, monkeypatch):
    """Чужое устройство (другого пользователя) переименовать нельзя — агент отказывает по владению."""
    owner = make_active_client(tg_id=7002, name="Владелец")
    other = make_active_client(tg_id=7003, name="Чужой")
    dc = services.add_device(owner.id, "ЧужоеУстройство")
    cb, nav = _cb(fake_bot, other.tg_id)
    st = FakeState()
    # 'other' пытается открыть переименование чужого устройства
    await Thin(services, other.tg_id, other)(
        ch.client_device_edit_name_start, cb, DeviceCB(action="edit_name", device_id=dc.device_id), state=st)
    # агент отказал по владению → ранний выход, device_id в state не записан
    assert "device_id" not in (await st.get_data())
    assert services.db.get_device(dc.device_id).name == "ЧужоеУстройство"


# ── РФ-доступ только админу ──────────────
