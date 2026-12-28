"""Такт монитора в покое: каждый факт такта и снимка читается один раз — дальше идёт прочитанное; запись замера —
только когда он изменился по существу, а не моментом, температурой или тем, чем доказан выход наружу.

Цена ошибки: второе чтение того же у службы хоста на каждом такте — шлюз в покое держит службу хоста занятой, а
экраны этого не показывают; запись замера на каждом такте (в нём меняется только изменчивое) изнашивает карту
памяти шлюза.
"""
from __future__ import annotations

import itertools
from collections import Counter

from awgbot.agent.gw.mon.store import Store
from awgbot.agent.kernel.state import State

from ._make import PUSH, chk, mon_stand, restart, tick, ticks, warm

# чтения такта у соседей, каждое из которых — факт службы хоста или его готовый итог
TICK_READS = ("gw.host.probe", "gw.host.observed", "gw.sshaccess.follow", "gw.lan.observe", "gw.svc.observe",
              "gw.own.observe", "health.taken", "health.observed", "health.hardware", "gw.channel.traffic")
PUSH_READS = ("gw.host.env", "gw.host.plumbing", "gw.cfg.prints", "health.boot",
              "updates.installed")
BROKEN = (chk("guard", True), chk("chains", False), chk("ip_forward", True))


def _egress(h):
    return next(c for c in h.checks if c.code == "egress")


def test_an_idle_tick_reads_each_fact_once_and_hands_the_probe_on(tmp_path):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    host = len(scene.host.calls)
    tick(st, scene)
    got = Counter(scene.ops())
    assert {op: got[op] for op in TICK_READS} == {op: 1 for op in TICK_READS}, f"чтения такта: {dict(got)}"
    assert "gw.host.env" not in got, "такт перечитал строки юнита, которые обход уже прочёл"
    (probe,) = [a["probe"] for a in scene.args_of("gw.host", "observed")]
    assert [a["probe"] for a in scene.args_of("gw.lan", "observe")] == [probe]
    for who in ("gw.sshaccess", "gw.svc", "gw.own"):
        step = "follow" if who == "gw.sshaccess" else "observe"
        assert [a["probe"] for a in scene.args_of(who, step)] == [probe], f"{who} получил не обход этого такта"
    assert scene.args_of("gw.own", "tick") == [{"lan_mode": True}], "режим VPN-транзита обхода не дошёл до шага списков"
    assert len(scene.host.calls) == host, "статика железа перечитана в пределах срока кэша"


def test_the_snapshot_reads_each_of_its_fields_once(tmp_path):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    st.tick(PUSH)
    got = Counter(scene.ops())
    assert {op: got[op] for op in PUSH_READS} == {op: 1 for op in PUSH_READS}, f"чтения снимка: {dict(got)}"
    assert "gw.host.link" not in got, "поля прежнего обхода не доказывают живой адрес сервера"


# ── изменчивое не пишется ────────────────────────────────────────────────────

def test_volatile_values_between_ticks_commit_nothing_and_a_changed_verdict_commits_once(tmp_path):
    """Температура, мс пробы и способ доказательства выхода наружу меняются от такта к такту — записи нет; вердикт
    проверки сменился — одна. (Возраст рукопожатия линка здесь не двигается: проверку `link` даёт `gw.host` — его
    сторожат обход `gw.host` и стенд пары.)"""
    step = itertools.count()
    # монотонные часы ускоряются с каждым вопросом: две пробы подряд дают разные мс
    st, scene = mon_stand(tmp_path, settings={"app.gateway.egress_idle_multiplier": 0},
                          monotonic=lambda: next(step) ** 2 * 0.001)
    warm(st, scene)
    tick(st, scene)                                              # серии тревог набраны
    before = st.kernel.commits
    shown = []
    for i in range(8):
        scene.temp_mc = 50_000 + 137 * i
        if i >= 4 and i % 2:
            scene.tx += 1 << 20                                  # выход доказан трафиком, а не пробой
        tick(st, scene)
        note = _egress(st.api.state()).note
        shown.append((None if note is None else note.code, None if note is None else note.number,
                      st.api.hardware().temp_mc))
    assert st.kernel.commits == before, f"изменчивое переписало замер: {st.kernel.commits - before} записей"
    probes = [ms for code, ms, _ in shown if code == "by_probe"]
    assert len(probes) >= 4 and len(set(probes)) == len(probes), f"мс проб не менялись — сторож пуст: {shown}"
    assert len({t for *_, t in shown}) == len(shown), f"температура не менялась: {shown}"
    assert {code for code, *_ in shown} == {"by_probe", "by_traffic"}, f"способ не менялся: {shown}"
    scene.checks = BROKEN
    tick(st, scene)
    assert st.kernel.commits - before == 1, "сменившийся вердикт не записан одной транзакцией"


def test_the_stored_record_has_no_egress_note_and_the_process_keeps_it(tmp_path):
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    stored = Store(st.kernel, clock=st.clock).health()
    assert stored is not None
    assert _egress(stored).note is None, "пояснение выхода наружу попало в запись"
    kept = _egress(st.api.state()).note
    assert kept is not None and kept.code == "by_probe", "процесс потерял пояснение своего замера"


def test_after_quiet_ticks_the_state_is_the_measure_of_the_process_not_a_live_one(tmp_path):
    """Запись не переписывалась дольше двух тактов, а такты шли: замер свеж — по моменту замера, не записи."""
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    ticks(st, scene, 4)
    scene.clear()
    got = st.api.state()
    assert "gw.host.probe" not in scene.ops(), "свежий замер процесса принят за устаревший — снят живьём"
    assert got.fresh is True and got.at == scene.clock.moment()


def test_a_rolled_back_measure_is_not_given_as_fresh(tmp_path):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    scene.checks = BROKEN

    def boom(_args) -> None:
        raise RuntimeError("DUMMY")
    scene.listeners[("health", "alert_streak")] = boom           # внутри транзакции записи монитора
    try:
        tick(st, scene)
    except RuntimeError:
        pass
    del scene.listeners[("health", "alert_streak")]
    chains = next(c for c in st.api.state().checks if c.code == "chains")
    assert chains.ok is True, "откаченный замер отдан как последний"


def test_hardware_lives_in_the_process_and_is_unknown_after_a_restart(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.temp_mc = 61_000
    tick(st, scene)
    assert st.api.hardware().temp_mc == 61_000
    assert State(st.kernel, "st_gw_mon", owner="gw.mon").get("hardware") is None, "железо записано на диск"
    hw = restart(st, scene).api.hardware()
    assert (hw.temp_mc, hw.power, hw.smart) == (None, None, None), "железо прошлого процесса выдано как замер"


def test_the_snapshot_egress_ages_from_the_last_measure_of_the_process(tmp_path):
    """Больше суток без изменений замера: запись старше суток, а процесс мерил только что — вердикт едет; после
    перезапуска до первого такта процесс не мерил — «не знаю»."""
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    tick(st, scene, minutes=13 * 60)
    tick(st, scene, minutes=13 * 60)
    st.tick(PUSH)
    assert scene.snapshots()[-1].egress_ok is True, "вердикт свежего замера сочтён суточным"
    restart(st, scene).tick(PUSH)
    assert scene.snapshots()[-1].egress_ok is None
