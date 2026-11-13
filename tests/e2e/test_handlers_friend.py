"""E2E: роутер гостя (роль invited) — выдача, блокировка с подтверждением,
удаление с уведомлением владельца, РФ-доступ у держателя, сброс диалога
командой.

Экраны гостя (главная и карточка с лимитами, устройства, выбор, отказ
выдачи, подтверждения, помощь, раздел РФ-доступа) — в эталоне
tests/screens/guest.txt (gst.*); здесь — БД и уведомления."""
import pytest

from awgbot.bot.handlers import friend as fh
from awgbot.bot.callbacks import BlockCB, DelDeviceCB, FriendCB
from awgbot.agent.blocks import DeviceBlock
from tests import eventkit
from tests.botagent import Thin
from tests.conftest import FakeCallback, FakeMessage, FakeState

pytestmark = pytest.mark.e2e


def _cb(bot, uid):
    nav = FakeMessage(chat_id=uid, user_id=uid, bot=bot)
    return FakeCallback(message=nav, user_id=uid, bot=bot), nav


def _lend(services, owner, friend_tg, name="d", tg_name="Артём"):
    dc = services.add_device(owner.id, name)
    res = services.activate_friend(services.make_device_friendly(dc.device_id), tg_id=friend_tg,
                                   tg_name=tg_name)
    assert res.ok, res.reason
    return dc, res.holder


async def test_guest_issue_message_becomes_the_guest_menu(services, fake_bot, make_active_client):
    """Выдача по устройству: сообщение со ссылкой становится меню гостя —
    его «⬅️ В меню» потом правится на месте, а не плодит новое."""
    owner = make_active_client(tg_id=8104, device_limit=3)
    a, guest = _lend(services, owner, 98104, "A")
    _, guest = _lend(services, owner, 98104, "B")
    cb, nav = _cb(fake_bot, 98104)
    await Thin(services, 98104, guest, "invited")(fh.friend_gen, cb, FriendCB(action="gen_link", device_id=a.device_id))
    assert services.db.get_nav_message_id(98104) is not None


async def test_guest_block_needs_confirmation(services, fake_bot, make_active_client):
    """Вопрос о блокировке сам ничего не блокирует — только подтверждение."""
    owner = make_active_client(tg_id=8105)
    dc, guest = _lend(services, owner, 98105, "Тел")
    cb, nav = _cb(fake_bot, 98105)
    await Thin(services, 98105, guest, "invited")(fh.friend_block_ask, cb,
                                                    BlockCB(target="dev", action="menu_block", ref=dc.device_id))
    assert not int(services.db.get_device(dc.device_id).block_reason) & int(DeviceBlock.USER)
    cb, nav = _cb(fake_bot, 98105)
    await Thin(services, 98105, guest, "invited")(fh.friend_block_do, cb,
                                                    BlockCB(target="dev", action="block", ref=dc.device_id, kind="user"))
    assert int(services.db.get_device(dc.device_id).block_reason) & int(DeviceBlock.USER)


async def test_guest_delete_notifies_owner_and_empty_guest_keeps_profile(services, fake_bot,
                                                                          make_active_client):
    """Удаление гостем — владельцу уведомление с новым счётом (событием модуля: сообщение приходит с
    тактом интерфейса); последнее удалённое не уносит профиль гостя: по новому коду друга он вернётся
    в тот же профиль."""
    owner = make_active_client(tg_id=8106, name="Вася", device_limit=3)
    a, guest = _lend(services, owner, 98106, "A")
    b, guest = _lend(services, owner, 98106, "B")
    cb, nav = _cb(fake_bot, 98106)
    fake_bot.records.clear()
    await Thin(services, 98106, guest, "invited")(fh.friend_delete_confirm, cb,
                                                    DelDeviceCB(device_id=a.device_id, stage="confirm"))
    await eventkit.deliver(services, fake_bot)
    owner_msgs = [r[2] for r in fake_bot.records if r[0] == "send_message" and r[1] == 8106]
    assert owner_msgs == ['🗑 Профиль <a href="tg://user?id=98106">Артём</a> удалил у себя устройство «A», '
                          'которое ты ему передал.\nМесто освободилось: можно добавить ещё 2']
    # последнее — профиль остаётся
    cb, nav = _cb(fake_bot, 98106)
    await Thin(services, 98106, guest, "invited")(fh.friend_delete_confirm, cb,
                                                    DelDeviceCB(device_id=b.device_id, stage="confirm"))
    assert services.db.get_client_by_tg(98106) is not None


# ── РФ-доступ у гостя ─────────────────────────────────

async def test_holder_toggles_held_device_owner_cannot(services, fake_bot, make_active_client,
                                                        monkeypatch):
    """Переключатель — у держателя; владелец своё переданное не трогает даже
    со старой кнопки, админ из чужой панели — тоже. Отказ владельцу
    всплывашкой — снимок cl.rf.dev.lent."""
    from awgbot.common import config
    from awgbot.bot.handlers import rfaccess as rh
    from awgbot.bot.callbacks import RoutingCB
    from tests.botagent import Thin
    monkeypatch.setattr(config, "ROUTING_ENABLED", True)
    owner = make_active_client(tg_id=8120, device_limit=3)
    services.set_routing_allowed(owner.id, True)
    dc, guest = _lend(services, owner, 98120, "Тел")
    assert services.db.get_device(dc.device_id).routing_on == 1
    st = FakeState()
    cb, _ = _cb(fake_bot, 98120)
    await Thin(services, 98120, guest)(rh.routing_device_toggle, cb, RoutingCB(action="dev", ref=dc.device_id),
                                       state=st)
    cb, _ = _cb(fake_bot, 98120)
    await Thin(services, 98120, guest)(rh.routing_apply, cb, RoutingCB(action="apply", ref=guest.id), state=st)
    assert services.db.get_device(dc.device_id).routing_on == 0
    owner = services.db.get_client(owner.id)
    cb, _ = _cb(fake_bot, 8120)
    await Thin(services, 8120, owner)(rh.routing_device_toggle, cb, RoutingCB(action="dev", ref=dc.device_id),
                                      state=FakeState())
    assert services.db.get_device(dc.device_id).routing_on == 0, "владелец переключил переданное"
    services.ensure_admin_client()
    cb, _ = _cb(fake_bot, config.ADMIN_ID)
    await Thin(services, config.ADMIN_ID)(rh.routing_device_toggle, cb, RoutingCB(action="dev", ref=dc.device_id),
                                          state=FakeState())
    assert cb.answers[-1][1] is True and services.db.get_device(dc.device_id).routing_on == 0


async def test_start_and_code_reset_the_dialog_of_a_guest(services, fake_bot, make_active_client):
    """У гостя /start и /code не сбрасывали FSM: текст после «➕ Сайт» уходил в
    добавление домена вместо ответа на команду."""
    owner = make_active_client(tg_id=8150, name="Вася", device_limit=3)
    _, guest = _lend(services, owner, 98150, "Ноут")
    st = FakeState()
    await st.set_state("Routing:domain")
    await st.update_data(ctx_kind="sites", ctx_ref=1)
    msg = FakeMessage(text="/start", chat_id=98150, user_id=98150, bot=fake_bot)
    await Thin(services, 98150, guest, "invited")(fh.friend_start, msg, state=st)
    assert await st.get_state() is None and await st.get_data() == {}
