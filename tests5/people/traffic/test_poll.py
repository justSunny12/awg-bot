"""Такт опроса: счётчики ядра через `peers.show` — в месяц и период устройства.

Цена ошибки: откат счётчика (перезапуск AWG), перезагрузка хоста или новый пир после смены ключей,
принятые за «новое − база», теряют трафик — предел не срабатывает; отказ службы хоста или пропавший на
один опрос пир, прочитанные как «счётчик ноль», обнуляют базу — следующий опрос засчитывает весь счётчик
второй раз; сбой чтения одного интерфейса срывает весь такт — никто не считается; неизменные счётчики
шлются второму серверу пары каждые пять минут.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefusal, HostRefused
from awgbot.proto.errors import ApiError

from ._make import moment


def _deltas(w, device):
    return [d for call in w.replica.calls_of("noted") for d in call["rows"] if d.device == device]


def test_the_first_poll_lays_the_base_and_the_next_adds_the_difference(w):
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 0, 0)
    w.poll()
    w.counters(d, 600, 200)
    w.poll()
    u = w.traffic.of_device(d)
    assert (u.month.rx, u.month.tx) == (600, 200), "прирост между опросами не лёг в месяц"
    assert (u.period.rx, u.period.tx) == (600, 200), "прирост не лёг в период подписки"


def test_a_peer_first_seen_with_counters_only_lays_its_base(w):
    """Записи без базы первое показание — только база: что накопилось до опроса, в месяц не идёт."""
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 500, 300)
    w.poll()
    assert w.month(d) == (0, 0), "первое показание пира без базы засчитано в месяц"
    w.counters(d, 600, 350)
    w.poll()
    assert w.month(d) == (100, 50)


def test_the_difference_adds_up_over_several_polls(w):
    p = w.user(700)
    d = w.dev(p)
    for rx in (0, 100, 250, 1000):
        w.counters(d, rx, rx // 2)
        w.poll()
    assert w.month(d) == (1000, 500)


def test_a_counter_that_fell_counts_its_whole_value(w):
    """Перезапуск AWG без перезагрузки хоста: показание меньше базы — всё текущее значение — прирост."""
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 0, 0)
    w.poll()
    w.counters(d, 5000, 5000)
    w.poll()
    w.counters(d, 300, 5100)
    w.poll()
    assert w.month(d) == (5300, 5100), "откат счётчика принят за отрицательный прирост или потерян"


@pytest.mark.parametrize("after", [700, 1500], ids=["below_base", "above_base"])
def test_after_a_reboot_the_whole_counter_counts(w, after):
    """Номер загрузки другой: база прежней загрузки — нулём, даже если новый счётчик её перерос."""
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 0, 0)
    w.poll()
    w.counters(d, 1000, 400)
    w.poll()
    w.health.reboot()
    w.counters(d, after, 50)
    w.poll()
    assert w.month(d) == (1000 + after, 450), "после перезагрузки засчитано «новое − база» прежней загрузки"
    w.counters(d, after + 10, 60)
    w.poll()
    assert w.month(d) == (1000 + after + 10, 460), "после перезагрузки следующий опрос снова считает с нуля"


def test_a_device_unseen_at_the_reboot_poll_gets_a_zero_base(w):
    """Пира не было на первом опросе после загрузки: позже его счётчик не сравнивается с базой прежней загрузки."""
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 0, 0)
    w.poll()
    w.counters(d, 1000, 1000)
    w.poll()
    w.health.reboot()
    w.wg.gone(w.pub(d))
    w.poll()
    w.counters(d, 1500, 1200)
    w.poll()
    assert w.month(d) == (2500, 2200)


def test_an_unread_boot_is_not_a_reboot_and_does_not_fail_the_poll(w):
    """Не узнать номер загрузки ≠ «перезагрузился»: прирост считается по базе, такт не срывается."""
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 0, 0)
    w.poll()
    w.counters(d, 1000, 1000)
    w.poll()
    w.health.api.reset("boot").raises("boot", HostRefused(HostRefusal(op="host.boot", code="failed", why="read",
                                                                      detail="DUMMY")))
    w.counters(d, 1600, 1100)
    w.poll()
    assert w.month(d) == (1600, 1100), "отказ чтения загрузки принят за перезагрузку"


def test_a_new_peer_after_rekey_counts_from_zero(w):
    """Смена ключей ставит новый пир с нулевыми счётчиками: база прежнего ключа к нему не относится."""
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 0, 0)
    w.poll()
    w.counters(d, 1000, 0)
    w.poll()
    old = w.pub(d)
    w.admin()
    with w.admin_acts():
        w.devices.rekey(d)
    assert w.pub(d) != old, "ключи не перевыпущены — тест ничего не проверяет"
    w.wg.gone(old)
    w.counters(d, 1500, 0)                                # новый пир успел перерасти базу прежнего
    w.poll()
    assert w.month(d) == (2500, 0), "счёт нового пира урезан базой прежнего ключа"


def test_a_peer_missing_for_a_poll_is_not_a_zero(w):
    """Пира нет в выводе одного опроса — его счётчики не обнуляются и база не теряется."""
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 0, 0)
    w.poll()
    w.counters(d, 1000, 100)
    w.poll()
    w.wg.gone(w.pub(d))
    w.poll()
    assert w.month(d) == (1000, 100), "пропавший пир обнулил месяц"
    w.counters(d, 1200, 150)                               # пир вернулся с теми же счётчиками ядра
    w.poll()
    assert w.month(d) == (1200, 150), "вернувшийся пир засчитан целиком второй раз"


def test_a_peer_put_back_with_fresh_counters_counts_them_whole(w):
    """Стёртый руками пир сервер ставит заново — счётчики ядра с нуля: показание ниже базы — всё в прирост."""
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 0, 0)
    w.poll()
    w.counters(d, 5000, 0)
    w.poll()
    w.wg.gone(w.pub(d))
    w.poll()
    w.counters(d, 40, 0)
    w.poll()
    assert w.month(d) == (5040, 0)


def test_an_unreadable_interface_is_skipped_and_its_peers_wait(w):
    """Отказ `peers.show` — не «пиров нет»: такт проходит, счётчики интерфейса ждут следующего опроса."""
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 0, 0)
    w.poll()
    w.counters(d, 1000, 0)
    w.poll()
    w.wg.refuse()
    w.counters(d, 1500, 0)
    w.poll()                                              # такт не срывается
    assert w.month(d) == (1000, 0), "нечитаемый интерфейс что-то записал"
    w.wg.heal()
    w.counters(d, 1700, 0)
    w.poll()
    assert w.month(d) == (1700, 0), "после отказа база потеряна: прирост засчитан неверно"


def test_an_unread_interface_does_not_stop_the_others(w):
    """Окно переезда: второй интерфейс не прочитался — устройства основного считаются."""
    p = w.user(700)
    d = w.dev(p)
    w.wg.moving = True
    from ..devices._make import NEXT
    w.wg.refuse(NEXT)
    w.counters(d, 0, 0)
    w.poll()
    w.counters(d, 300, 0)
    w.poll()
    assert w.month(d) == (300, 0)


def test_a_peer_without_a_device_is_not_counted_and_does_not_fail_the_poll(w):
    from ..users._make import key
    p = w.user(700)
    d = w.dev(p)
    w.wg.put(key(0x71), 999, 999)
    w.counters(d, 0, 0)
    assert w.poll().online == 0
    assert w.month(d) == (0, 0)


def test_a_device_without_any_poll_reads_as_zeros_without_a_limit(w):
    """Строки счётчиков ленивые: устройства, которого опрос не видел, — нули, предела нет."""
    p = w.user(700)
    d = w.dev(p)
    u = w.traffic.of_device(d)
    assert (u.device, u.limit, u.profile_limit) == (d, 0, 0)
    assert (u.month.rx, u.month.tx, u.period.rx, u.period.tx) == (0, 0, 0, 0)
    assert (u.last_handshake, u.online) == (None, False)


def test_the_profile_month_sums_its_devices(w):
    p = w.user(700)
    a, b = w.dev(p, "A"), w.dev(p, "B")
    w.use(a, 100)
    w.use(b, 250)
    u = w.traffic.month(p)
    assert (u.profile, u.month.rx, u.month.tx) == (p, 350, 0)
    assert [x.device for x in w.traffic.of_devices(p)] == [x.id for x in w.devices.of_profile(p)], \
        "трафик устройств не в порядке списка устройств"


def test_reads_of_missing_targets_refuse(w):
    with pytest.raises(ApiError) as e:
        w.traffic.of_device(999)
    assert (e.value.name, e.value.data.get("why")) == ("failed", "no_device")
    with pytest.raises(ApiError) as e:
        w.traffic.month(999)
    assert (e.value.name, e.value.data.get("why")) == ("failed", "no_profile")


# ── журнал пары ──────────────────────────────────────────────────────────────

def test_the_poll_delta_goes_to_the_pair_journal(w):
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 0, 0)
    w.poll()
    hs = moment(w.clock.now())
    w.counters(d, 600, 200, hs)
    w.poll()
    got = _deltas(w, d)
    assert [(x.rx, x.tx, x.rf_rx, x.rf_tx) for x in got if x.rx or x.tx] == [(600, 200, 0, 0)], \
        "второй сервер пары получил не тот прирост"


def test_unchanged_counters_send_no_delta(w):
    p = w.user(700)
    d = w.dev(p)
    w.counters(d, 0, 0)
    w.poll()
    w.counters(d, 600, 200)
    w.poll()
    before = len([x for x in _deltas(w, d) if x.rx or x.tx])
    w.clock.shift(minutes=5)
    w.poll()
    assert len([x for x in _deltas(w, d) if x.rx or x.tx]) == before, "тот же счётчик ушёл приростом ещё раз"


# ── отметки связи ────────────────────────────────────────────────────────────

def test_the_handshake_is_kept_and_read(w):
    p = w.user(700)
    a, b = w.dev(p, "A"), w.dev(p, "B")
    hs = moment(w.clock.now())
    w.counters(a, 1, 1, hs)
    w.counters(b, 1, 1)
    w.poll()
    got = {h.device: h.at for h in w.traffic.handshakes([a, b])}
    assert got == {a: hs, b: None}
    assert w.traffic.of_device(a).last_handshake == hs


def test_a_peer_without_a_handshake_does_not_erase_the_kept_one(w):
    p = w.user(700)
    d = w.dev(p)
    hs = moment(w.clock.now())
    w.counters(d, 1, 1, hs)
    w.poll()
    w.clock.shift(minutes=5)
    w.counters(d, 2, 2, None)
    w.poll()
    assert w.traffic.of_device(d).last_handshake == hs, "пустое рукопожатие затёрло отметку связи"


# ── пара переезда ────────────────────────────────────────────────────────────

def test_a_migration_pair_reads_as_one_device_with_the_sum(w):
    from ..devices._make import NEXT
    w.wires.window()
    w.window.open()
    w.wg.moving = True
    p = w.user(700)
    d = w.dev(p)
    pair = [x.id for x in w.devices.pair(d)]
    assert len(pair) == 2, "двойник не родился — тест ничего не проверяет"
    twin = pair[1]
    w.counters(d, 0, 0)
    w.wg.put(w.pub(twin), 0, 0, iface=NEXT)
    w.poll()
    w.counters(d, 100, 0)
    w.wg.put(w.pub(twin), 50, 0, iface=NEXT)
    w.poll()
    u = w.traffic.of_device(d)
    assert (u.month.rx, u.month.tx) == (150, 0), "расход пары переезда — не суммой записей"
