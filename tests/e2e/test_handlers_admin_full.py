"""E2E: роутер администратора (handlers/admin/) — панель, создание/правка/
удаление пользователя, устройства пользователя, перепривязка устройства без профиля,
бэкап, перезапуск, личный VPN админа.

Не дублирует уже покрытое в test_handlers_block / test_handlers_extend.
Экраны этих веток (с переспросами, кнопками прежнего образца и выдачей) — в
эталоне tests/screens/admin.txt; здесь — БД, память диалога и вызовы сервисов.
"""
import pytest

from awgbot.bot.handlers import admin as ah
from awgbot.bot.callbacks import ClientCB, DelDeviceCB, DeviceCB, ReassignCB
from awgbot.common import config
from tests.botagent import Thin
from tests.conftest import FakeCallback, FakeMessage, FakeState

pytestmark = pytest.mark.e2e

ADMIN = config.ADMIN_ID


def _acb(bot):
    nav = FakeMessage(chat_id=ADMIN, user_id=ADMIN, bot=bot)
    return FakeCallback(message=nav, user_id=ADMIN, bot=bot), nav


def _amsg(bot, text=""):
    return FakeMessage(text=text, chat_id=ADMIN, user_id=ADMIN, bot=bot)


def _thin(services):
    """Обработчик над агентом, позванный напрямую от администратора (как его позвал бы диспетчер);
    администратора агент знает после того, что служба делает на старте."""
    from tests.botagent import Thin
    services.ensure_admin_client()
    return Thin(services, ADMIN, role="admin")


# ── создание пользователя (FSM) ──────────────────────────────────────────────
async def test_create_client_bad_inputs(services, fake_bot):
    """Пустое имя и нечисловой лимит не принимаются (переспросы — снимки
    adm.new.name.empty, adm.new.devs.bad)."""
    st = FakeState()
    m = _amsg(fake_bot, "   ")
    await Thin(services, ADMIN, role="admin")(ah.add_client_name, m, state=st)
    assert "name" not in await st.get_data(), "пустое имя принято"
    await st.update_data(name="X")
    m2 = _amsg(fake_bot, "abc")
    await Thin(services, ADMIN, role="admin")(ah.add_client_limit, m2, state=st)
    assert "limit" not in await st.get_data(), "нечисловой лимит принят"


# ── добавление устройства пользователю (FSM) ─────────────────────────────────
async def test_admin_add_device_for_client(services, fake_bot, make_active_client):
    client = make_active_client(tg_id=6002, device_limit=3)
    st = FakeState()
    cb, nav = _acb(fake_bot)
    await _thin(services)(ah.admin_add_device_start, cb, ClientCB(action="add_device", client_id=client.id), state=st)
    await _thin(services)(ah.admin_add_device_name, _amsg(fake_bot, "Дев"), state=st)
    assert any(d.name == "Дев" for d in services.db.list_devices(client.id))
    assert await st.get_data() == {}, "после имени диалог обязан закрыться — шага лимита больше нет"


# ── правка имени / лимита / трафика ──────────────────────────────────────────
async def test_edit_name_flow(services, fake_bot, make_active_client):
    client = make_active_client(tg_id=6003)
    st = FakeState()
    cb, nav = _acb(fake_bot)
    services.ensure_admin_client()                   # агент знает администратора, как после старта службы
    await Thin(services, ADMIN, role="admin")(ah.edit_name_start, cb, ClientCB(action="edit_name", client_id=client.id),
                                              state=st)
    await _thin(services)(ah.edit_name_apply, _amsg(fake_bot, "НовоеИмя"), state=st)
    assert services.db.get_client(client.id).name == "НовоеИмя"


async def test_edit_client_traffic_flow(services, fake_bot, make_active_client):
    """Пресет трафика профиля применяется сразу, без второго вопроса."""
    from awgbot.bot.callbacks import PresetCB
    client = make_active_client(tg_id=6004)
    st = FakeState()
    cb, nav = _acb(fake_bot)
    services.ensure_admin_client()                   # агент знает администратора, как после старта службы
    await Thin(services, ADMIN, role="admin")(
        ah.edit_client_traffic_start, cb, ClientCB(action="edit_traffic", client_id=client.id), state=st)
    cb2, nav2 = _acb(fake_bot)
    await _thin(services)(ah.edit_traffic_preset, cb2, PresetCB(kind="cli_traffic", ref=client.id, val=50), state=st)
    assert services.db.get_client(client.id).traffic_limit == 50 * (1024 ** 3)


async def test_edit_client_traffic_other_writes_the_typed_number(
        services, fake_bot, make_active_client):
    """«✏️ Другое» у трафика профиля — ввод числа, число записано (приглашение
    и «✏️ Изменить» с итогом первой строкой — снимки adm.cl.traffic.other,
    adm.cl.traffic.other.done). Не откроется ввод — лимит, которого нет в
    пресетах (70 ГБ), не поставить."""
    from awgbot.bot.callbacks import PresetCB
    client = make_active_client(tg_id=6006, traffic_limit=50 * (1024 ** 3))
    st = FakeState()
    cb3, nav3 = _acb(fake_bot)
    await _thin(services)(ah.edit_traffic_preset, cb3, PresetCB(kind="cli_traffic", ref=client.id, val=-1), state=st)
    msg = _amsg(fake_bot, "70")
    await _thin(services)(ah.edit_traffic_apply, msg, state=st)
    assert services.db.get_client(client.id).traffic_limit == 70 * (1024 ** 3), "своё число не записано"


async def test_edit_limit_raise(services, fake_bot, make_active_client):
    """Пресет лимита устройств записывается в профиль."""
    from awgbot.bot.callbacks import PresetCB
    client = make_active_client(tg_id=6005, device_limit=2)
    cb, nav = _acb(fake_bot)
    await _thin(services)(ah.edit_limit_preset, cb, PresetCB(kind="cli_devs", ref=client.id, val=5), state=FakeState())
    assert services.db.get_client(client.id).device_limit == 5


# ── инвайт / удаление ────────────────────────────────────────────────────────
async def test_delete_client_asks_before_deleting(services, fake_bot, make_active_client):
    """Кнопка «Удалить» открывает подтверждение и ничего не удаляет сама;
    само удаление — в test_handlers_admin.py."""
    client = make_active_client(tg_id=6007)
    cb, nav = _acb(fake_bot)
    services.ensure_admin_client()                   # агент знает администратора, как после старта службы
    await Thin(services, ADMIN, role="admin")(ah.client_delete_confirm, cb, ClientCB(action="delete", client_id=client.id))
    assert services.db.get_client(client.id) is not None


# ── перепривязка устройства без профиля ──────────────────────────────────────
async def test_reassign_flow_with_slot(services, fake_bot, make_active_client):
    a = make_active_client(tg_id=6011, device_limit=3)
    b = make_active_client(tg_id=6012, device_limit=3)
    dc = services.add_device(a.id, "d")
    cb, nav = _acb(fake_bot)
    await _thin(services)(ah.device_reassign_start, cb, DeviceCB(action="reassign", device_id=dc.device_id))
    cb2, nav2 = _acb(fake_bot)
    await _thin(services)(ah.device_reassign_apply, cb2, ReassignCB(device_id=dc.device_id, client_id=b.id, stage="go"))
    assert services.db.get_device(dc.device_id).client_id == b.id


async def test_reassign_no_slot_prompts_then_slot_yes(services, fake_bot, make_active_client):
    a = make_active_client(tg_id=6013, device_limit=3)
    b = make_active_client(tg_id=6014, device_limit=1)
    services.add_device(b.id, "occupied")
    dc = services.add_device(a.id, "d")
    cb, nav = _acb(fake_bot)
    await _thin(services)(ah.device_reassign_apply, cb, ReassignCB(device_id=dc.device_id, client_id=b.id, stage="go"))
    assert services.db.get_device(dc.device_id).client_id == a.id, "перенесено без согласия на слот"
    cb2, nav2 = _acb(fake_bot)
    await _thin(services)(ah.device_reassign_slot_yes, cb2,
                          ReassignCB(device_id=dc.device_id, client_id=b.id, stage="slot_yes"))
    assert services.db.get_device(dc.device_id).client_id == b.id
    assert services.db.get_client(b.id).device_limit == 2


async def test_reassign_slot_no_aborts(services, fake_bot, make_active_client):
    a = make_active_client(tg_id=6015, device_limit=3)
    b = make_active_client(tg_id=6016, device_limit=1)
    services.add_device(b.id, "occupied")
    dc = services.add_device(a.id, "d")
    cb, nav = _acb(fake_bot)
    await _thin(services)(ah.device_reassign_slot_no, cb,
                          ReassignCB(device_id=dc.device_id, client_id=b.id, stage="slot_no"), state=FakeState())
    assert services.db.get_device(dc.device_id).client_id == a.id   # не перепривязано


# ── бэкап / перезапуск (переехали в ⚙️ Настройки) ────────────────────────────
async def test_restart_awg_from_settings(services, fake_bot, monkeypatch):
    from awgbot.bot.handlers import settings as sh
    from awgbot.bot.callbacks import SetCB
    restarted = []
    monkeypatch.setattr(services, "restart_service", lambda: restarted.append(1))
    cb, nav = _acb(fake_bot)
    # кнопка сама ничего не рвёт — сначала подтверждение с ценой
    await sh.do_action(cb, SetCB(sec="svc", act="do", key="awg"), services)
    assert restarted == []
    await sh.do_action(cb, SetCB(sec="svc", act="do", key="awg!"), services)
    assert restarted == [1]


async def test_restart_bot_from_settings_needs_confirmation(services, fake_bot, monkeypatch):
    from awgbot.bot.handlers import settings as sh
    from awgbot.bot.callbacks import SetCB
    restarted = []
    monkeypatch.setattr(services, "restart_bot", lambda: restarted.append(1))
    cb, nav = _acb(fake_bot)
    await sh.do_action(cb, SetCB(sec="svc", act="do", key="bot"), services)
    assert restarted == [] and services.db.get_state("restart_wait") in (None, "")
    await sh.do_action(cb, SetCB(sec="svc", act="do", key="bot!"), services)
    assert restarted == [1] and services.db.get_state("restart_wait")


# ── личный VPN админа ────────────────────────────────────────────────────────
async def test_admin_self_add(services, fake_bot):
    """Своё устройство админа после имени появляется в его профиле."""
    services.ensure_admin_client()
    st = FakeState()
    cb2, nav2 = _acb(fake_bot)
    thin = _thin(services)
    await thin(ah.self_add_start, cb2, state=st)
    msg = _amsg(fake_bot, "МойДев")
    await thin(ah.self_add_name, msg, state=st)
    ac = services.admin_client()
    assert any(d.name == "МойДев" for d in services.db.list_devices(ac.id))


# ── удаление устройства (админ) ──────────────────────────────────────────────
async def test_admin_delete_device(services, fake_bot, make_active_client):
    client = make_active_client(tg_id=6017)
    d1 = services.add_device(client.id, "a")
    d2 = services.add_device(client.id, "b")
    cb, nav = _acb(fake_bot)
    await _thin(services)(ah.admin_del_ask, cb, DelDeviceCB(device_id=d2.device_id, stage="ask"))
    assert services.db.get_device(d2.device_id) is not None, "вопрос ещё ничего не удаляет"
    cb2, nav2 = _acb(fake_bot)
    await _thin(services)(ah.admin_del_confirm, cb2, DelDeviceCB(device_id=d2.device_id, stage="confirm"))
    assert services.db.get_device(d2.device_id) is None
    assert services.db.get_device(d1.device_id) is not None, "соседнее устройство цело"


async def test_delete_client_keeps_profile_when_peer_stays_on_server(
        services, fake_bot, make_active_client, monkeypatch):
    """Пир не снялся — профиль обязан остаться, и об этом надо сказать.

    Прежде отказ remove_peer глотался, запись пользователя удалялась каскадом, а
    админу докладывалось «удалено, устройств: N». Итог: VPN у человека
    продолжает работать, а записи, по которой его можно найти, больше нет.
    Соседний поток (удаление ОДНОГО устройства) на том же отказе
    останавливается — расхождение и было ошибкой.
    """
    from awgbot.infra import awg

    client = make_active_client(tg_id=6099)
    dc = services.add_device(client.id, "телефон")
    monkeypatch.setattr(awg, "remove_peer",
                        lambda pub, iface=None: (_ for _ in ()).throw(awg.AwgError("awg не отвечает")))

    cb, nav = _acb(fake_bot)
    await _thin(services)(ah.client_delete_apply,
        cb, ClientCB(action="delete_yes", client_id=client.id))

    assert services.db.get_client(client.id) is not None, "профиль удалён вопреки отказу"
    assert services.db.get_device(dc.device_id) is not None
