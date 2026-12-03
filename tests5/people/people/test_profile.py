"""Сценарии профиля: завести со сроком и пределом, удалить с устройствами, получатели объявления.

Цена ошибки: профиль без срока или предела, о которых просили, остаётся (отказ вида периода — а профиль
заведён); удаление снимает профиль, а пир его устройства остаётся без записи и работает; одно несъёмное
устройство срывает снятие остальных; держатели снятых устройств не узнают об этом при частичном отказе;
после удаления остаются срок, квота, причины, участник и живая ссылка-приглашение; объявление приходит
человеку дважды или не приходит держателю.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.people.model import Kept
from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import To

from ..traffic._make import GB


def _why(e):
    return e.value.name, e.value.data.get("why")


def _invited(w, created, tg):
    with w.as_(1):
        code = w.users.invite(created.id).code
    with w.as_(tg):
        w.identity.claim(code, "", "")
    return created.id


# ── создание ─────────────────────────────────────────────────────────────────

def test_create_makes_a_pending_profile_with_its_term_and_limit(w):
    with w.as_(1):
        got = w.people.create("Ann", 3, "month", 5 * GB)
    p = got.id
    assert (got.state, got.device_limit, got.name) == ("pending", 3, "Ann")
    assert not w.identity.code_live("profile", p), "заведение выпустило код приглашения"
    assert w.subscription.get(p).kind == "month"
    assert w.traffic.month(p).limit == 5 * GB


def test_create_without_kind_and_limit_makes_an_unlimited_profile(w):
    with w.as_(1):
        p = w.people.create("Ann", 0).id
    assert w.subscription.get(p).kind is None and w.traffic.month(p).limit == 0


def test_create_tells_nobody(w):
    with w.as_(1):
        w.people.create("Ann", 0, "month", GB)
    assert w.events("people").kinds() == []
    assert w.events("traffic").of("evt_traffic_limit_changed") == [], "о пределе нового профиля сказано"
    assert w.events("subscription").kinds() == []


def test_a_kind_missing_from_the_settings_leaves_no_profile(make):
    w = make(settings={"subscription.period_choices": ["month", "year"]})
    before = [x.id for x in w.users.list().items]
    with w.as_(1), pytest.raises(ApiError) as e:
        w.people.create("Ann", 0, "week", GB)
    assert _why(e) == ("failed", "kind") and e.value.data.get("kind") == "week"
    assert [x.id for x in w.users.list().items] == before, "профиль остался после отказа вида периода"


def test_the_invite_of_a_created_profile_activates_it(w):
    with w.as_(1):
        created = w.people.create("Ann", 0, "month")
    p = _invited(w, created, 700)
    assert w.users.get(p).state == "active" and w.tg_of(p) == 700


# ── удаление ─────────────────────────────────────────────────────────────────

def test_remove_takes_the_devices_then_the_profile_and_all_about_it(w):
    with w.as_(1):
        created = w.people.create("Ann", 0, "year", 10 * GB)
    p = _invited(w, created, 700)
    a, b = w.dev(p, "A"), w.dev(p, "B")
    with w.as_(1):
        w.blocks.device_block(a, "admin_silent")
        got = w.people.remove(p)
    assert got.done is True and got.kept == []
    assert sorted(x.device for x in got.gone) == sorted([a, b])
    assert w.wires.peers["awg0"] == {}, "пир удалённого профиля остался в конфиге"
    for read in (w.users.get, w.subscription.get, w.traffic.month, w.blocks.profile):
        with pytest.raises(ApiError) as e:
            read(p)
        assert _why(e) == ("failed", "no_profile"), f"{read}: данные удалённого профиля остались"
    assert w.identity.of_binding("telegram", "700") is None, "участник без ролей остался"
    assert [a for _, a in w.leaving.of("profile_leaving")] == [(p, "deleted", None)], "доступ через шлюзы не убран"


def test_the_removed_profile_invite_opens_nothing(w):
    with w.as_(1):
        created = w.people.create("Ann", 0)
        code = w.users.invite(created.id).code
        w.people.remove(created.id)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.identity.claim(code, "", "")
    assert e.value.name == "failed"


def test_a_device_whose_peer_stays_keeps_the_profile_and_the_rest_go(w):
    p = w.user(700)
    w.dev(p, "A")
    b = w.dev(p, "B")
    w.dev(p, "C")
    holder_b = w.hand(b, 700, 800)
    listed = w.devices.of_profile(p)
    order = [x.id for x in listed]
    stuck = w.pub(order[0])
    drop = w.wires._drop

    def refuse_one(iface, pub):
        if pub == stuck:
            from awgbot.agent.kernel.host import HostRefused
            from awgbot.proto.errors import HostRefusal
            raise HostRefused(HostRefusal(op="peers.drop", code="failed", why="exit", detail="DUMMY"))
        return drop(iface, pub)

    w.wires.port.reset("drop").answer_with("drop", refuse_one)
    with w.as_(1):
        got = w.people.remove(p)
    # неснятое названо номером и именем, каким было перед попыткой: клиенту не нужно своё чтение
    assert listed[0].name and (got.done, got.kept) == (False, [Kept(device=order[0], name=listed[0].name)])
    assert sorted(x.device for x in got.gone) == sorted(order[1:]), "отказ одного устройства сорвал снятие остальных"
    assert w.users.get(p).id == p, "профиль снят, хотя пир его устройства остался"
    assert [x.id for x in w.devices.of_profile(p)] == [order[0]]
    assert b != order[0], "переданное устройство — то, что не снялось: тест не про то"
    told = [e.to for e in w.events("devices").of("evt_device_removed") if e.variant == "profile_deleted"]
    assert (To("holder", w.users.get(holder_b).participant),) in told, \
        "держателю снятого устройства не сказано при частичном отказе"


def test_the_kept_devices_are_named_by_number_not_by_the_order_of_creation(w):
    """Часы хоста переведены назад между заведениями: время заведения обратно номерам, список профиля идёт
    по времени — а оставшиеся названы по номерам."""
    p = w.user(700)
    first = w.dev(p, "A")
    w.clock._now = w.clock._now - timedelta(hours=2)          # перевод часов назад на хосте
    second = w.dev(p, "B")
    assert first < second and [x.id for x in w.devices.of_profile(p)] == [second, first], \
        "список профиля идёт номерами: тест не про то"

    def refuse_all(iface, pub):
        from awgbot.agent.kernel.host import HostRefused
        from awgbot.proto.errors import HostRefusal
        raise HostRefused(HostRefusal(op="peers.drop", code="failed", why="exit", detail="DUMMY"))

    w.wires.port.reset("drop").answer_with("drop", refuse_all)
    with w.as_(1):
        got = w.people.remove(p)
    assert (got.done, got.kept) == (False, [Kept(device=first, name="A"), Kept(device=second, name="B")])


@pytest.mark.parametrize("which", ["service", "admin"])
def test_the_service_and_the_admin_profile_are_not_removed(w, which):
    target = w.users.service() if which == "service" else w.users.admin().id
    with w.as_(1), pytest.raises(ApiError) as e:
        w.people.remove(target)
    assert _why(e) == ("failed", "service")


def test_remove_of_a_missing_profile_refuses(w):
    with w.as_(1), pytest.raises(ApiError) as e:
        w.people.remove(999)
    assert _why(e) == ("failed", "no_profile")


def test_removing_a_holder_profile_gives_the_devices_back(w):
    p = w.user(700)
    d = w.dev(p)
    holder = w.hand(d, 700, 800)
    with w.as_(1):
        assert w.people.remove(holder).done is True
    assert w.devices.get(d).holder is None and w.devices.get(d).profile == p


# ── получатели объявления ────────────────────────────────────────────────────

def test_recipients_are_owners_and_holders_each_once_in_order(w):
    a, b = w.user(700, "A"), w.user(701, "B")
    d = w.dev(a)
    holder = w.hand(d, 700, 701)                             # держит устройство A участник профиля B
    w.dev(b)
    got = w.people.recipients([a, b])
    parts = [r.participant for r in got]
    assert parts == sorted(set(parts)), "участник назван дважды или не по возрастанию"
    by = {r.participant: r for r in got}
    pa, pb = w.participant_of(a), w.participant_of(b)
    assert by[pa].owns == [a] and by[pb].owns == [b] and by[pb].holds is True
    assert holder is not None


def test_owners_only_leaves_the_holders_out(w):
    a = w.user(700, "A")
    w.hand(w.dev(a), 700, 800)
    got = w.people.recipients([a], owners_only=True)
    assert [r.participant for r in got] == [w.participant_of(a)]
    assert all(r.holds is False for r in got)


def test_the_holder_of_a_profile_device_is_a_recipient(w):
    a = w.user(700, "A")
    d = w.dev(a)
    holder = w.hand(d, 700, 800)
    got = {r.participant: r for r in w.people.recipients([a])}
    hp = w.users.get(holder).participant
    assert hp in got and got[hp].holds is True and got[hp].owns == []
    assert got[hp].bindings, "у получателя нет привязок — слово некуда доставить"


def test_the_service_profile_and_a_pending_profile_are_skipped(w):
    with w.as_(1):
        pending = w.people.create("P", 0).id
    assert w.people.recipients([w.users.service(), pending]) == []

