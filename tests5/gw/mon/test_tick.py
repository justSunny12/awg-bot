"""Такт монитора: порядок шагов модулей шлюза, транзакции (шаги соседей — свои, запись монитора — одна в конце), сбой
соседа, чтения `state`/`hardware`, `refresh`.

Цена ошибки: SSH-доступ, собранный до того, как он пошёл за портом, — проверка «sshd не на порту» висит красной до
следующего такта; шаг, ждущий службу хоста внутри общей транзакции, держит замок записи базы минуты (перевыставление
обвязки, задания помощников), и слова канала, действия бота, журнал транзакций обвязки получают «база занята»;
документ и копия настроек до записи фактов такта — серверу уходит вчерашнее; сорвавшийся замер отменяет лечение,
повтор документа и копию настроек; полтакта в базе после сбоя — счётчики серий без событий, которые они решили; один
молчащий сосед — у администратора пропадает вся панель здоровья.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.host.model import Healed, Stale
from awgbot.agent.gw.model import Note
from awgbot.agent.gw.mon.model import Health, Hardware, Power

from ._db import neighbour_write, other_write, scratch
from ._make import MODULE_TAG, PERIOD_MIN, STATIC_MIN, chk, codes, in_tx, mon_stand, refusal, tick, warm

OBSERVES = ("gw.lan.observe", "gw.svc.observe", "gw.own.observe")


# ── порядок ──────────────────────────────────────────────────────────────────

def test_the_tick_probes_first_and_ssh_follows_the_port_before_the_checks_are_gathered(tmp_path):
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    ops = scene.ops()
    assert ops[0] == "gw.host.unit", f"первый такт не спросил, запускается ли обвязка: {ops[:3]}"
    ops = ops[1:]                                 # замер — после этого вопроса
    assert ops[0] == "gw.host.probe", f"такт начался не с обхода обвязки: {ops[:3]}"
    assert ops.count("gw.host.probe") == 1, "обвязку обошли в такте дважды"
    follow = ops.index("gw.sshaccess.follow")
    for name in OBSERVES:
        assert name in ops, f"такт не собрал {name}"
        assert follow < ops.index(name), f"SSH-доступ пошёл за портом после {name}"


def test_ssh_and_transit_get_the_table_and_the_probe_of_this_tick(tmp_path):
    """Таблица одна на такт: второго чтения `awg_gw_guard` у соседей нет."""
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    (probe,) = [a for a in scene.args_of("gw.lan", "observe")]
    assert [a["probe"].table for a in scene.args_of("gw.sshaccess", "follow")] == [scene.table]
    assert probe["probe"].table == scene.table and probe["probe"].checks == scene.checks
    assert [a["probe"] for a in scene.args_of("gw.host", "observed")] == [probe["probe"]], \
        "в базу записан не тот обход, что видели соседи"


def test_the_facts_of_the_tick_are_written_before_ssh_follows(tmp_path):
    """SSH-доступ берёт подсети локальной сети из `gw.host.plumbing()` — факты обхода этого такта, записанные
    `observed`: позже записи шаг увидел бы подсети прошлого такта."""
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    ops = scene.ops()
    assert ops.index("gw.host.observed") < ops.index("gw.sshaccess.follow"), ops[:6]


def test_the_table_not_read_goes_to_ssh_as_none(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.table = None
    tick(st, scene)
    assert [a["probe"].table for a in scene.args_of("gw.sshaccess", "follow")] == [None]


WRITES = {"gw.host.observed", "health.observed"}           # одной записью на карту памяти
STEPS = (("gw.host", "probe"), ("health", "taken"), ("gw.host", "observed"), ("health", "observed"),
         ("gw.sshaccess", "follow"), ("gw.lan", "observe"),
         ("gw.svc", "observe"), ("gw.own", "observe"), ("health", "hardware"),
         ("gw.host", "heal"), ("gw.own", "tick"), ("gw.cfg", "tick"), ("gw.keep", "tick"))


def test_no_step_of_the_tick_runs_inside_a_transaction(tmp_path):
    """Шаги соседей пишут своими короткими транзакциями; монитор их общей транзакцией не оборачивает — и лечение,
    свои списки, документ и копия настроек после замера тоже идут вне транзакции. Внутри неё — только две записи без
    обращений к службе хоста: факты обхода и замер ресурсов хоста (`WRITES`)."""
    st, scene = mon_stand(tmp_path)
    where: dict[str, bool] = {}
    for who, op in STEPS:
        scene.listeners[(who, op)] = lambda _a, k=f"{who}.{op}": where.__setitem__(k, in_tx(st))
    tick(st, scene)
    assert set(where) == {f"{w}.{o}" for w, o in STEPS}, f"такт обошёл не все шаги: {sorted(where)}"
    assert {k for k, v in where.items() if v} == WRITES, f"внутри транзакции: {[k for k, v in where.items() if v]}"


@pytest.mark.parametrize("who, op", [("gw.sshaccess", "follow"), ("gw.lan", "observe"), ("gw.svc", "observe"),
                                     ("gw.own", "observe"), ("health", "hardware"),
                                     ("gw.host", "heal"), ("gw.own", "tick"), ("gw.cfg", "tick")])
def test_another_thread_writes_while_a_step_waits_for_the_host(tmp_path, who, op):
    """`gw.host.observed` уже записал факты такта; пока следующий шаг ждёт службу хоста (перевыставление обвязки до
    90 с, задание полного списка до 150 с, разрешение имён), другой поток пишет в базу без отказа «база занята»."""
    st, scene = mon_stand(tmp_path)
    scratch(st)
    scene.listeners[("gw.host", "observed")] = lambda _a: neighbour_write(st, "gw.host")
    got: list[str] = []
    scene.listeners[(who, op)] = lambda _a: got.append(other_write(st, "channel"))
    tick(st, scene)
    assert got == [""], f"запись другого потока, пока {who}.{op} ждёт службу хоста: {got}"


def test_after_the_measure_heal_then_own_lists_then_document_then_backup_of_settings(tmp_path):
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    ops = scene.ops()
    tail = [o for o in ops if o in ("gw.host.heal", "gw.own.tick", "gw.cfg.tick", "gw.keep.tick")]
    assert tail == ["gw.host.heal", "gw.own.tick", "gw.cfg.tick", "gw.keep.tick"], f"хвост такта: {tail}"
    heal = ops.index("gw.host.heal")
    assert heal > ops.index("gw.host.observed") and all(heal > ops.index(n) for n in OBSERVES)


def test_own_lists_are_reconciled_after_the_monitor_has_written(tmp_path):
    """Сверка своих списков (`gw.own.tick`) — после записи монитора: замер такта уже в базе, пока она ждёт помощника."""
    st, scene = mon_stand(tmp_path)
    seen: list[object] = []
    scene.listeners[("gw.own", "tick")] = lambda _a: seen.append(st.api.state())
    tick(st, scene)
    assert len(seen) == 1 and seen[0].at == scene.clock.moment(), "к сверке своих списков замер такта не записан"


@pytest.mark.parametrize("fail", ["observed", "egress"])
def test_a_failed_measure_does_not_cancel_the_steps_after_it(tmp_path, fail):
    """Замер сорвался (база занята дольше срока, сбой соседа вне его отказов) — лечение по обходу, свои списки,
    документ и копия настроек всё равно идут; срыв уходит планировщику после них."""
    import sqlite3
    st, scene = mon_stand(tmp_path)
    boom = sqlite3.OperationalError("database is locked")
    if fail == "observed":
        scene.gwhost.reset("observed").raises("observed", boom)
    else:
        scene.channel.reset("traffic").raises("traffic", boom)
    before = st.kernel.commits
    with pytest.raises(sqlite3.OperationalError):
        tick(st, scene)
    tail = [o for o in scene.ops() if o in ("gw.host.heal", "gw.own.tick", "gw.cfg.tick", "gw.keep.tick")]
    assert tail == ["gw.host.heal", "gw.own.tick", "gw.cfg.tick", "gw.keep.tick"], f"после срыва замера: {tail}"
    assert scene.args_of("gw.host", "heal") == [{"stale": scene.stale}]
    assert st.kernel.commits == before, "сорвавшийся замер записал полтакта"


def test_without_a_walk_there_is_no_healing_but_the_other_steps_go(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.gwhost.reset("probe").raises("probe", RuntimeError("DUMMY probe failed"))
    with pytest.raises(RuntimeError):
        tick(st, scene)
    ops = scene.ops()
    assert "gw.host.heal" not in ops, "обхода не было — а лечить пошли"
    assert [o for o in ops if o in ("gw.own.tick", "gw.cfg.tick", "gw.keep.tick")] == \
        ["gw.own.tick", "gw.cfg.tick", "gw.keep.tick"]


def test_heal_gets_what_the_probe_saw_diverged(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.stale = Stale(tg_missing=("149.154.160.0/20",), client_masq=True)               # type: ignore[arg-type]
    tick(st, scene)
    assert scene.args_of("gw.host", "heal") == [{"stale": scene.stale}]


def test_the_alarm_of_the_tick_is_already_committed_when_healing_starts(tmp_path):
    """Событие такта уходит после коммита — лечение обвязки (минуты юнита) его не задерживает."""
    st, scene = mon_stand(tmp_path)
    scene.streak = 1
    warm(st, scene)
    scene.checks = (chk("chains", False, note=Note("missing", names=("gw_fwd",))),)
    seen: list[list[str]] = []
    scene.listeners[("gw.host", "heal")] = lambda _a: seen.append([k for k, _ in st.events.kinds()])
    tick(st, scene)
    assert seen == [["evt_gateway_plumbing_broken"]], f"к началу лечения выпущено: {seen}"


def test_the_monitor_writes_its_measure_with_one_commit(tmp_path):
    """Запись самого монитора — проверки, серии и их события — одна транзакция (соседи стенда не пишут)."""
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    scene.checks = (chk("chains", False),)                       # тот же замер не пишется вовсе
    before = st.kernel.commits
    tick(st, scene)
    assert st.kernel.commits - before == 1, "запись монитора — не одна транзакция"


# ── запись монитора: сбой посреди ────────────────────────────────────────────

def test_a_failure_inside_the_tick_writes_nothing_and_the_next_tick_goes(tmp_path):
    """Серия длиной три: сбойный такт не засчитан — тревога приходит на третьем удачном плохом такте."""
    st, scene = mon_stand(tmp_path)
    scene.streak = 3
    warm(st, scene)
    bad = (chk("chains", False),)
    scene.checks = bad
    tick(st, scene)                                               # 1
    scene.gwhost.reset("observed").raises("observed", RuntimeError("DUMMY write failed"))
    try:
        tick(st, scene)                                           # сбой: не засчитан
    except RuntimeError:
        pass
    assert st.events.kinds() == [], "событие пережило откат такта"
    scene.gwhost.reset("observed").answer_with("observed", lambda probe: probe.link)
    tick(st, scene)                                               # 2
    assert st.events.kinds() == [], "откаченный такт засчитан в серию"
    tick(st, scene)                                               # 3
    assert [k for k, _ in st.events.kinds()] == ["evt_gateway_plumbing_broken"], "следующий такт не пошёл"


# ── сбой соседа не роняет такт ───────────────────────────────────────────────

OTHERS = {"gw.sshaccess": "ssh_port", "gw.lan": "transit", "gw.svc": "smb_own", "gw.own": "own_lists"}


def _break(scene, who: str, how: str) -> None:
    f, op = {"gw.sshaccess": (scene.sshaccess, "follow"), "gw.lan": (scene.lan, "observe"),
             "gw.svc": (scene.svc, "observe"), "gw.own": (scene.own, "observe"),
             "health": (scene.health, "hardware")}[who]
    f.reset(op)
    if how == "host":
        f.raises(op, refusal(op))
    else:
        f.refuse(op, "unavailable", {"via": "core", "op": op, "code": "failed", "why": "exit", "detail": "DUMMY"})


@pytest.mark.parametrize("how", ["host", "api"])
@pytest.mark.parametrize("who", ["gw.sshaccess", "gw.lan", "gw.svc", "gw.own", "health"])
def test_one_silent_neighbour_does_not_drop_the_tick_nor_the_other_checks(tmp_path, who, how):
    st, scene = mon_stand(tmp_path)
    _break(scene, who, how)
    tick(st, scene)
    got = st.api.state()
    assert isinstance(got, Health) and got.at == scene.clock.moment(), "такт не записан"
    present = set(codes(got.checks))
    for other, code in OTHERS.items():
        if other != who:
            assert code in present, f"сбой {who} унёс проверку {code}"
    assert {"chains", "egress"} <= present, "сбой соседа унёс обвязку или выход наружу"
    assert scene.ops()[-2:] == ["gw.cfg.tick", "gw.keep.tick"], "после сбоя соседа хвост такта не исполнен"


def test_a_silent_neighbour_raises_no_alarm_of_its_series(tmp_path):
    """Не прочитанный VPN-транзит — не замер: тревоги транзита нет, сколько бы тактов он ни молчал."""
    st, scene = mon_stand(tmp_path)
    scene.streak = 1
    warm(st, scene)
    _break(scene, "gw.lan", "host")
    for _ in range(3):
        tick(st, scene)
    assert st.events.kinds() == []


# ── чтения ───────────────────────────────────────────────────────────────────

def test_state_after_a_tick_carries_the_checks_of_every_module_and_the_egress(tmp_path):
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    scene.clear()
    got = st.api.state()
    assert got.fresh is True and got.at == scene.clock.moment()
    assert {"guard", "chains", "ip_forward", "ssh_port", "transit", "smb_own", "own_lists",
            "egress"} <= set(codes(got.checks))
    assert got.egress_ok is True and got.problems == 0
    assert "gw.host.probe" not in scene.ops(), "чтение свежего такта пошло к хосту"


def test_the_ip_forward_check_of_the_plumbing_is_shown_and_counted(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.checks = (chk("guard", True), chk("ip_forward", False, note=Note("off")))
    tick(st, scene)
    got = st.api.state()
    fwd = [c for c in got.checks if c.code == "ip_forward"]
    assert fwd and fwd[0].ok is False and fwd[0].note == Note("off"), "проверка пересылки ядра пропала с экрана"
    assert got.problems == 1


def test_state_older_than_two_ticks_is_taken_live_and_not_saved(tmp_path):
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    at = scene.clock.moment()
    scene.clock.shift(minutes=2 * PERIOD_MIN + 1)
    scene.clear()
    scene.checks = (chk("chains", False),)
    live = st.api.state()
    assert "gw.host.probe" in scene.ops(), "такт пропущен, а экран показал устаревшее"
    assert live.fresh is True and "chains" in codes(live.checks) and live.problems >= 1
    assert live.at != at


def test_state_not_older_than_two_ticks_is_the_last_tick(tmp_path):
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    at = scene.clock.moment()
    scene.clock.shift(minutes=2 * PERIOD_MIN - 1)
    scene.clear()
    got = st.api.state()
    assert got.at == at and "gw.host.probe" not in scene.ops()


def test_live_state_is_not_saved_for_the_next_show(tmp_path):
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    at = scene.clock.moment()
    scene.checks = (chk("chains", False),)
    live = st.api.state(live=True)
    assert live.problems == 1 and live.fresh is True
    again = st.api.state()
    assert again.at == at and again.problems == 0, "живое чтение сохранилось вместо такта"


def test_live_state_raises_no_alarm(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.streak = 1
    warm(st, scene)
    scene.checks = (chk("chains", False),)
    for _ in range(3):
        st.api.state(live=True)
    assert st.events.kinds() == []


def test_state_before_the_first_tick_is_taken_live(tmp_path):
    st, scene = mon_stand(tmp_path)
    got = st.api.state()
    assert isinstance(got, Health) and "gw.host.probe" in scene.ops()


def test_hardware_is_the_last_tick_with_power_bits_kernels_and_the_built_module(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.temp_mc, scene.throttled = 61_500, 0x1 | 0x40000          # недонапряжение сейчас; троттлинг с загрузки
    scene.missing, scene.kernels_total, scene.smart = ("6.12.1-DUMMY",), 3, "fail"
    tick(st, scene)
    scene.clear()
    hw = st.api.hardware()
    assert isinstance(hw, Hardware)
    assert (hw.temp_mc, hw.smart, hw.kernels_total, hw.kernels_missing) == (61_500, "fail", 3, ("6.12.1-DUMMY",))
    assert hw.power == Power(now=("under_voltage",), ever=("throttled",))
    assert (hw.module.version, hw.module.srcversion, hw.module.tag) == (scene.awg.version, scene.awg.srcversion,
                                                                         MODULE_TAG)
    assert hw.at == scene.clock.moment()
    assert "health.hardware" not in scene.ops(), "чтение железа пошло к хосту, а не к последнему такту"


def test_kernels_and_smart_are_static_for_45_minutes_while_temperature_and_power_follow_every_tick(tmp_path):
    """Статика (ядра без модуля, SMART, модуль) меняется руками и редко — перечитывается не чаще раза в 45 минут;
    температура и питание — каждым тактом: на них серии перегрева и питания."""
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    scene.missing, scene.kernels_total, scene.smart = ("6.12.1-DUMMY",), 3, "fail"
    scene.temp_mc, scene.throttled = 71_000, 0x1
    tick(st, scene)
    hw = st.api.hardware()
    assert hw.power is not None
    assert (hw.temp_mc, hw.power.now) == (71_000, ("under_voltage",)), "температура и питание — не этого такта"
    assert (hw.smart, hw.kernels_total, hw.kernels_missing) == ("ok", 2, ()), "статика перечитана раньше срока"
    tick(st, scene, STATIC_MIN)
    hw = st.api.hardware()
    assert (hw.smart, hw.kernels_total, hw.kernels_missing) == ("fail", 3, ("6.12.1-DUMMY",)), \
        "статика не перечитана по сроку"
    asked = [a.get("static", True) for a in scene.args_of("health", "hardware")]
    assert asked == [True, False, True], f"диск и ядра читались не раз в срок, а {asked}"


def test_hardware_values_not_read_are_none(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.temp_mc = scene.throttled = scene.smart = scene.kernels_total = None
    tick(st, scene)
    hw = st.api.hardware()
    assert (hw.temp_mc, hw.smart, hw.kernels_total) == (None, None, None)
    assert hw.power is None and hw.kernels_missing == ()


def test_no_power_word_and_a_clean_word_are_different_answers(tmp_path):
    """Слова питания нет (хост не одноплатник, прочитать нечем) — не «питание в порядке»: чистое слово — пустые
    коды, отсутствие слова — `None`; путать их значит сказать «питание ОК» о хосте, где его не спрашивали."""
    st, scene = mon_stand(tmp_path)
    scene.throttled = None
    tick(st, scene)
    assert st.api.hardware().power is None, "слова нет, а монитор сказал о питании"
    scene.throttled = 0
    tick(st, scene)
    clean = st.api.hardware().power
    assert clean is not None and clean == Power(now=(), ever=()), "чистое слово стало «слова нет»"


def test_hardware_before_the_first_tick_has_no_power_word(tmp_path):
    st, _scene = mon_stand(tmp_path)
    hw = st.api.hardware()
    assert hw.power is None and hw.temp_mc is None, "до первого такта питание выдано как известное"


# ── refresh ──────────────────────────────────────────────────────────────────

def test_refresh_takes_everything_live_saves_it_and_raises_no_alarm(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.streak = 1
    warm(st, scene)
    scene.checks = (chk("chains", False),)
    scene.missing = ("6.12.1-DUMMY",)
    got = st.api.refresh()
    assert isinstance(got, Health) and got.problems >= 1
    assert {"gw.host.probe", "health.hardware"} <= set(scene.ops())
    assert st.events.kinds() == [], "«Статус» выпустил тревогу"
    scene.clear()
    shown = st.api.state()
    assert shown.at == got.at and shown.problems == got.problems, "итог «Статуса» не сохранён для следующих показов"
    assert st.api.hardware().kernels_missing == ("6.12.1-DUMMY",)
    assert "gw.host.probe" not in scene.ops()


def test_refresh_does_not_move_the_series(tmp_path):
    """Серия длиной три: два «Статуса» между плохими тактами в счёт не идут."""
    st, scene = mon_stand(tmp_path)
    scene.streak = 3
    warm(st, scene)
    scene.checks = (chk("chains", False),)
    tick(st, scene)
    st.api.refresh()
    st.api.refresh()
    tick(st, scene)
    assert st.events.kinds() == [], "«Статус» засчитан в серию"
    tick(st, scene)
    assert [k for k, _ in st.events.kinds()] == ["evt_gateway_plumbing_broken"]


def test_refresh_reads_the_module_and_the_kernels_anew(tmp_path):
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    scene.missing = ("6.12.2-DUMMY",)
    scene.clear()
    st.api.refresh()
    assert "health.hardware" in scene.ops() and "health.awg_module" in scene.ops()
    assert st.api.hardware().kernels_missing == ("6.12.2-DUMMY",)


def test_a_route_healed_by_the_tick_is_told_once(tmp_path):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    scene.healed = Healed(policy=("rule",))
    tick(st, scene)
    assert [(e.kind, e.fields) for e in st.events.of("evt_gateway_tg_route_healed")] == \
        [("evt_gateway_tg_route_healed", {"rules": ["rule"]})]
    scene.healed = Healed()
    tick(st, scene)
    assert len(st.events.of("evt_gateway_tg_route_healed")) == 1, "пустое лечение снова сказано"


def test_reasserting_without_policy_parts_is_not_a_route_note(tmp_path):
    st, scene = mon_stand(tmp_path)
    warm(st, scene)
    scene.healed = Healed(reasserted=("client_masq",))
    tick(st, scene)
    assert st.events.of("evt_gateway_tg_route_healed") == []


def test_a_refused_heal_does_not_fail_the_tick(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.gwhost.reset("heal").refuse("heal", "busy", {"why": "applying"})
    tick(st, scene)
    assert scene.ops()[-2:] == ["gw.cfg.tick", "gw.keep.tick"], "отказ лечения сорвал документ и копию настроек"


def test_the_settings_of_the_monitor_do_not_go_to_the_copy_on_the_server(tmp_path):
    """Ключи экрана монитора задаёт сервер документом: в копии настроек шлюза их нет — и реакции, которая слала бы
    копию после их правки, тоже."""
    st, _ = mon_stand(tmp_path)
    assert dict(st.built.setting_reacts) == {}, sorted(st.built.setting_reacts)



def test_refresh_forgets_the_static_of_ssh_access_too(tmp_path):
    """Как в 4.2.0: «Статус» сбрасывает и память SSH-доступа — владельца конфига sshd и правила OMV."""
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    assert "gw.sshaccess.forget_static" not in scene.ops(), "такт сбрасывает память SSH-доступа"
    scene.clear()
    st.api.refresh()
    ops = scene.ops()
    assert "gw.sshaccess.forget_static" in ops, "«Статус» не сбросил память SSH-доступа"
    assert ops.index("gw.sshaccess.forget_static") < ops.index("gw.sshaccess.follow")


@pytest.mark.parametrize("read, mode", [(True, False), (False, None)])
def test_the_lists_step_after_the_tick_gets_the_mode_of_the_walk(tmp_path, read, mode):
    """Режим VPN-транзита шагу своих списков — из строк юнита обхода; обход их не прочитал — `None` (шаг читает
    сам), а не «выключен»."""
    st, scene = mon_stand(tmp_path)
    scene.lan_mode, scene.env_read = False, read
    tick(st, scene)
    assert scene.args_of("gw.own", "tick") == [{"lan_mode": mode}]


def test_a_busy_base_in_one_step_does_not_cancel_the_next_ones(tmp_path):
    from awgbot.agent.kernel.errors import WriteBusy
    st, scene = mon_stand(tmp_path)
    scene.own.reset("tick").raises("tick", WriteBusy())
    tick(st, scene)
    assert [o for o in scene.ops() if o in ("gw.cfg.tick", "gw.keep.tick")] == ["gw.cfg.tick", "gw.keep.tick"]
