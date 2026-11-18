"""Сети Telegram: ядро адресов, анонсы (такт `telegram.pool`), выученное по стуку в порт приёма (такт
`telegram.learn`), `networks`, `pool`, `pool_refresh`; события `evt_channel_pool_*`.

Цена ошибки: файервол зоны резерва не пускает сообщения Telegram с нового адреса, и гостевой
экземпляр молчит; недоступный источник анонсов стирает выученное, и вход закрывается; сервер без
пары ходит в сеть за анонсами (маячок без пользы); выучивается /8 по одному стуку; о потерянной
части ядра администратор слышит каждые сутки; отказ чтения счётчиков файервола стирает выученное
(«не узнать» стало «нет»).
"""
from __future__ import annotations

import ipaddress

import pytest

from awgbot.agent.channels.telegram import model as telegram_model
from awgbot.core.fw.model import Counted

from . import _make

AS_A, AS_B = 62041, 62014


def _due_tick(st) -> None:
    """Такт анонсов, которому заведомо пора: первый — скоро после старта, следующий — не позже периода + 40 %."""
    st.tick("channels.telegram.pool")
    st.clock.shift(hours=40)
    st.tick("channels.telegram.pool")


def _covers(nets, prefix: str) -> bool:
    p = ipaddress.ip_network(prefix)
    return any(p.subnet_of(ipaddress.ip_network(n)) for n in nets)


@pytest.fixture
def ripe():
    return _make.FakeRipe()


@pytest.fixture
def st(tmp_path, ripe):
    stand = _make.stand_tg(tmp_path, pair=_make.pair(serving=True), net=ripe,
                           settings={telegram_model.POOL_ASNS.key: [AS_A, AS_B]})
    core = stand.api.networks().core
    ripe.by_asn = {AS_A: list(core), AS_B: ["203.0.113.0/24", "198.51.100.0/24", "198.0.0.0/8"]}
    return stand


def test_the_networks_have_the_core_and_the_way_out_before_anything_is_learned(tmp_path):
    st = _make.stand_tg(tmp_path)
    nets = st.api.networks()
    assert nets.core and nets.out and nets.learned == (), "ядро адресов Telegram пусто до первых анонсов"
    pool = st.api.pool()
    assert (pool.fetched_at, pool.learned, pool.stale) == (None, 0, False), \
        "до первого обновления анонсы показаны устаревшими"


def test_without_a_pair_the_announces_are_never_fetched(tmp_path):
    ripe = _make.FakeRipe({AS_A: ["203.0.113.0/24"]})
    st = _make.stand_tg(tmp_path, net=ripe)
    _due_tick(st)
    st.api.pool_refresh()
    st.tick("channels.telegram.pool")
    assert ripe.asked == [], "сервер без пары ходил за анонсами"


def test_a_due_tick_asks_every_listed_asn_once_and_says_nothing_when_all_is_well(st, ripe):
    _due_tick(st)
    assert sorted(a for a, _ in ripe.asked) == sorted([AS_A, AS_B]), "не каждая AS спрошена ровно раз"
    assert {url for _, url in ripe.asked} == {telegram_model.POOL_URL.default}, \
        "сети модуля отдан не адрес источника из настройки (подстановку номера AS делает она)"
    assert st.events.of("evt_channel_pool_core_lost") == [] and st.events.of("evt_channel_pool_stale") == []
    assert st.api.pool().fetched_at is not None


def test_the_announces_are_fetched_once_per_period_not_on_every_tick(st, ripe):
    _due_tick(st)
    n = len(ripe.asked)
    st.clock.shift(minutes=1)
    st.tick("channels.telegram.pool")
    assert len(ripe.asked) == n, "анонсы спрошены на каждом такте (раз в минуту)"


def test_pool_refresh_wakes_the_next_tick(st, ripe):
    _due_tick(st)
    n = len(ripe.asked)
    st.api.pool_refresh()
    st.clock.shift(minutes=1)
    st.tick("channels.telegram.pool")
    assert len(ripe.asked) > n, "«обновить анонсы» не подействовало на ближайший такт"


def test_an_unreachable_source_keeps_the_pool(st, ripe):
    _due_tick(st)
    st.fakehost.answer("fw.host_counters", (Counted(addr="203.0.113.7", packets=5),))
    st.tick("channels.telegram.learn")
    learned = st.api.networks().learned
    ripe.down = True
    st.clock.shift(hours=40)
    st.tick("channels.telegram.pool")
    assert st.api.networks().learned == learned, "недоступный источник анонсов стёр выученное"
    assert st.api.pool().error == "fetch"


def test_a_lost_core_prefix_is_told_once_per_discrepancy(st, ripe):
    core = st.api.networks().core
    ripe.by_asn[AS_A] = list(core[1:])                         # первую сеть ядра больше никто не анонсирует
    _due_tick(st)
    lost = [e.fields["prefix"] for e in st.events.of("evt_channel_pool_core_lost")]
    assert lost == [core[0]], "потеря части ядра не названа (или названа не та сеть)"
    assert core[0] in st.api.networks().core, "ядро ушло из пула оттого, что его не анонсируют"
    st.clock.shift(hours=40)
    st.tick("channels.telegram.pool")
    assert len(st.events.of("evt_channel_pool_core_lost")) == 1, "о той же потере сказано второй раз"


# ── выучивание по стуку в порт приёма ────────────────────────────────────────

def test_an_address_that_knocked_is_learned_by_its_narrowest_announced_prefix(st):
    _due_tick(st)
    st.fakehost.answer("fw.host_counters", (Counted(addr="203.0.113.7", packets=5),))
    st.tick("channels.telegram.learn")
    assert "203.0.113.0/24" in st.api.networks().learned, "адрес анонса Telegram не выучен узкой сетью"
    assert st.fakehost.calls_of("fw.host_counters") == [{"name": "tg_seen4"}]


def test_fewer_knocks_than_the_threshold_teach_nothing(st):
    _due_tick(st)
    st.fakehost.answer("fw.host_counters", (Counted(addr="203.0.113.7", packets=2),))
    st.tick("channels.telegram.learn")
    assert st.api.networks().learned == ()


def test_a_prefix_wider_than_12_is_not_learned(st):
    _due_tick(st)
    st.fakehost.answer("fw.host_counters", (Counted(addr="198.18.0.1", packets=9),))   # только в 198.0.0.0/8
    st.tick("channels.telegram.learn")
    assert not _covers(st.api.networks().learned, "198.18.0.1/32"), "выучена сеть шире /12"


def test_an_address_outside_every_announce_is_not_learned(st):
    _due_tick(st)
    st.fakehost.answer("fw.host_counters", (Counted(addr="192.0.2.9", packets=9),))
    st.tick("channels.telegram.learn")
    assert st.api.networks().learned == ()


def test_a_failing_counter_read_learns_nothing_drops_nothing_and_does_not_raise(st):
    _due_tick(st)
    st.fakehost.answer("fw.host_counters", (Counted(addr="203.0.113.7", packets=5),))
    st.tick("channels.telegram.learn")
    learned = st.api.networks().learned
    st.fakehost.refuse("fw.host_counters", "failed", why="read")
    st.tick("channels.telegram.learn")
    assert st.api.networks().learned == learned, "отказ чтения счётчиков стал «никто не стучался»"


def test_learning_runs_only_while_the_zone_serves(tmp_path):
    ripe = _make.FakeRipe()
    st = _make.stand_tg(tmp_path, pair=_make.pair(serving=False), net=ripe)
    st.tick("channels.telegram.learn")
    assert st.fakehost.ops() == [], "выучивание шло, когда зона не обслуживает"


def test_the_learned_count_has_a_ceiling(tmp_path):
    ripe = _make.FakeRipe()
    st = _make.stand_tg(tmp_path, pair=_make.pair(serving=True), net=ripe,
                        settings={telegram_model.POOL_ASNS.key: [AS_B], telegram_model.POOL_MAX.key: 2})
    ripe.by_asn = {AS_B: ["203.0.113.0/26", "203.0.113.64/26", "203.0.113.128/26"]}
    _due_tick(st)
    st.fakehost.answer("fw.host_counters", tuple(Counted(addr=f"203.0.113.{n}", packets=5) for n in (1, 65, 129)))
    st.tick("channels.telegram.learn")
    assert len(st.api.networks().learned) <= 2, "выученное не ограничено потолком"


def test_the_pool_ticks_belong_to_the_server_only(tmp_path):
    st = _make.stand_tg(tmp_path, role="gateway")
    assert not {"channels.telegram.pool", "channels.telegram.learn"} & set(st.sched.jobs), \
        "такты анонсов и выучивания идут не на сервере"



# ── устаревшие анонсы и отбой ────────────────────────────────────────────────

def _down_ticks(st, n: int) -> None:
    for _ in range(n):
        st.clock.shift(hours=40)
        st.tick("channels.telegram.pool")


def test_announces_not_refreshed_for_longer_than_the_stale_days_are_told_once_and_then_cleared(st, ripe):
    """Источник лежит дольше `tg_pool_stale_days` — администратору один раз; источник ожил — отбой один раз."""
    _due_tick(st)
    fetched = st.api.pool().fetched_at
    ripe.down = True
    _down_ticks(st, 1)                                         # 40 ч — ещё не «давно»
    assert st.events.of("evt_channel_pool_stale") == [] and st.api.pool().stale is False
    _down_ticks(st, 2)                                         # 80 и 120 ч — дольше трёх суток
    (stale,) = st.events.of("evt_channel_pool_stale")
    assert stale.fields.get("since") == fetched, "устаревшие анонсы не названы (или без момента обновления)"
    assert st.api.pool().stale is True and st.api.pool().error == "fetch"
    ripe.down = False
    _down_ticks(st, 2)
    assert len(st.events.of("evt_channel_pool_ok")) == 1, "отбой устаревания не сказан (или сказан дважды)"
    assert len(st.events.of("evt_channel_pool_stale")) == 1
    assert st.api.pool().stale is False and st.api.pool().error == ""


def test_without_any_good_refresh_the_staleness_counts_from_the_first_failure(tmp_path):
    """Свежая пара, источник недоступен с начала: «давно» — от первой неудачи, событие — без момента обновления."""
    ripe = _make.FakeRipe()
    ripe.down = True
    st = _make.stand_tg(tmp_path, pair=_make.pair(serving=True), net=ripe,
                        settings={telegram_model.POOL_ASNS.key: [AS_A]})
    _due_tick(st)
    assert st.api.pool().stale is False, "свежая пара с первой неудачей показана «давно не обновлялось»"
    _down_ticks(st, 2)
    (stale,) = st.events.of("evt_channel_pool_stale")
    assert "since" not in stale.fields and st.api.pool().fetched_at is None


def test_without_a_pair_the_first_failure_mark_is_dropped(tmp_path):
    """Пара распалась — отметка первой неудачи снимается: у новой пары застой не начнётся с неудач прежней."""
    ripe = _make.FakeRipe()
    ripe.down = True
    p = _make.pair(serving=True)
    st = _make.stand_tg(tmp_path, pair=p, net=ripe, settings={telegram_model.POOL_ASNS.key: [AS_A]})
    _due_tick(st)
    _down_ticks(st, 1)
    p.reset("paired").answer("paired", False)
    st.clock.shift(hours=40)
    st.tick("channels.telegram.pool")
    p.reset("paired").answer("paired", True)
    _down_ticks(st, 1)
    assert st.events.of("evt_channel_pool_stale") == [], "застой новой пары начался с неудач прежней"
