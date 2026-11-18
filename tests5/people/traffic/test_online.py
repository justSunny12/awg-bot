"""«На связи»: одно правило и один опорный момент — момент последнего опроса (опрос старше порога — «сейчас»).

Цена ошибки: значок на карточке устройства, счётчик главной и перечень «📶 Онлайн» расходятся между собой
(карточка «на связи», в перечне устройства нет); устройство на границе порога то есть, то нет; в числе
«на связи» считаются чужие пиры, которых сервер не заводил; опрос, переставший идти, держит всех «на
связи» вечно.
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
    polled = w.poll()
    assert polled.online == (1 if online else 0), "число «на связи» такта не по правилу порога"
    assert ([o.device for o in w.traffic.online()] == [d]) is online, "перечень «📶 Онлайн» не по правилу порога"
    assert w.traffic.of_device(d).online is online, "значок карточки не по правилу порога"


def test_without_a_handshake_the_device_is_not_online(w):
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 1, 1, None)
    assert w.poll().online == 0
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
    assert w.poll().online == 0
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
    assert w.poll().online == 1, "чужой пир посчитан «на связи»"
    assert [o.device for o in w.traffic.online()] == [d]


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


# ── справка кворуму ──────────────────────────────────────────────────────────

def test_live_counts_now_and_writes_no_counters(w):
    """Справка пробе кворума: свежий опрос интерфейсов тем же правилом, счётчики не пишутся."""
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 0, 0)
    w.poll()
    w.counters(d, 5000, 0, _ago(w, 5))
    live = w.traffic.live()
    assert live.online == 1
    assert w.month(d) == (0, 0), "справка «на связи» записала счётчики"


def test_live_tells_whether_reception_grows(w):
    """Свежее чтение — не чаще раза в 30 с; «приём растёт» — против прошлой справки не старше 90 с."""
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 100, 0, _ago(w, 5))
    w.traffic.live()
    w.counters(d, 200, 0, _ago(w, 5))
    w.clock.shift(seconds=30)
    assert w.traffic.live().flowing is True
    w.clock.shift(seconds=30)
    assert w.traffic.live().flowing is False, "приём без роста назван растущим"


def test_live_between_fresh_reads_answers_the_last_one(w):
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 100, 0, _ago(w, 5))
    assert w.traffic.live().online == 1
    w.wg.gone(w.pub(d))
    w.clock.shift(seconds=29)
    assert w.traffic.live().online == 1, "справка прочитана заново раньше 30 с"
    w.clock.shift(seconds=1)
    assert w.traffic.live().online == 0


def test_live_does_not_call_old_growth_flowing(w):
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 100, 0, _ago(w, 5))
    w.traffic.live()
    w.counters(d, 200, 0, _ago(w, 5))
    w.clock.shift(seconds=91)
    assert w.traffic.live().flowing is False, "рост против справки старше 90 с назван растущим приёмом"
