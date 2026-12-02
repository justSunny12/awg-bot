"""«На связи»: одно правило и один опорный момент — момент последнего опроса (опрос старше порога — «сейчас»).

Цена ошибки: значок на карточке устройства, счётчик главной и перечень «📶 Онлайн» расходятся между собой
(карточка «на связи», в перечне устройства нет); устройство на границе порога то есть, то нет; в числе
«на связи» считаются чужие пиры, которых сервер не заводил; опрос, переставший идти, держит всех «на
связи» вечно; шлюз с аплинком, который бьётся всегда, считается человеком на связи; телефон в переезде —
двумя устройствами; устройство без профиля добавляет главной профиль.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from ._make import moment


def _ago(w, seconds: int):
    return moment(w.clock.now() - timedelta(seconds=seconds))


@pytest.mark.parametrize("age, online", [(0, True), (299, True), (300, True), (301, False), (3600, False)])
def test_the_threshold_is_inclusive_and_shared_by_the_count_the_list_and_the_field(w, age, online):
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 1, 1, _ago(w, age))
    w.poll()
    assert ([o.device for o in w.traffic.online()] == [d]) is online, "перечень «📶 Онлайн» не по правилу порога"
    assert w.traffic.of_device(d).online is online, "значок карточки не по правилу порога"


def test_without_a_handshake_the_device_is_not_online(w):
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 1, 1, None)
    w.poll()
    assert w.traffic.online() == [] and w.traffic.of_device(d).online is False


def test_between_polls_the_badge_holds_by_the_poll_moment(w):
    """Устройство, отключившееся после опроса, остаётся «на связи» до следующего опроса — везде одинаково."""
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 1, 1, _ago(w, 250))
    w.poll()
    w.clock.shift(minutes=4)                              # по часам рукопожатию уже 490 с, опросу — 240 с
    assert w.traffic.of_device(d).online is True, "значок считается по часам чтения, а не по моменту опроса"
    assert [o.device for o in w.traffic.online()] == [d], "перечень и значок считаются на разные моменты"


def test_a_poll_older_than_the_threshold_gives_way_to_now(w):
    """Опрос перестал идти: опорный момент — «сейчас», иначе «на связи» держалось бы вечно."""
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 1, 1, _ago(w, 10))
    w.poll()
    w.clock.shift(minutes=6)
    assert w.traffic.of_device(d).online is False
    assert w.traffic.online() == []


def test_a_changed_threshold_moves_all_three_at_once(make):
    w = make(settings={"app.online_handshake_seconds": 60})
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 1, 1, _ago(w, 120))
    w.poll()
    assert w.traffic.online() == [] and w.traffic.of_device(d).online is False
    w.conf("traffic").change("app.online_handshake_seconds", 300)
    assert w.traffic.of_device(d).online is True and [o.device for o in w.traffic.online()] == [d], \
        "новый порог действует не на всё сразу"


def test_a_peer_the_server_never_set_is_not_online(w):
    """Чужой пир (до карантина сверки) — не запись устройства: в числе «на связи» его нет."""
    from ..users._make import key
    p = w.user(700)
    d = w.dev(p)
    w.wg.put(key(0x72), 1, 1, _ago(w, 5))
    w.counters(d, 1, 1, _ago(w, 5))
    w.poll()
    assert [o.device for o in w.traffic.online()] == [d], "чужой пир посчитан «на связи»"


def test_the_online_record_names_the_owner_profile(w):
    p = w.user(700)
    d = w.dev(p)
    hs = _ago(w, 5)
    w.counters(d, 1, 1, hs)
    w.poll()
    rec = w.traffic.online()
    assert [(o.device, o.profile, o.last_handshake) for o in rec] == [(d, p, hs)]


def test_a_migration_pair_is_online_by_its_freshest_handshake(w):
    from ..devices._make import NEXT
    w.wires.window()
    w.window.open()
    w.wg.moving = True
    p = w.user(700)
    d = w.dev(p)
    twin = [x.id for x in w.devices.pair(d)][1]
    w.counters(d, 1, 1, _ago(w, 3600))
    w.wg.put(w.pub(twin), 1, 1, _ago(w, 10), iface=NEXT)
    w.poll()
    u = w.traffic.of_device(d)
    assert u.online is True and u.last_handshake == _ago(w, 10), "пара «на связи» не по свежему рукопожатию"


def _moving(w):
    """Окно переезда открыто: у каждого нового устройства — двойник на втором интерфейсе."""
    w.wires.window()
    w.window.open()
    w.wg.moving = True


@pytest.mark.parametrize("old_age, twin_age", [(5, 10), (10, 5), (3600, 10)])
def test_a_migration_pair_is_one_online_device_with_the_freshest_handshake(w, old_age, twin_age):
    """Телефон на двойнике, чья прежняя запись ещё свежа, — одно устройство на связи, не два."""
    from ..devices._make import NEXT
    _moving(w)
    p = w.user(700)
    d = w.dev(p)
    pair = w.devices.pair(d)
    twin = pair[1].id
    shown = next(x.id for x in pair if x.visible)
    w.counters(d, 1, 1, _ago(w, old_age))
    w.wg.put(w.pub(twin), 1, 1, _ago(w, twin_age), iface=NEXT)
    w.poll()
    rec = w.traffic.online()
    assert [(o.device, o.profile, o.last_handshake) for o in rec] == [(shown, p, _ago(w, min(old_age, twin_age)))], \
        "пара переезда на связи не одним устройством со свежим рукопожатием"


def test_with_the_new_records_shown_the_pair_is_one_online_device_by_its_twin(w):
    """Окно показывает новые записи: видимая запись пары — двойник; на связи — он один, со свежим рукопожатием."""
    from ..devices._make import NEXT
    w.wires.window()
    w.window.open(show_new=True)
    w.wg.moving = True
    p = w.user(700)
    d = w.dev(p)
    pair = w.devices.pair(d)
    shown = next(x.id for x in pair if x.visible)
    twin = next(x.id for x in pair if x.twin_of is not None)
    first = next(x.id for x in pair if x.twin_of is None)            # заведённое в окне — номер видимой записи
    w.counters(first, 1, 1, _ago(w, 5))
    w.wg.put(w.pub(twin), 1, 1, _ago(w, 60), iface=NEXT)
    w.poll()
    assert shown == twin
    assert [(o.device, o.profile, o.last_handshake) for o in w.traffic.online()] == [(twin, p, _ago(w, 5))], \
        "пара при показе новых записей — не одно устройство по двойнику"


def test_a_gateway_with_a_beating_uplink_is_not_a_person_online_and_is_seen_among_the_gateways(w):
    p = w.user(700)
    phone = w.dev(p)
    gw = w.dev(p, "NAS")
    w.devices.gateway_put(gw, True)
    w.counters(phone, 1, 1, _ago(w, 5))
    w.counters(gw, 1, 1, _ago(w, 5))
    w.poll()
    assert [o.device for o in w.traffic.online()] == [phone], "устройство шлюза посчитано человеком на связи"
    assert [(u.device, u.online) for u in w.traffic.of_gateways()] == [(gw, True)]


def test_a_gateway_alone_on_the_air_leaves_nobody_online(w):
    p = w.user(700)
    gw = w.dev(p)
    w.devices.gateway_put(gw, True)
    w.counters(gw, 1, 1, _ago(w, 5))
    w.poll()
    assert w.traffic.online() == []


def test_a_device_without_a_profile_is_a_device_but_not_a_profile(w):
    p = w.user(700)
    d = w.dev(p)
    w.devices.move(d, w.users.service())
    w.counters(d, 1, 1, _ago(w, 5))
    w.poll()
    assert [(o.device, o.profile) for o in w.traffic.online()] == [(d, None)], \
        "служебный профиль назван профилем устройства на связи"
