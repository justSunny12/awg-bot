"""Экраны за счётчиками главной администратора на подставном агенте: «📶 Онлайн», «🟡 Истекают»,
«📊 Трафик» по профилям и по устройствам — обработчики роутера панели, макет Bot API, хранилище бота
во временном каталоге.

- все чтения — от нажавшего (`telegram:<номер>`), действий нет;
- трафик по профилям — одна пачка; по устройствам — одна пачка; онлайн и истекающие — перечень, затем
  пачка записей и профилей;
- запись, которой не стало между двумя пачками, выпадает из списка, профиль, которого нет, — всплывашка;
- строка трафика через шлюзы под устройством в слоте шлюза не печатается и при ненулевом трафике;
- страница списка — по чату: второй аккаунт администратора листает свою, не страницу первого.

Цена ошибки: экран мимо агента или не от нажавшего — без прав; список, упавший целиком из-за одной
удалённой записи, — пустой экран у администратора; общая на двоих страница — второй аккаунт видит не
то, что листал.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.subscription.model import Expiring
from awgbot.agent.traffic.model import DeviceUsage, Flow, Online
from awgbot.bot import paging, ui
from awgbot.bot.agent import AgentClient
from awgbot.bot.callbacks import ClientCB, Menu
from awgbot.bot.handlers.admin import panel
from awgbot.bot.store import Store
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Page
from tests.botkit import Chat, dispatcher
from tests.fakeagent import MOMENT, FakeAgent
from tests.fakeagent_samples import ADMIN_TG, DEVICE, PROFILE

pytestmark = pytest.mark.e2e

GB = 1 << 30
SECOND_TG = 4343                                  # второй аккаунт администратора — свой чат
ACTOR = f"telegram:{ADMIN_TG}"


class Counting:
    """Транспорт клиента, который считает обходы агента: вызов и пачка — по одному."""

    def __init__(self, inner: FakeAgent) -> None:
        self.inner, self.trips = inner, []

    @property
    def via(self) -> str:
        return self.inner.via

    def call(self, method, params=None, **kw):
        if method != "access.whoami":
            self.trips.append(method)
        return self.inner.call(method, params, **kw)

    def call_batch(self, calls, **kw):
        self.trips.append(tuple(op for op, _p in calls))
        return self.inner.call_batch(calls, **kw)

    def hello(self, **kw):
        return self.inner.hello(**kw)


@pytest.fixture()
def fake():
    return FakeAgent("client")


@pytest.fixture()
def world(fake, tmp_path):
    counting = Counting(fake)
    router = panel.router
    router._parent_router = None                     # роутер модульный: отцепить от диспетчера соседнего теста
    dp = dispatcher(AgentClient.connect(counting), router, role="admin", store=Store(str(tmp_path / "ui.db")))
    return dp, counting


def _body(chat: Chat) -> str:
    return [c.body or "" for c in chat.calls if c.head.startswith(("+ send", "= edit"))][-1]


def _buttons(chat: Chat) -> list:
    markup = [c.markup for c in chat.calls if c.markup is not None][-1]
    return [b for row in markup.inline_keyboard for b in row]


def _actors(fake: FakeAgent) -> set[str | None]:
    return {s.actor for s in fake.calls if s.op != "access.whoami"}


def _devices(fake: FakeAgent, n: int) -> None:
    """`n` записей на связи у одного профиля, устройство — по номеру записи."""
    phone = fake.samples["devices.get"]
    fake.answer("traffic.online", [Online(device=100 + i, profile=PROFILE, last_handshake=MOMENT, online=True) for i in range(n)])
    fake.answer("devices.get", lambda device: replace(phone, id=device, name=f"Dev{device:03d}"))


async def test_online_is_a_list_then_one_batch_of_its_records_from_the_presser(world, fake):
    dp, counting = world
    _devices(fake, 3)
    chat = Chat(dp, ADMIN_TG)
    await chat.press(Menu(action="online").pack())
    assert counting.trips == ["traffic.online", ("devices.get",) * 3 + ("users.get",)]
    assert all(f"Dev{100 + i:03d}" in _body(chat) for i in range(3))
    assert _actors(fake) == {ACTOR}


async def test_a_record_gone_between_the_reads_drops_out_of_the_list(world, fake):
    dp, _counting = world
    phone = fake.samples["devices.get"]
    _devices(fake, 2)

    def get(device):
        if device == 101:
            raise ApiError("failed", {"why": "no_device"})
        return replace(phone, id=device, name=f"Dev{device:03d}")
    fake.answer("devices.get", get)
    chat = Chat(dp, ADMIN_TG)
    await chat.press(Menu(action="online").pack())
    assert "Dev100" in _body(chat) and "Dev101" not in _body(chat)


async def test_the_page_is_remembered_per_chat_for_the_second_admin_account(world, fake):
    dp, _counting = world
    _devices(fake, 70)
    first, second = Chat(dp, ADMIN_TG), Chat(dp, SECOND_TG)
    paging.remember(ADMIN_TG, "online", 0, 1)
    paging.forget(SECOND_TG, "online")
    try:
        await first.press(Menu(action="online").pack())
        await second.press(Menu(action="online").pack())
    finally:
        paging.forget(ADMIN_TG, "online")
    assert "Dev100" not in _body(first), "первый аккаунт не на своей второй странице"
    assert "Dev100" in _body(second), "второй аккаунт получил страницу первого"


async def test_expiring_drops_a_profile_gone_between_the_reads(world, fake):
    dp, counting = world
    fake.answer("subscription.expiring", [Expiring(profile=PROFILE, left_s=3600), Expiring(profile=99, left_s=7200)])
    owned = fake.samples["users.get"]

    def get(profile):
        if profile == 99:
            raise ApiError("failed", {"why": "no_profile"})
        return owned
    fake.answer("users.get", get)
    chat = Chat(dp, ADMIN_TG)
    await chat.press(Menu(action="expiring").pack())
    assert counting.trips == ["subscription.expiring", ("users.get",) * 2 + ("subscription.get",) * 2]
    extend = [b for b in _buttons(chat) if b.callback_data.startswith(ClientCB.__prefix__)]
    assert [ClientCB.unpack(b.callback_data).client_id for b in extend] == [PROFILE]


async def test_traffic_by_profile_is_one_batch(world, fake):
    dp, counting = world
    chat = Chat(dp, ADMIN_TG)
    await chat.press(Menu(action="traffic").pack())
    assert counting.trips == [("traffic.months", "users.list", "traffic.month_total", "traffic.rf_shown")]
    assert fake.samples["users.get"].name in _body(chat)
    assert _actors(fake) == {ACTOR}


async def test_traffic_by_device_is_one_batch_and_a_gateway_gets_no_rf_line(world, fake):
    dp, counting = world
    phone = fake.samples["devices.get"]
    gw = replace(phone, id=DEVICE + 1, name="Gw", gateway=True)
    fake.answer("devices.list", Page(items=(phone, gw)))
    rf = Flow(rx=GB, tx=GB)
    fake.answer("traffic.of_devices", [DeviceUsage(device=d, limit=0, month=Flow(rx=GB, tx=GB), period=Flow(rx=0, tx=0),
                                                   rf_month=rf, last_handshake=None, online=False) for d in (DEVICE, DEVICE + 1)])
    chat = Chat(dp, ADMIN_TG)
    await chat.press(ClientCB(action="traffic", client_id=PROFILE).pack())
    assert counting.trips == [("users.get", "devices.list", "traffic.of_devices", "traffic.month")]
    lines = _body(chat).split("\n")
    gw_at = next(i for i, ln in enumerate(lines) if "Gw" in ln)
    phone_at = next(i for i, ln in enumerate(lines) if "Phone" in ln)
    assert lines[phone_at + 1].startswith("└"), "под устройством нет строки трафика через шлюзы"
    assert gw_at + 1 >= len(lines) or not lines[gw_at + 1].startswith("└"), "под шлюзом — строка трафика через шлюзы"


async def test_traffic_of_a_gone_profile_is_a_toast(world, fake):
    dp, _counting = world
    fake.refuse("users.get", "failed", {"why": "no_profile"})
    chat = Chat(dp, ADMIN_TG)
    await chat.press(ClientCB(action="traffic", client_id=99).pack())
    assert [c.toast for c in chat.calls if c.toast] == [ui.Toast.no_profile]
    assert not [c for c in chat.calls if c.head.startswith(("+ send", "= edit"))]
