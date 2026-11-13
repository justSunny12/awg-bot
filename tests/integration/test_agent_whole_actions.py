"""Три составных действия людей — на настоящих модулях агента: снятие блокировки профиля на
приостановке администратора, устройство для друга, устройство с местом под него.

- каждое — одна операция модуля-владельца; нажатие в чате — одно действие в журнале агента;
- отказ посередине не оставляет половины: после отказа шага внутри операции база и ядро — какими
  были до неё, людям ничего не сказано; повтор после отказа проходит;
- слова те же, тем же людям и в том же порядке, что говорили прежние два действия подряд:
  держателю — «доступ снова активен» о снятой приостановке, затем слова о снятой блокировке;
  владельцу — «изменено число мест» без кнопки подписки, затем «администратор добавил устройство».

Цена ошибки: подписка, пошедшая у профиля, который остался закрытым; устройство друга, которое
занимает место, а кода передачи нет; место, добавленное профилю без устройства; владелец, которому
сказали о месте, которого нет.
"""
from __future__ import annotations

import pytest

from awgbot.agent.blocks import ClientBlock, DeviceBlock
from awgbot.bot.callbacks import BlockCB, ClientCB, DeviceCB, PresetCB
from awgbot.common import config
from awgbot.domain.services.agentwire import acting
from awgbot.infra import awg
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from tests import eventkit, eventto
from tests.botagent import dispatcher_of
from tests.botkit import Chat

pytestmark = pytest.mark.integration

ADMIN = config.ADMIN_ID
GB = 1 << 30
# что откат составного действия вернуть не обязан: счётчики номеров строк и журнал действий
_SKIP = ("sqlite_sequence", "action_log")


def _dump(services, skip: tuple[str, ...] = _SKIP) -> dict[str, list[tuple]]:
    """Вся база агента — таблица за таблицей."""
    with services.agent.kernel.tx() as cur:
        tables = [r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        return {t: sorted((tuple(r) for r in cur.execute(f"SELECT * FROM {t}")), key=repr)
                for t in tables if t not in skip}


def _journal(services) -> list[tuple[str, str, str, str]]:
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op, target, outcome FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1] != "identity.label_put"]


def _lent(services, make_active_client, owner_tg: int, holder_tg: int, n: int = 2, name: str = "o"):
    """Профиль на годовой подписке: своё устройство и `n` устройств, переданных одному держателю."""
    owner = make_active_client(name=name, tg_id=owner_tg, period_kind="year", device_limit=5)
    services.add_device(owner.id, "DUMMY-own")
    lent = []
    for i in range(n):
        dc = services.add_device(owner.id, f"DUMMY-lent{i}")
        assert services.activate_friend(services.make_device_friendly(dc.device_id), tg_id=holder_tg).ok
        lent.append(dc.device_id)
    return owner, lent


def _blocked_on_pause(services, make_active_client, owner_tg: int, holder_tg: int):
    """Профиль закрыт видимой причиной с открытой приостановкой; первое переданное устройство
    администратор открыл отдельно — его держит только приостановка."""
    owner, lent = _lent(services, make_active_client, owner_tg, holder_tg)
    services.block_client_manual(owner.id, ClientBlock.ADMIN_NOTIFIED, notify=False, pause_days=0)
    services.unblock_device_manual(lent[0], DeviceBlock.ADMIN_NOTIFIED, notify=False)
    eventkit.take(services)
    return owner, lent


def _shape(services, events, lent: list[int]) -> list[tuple[str, str, int | None]]:
    """(событие, роль, какое по счёту переданное устройство или `None`) — по порядку выпуска."""
    return [(ev.name(e.kind, e.variant), e.role,
             lent.index(e.fields["device"]["id"]) if "device" in e.fields else None) for e in events]


# ── снятие блокировки профиля на приостановке администратора ─────────────────

def test_a_refusal_in_the_middle_of_the_unblock_leaves_the_base_and_the_core_as_they_were(
        services, fake_awg, make_active_client, monkeypatch):
    services.ensure_admin_client()
    owner, lent = _blocked_on_pause(services, make_active_client, 7701, 7702)
    before, closed = _dump(services), set(fake_awg.blocked)
    assert services.db.get_client(owner.id).pause_mode == "admin_open" and len(closed) == 3
    put, broken = services.agent.devices.mask_put, [True]

    def flaky(device, add, drop):
        if broken[0] and device == lent[-1] and "admin_notified" in drop:
            # приостановка уже снята, причина снята с профиля и с первых устройств
            raise RuntimeError("DUMMY-refused")
        return put(device, add, drop)
    monkeypatch.setattr(services.agent.devices, "mask_put", flaky)
    with acting(f"telegram:{ADMIN}"), pytest.raises(RuntimeError):
        services.agent.blocks.profile_unblock(owner.id, ["admin_notified"])
    assert _dump(services) == before, "после отказа посередине база не та, что была"
    assert set(fake_awg.blocked) == closed, "ядро тронуто до конца действия"
    assert eventkit.queued(services) == [], "людям сказано о действии, которого не было"
    # повтор проходит целиком
    broken[0] = False
    with acting(f"telegram:{ADMIN}"):
        got = services.agent.blocks.profile_unblock(owner.id, ["admin_notified"])
    fresh = services.db.get_client(owner.id)
    assert got.reasons == [] and not fresh.is_paused and int(fresh.block_reason) == 0 and fresh.period_end
    assert fake_awg.blocked == set()
    assert all(int(d.block_reason) == 0 for d in services.db.list_devices(owner.id))


def test_one_unblock_says_what_the_resume_and_the_unblock_said_in_the_same_order(
        services, fake_awg, make_active_client):
    """Прежде бот звал снятие приостановки администратором, затем снятие причины; теперь это одна
    операция — слова, адресаты и порядок те же."""
    services.ensure_admin_client()
    two, two_lent = _blocked_on_pause(services, make_active_client, 7711, 7712)
    one, one_lent = _blocked_on_pause(services, make_active_client, 7713, 7714)

    def in_two_steps():
        services.agent.subscription.resume(two.id, "admin")
        services.agent.blocks.profile_unblock(two.id, ["admin_notified"])
    with acting(f"telegram:{ADMIN}"):
        was = eventto.fresh(services, in_two_steps)
        now = eventto.fresh(services, lambda: services.agent.blocks.profile_unblock(one.id, ["admin_notified"]))
    unblocked = ev.name(ev.evt_profile_unblocked, "profile")
    assert _shape(services, now, one_lent) == _shape(services, was, two_lent) == [
        (ev.name(ev.evt_subscription_resumed, "by_admin"), "holder", 0),     # доступ вернулся со снятием паузы
        (unblocked, "holder", 0), (unblocked, "holder", 1), (unblocked, "user", None)]
    assert [eventto.accounts(services, e) for e in now] == [[7714], [7714], [7714], [7713]]
    assert [tuple(e.actions) for e in now] == [tuple(e.actions) for e in was]
    assert not services.db.get_client(one.id).is_paused and not services.db.get_client(two.id).is_paused


def test_the_hidden_reason_is_lifted_without_a_word_but_the_pause_is_still_told(services, fake_awg,
                                                                                make_active_client):
    services.ensure_admin_client()
    owner, lent = _lent(services, make_active_client, 7721, 7722, n=1)
    services.block_client_manual(owner.id, ClientBlock.ADMIN_SILENT, notify=False, pause_days=7)
    services.unblock_device_manual(lent[0], DeviceBlock.ADMIN_SILENT, notify=False)
    eventkit.take(services)
    with acting(f"telegram:{ADMIN}"):
        said = eventto.fresh(services, lambda: services.agent.blocks.profile_unblock(owner.id, ["admin_silent"]))
    assert _shape(services, said, lent) == [(ev.name(ev.evt_subscription_resumed, "by_admin"), "holder", 0)]
    assert not services.db.get_client(owner.id).is_paused and fake_awg.blocked == set()


async def test_the_unblock_press_is_one_action_of_the_agent(services, fake_awg, make_active_client):
    services.ensure_admin_client()
    owner, _lent_ids = _blocked_on_pause(services, make_active_client, 7731, 7732)
    services.block_client_manual(owner.id, ClientBlock.ADMIN_SILENT, notify=False)
    eventkit.take(services)
    chat = Chat(dispatcher_of("client", services), ADMIN)
    await chat.press(BlockCB(target="cli", action="unblock", ref=owner.id, kind="all"))
    assert _journal(services) == [(f"telegram:{ADMIN}", "blocks.profile_unblock", f"profile:{owner.id}", "ok")]
    fresh = services.db.get_client(owner.id)
    assert not fresh.is_paused and int(fresh.block_reason) == 0 and fake_awg.blocked == set()
    assert [c for c in chat.calls if c.head.startswith("+ send")] == [], "бот пишет сторонам сам"


# ── устройство для друга ─────────────────────────────────────────────────────

def test_a_device_for_a_friend_is_made_whole(services, fake_awg, make_active_client):
    owner = make_active_client(name="o", tg_id=7741, traffic_limit=10 * GB)
    with acting("telegram:7741"):
        got = services.agent.devices.add_handover(owner.id, "DUMMY-pad", 5 * GB)
    row = services.db.get_device(got.device.id)
    assert (row.name, int(row.traffic_limit), row.holder_client_id) == ("DUMMY-pad", 5 * GB, None)
    assert got.device.handover and services.agent.devices.get(got.device.id).handover
    assert services.activate_friend(got.issued.code, tg_id=7742).ok, "выданный код не открывает устройство"


def test_a_limit_over_the_profiles_leaves_no_device_behind(services, fake_awg, make_active_client):
    owner = make_active_client(name="o", tg_id=7751, traffic_limit=GB)
    services.add_device(owner.id, "DUMMY-own")
    before, peers = _dump(services), dict(fake_awg.peers)
    with acting("telegram:7751"), pytest.raises(ApiError) as e:
        services.agent.devices.add_handover(owner.id, "DUMMY-pad", 5 * GB)
    assert (e.value.name, e.value.data) == ("failed", {"why": "over_profile", "limit": GB})
    assert _dump(services) == before, "после отказа предела в базе остался след устройства"
    assert fake_awg.peers == peers and fake_awg.blocked == set()
    assert services.agent.devices.count(owner.id) == 1


def test_a_code_that_failed_leaves_no_device_and_no_limit(services, fake_awg, make_active_client, monkeypatch):
    owner = make_active_client(name="o", tg_id=7761, traffic_limit=10 * GB)
    before, peers = _dump(services), dict(fake_awg.peers)

    def refuse(purpose, target):
        raise RuntimeError("DUMMY-code-refused")
    monkeypatch.setattr(services.agent.identity, "code_issue", refuse)
    with acting("telegram:7761"), pytest.raises(RuntimeError):
        services.agent.devices.add_handover(owner.id, "DUMMY-pad", 5 * GB)
    assert _dump(services) == before and fake_awg.peers == peers


async def test_the_friend_device_press_is_one_action_and_the_invite_carries_its_code(services, fake_awg,
                                                                                    make_active_client):
    owner = make_active_client(name="Вера", tg_id=7771, traffic_limit=10 * GB)
    chat = Chat(dispatcher_of("client", services), 7771)
    await chat.press(DeviceCB(action="add"))
    await chat.press(DeviceCB(action="add_friend"))
    await chat.say("DUMMY-pad")
    assert _journal(services) == [], "устройство заведено до выбора предела"
    await chat.press(PresetCB(kind="devlimit", ref=0, val=5))
    assert _journal(services) == [("telegram:7771", "devices.add_handover", f"profile:{owner.id}", "ok")]
    [dev] = services.db.list_devices(owner.id)
    assert (dev.name, int(dev.traffic_limit)) == ("DUMMY-pad", 5 * GB)
    assert services.agent.devices.get(dev.id).handover


async def test_a_refused_friend_device_shows_the_words_and_leaves_nothing(services, fake_awg, make_active_client,
                                                                          monkeypatch):
    """Предел профиля понизили между экраном и нажатием: человек читает слова о пределе, устройства нет."""
    from awgbot.bot.texts.client.devices import device_limit_over
    owner = make_active_client(name="Вера", tg_id=7781, traffic_limit=10 * GB)
    chat = Chat(dispatcher_of("client", services), 7781)
    await chat.press(DeviceCB(action="add"))
    await chat.press(DeviceCB(action="add_friend"))
    await chat.say("DUMMY-pad")
    real = services.agent.traffic.limit_device_put

    def lowered(device, limit):
        services.set_client_traffic_limit(owner.id, GB)
        return real(device, limit)
    monkeypatch.setattr(services.agent.traffic, "limit_device_put", lowered)
    await chat.press(PresetCB(kind="devlimit", ref=0, val=5))
    assert [(op, outcome) for _a, op, _t, outcome in _journal(services)] == [("devices.add_handover", "failed")]
    assert services.db.list_devices(owner.id) == [] and fake_awg.peers == {}
    bodies = [c.body or "" for c in chat.calls if c.head.startswith(("+ send", "= edit"))]
    assert any(device_limit_over(GB) in body for body in bodies), bodies[-1:]


# ── устройство с местом под него ─────────────────────────────────────────────

def _full(services, make_active_client, tg: int):
    owner = make_active_client(name="o", tg_id=tg, device_limit=1)
    services.add_device(owner.id, "DUMMY-own")
    eventkit.take(services)
    return owner


def test_the_seat_and_the_device_tell_the_owner_in_the_old_order(services, fake_awg, make_active_client):
    services.ensure_admin_client()
    owner = _full(services, make_active_client, 7801)
    got: list = []
    with acting(f"telegram:{ADMIN}"):
        seat, added = eventto.fresh(services, lambda: got.append(
            services.agent.devices.add(owner.id, "DUMMY-tab", notify=True, add_slot=True)))
    assert services.db.get_client(owner.id).device_limit == 2
    assert (ev.name(seat.kind, seat.variant), seat.role, eventto.accounts(services, seat)) == (
        ev.name(ev.evt_profile_terms_changed, "device_limit"), "user", [7801])
    assert (seat.fields["before"], seat.fields["after"], tuple(seat.actions)) == (1, 2, ())   # без кнопки подписки
    assert (ev.name(added.kind, added.variant), added.role, eventto.accounts(services, added)) == (
        ev.name(ev.evt_device_added, "by_admin"), "user", [7801])
    assert added.fields == {"profile": {"id": owner.id, "name": "o"}, "device": {"id": got[0].id, "name": "DUMMY-tab"},
                            "used": 2, "limit": 2}


def test_a_peer_the_core_refused_leaves_the_limit_and_says_nothing(services, fake_awg, make_active_client,
                                                                   monkeypatch):
    services.ensure_admin_client()
    owner = _full(services, make_active_client, 7811)
    before, peers = _dump(services), dict(fake_awg.peers)

    def refuse(pub, psk, ip, iface=None):
        raise awg.AwgError("DUMMY-core-says-no")
    monkeypatch.setattr(awg, "add_peer", refuse)
    with acting(f"telegram:{ADMIN}"), pytest.raises(ApiError) as e:
        services.agent.devices.add(owner.id, "DUMMY-tab", notify=True, add_slot=True)
    assert e.value.data.get("why") == "core"
    assert _dump(services) == before and fake_awg.peers == peers
    assert eventkit.queued(services) == [], "владельцу сказано о месте, которого нет"


def test_a_seat_that_was_not_written_leaves_no_device_and_says_nothing(services, fake_awg, make_active_client,
                                                                       monkeypatch):
    services.ensure_admin_client()
    owner = _full(services, make_active_client, 7821)
    before, peers = _dump(services), dict(fake_awg.peers)

    def refuse(profile, device_limit, notify=False, plain=False):
        raise RuntimeError("DUMMY-limit-refused")
    monkeypatch.setattr(services.agent.users, "limit_put", refuse)
    with acting(f"telegram:{ADMIN}"), pytest.raises(RuntimeError):
        services.agent.devices.add(owner.id, "DUMMY-tab", notify=True, add_slot=True)
    assert _dump(services) == before, "устройство сверх предела осталось"
    assert fake_awg.peers == peers and eventkit.queued(services) == []


def test_the_owner_cannot_add_a_seat_to_himself_over_the_agent(services, fake_awg, make_active_client):
    services.ensure_admin_client()
    owner = _full(services, make_active_client, 7831)
    before = _dump(services)
    with acting("telegram:7831"), pytest.raises(ApiError) as e:
        services.agent.devices.add(owner.id, "DUMMY-tab", add_slot=True)
    assert (e.value.name, e.value.data.get("why")) == ("denied", "role")
    assert _dump(services) == before


async def test_the_slot_button_writes_nothing_until_the_name_and_then_is_one_action(services, fake_awg,
                                                                                   make_active_client):
    services.ensure_admin_client()
    owner = _full(services, make_active_client, 7841)
    chat = Chat(dispatcher_of("client", services), ADMIN)
    await chat.press(ClientCB(action="add_device_slot", client_id=owner.id))
    assert _journal(services) == [] and services.db.get_client(owner.id).device_limit == 1
    assert eventkit.queued(services) == [], "о месте сказано до устройства"
    await chat.say("DUMMY-tab")
    assert _journal(services) == [(f"telegram:{ADMIN}", "devices.add", f"profile:{owner.id}", "ok")]
    assert services.db.get_client(owner.id).device_limit == 2
    assert sorted(d.name for d in services.db.list_devices(owner.id)) == ["DUMMY-own", "DUMMY-tab"]
    assert [ev.name(e.kind, e.variant) for e in eventkit.queued(services)] == [
        ev.name(ev.evt_profile_terms_changed, "device_limit"), ev.name(ev.evt_device_added, "by_admin")]
    assert not [c for c in chat.calls if c.head.startswith("+ send") and "чат tg 7841" in c.head]
