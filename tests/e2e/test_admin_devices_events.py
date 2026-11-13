"""E2E: удаление и перенос устройства администратором, переименование профиля — слово держателю
(и сторонам переноса) говорит модуль агента событием, обработчик сам в чат им больше не пишет;
сообщение приходит, когда интерфейс доставит событие. Перенос — каждой стороне ровно одно сообщение.

Цена ошибки: обработчик и модуль оба говорят — человек получает два сообщения; ни один —
не получает ни одного.
"""
import pytest

from awgbot.bot.callbacks import DelDeviceCB, ReassignCB
from awgbot.bot.handlers import admin as ah
from awgbot.bot.states import EditName
from awgbot.common import config
from awgbot.proto import events as ev
from tests import eventkit
from tests.botagent import Thin
from tests.conftest import FakeCallback, FakeMessage, FakeState

pytestmark = pytest.mark.e2e

ADMIN = config.ADMIN_ID


def _admin(services) -> Thin:
    """Обработчик над агентом от администратора — агент знает его, как после старта службы."""
    services.ensure_admin_client()
    return Thin(services, config.ADMIN_ID, role="admin")


def _acb(bot):
    nav = FakeMessage(chat_id=ADMIN, user_id=ADMIN, bot=bot)
    return FakeCallback(message=nav, user_id=ADMIN, bot=bot)


def _thin(services):
    """Обработчик над агентом, позванный напрямую от администратора (как его позвал бы диспетчер);
    администратора агент знает после того, что служба делает на старте."""
    from tests.botagent import Thin
    services.ensure_admin_client()
    return Thin(services, ADMIN, role="admin")


def _sent_to(bot, chat_id: int) -> list:
    return [r for r in bot.records if r[0] == "send_message" and r[1] == chat_id]


def _lent(services, make_active_client, owner_tg, holder_tg):
    owner = make_active_client(name="o", tg_id=owner_tg, device_limit=3)
    dc = services.add_device(owner.id, "DUMMY-phone")
    services.activate_friend(services.make_device_friendly(dc.device_id), tg_id=holder_tg)
    eventkit.take(services)
    return owner, dc


async def test_the_reassignment_reaches_each_side_once(services, fake_bot, fake_awg, make_active_client):
    """Сторонам переноса говорит модуль, обработчик сам не пишет: каждой стороне — одно
    сообщение, и только после такта интерфейса."""
    owner, dc = _lent(services, make_active_client, 7871, 7872)
    b = make_active_client(name="b", tg_id=7873, device_limit=3)
    await _thin(services)(ah.device_reassign_apply, _acb(fake_bot),
                          ReassignCB(device_id=dc.device_id, client_id=b.id, stage="go"))
    assert services.db.get_device(dc.device_id).client_id == b.id
    assert [len(_sent_to(fake_bot, tg)) for tg in (7871, 7872, 7873)] == [0, 0, 0], "обработчик пишет сам"
    await eventkit.deliver(services, fake_bot)
    assert [len(_sent_to(fake_bot, tg)) for tg in (7871, 7872, 7873)] == [1, 1, 1]
    assert eventkit.queued(services, ev.evt_device_reassigned) == []


async def test_the_admins_removal_is_told_to_the_holder_by_the_module(services, fake_bot, fake_awg,
                                                                     make_active_client):
    _owner, dc = _lent(services, make_active_client, 7874, 7875)
    await _thin(services)(ah.admin_del_confirm, _acb(fake_bot), DelDeviceCB(device_id=dc.device_id, stage="confirm"))
    assert services.db.get_device(dc.device_id) is None
    assert not _sent_to(fake_bot, 7875), "обработчик сам пишет держателю"
    [e] = eventkit.queued(services, ev.evt_device_removed)
    assert (e.variant, e.role) == ("by_admin", "holder")
    await eventkit.deliver(services, fake_bot)
    assert len(_sent_to(fake_bot, 7875)) == 1


async def test_the_profile_name_is_written_by_the_module(services, fake_bot, make_active_client, monkeypatch):
    c = make_active_client(name="old", tg_id=7876)
    calls: list = []
    real = services.agent.users.name_put

    def spy(profile, name):
        calls.append((profile, name))
        return real(profile, name)
    monkeypatch.setattr(services.agent.users, "name_put", spy)
    st = FakeState()
    await st.set_state(EditName.value)
    await st.update_data(client_id=c.id)
    typed = FakeMessage(text="  DUMMY-new ", chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)
    await _admin(services)(ah.edit_name_apply, typed, state=st)
    assert calls == [(c.id, "DUMMY-new")] and services.db.get_client(c.id).name == "DUMMY-new"
