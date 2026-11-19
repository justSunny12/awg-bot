"""Серии тревог монитора: линк, выход наружу, обвязка, VPN-транзит, ядра, питание, температура.

Тревога серии выпускается, когда серия плохих замеров дошла до своей длины, и повторяется каждым тактом, пока её
доставка не «взвела» серию (`gw.mon.streak_armed`); отбой — серией нормы при взведённой, до доставки отбоя
(`gw.mon.streak_disarmed`). Первый замер процесса идёт в счёт, счётчики лежат в базе и переживают перезапуск; замера
нет — счётчики стоят.

Цена ошибки: «взведено» до доставки — тревога, не дошедшая при лежащей сети, не повторится, а первым словом придёт
отбой; без «взведено» по доставке — тревога каждые три минуты; два сообщения об одной беде (выход наружу в перечне
обвязки); мягкая группа — «обвязка неисправна» с громким звуком из-за свежих списков; «не проверено» — авария
среди ночи; первый замер вне счёта или серия заново после перезапуска агента — о лежащем линке или выходе наружу
узнают на такт позже, а при перезапусках по кругу — никогда.
"""
from __future__ import annotations

from typing import Callable

import pytest

from awgbot.agent.gw.mon.model import Note

from ._make import ARMED, DISARMED, PERIOD_MIN, STATIC_MIN, ack, chk, mon_stand, refusal, restart, tick, ticks, warm

SET = {"app.gateway.egress_idle_multiplier": 0}                # выход наружу — пробой каждого такта
# ядра без модуля — статика: монитор перечитывает её не чаще раза в 45 минут, такты этой серии — реже срока кэша
EVERY = {"kernels": STATIC_MIN}


def _bad_link(s): s.link_state = "dead"
def _good_link(s): s.link_state = "alive"
def _bad_egress(s): s.net.ok = False
def _good_egress(s): s.net.ok = True
def _bad_plumbing(s): s.checks = (chk("guard", True), chk("chains", False, note=Note("missing", names=("gw_fwd",))))
def _good_plumbing(s): s.checks = (chk("guard", True), chk("chains", True))
def _bad_lan(s): s.lan_checks = (chk("transit", False, "lan"),)
def _good_lan(s): s.lan_checks = (chk("transit", True, "lan"),)
def _bad_kernels(s): s.missing = ("6.12.1-DUMMY",)
def _good_kernels(s): s.missing = ()
def _bad_power(s): s.throttled = 0x1 | 0x10000
def _good_power(s): s.throttled = 0
def _bad_temp(s): s.temp_mc = 82_000
def _good_temp(s): s.temp_mc = 50_000


SERIES: dict[str, tuple[Callable, Callable, str, str, str]] = {
    "link": (_bad_link, _good_link, "evt_gateway_link_down", "loud", "evt_gateway_link_up"),
    "egress": (_bad_egress, _good_egress, "evt_gateway_uplink_down", "", "evt_gateway_uplink_up"),
    "plumbing": (_bad_plumbing, _good_plumbing, "evt_gateway_plumbing_broken", "", "evt_gateway_plumbing_restored"),
    "lan": (_bad_lan, _good_lan, "evt_gateway_transit_broken", "", "evt_gateway_transit_restored"),
    "kernels": (_bad_kernels, _good_kernels, "evt_health_kernel_module_missing", "",
                "evt_health_kernel_module_restored"),
    "power": (_bad_power, _good_power, "evt_health_power_low", "", "evt_health_power_restored"),
    "temp": (_bad_temp, _good_temp, "evt_health_overheat", "", "evt_health_overheat_cleared"),
}


# что законно сопровождает серию: ядро без модуля — ещё и непрошедшая строка «модуль» обвязки (своя серия, её тест ниже)
ALONGSIDE: dict[str, frozenset[str]] = {
    "kernels": frozenset({"evt_gateway_plumbing_broken", "evt_gateway_plumbing_restored"}),
}


def _kinds(st, series: str) -> list[tuple[str, str]]:
    return [(k, v) for k, v in st.events.kinds() if k not in ALONGSIDE.get(series, frozenset())]


@pytest.mark.parametrize("series", list(SERIES))
def test_one_alarm_per_trouble_and_one_recovery_each_armed_by_its_delivery(tmp_path, series):
    bad, good, alarm, variant, clear = SERIES[series]
    m = EVERY.get(series, PERIOD_MIN)
    st, scene = mon_stand(tmp_path, settings=SET)
    warm(st, scene)
    bad(scene)
    tick(st, scene, m)
    assert _kinds(st, series) == [], f"{series}: тревога раньше серии"
    tick(st, scene, m)
    assert _kinds(st, series) == [(alarm, variant)], f"{series}: на длине серии — {st.events.kinds()}"
    tick(st, scene, m)
    assert _kinds(st, series) == [(alarm, variant)] * 2, f"{series}: не доставленная тревога не повторилась"
    fields = dict(st.events.of(alarm)[-1].fields)
    ack(st, ARMED, alarm, variant, fields)
    st.events.clear()
    ticks(st, scene, 2, m)
    assert _kinds(st, series) == [], f"{series}: взведённая доставкой тревога повторилась"
    good(scene)
    tick(st, scene, m)
    assert _kinds(st, series) == [], f"{series}: отбой раньше серии нормы"
    tick(st, scene, m)
    assert [k for k, _ in _kinds(st, series)] == [clear], f"{series}: отбой — {st.events.kinds()}"
    tick(st, scene, m)
    assert [k for k, _ in _kinds(st, series)] == [clear] * 2, f"{series}: не доставленный отбой не повторился"
    ack(st, DISARMED, clear, "", dict(st.events.of(clear)[-1].fields))
    st.events.clear()
    ticks(st, scene, 2, m)
    assert _kinds(st, series) == [], f"{series}: отбой повторился после доставки"


def test_a_norm_without_an_alarm_says_nothing(tmp_path):
    st, scene = mon_stand(tmp_path, settings=SET)
    ticks(st, scene, 5)
    assert st.events.kinds() == []


@pytest.mark.parametrize("series", list(SERIES))
def test_one_good_measurement_breaks_the_bad_streak(tmp_path, series):
    bad, good, *_ = SERIES[series]
    st, scene = mon_stand(tmp_path, settings=SET)
    warm(st, scene)
    for step in (bad, good, bad, good, bad):
        step(scene)
        tick(st, scene, EVERY.get(series, PERIOD_MIN))
    assert st.events.kinds() == [], f"{series}: серия не сброшена хорошим замером"


def test_the_series_actions_are_declared_and_eager(tmp_path):
    """У шлюза без бота и до /start подтверждать некому: действия исполняются при выпуске (`Ack.eager`)."""
    st, _ = mon_stand(tmp_path)
    for name in (ARMED, DISARMED):
        assert name in st.built.acks, f"действие {name} не объявлено ядру"
        assert st.built.acks[name].eager is True, f"{name} ждёт доставки и у шлюза без своего канала"


def test_the_first_measurement_of_the_process_counts(tmp_path):
    """Тревога выхода наружу приходит на втором такте процесса, а не на третьем."""
    st, scene = mon_stand(tmp_path, settings=SET)
    _bad_egress(scene)
    tick(st, scene)
    assert st.events.kinds() == [], "тревога раньше серии"
    tick(st, scene)
    assert st.events.kinds() == [("evt_gateway_uplink_down", "")], "первый замер процесса не засчитан в серию"


def test_a_short_streak_alarms_on_the_very_first_measurement(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.streak = 1
    _bad_plumbing(scene)
    tick(st, scene)
    assert [k for k, _ in st.events.kinds()] == ["evt_gateway_plumbing_broken"], "первый замер процесса не засчитан"


def test_after_a_restart_the_series_goes_on_from_the_stored_count(tmp_path):
    """Счётчики лежат в базе: длящаяся беда, начатая до перезапуска, дотягивает серию первым замером нового процесса."""
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    _bad_plumbing(scene)
    tick(st, scene)                                            # 1 из 2
    assert st.events.kinds() == []
    st2 = restart(st, scene)
    tick(st2, scene)                                           # 2 из 2 — первый замер нового процесса
    assert [k for k, _ in st2.events.kinds()] == ["evt_gateway_plumbing_broken"], \
        "первый замер нового процесса не продолжил серию"


def test_a_missing_module_is_also_a_plumbing_line(tmp_path):
    """Ядро без модуля — своя серия и непрошедшая строка «модуль» среди проверок обвязки (как прежде)."""
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    _bad_kernels(scene)
    ticks(st, scene, 2, STATIC_MIN)
    assert {k for k, _ in st.events.kinds()} == {"evt_health_kernel_module_missing", "evt_gateway_plumbing_broken"}
    (plumbing,) = st.events.of("evt_gateway_plumbing_broken")
    assert [c["code"] for c in plumbing.fields["checks"]] == ["module"]


def test_an_armed_series_survives_a_restart(tmp_path):
    """«Взведено» лежит в базе: перезапуск агента при длящейся беде не повторяет доставленную тревогу."""
    st, scene = mon_stand(tmp_path)
    scene.streak = 1
    warm(st, scene)
    _bad_plumbing(scene)
    tick(st, scene)
    (alarm,) = st.events.of("evt_gateway_plumbing_broken")
    ack(st, ARMED, alarm.kind, "", dict(alarm.fields))
    st.events.clear()
    st2 = restart(st, scene)
    ticks(st2, scene, 3)
    assert st2.events.kinds() == [], "доставленная тревога повторилась после перезапуска"


# ── линк ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("loud, variant", [(True, "loud"), (False, "calm")])
def test_the_link_alarm_takes_its_sound_from_the_setting(tmp_path, loud, variant):
    st, scene = mon_stand(tmp_path, settings={"app.gateway.link_alert_loud": loud})
    warm(st, scene)
    _bad_link(scene)
    ticks(st, scene, 2)
    assert st.events.kinds() == [("evt_gateway_link_down", variant)]


def test_the_sound_of_the_link_alarm_follows_a_changed_setting(tmp_path):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    st.conf.change("app.gateway.link_alert_loud", False)
    _bad_link(scene)
    ticks(st, scene, 2)
    assert st.events.kinds() == [("evt_gateway_link_down", "calm")]


@pytest.mark.parametrize("variant", ["loud", "calm"])
def test_both_variants_arm_the_one_link_series(tmp_path, variant):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    _bad_link(scene)
    ticks(st, scene, 2)
    ack(st, ARMED, "evt_gateway_link_down", variant, {})
    st.events.clear()
    ticks(st, scene, 2)
    assert st.events.kinds() == [], f"доставка варианта {variant} не взвела серию линка"


def test_the_link_streak_has_its_own_length(tmp_path):
    st, scene = mon_stand(tmp_path, settings={"app.gateway.link_alert_streak": 3})
    scene.streak = 1
    warm(st, scene)
    _bad_link(scene)
    ticks(st, scene, 2)
    assert st.events.kinds() == [], "серия линка взяла общую длину"
    tick(st, scene)
    assert [k for k, _ in st.events.kinds()] == ["evt_gateway_link_down"]


# (роль от сервера, есть ли другие шлюзы по словам сервера, нужен ли хвост «РФ-доступ не работает»)
RF = [("active", None, True), ("active", False, True), ("active", True, False), ("standby", False, False),
      (None, None, False)]


@pytest.mark.parametrize("role, standby, rf", RF)
def test_the_dead_link_alarm_names_rf_access_only_when_this_gateway_carries_it_alone(tmp_path, role, standby, rf):
    st, scene = mon_stand(tmp_path)
    scene.role, scene.standby = role, standby
    warm(st, scene)
    _bad_link(scene)
    ticks(st, scene, 2)
    (alarm,) = st.events.of("evt_gateway_link_down")
    assert bool(alarm.fields.get("rf_down")) is rf, f"роль {role}, другие шлюзы {standby}: {alarm.fields}"


@pytest.mark.parametrize("role, standby, rf", RF)
def test_the_egress_alarm_names_rf_access_only_when_this_gateway_carries_it_alone(tmp_path, role, standby, rf):
    st, scene = mon_stand(tmp_path, settings=SET)
    scene.role, scene.standby = role, standby
    warm(st, scene)
    _bad_egress(scene)
    ticks(st, scene, 2)
    (alarm,) = st.events.of("evt_gateway_uplink_down")
    assert bool(alarm.fields.get("rf_down")) is rf, f"роль {role}, другие шлюзы {standby}: {alarm.fields}"


# ── замера нет — счётчики стоят ──────────────────────────────────────────────

NONE: dict[str, Callable] = {
    "link": lambda s: setattr(s, "link_state", "unknown"),
    "kernels": lambda s: setattr(s, "kernels_total", None),
    "power": lambda s: setattr(s, "throttled", None),
    "temp": lambda s: setattr(s, "temp_mc", None),
}


def _restore(s) -> None:
    s.link_state, s.kernels_total, s.throttled, s.temp_mc = "alive", 2, 0, 50_000


@pytest.mark.parametrize("series", list(NONE))
def test_a_tick_without_a_measurement_neither_counts_nor_breaks_the_series(tmp_path, series):
    bad, good, alarm, variant, _ = SERIES[series]
    m = EVERY.get(series, PERIOD_MIN)
    st, scene = mon_stand(tmp_path, settings=SET)
    warm(st, scene)
    bad(scene)
    tick(st, scene, m)                                        # 1
    good(scene)
    NONE[series](scene)
    tick(st, scene, m)                                        # замера нет
    assert st.events.kinds() == [], f"{series}: «не узнать» засчитано бедой"
    _restore(scene)
    bad(scene)
    tick(st, scene, m)                                        # 2
    assert st.events.kinds() == [(alarm, variant)], f"{series}: такт без замера сбросил серию"


# ── что не тревога обвязки ───────────────────────────────────────────────────

def test_not_checked_is_no_alarm_whatever_its_group_or_heal_mark(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.streak = 1
    warm(st, scene)
    scene.checks = (chk("guard", None), chk("chains", None, heal=True), chk("ip_forward", None,
                                                                           note=Note("unread")))
    scene.ssh_checks = (chk("ssh_port", None, "ssh"), chk("ssh_filter", None, "ssh", heal=True))
    scene.svc_checks = (chk("smb_own", None, "svc"),)
    scene.own_checks = (chk("own_lists", None, "own"),)
    scene.lan_checks = (chk("transit", None, "lan", note=Note("first_tick")),)
    scene.rsv_checks = (chk("rsv_link", None, "rsv"),)
    ticks(st, scene, 4)
    assert st.events.kinds() == [], "«не проверено» подняло тревогу"


@pytest.mark.parametrize("group, code", [("svc", "smb_own"), ("own", "own_lists"), ("rsv", "rsv_link")])
def test_a_broken_soft_group_without_a_series_raises_nothing(tmp_path, group, code):
    st, scene = mon_stand(tmp_path)
    scene.streak = 1
    warm(st, scene)
    setattr(scene, {"svc": "svc_checks", "own": "own_checks", "rsv": "rsv_checks"}[group], (chk(code, False, group),))
    ticks(st, scene, 4)
    assert st.events.kinds() == [], f"мягкая группа {group} подняла тревогу"


def test_a_broken_transit_is_its_own_series_not_the_plumbing(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.streak = 1
    warm(st, scene)
    scene.lan_checks = (chk("transit", False, "lan"), chk("resolver", False, "lan"))
    tick(st, scene)
    assert [k for k, _ in st.events.kinds()] == ["evt_gateway_transit_broken"]
    (alarm,) = st.events.of("evt_gateway_transit_broken")
    assert [c["code"] for c in alarm.fields["checks"]] == ["transit", "resolver"]


def test_a_dead_egress_alone_is_the_egress_alarm_only(tmp_path):
    """Одна беда — одно сообщение: выход наружу больше не неисправность обвязки (Г-19)."""
    st, scene = mon_stand(tmp_path, settings=SET)
    warm(st, scene)
    _bad_egress(scene)
    ticks(st, scene, 4)
    assert {k for k, _ in st.events.kinds()} == {"evt_gateway_uplink_down"}


def test_another_broken_check_raises_the_plumbing_alarm_without_the_egress_line(tmp_path):
    st, scene = mon_stand(tmp_path, settings=SET)
    warm(st, scene)
    _bad_egress(scene)
    _bad_plumbing(scene)
    ticks(st, scene, 2)
    kinds = {k for k, _ in st.events.kinds()}
    assert kinds == {"evt_gateway_uplink_down", "evt_gateway_plumbing_broken"}
    (plumbing,) = st.events.of("evt_gateway_plumbing_broken")
    lines = [c["code"] for c in plumbing.fields["checks"]]
    assert lines == ["chains"], f"в тревоге обвязки: {lines}"


def test_the_plumbing_alarm_names_at_most_three_broken_checks(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.streak = 1
    warm(st, scene)
    scene.checks = (chk("guard", False), chk("chains", False), chk("ip_forward", False, note=Note("off")),
                    chk("unit", False), chk("forward_policy", False), chk("masq_isolation", True))
    tick(st, scene)
    (alarm,) = st.events.of("evt_gateway_plumbing_broken")
    lines = alarm.fields["checks"]
    assert len(lines) == 3 and [c["code"] for c in lines] == ["guard", "chains", "ip_forward"]
    assert lines[2].get("note") == "off", "код пояснения проверки потерян"


def test_the_plumbing_alarm_carries_the_note_data_of_the_check(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.streak = 1
    warm(st, scene)
    scene.checks = (chk("chains", False, note=Note("missing", names=("gw_fwd", "gw_nat"))),)
    tick(st, scene)
    (alarm,) = st.events.of("evt_gateway_plumbing_broken")
    (line,) = alarm.fields["checks"]
    assert line["code"] == "chains" and line["note"] == "missing" and "gw_fwd" in line["names"] \
        and "gw_nat" in line["names"]


def test_a_check_that_heals_itself_is_not_a_problem(tmp_path):
    """Проверка SSH-доступа с пометкой «перевыставится сама» в счёт проблем не идёт."""
    st, scene = mon_stand(tmp_path)
    scene.streak = 1
    warm(st, scene)
    scene.ssh_checks = (chk("ssh_port", False, "ssh", heal=True, note=Note("not_on_port", number=2222)),)
    tick(st, scene)
    assert st.api.state().problems == 0, "проверка, которая перевыставится сама, посчитана проблемой"


def test_the_overheat_alarm_names_whole_degrees_and_follows_the_threshold(tmp_path):
    st, scene = mon_stand(tmp_path, settings={"app.gateway.temp_alert_c": 85})
    warm(st, scene)
    _bad_temp(scene)                                           # 82 °C
    ticks(st, scene, 3)
    assert st.events.kinds() == [], "82 °C при пороге 85 — перегрев"
    st.conf.change("app.gateway.temp_alert_c", 80)
    ticks(st, scene, 2)
    (alarm,) = st.events.of("evt_health_overheat")
    assert alarm.fields == {"temperature": 82}


def test_the_power_alarm_names_the_bits_now_and_its_streak_is_short(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.streak = 5                                           # общая длина серии питанию не указ
    warm(st, scene)
    _bad_power(scene)
    ticks(st, scene, 2)
    (alarm,) = st.events.of("evt_health_power_low")
    assert alarm.fields == {"flags": ["under_voltage"]}


def test_power_bits_seen_only_since_boot_are_not_low_power_now(tmp_path):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    scene.throttled = 0x50000                                  # недонапряжение и троттлинг — только с загрузки
    ticks(st, scene, 4)
    assert st.events.of("evt_health_power_low") == []


def test_the_kernels_alarm_names_the_kernels_without_the_module(tmp_path):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    scene.missing = ("6.12.1-DUMMY", "6.12.2-DUMMY")
    scene.kernels_total = 3
    ticks(st, scene, 2, STATIC_MIN)
    (alarm,) = st.events.of("evt_health_kernel_module_missing")
    assert alarm.fields == {"kernels": ["6.12.1-DUMMY", "6.12.2-DUMMY"]}


@pytest.mark.parametrize("clear", ["evt_gateway_uplink_up", "evt_gateway_transit_restored"])
def test_recoveries_name_the_gateway_host(tmp_path, clear):
    series = {"evt_gateway_uplink_up": "egress", "evt_gateway_transit_restored": "lan"}[clear]
    bad, good, alarm, variant, _ = SERIES[series]
    st, scene = mon_stand(tmp_path, settings=SET)
    warm(st, scene)
    bad(scene)
    ticks(st, scene, 2)
    ack(st, ARMED, alarm, variant, dict(st.events.of(alarm)[-1].fields))
    good(scene)
    ticks(st, scene, 2)
    (back,) = st.events.of(clear)
    assert isinstance(back.fields["host"], str) and back.fields["host"], "отбой без имени машины шлюза"


# ── служба хоста молчит — не норма ───────────────────────────────────────────

def _silent_plumbing(s) -> None:
    """Служба хоста не отвечает: все проверки обхода и SSH — «не проверено», железо не прочитано (модуль — из кэша
    статики)."""
    s.checks = (chk("guard", None, note=Note("unread")), chk("chains", None, note=Note("unread")),
                chk("ip_forward", None, note=Note("unread")))
    s.ssh_checks = (chk("ssh_port", None, "ssh", note=Note("unread")),)
    s.health.reset("hardware").raises("hardware", refusal("health.hardware"))


def _silent_lan(s) -> None:
    """Строки юнита не прочитаны: `gw.lan.observe` отдал транзит непрочитанным."""
    s.lan_checks = (chk("transit", None, "lan", note=Note("unread")),)


SILENT = {"plumbing": _silent_plumbing, "lan": _silent_lan}


@pytest.mark.parametrize("series", list(SILENT))
def test_a_silent_host_for_a_whole_streak_is_no_recovery_of_an_armed_alarm(tmp_path, series):
    """Тревога взведена, служба хоста молчит `alert_streak` тактов и дольше — «снова в порядке» не приходит: ничего не
    узнано. Серия стоит, а не сброшена: ответившая служба хоста с нормой даёт отбой в свой срок."""
    bad, good, alarm, variant, clear = SERIES[series]
    st, scene = mon_stand(tmp_path, settings=SET)
    warm(st, scene)
    bad(scene)
    ticks(st, scene, scene.streak)
    assert [k for k, _ in st.events.kinds()] == [alarm]
    ack(st, ARMED, alarm, variant, dict(st.events.of(alarm)[-1].fields))
    st.events.clear()
    SILENT[series](scene)
    ticks(st, scene, scene.streak + 2)
    assert st.events.of(clear) == [], f"{series}: отбой по молчанию службы хоста"
    scene.health.reset("hardware").answer_with("hardware", lambda static=True: scene.hw(static))
    good(scene)
    scene.ssh_checks = (chk("ssh_port", True, "ssh"),)
    ticks(st, scene, scene.streak)
    assert [k for k, _ in st.events.kinds()] == [clear], f"{series}: после молчания отбой не пришёл в свой срок"


def test_one_known_plumbing_check_among_unread_ones_is_a_measurement(tmp_path):
    """Узнана хоть одна проверка группы и она прошла — это норма, как прежде (не «замера нет»)."""
    bad, _, alarm, variant, clear = SERIES["plumbing"]
    st, scene = mon_stand(tmp_path, settings=SET)
    warm(st, scene)
    bad(scene)
    ticks(st, scene, scene.streak)
    ack(st, ARMED, alarm, variant, dict(st.events.of(alarm)[-1].fields))
    st.events.clear()
    scene.checks = (chk("guard", True), chk("chains", None, note=Note("unread")))
    ticks(st, scene, scene.streak)
    assert [k for k, _ in st.events.kinds()] == [clear]


def test_a_transit_switched_off_is_still_a_norm_for_its_series(tmp_path):
    """VPN-транзит выключен — проверок группы нет: это норма (как прежде), взведённая тревога транзита снимается."""
    bad, _, alarm, variant, clear = SERIES["lan"]
    st, scene = mon_stand(tmp_path, settings=SET)
    warm(st, scene)
    bad(scene)
    ticks(st, scene, scene.streak)
    ack(st, ARMED, alarm, variant, dict(st.events.of(alarm)[-1].fields))
    st.events.clear()
    scene.lan_checks = ()
    ticks(st, scene, scene.streak)
    assert [k for k, _ in st.events.kinds()] == [clear]
