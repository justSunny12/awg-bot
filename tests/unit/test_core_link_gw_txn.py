"""core: транзакция аплинка и замок обвязки шлюза в одновременных вызовах
(`core/link/gw.py`, `core/os/applylock.py`).

Состояние транзакции — явное (`none | beginning | begun | ending`): итог при
идущем начале и начало при идущем итоге — `busy{why: ours}`; откат
возвращает прежние строки юнита тем же вызовом и под тем же замком;
конфиг линка и сопряжение идут под замком обвязки в руках core
(`AWG_GW_LOCK_HELD=1` скрипту всегда), полная обвязка после сопряжения —
заданием; временные файлы — имя на вызов, остатки прежнего процесса
убирает `sweep` на старте. Замок: короткое действие внутри своей
транзакции не держит `_guard`, вложенный `brief` того же потока замок
второй раз не берёт, `release` ждёт заимствовавших, файл замка — 0600.

Хост и шлюз — `_Gw` из `test_core_link_gw.py` (подставной хост, настоящий
flock во временном каталоге); «скрипт в работе» — ответ хоста, ждущий
`threading.Event` теста.

Цена ошибки:
- перезапустившийся агент зовёт откат, пока у core ещё идёт `--uplink`:
  откат и установка нового конфига идут параллельно, на диске — смесь;
- строки юнита вернулись после отпуска замка (или не вернулись вовсе, а
  итог «ок»): ждущий прогон юнита поднимает обвязку с новыми ключами
  признания поверх старого конфига — линк опускается как у чужого;
- правка юнита посреди транзакции держит внутренний замок — соседний
  вызов (итог, начало) висит до конца правки; вложенный brief ждёт сам
  себя и отвечает `busy`; `release` посреди правки отпускает flock, и прогон
  юнита вклинивается;
- файл замка с правами по умолчанию: любой пользователь хоста берёт flock
  на чтение и подвешивает обвязку;
- скрипт без `AWG_GW_LOCK_HELD=1` ждёт свой же замок и снимается по сроку;
- два вызова одного вида делят временный файл: один удаляет файл с ключом
  у другого посреди прогона; файлы с ключом после обрыва остаются на диске.
"""
from __future__ import annotations

import os
import re
import stat
import threading
import time

import pytest

from awgbot.core.link import gw as G
from awgbot.core.link.gw import GwLink
from awgbot.core.link.model import Script
from awgbot.core.os import applylock
from awgbot.core.os.applylock import ApplyLock
from awgbot.core.os.host import Done
from awgbot.core.unit.model import UnitEnvLine
from awgbot.core.unit.ops import Units
from awgbot.proto.errors import ApiError
from tests.corekit import SCRIPTS, File, FakeHost, core_over
from tests.unit.test_core_link_gw import KEY_A, KEY_B, UNIT_PATH, UPLINK, _Clock, _conf, _Gw, _hold, _taken
from tests.unit.test_core_link_rsv import CONF as RSV_CONF, RSV, on_rsv
from tests.unit.test_wgconf_allowed import LINK

pytestmark = pytest.mark.unit

# прежние строки ключей признания по журналу агента: ключ по форме и снятая строка
OLD_KEYS = (UnitEnvLine("GATEWAY_PUBKEY", KEY_B), UnitEnvLine("GATEWAY_PREV_PUBKEY", "", False))


def _blocking(g: _Gw, mode: str, out: str = "uplink: installed\n"):
    """Скрипт режима `mode` ждёт события теста; прочие режимы — «удался».
    (`inside` — скрипт запущен, `go` — отпустить.)"""
    inside, go = threading.Event(), threading.Event()
    plain = g.answer

    def answer(run):
        if run.argv[1] == mode:
            inside.set()
            assert go.wait(5), "тест не отпустил скрипт"
            return 0, out
        return plain(run)
    g.answer = answer
    return inside, go


def _in_thread(fn):
    """Вызов в соседнем потоке: (поток, ящик итога: ("ok", значение) | ("err", исключение))."""
    box = []

    def run():
        try:
            box.append(("ok", fn()))
        except BaseException as e:                 # noqa: BLE001 — итог потока тесту
            box.append(("err", e))
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t, box


# ── состояние транзакции: гонки начала и итога ──────────────────────────────

def test_an_end_while_the_begin_still_runs_is_busy_ours_and_runs_nothing(tmp_path):
    """Агент перезапустился, пока у core идёт `--uplink`, и зовёт откат по
    журналу: core отвечает `busy{why: ours}` и не запускает `--uplink-revert`
    параллельно с установкой. Начало доходит до конца, замок остаётся у
    транзакции, и итог после него проходит обычным путём."""
    g = _Gw(tmp_path)
    inside, go = _blocking(g, "--uplink")
    t, box = _in_thread(lambda: g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (), 0))
    assert inside.wait(5), "начало не дошло до скрипта"
    try:
        with pytest.raises(ApiError) as ei:
            g.gw.uplink_end("awg0", False, OLD_KEYS)
        assert (ei.value.name, ei.value.data) == ("busy", {"why": "ours"}), ei.value
        assert [r.argv[1] for r in g.runs] == ["--uplink"], "откат запущен параллельно с установкой"
    finally:
        go.set()
        t.join(5)
    assert box and box[0][0] == "ok" and box[0][1].ok, box
    assert g.lock.held and _taken(g.lock_path), "отказ итога отпустил замок идущего начала"
    assert g.gw.uplink_end("awg0", True).ok
    assert [r.argv[1] for r in g.runs] == ["--uplink", "--uplink-commit"] and not g.lock.held


def test_a_begin_or_a_second_end_while_the_end_runs_is_busy_ours(tmp_path):
    """Итог идёт (`--uplink-revert` в работе): новое начало — `busy{why: ours}`,
    ни ключей в юнит, ни скрипта; второй итог — тоже `busy`. После итога замок
    свободен и новая транзакция начинается."""
    g = _Gw(tmp_path)
    assert g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (), 0).ok
    inside, go = _blocking(g, "--uplink-revert", "uplink: reverted\n")
    t, box = _in_thread(lambda: g.gw.uplink_end("awg0", False))
    assert inside.wait(5)
    try:
        before = [e for e in g.host.events if e.kind != "run"]
        with pytest.raises(ApiError) as ei:
            g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (UnitEnvLine("GATEWAY_PUBKEY", KEY_A),), 0)
        assert (ei.value.name, ei.value.data) == ("busy", {"why": "ours"}), ei.value
        with pytest.raises(ApiError) as ei2:
            g.gw.uplink_end("awg0", False)
        assert (ei2.value.name, ei2.value.data) == ("busy", {"why": "ours"}), ei2.value
        assert [e for e in g.host.events if e.kind != "run"] == before, "начало при идущем итоге что-то записало"
        assert [r.argv[1] for r in g.runs] == ["--uplink", "--uplink-revert"], [r.argv for r in g.runs]
    finally:
        go.set()
        t.join(5)
    assert box and box[0][0] == "ok" and box[0][1].ok, box
    assert not g.lock.held and not _taken(g.lock_path)
    assert g.unit_lines()["GATEWAY_PUBKEY"] == "AAAAPUBKEY=", "отвергнутое начало записало ключи в юнит"
    assert g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (), 0).ok, "после итога транзакция не начинается"
    g.gw.uplink_end("awg0", True)


# ── откат возвращает строки юнита ───────────────────────────────────────────

def test_the_revert_puts_the_unit_lines_back_in_the_same_call_before_the_lock_goes(tmp_path):
    """Откат: сначала `--uplink-revert`, затем прежние строки юнита — тем же
    вызовом, пока замок у core (перезагрузка юнита видит flock занятым); после
    — замок свободен, строки ключей признания прежние, снятая строка снята."""
    g = _Gw(tmp_path)
    g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0",
                      (UnitEnvLine("GATEWAY_PUBKEY", KEY_A), UnitEnvLine("GATEWAY_PREV_PUBKEY", KEY_A)), 0)
    assert g.unit_lines()["GATEWAY_PUBKEY"] == KEY_A, "сценарий не тот"
    seen = []
    g.host.on(("systemctl", "daemon-reload"),
              lambda argv, stdin: (seen.append((_taken(g.lock_path), g.lock.held)), Done(0, "", ""))[1])
    n = len(g.host.events)
    g.answer = lambda run: (0, "uplink: reverted\n")
    got = g.gw.uplink_end("awg0", False, OLD_KEYS)
    assert got == Script(True, "reverted", "uplink: reverted"), got
    steps = [(e.kind, e.path or e.argv[1]) for e in g.host.events[n:]]
    assert steps.index(("run", "--uplink-revert")) < steps.index(("write", UNIT_PATH)), steps
    assert seen == [(True, True)], f"строки юнита вернулись без замка транзакции: {seen}"
    lines = g.unit_lines()
    assert lines["GATEWAY_PUBKEY"] == KEY_B and "GATEWAY_PREV_PUBKEY" not in lines, lines
    assert not g.lock.held and not _taken(g.lock_path), "замок остался взятым после отката"


def test_the_revert_without_a_begin_puts_the_unit_lines_back_under_the_brief_lock(tmp_path):
    """Перезапуск посреди транзакции: начала у core нет — откат и строки юнита
    идут под одним коротким замком; правка юнита внутри него (вложенный brief
    того же потока) не ждёт сама себя и не отвечает `busy`."""
    g = _Gw(tmp_path)
    seen = []
    g.host.on(("systemctl", "daemon-reload"), lambda argv, stdin: (seen.append(_taken(g.lock_path)), Done(0, "", ""))[1])
    got = g.gw.uplink_end("awg0", False, (UnitEnvLine("GATEWAY_PUBKEY", KEY_A),))
    assert got.ok, got
    assert g.unit_lines()["GATEWAY_PUBKEY"] == KEY_A and seen == [True], seen
    assert g.held == [True] and not _taken(g.lock_path)


def test_a_commit_ignores_the_lines_to_restore(tmp_path):
    """При commit прежние строки не нужны: новые ключи признания остаются в юните."""
    g = _Gw(tmp_path)
    g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (UnitEnvLine("GATEWAY_PUBKEY", KEY_A),), 0)
    n = len(g.host.events)
    assert g.gw.uplink_end("awg0", True, OLD_KEYS).ok
    assert [e for e in g.host.events[n:] if e.path == UNIT_PATH] == [], "commit переписал юнит прежними строками"
    assert g.unit_lines()["GATEWAY_PUBKEY"] == KEY_A


def test_unit_lines_that_did_not_come_back_make_the_revert_a_failure_in_words(tmp_path):
    """Конфиг вернулся, а строки юнита — нет (юнита не стало): итог не «ок»,
    а `ok=False` с причиной последней строкой; строка-итог скрипта цела, замок
    отпущен — иначе агент сказал бы «вернул прежний» при новых ключах в юните."""
    g = _Gw(tmp_path)
    g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (UnitEnvLine("GATEWAY_PUBKEY", KEY_A),), 0)
    del g.host.files[UNIT_PATH]
    g.answer = lambda run: (0, "uplink: reverted\n")
    got = g.gw.uplink_end("awg0", False, OLD_KEYS)
    assert got.ok is False and got.how == "reverted", got
    assert re.search(r"\nОШИБКА: строки юнита обвязки не возвращены \(\w+\)$", got.out), got.out
    assert not g.lock.held and not _taken(g.lock_path)


# ── конфиг линка и сопряжение под замком core ───────────────────────────────

@pytest.mark.parametrize("call", ["link_apply", "join"])
def test_link_and_join_wait_for_the_lock_and_give_up_with_busy(tmp_path, monkeypatch, call):
    """Прогон юнита держит обвязку: core ждёт замок `LOCK_WAIT_S` и отвечает
    `busy{why: script}` — ни временного файла, ни скрипта (прежде скрипт ждал
    сам до 5 минут, а core снимал его по сроку посреди ожидания)."""
    clock = _Clock(monkeypatch)
    g = _Gw(tmp_path, clock=clock)
    fd = _hold(g.lock_path)
    try:
        with pytest.raises(ApiError) as ei:
            if call == "link_apply":
                g.gw.link_apply(_conf(LINK), (), ())
            else:
                g.gw.join(_conf(LINK), 8787)
    finally:
        os.close(fd)
    assert (ei.value.name, ei.value.data) == ("busy", {"why": "script", "seconds": int(G.LOCK_WAIT_S)}), ei.value
    assert G.LOCK_WAIT_S <= clock.slept < G.LOCK_WAIT_S + 1.1, clock.slept
    assert g.runs == [] and g.leftovers() == [] and not _taken(g.lock_path)


def test_a_lock_wait_that_ate_the_budget_starts_no_script(tmp_path, monkeypatch):
    """Замок освободился, но ожидание съело бюджет операции: скрипту осталось
    меньше `SCRIPT_MIN_S` — `busy`, скрипт не запускается (его сняли бы по
    сроку посреди прогона), замок возвращён."""
    clock = _Clock(monkeypatch)
    monkeypatch.setattr(G.time, "monotonic", clock)
    g = _Gw(tmp_path, clock=clock)
    fd = _hold(g.lock_path)

    def sleep(s):
        clock.t += G.BEGIN_S - G.SCRIPT_MIN_S + 1
        os.close(fd)
    monkeypatch.setattr(applylock.time, "sleep", sleep)
    with pytest.raises(ApiError) as ei:
        g.gw.link_apply(_conf(LINK), (), ())
    assert ei.value.name == "busy", ei.value
    assert g.runs == [] and not _taken(g.lock_path)


def test_the_script_gets_what_is_left_after_the_lock_wait(tmp_path, monkeypatch):
    """Ожидание замка и скрипт делят бюджет `BEGIN_S`: ждали 40 с — срок
    скрипта короче на столько же (но не больше `LINK_S`)."""
    clock = _Clock(monkeypatch)
    monkeypatch.setattr(G.time, "monotonic", clock)
    g = _Gw(tmp_path, clock=clock)
    fd = _hold(g.lock_path)
    real = clock._sleep

    def sleep(s):
        real(40.0)
        os.close(fd)
    monkeypatch.setattr(applylock.time, "sleep", sleep)
    assert g.gw.link_apply(_conf(LINK), (), ()).ok
    ev = [e for e in g.host.events if e.kind == "run"][-1]
    assert ev.timeout == pytest.approx(min(G.LINK_S, G.BEGIN_S - 40.0)), ev.timeout
    assert g.held == [True]


@pytest.mark.parametrize("mode", ["--link-apply", "--join", "--apply", "--uplink", "--uplink-commit"])
def test_every_setup_run_of_core_holds_the_lock_and_tells_the_script(tmp_path, mode):
    """Любой прогон обвязки от core — под замком в руках core и с
    `AWG_GW_LOCK_HELD=1`: скрипт иначе ждал бы свой же замок."""
    g = _Gw(tmp_path)
    if mode == "--link-apply":
        g.gw.link_apply(_conf(LINK), (), ())
    elif mode == "--join":
        g.gw.join(_conf(LINK), 8787)
    elif mode == "--apply":
        g.job(g.gw.join_finish(8787, ()))
    else:
        g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (), 0)
        if mode == "--uplink-commit":
            g.gw.uplink_end("awg0", True)
    run = [r for r in g.runs if r.argv[1] == mode][-1]
    assert run.env.get("AWG_GW_LOCK_HELD") == "1", run.env
    assert g.held[g.runs.index(run)] is True, f"{mode} шёл без замка обвязки"


# ── полная обвязка после сопряжения — заданием ──────────────────────────────

def test_join_finish_is_a_job_and_a_second_one_is_busy(tmp_path):
    """Ответ — номер задания сразу, прогон идёт в задании; второе такое же,
    пока идёт первое, — `busy{why: job}` без второго прогона; итог первого —
    чтением задания."""
    g = _Gw(tmp_path)
    inside, go = _blocking(g, "--apply", "link: restarted\n")
    started = g.gw.join_finish(8787, ())
    assert re.fullmatch(r"[0-9a-f]{16}", started.job), started
    assert inside.wait(5), "задание не запустило скрипт"
    try:
        assert g.jobs.wait(started.job, 0).done is False
        with pytest.raises(ApiError) as ei:
            g.gw.join_finish(8787, ())
        assert (ei.value.name, ei.value.data) == ("busy", {"why": "job", "kind": "gwjoin"}), ei.value
    finally:
        go.set()
    job = g.job(started)
    assert (job.ok, job.how) == (True, "restarted"), job
    assert [r.argv[1] for r in g.runs] == ["--apply"], "второе задание запустило второй прогон"
    assert [e.timeout for e in g.host.events if e.kind == "run"] == [G.JOIN_FINISH_S]
    assert not _taken(g.lock_path), "задание не вернуло замок"


def test_join_finish_waits_for_the_lock_inside_the_job(tmp_path, monkeypatch):
    """Обвязку держит прогон юнита дольше `JOIN_LOCK_WAIT_S`: задание кончается
    отказом `busy`, скрипт не запускается."""
    clock = _Clock(monkeypatch)
    g = _Gw(tmp_path, clock=clock)
    fd = _hold(g.lock_path)
    try:
        job = g.job(g.gw.join_finish(8787, ()))
    finally:
        os.close(fd)
    assert (job.ok, job.how) == (False, "busy"), job
    assert G.JOIN_LOCK_WAIT_S <= clock.slept < G.JOIN_LOCK_WAIT_S + 1.1, clock.slept
    assert g.runs == []


def test_join_finish_without_jobs_is_unavailable(tmp_path):
    host = FakeHost(scripts=(SCRIPTS,))
    lock = ApplyLock(str(tmp_path / "l"))
    gw = GwLink(host, Units(host, lock=lock), lock, scripts=SCRIPTS, state=tmp_path / "core")
    with pytest.raises(ApiError) as ei:
        gw.join_finish(8787, ())
    assert (ei.value.name, ei.value.data) == ("unavailable", {"why": "jobs"}), ei.value
    assert host.events == []


# ── временные файлы: имя на вызов и уборка на старте ────────────────────────

def test_two_calls_in_a_row_get_two_different_temporary_files(tmp_path):
    g = _Gw(tmp_path)
    g.gw.link_apply(_conf(LINK), (), ())
    g.gw.link_apply(_conf(LINK), (), ())
    paths = [r.argv[2] for r in g.runs]
    assert len(set(paths)) == 2, f"два вызова подряд — один временный файл: {paths}"
    assert g.leftovers() == []


def test_two_concurrent_runs_do_not_remove_each_others_file(tmp_path):
    """Исполнитель многопоточный: второй прогон линка к резерву, закончившись,
    убирает свой файл, а не файл первого, который ещё идёт."""
    host = FakeHost(scripts=(SCRIPTS,))
    lock = ApplyLock(str(tmp_path / "l"))
    gw = GwLink(host, Units(host, lock=lock), lock, scripts=SCRIPTS, state=tmp_path / "core")
    runs, inside, go = [], threading.Event(), threading.Event()

    def answer(run):
        if not inside.is_set():
            inside.set()
            assert go.wait(5)
            return 0, ""
        return 0, ""
    on_rsv(host, runs, answer)
    t, box = _in_thread(lambda: gw.rsv_up(_conf(RSV_CONF, "rsvlink"), ()))
    assert inside.wait(5)
    try:
        assert gw.rsv_up(_conf(RSV_CONF, "rsvlink"), ()).ok
        first, second = runs[0].argv[2], runs[1].argv[2]
        assert first != second and first in host.files, "второй прогон убрал файл первого, пока тот шёл"
    finally:
        go.set()
        t.join(5)
    assert box[0][0] == "ok" and runs[0].text is not None
    assert not [p for p in host.files if p.startswith(f"{tmp_path}/core/link/")]
    assert all(r.argv[0] == RSV for r in runs)


def _leftovers_host(tmp_path):
    g = _Gw(tmp_path)
    for p in (f"{g.state}/link/link-123-1.conf", f"{g.state}/link/uplink-9-4.conf", f"{g.state}/link/note.txt",
              f"{G.GW_ETC}/.conf-in.ab12", f"{G.GW_ETC}/uplink.txn", f"{G.GW_ETC}/firewall.env"):
        g.host.files[p] = File(b"PrivateKey = DUMMY\n", 0o600)
    return g


def test_sweep_removes_the_previous_process_files_with_keys(tmp_path):
    """Старт core: временные конфиги прежнего процесса (`*.conf` своего
    каталога) и копии `.conf-in.*` скрипта в /etc/awg-gw — прочь; прочие файлы
    (журнал транзакции агента, firewall.env, чужие имена) не тронуты."""
    g = _leftovers_host(tmp_path)
    g.gw.sweep()
    left = sorted(p for p in g.host.files if p.startswith((f"{g.state}/link/", f"{G.GW_ETC}/")))
    assert left == sorted([f"{g.state}/link/note.txt", f"{G.GW_ETC}/firewall.env", f"{G.GW_ETC}/uplink.txn"]), left
    assert not _taken(g.lock_path), "уборка оставила замок взятым"


def test_sweep_leaves_the_copy_of_a_running_foreign_setup_and_does_not_wait(tmp_path, monkeypatch):
    """Прогон юнита идёт (замок занят): его копию `.conf-in.*` уборка не трогает
    и замка не ждёт; свои `.conf` убирает всё равно."""
    clock = _Clock(monkeypatch)
    g = _leftovers_host(tmp_path)
    g.lock = ApplyLock(str(g.lock_path), clock=clock)
    g.gw = GwLink(g.host, Units(g.host, lock=g.lock), g.lock, scripts=SCRIPTS, state=g.state, jobs=g.jobs)
    fd = _hold(g.lock_path)
    try:
        g.gw.sweep()
    finally:
        os.close(fd)
    assert f"{G.GW_ETC}/.conf-in.ab12" in g.host.files, "уборка сняла копию идущего чужого прогона"
    assert g.leftovers() == [f"{g.state}/link/note.txt"], g.leftovers()
    assert clock.slept == 0, f"уборка ждала замок {clock.slept} с"


def test_sweep_without_the_directories_is_quiet(tmp_path):
    g = _Gw(tmp_path)
    g.gw.sweep()
    assert [e for e in g.host.events if e.kind == "remove"] == []


def test_the_core_build_sweeps_the_link_and_zone_leftovers(tmp_path):
    """Сборка core (старт процесса) зовёт уборку обеих групп: конфиг линка и
    зонда кворума с закрытым ключом от оборванного прогона не переживают
    перезапуск core."""
    root = tmp_path / "desired"
    root.mkdir()
    host = FakeHost(scripts=(SCRIPTS,))
    link_file = f"{tmp_path}/link/link-1-1.conf"           # состояние core — над каталогом принятого
    probe = f"{tmp_path}/zone/probe-awgq1-ab12cd34.conf"
    keep = f"{tmp_path}/zone/other.txt"
    for p in (link_file, probe, keep):
        host.files[p] = File(b"PrivateKey = DUMMY\n", 0o600)
    core_over(host, str(root), scripts=SCRIPTS)
    assert link_file not in host.files and probe not in host.files, sorted(host.files)
    assert keep in host.files, "уборка сняла чужой файл каталога зоны"


# ── ApplyLock ────────────────────────────────────────────────────────────────

def test_an_action_under_the_transaction_lock_does_not_block_its_neighbours(tmp_path):
    """Правка юнита посреди своей транзакции идёт вне внутреннего замка:
    соседний вызов `hold` (второе начало) отвечает `busy{why: ours}` сразу,
    а не ждёт конца правки."""
    lock = ApplyLock(str(tmp_path / "l"))
    lock.hold(0)
    inside, go = threading.Event(), threading.Event()

    def action():
        with lock.brief(5):
            inside.set()
            go.wait(5)
    t, _ = _in_thread(action)
    assert inside.wait(5)
    try:
        t2, box = _in_thread(lambda: lock.hold(0))
        t2.join(1.0)
        assert not t2.is_alive(), "второе начало ждёт конца короткого действия"
        assert box and box[0][0] == "err" and (box[0][1].name, box[0][1].data) == ("busy", {"why": "ours"}), box
    finally:
        go.set()
        t.join(5)
    assert lock.release() is True and not _taken(tmp_path / "l")


def test_release_hands_the_lock_over_to_an_action_under_it(tmp_path):
    """Итог транзакции короткое действие под её замком не ждёт (срок операции) и
    flock под ним не снимает: транзакции уже нет (`held` — False), а файл
    закрывает само действие, когда кончится, — прогон юнита посреди правки не
    вклинится."""
    lock = ApplyLock(str(tmp_path / "l"))
    lock.hold(0)
    inside, go = threading.Event(), threading.Event()

    def action():
        with lock.brief(5):
            inside.set()
            go.wait(5)
    t, _ = _in_thread(action)
    assert inside.wait(5)
    t0 = time.monotonic()
    try:
        assert lock.release() is True
        assert time.monotonic() - t0 < 1.0, "итог ждал короткое действие"
        assert not lock.held and _taken(tmp_path / "l"), "flock снят посреди короткого действия"
        assert lock.release() is False, "второй итог отпустил доживающий замок"
    finally:
        go.set()
        t.join(5)
    assert not _taken(tmp_path / "l"), "последнее действие не закрыло доживающий замок"


def test_a_new_transaction_waits_for_the_actions_the_lock_was_left_to(tmp_path):
    """Замок прежней транзакции доживает у короткого действия: новое начало ждёт
    его в счёт своего срока — не дождалось — `busy{why: ours}`, дождалось — берёт."""
    lock = ApplyLock(str(tmp_path / "l"))
    lock.hold(0)
    inside, go = threading.Event(), threading.Event()

    def action():
        with lock.brief(5):
            inside.set()
            go.wait(5)
    t, _ = _in_thread(action)
    assert inside.wait(5)
    assert lock.release() is True
    try:
        with pytest.raises(ApiError) as e:
            lock.hold(0.2)
        assert (e.value.name, e.value.data) == ("busy", {"why": "ours"})
        t2, box = _in_thread(lambda: lock.hold(5))
        t2.join(0.3)
        assert t2.is_alive(), "новое начало не ждёт доживающий замок"
    finally:
        go.set()
        t.join(5)
    t2.join(5)
    assert box == [("ok", None)] and lock.held and _taken(tmp_path / "l"), box
    assert lock.release() is True and not _taken(tmp_path / "l")


def test_an_action_joining_a_left_lock_keeps_it(tmp_path):
    """Действие, пришедшее, пока замок доживает у другого, идёт под ним же: файл
    закрывает последнее из них."""
    lock = ApplyLock(str(tmp_path / "l"))
    lock.hold(0)
    in1, go1, in2, go2 = (threading.Event() for _ in range(4))

    def action(inside, go):
        with lock.brief(0):
            inside.set()
            go.wait(5)
    t1, _ = _in_thread(lambda: action(in1, go1))
    assert in1.wait(5)
    assert lock.release() is True
    t2, box2 = _in_thread(lambda: action(in2, go2))
    try:
        assert in2.wait(5), box2
        go1.set()
        t1.join(5)
        assert _taken(tmp_path / "l"), "первое действие закрыло замок под вторым"
    finally:
        go1.set()
        go2.set()
        t1.join(5)
        t2.join(5)
    assert not _taken(tmp_path / "l")


def test_a_nested_brief_of_the_same_thread_does_not_take_the_lock_twice(tmp_path):
    """Вложенный brief того же потока (итог транзакции правит юнит под коротким
    замком) не ждёт сам себя: без транзакции второй flock того же процесса на
    другом дескрипторе — `busy`. Внутренний выход не отпускает внешний замок."""
    lock = ApplyLock(str(tmp_path / "l"))
    with lock.brief(0):
        with lock.brief(0):
            assert _taken(tmp_path / "l")
        assert _taken(tmp_path / "l"), "вложенный brief отпустил замок внешнего"
    assert not _taken(tmp_path / "l")
    with lock.brief(0):                              # счётчик вложенности сброшен — замок снова берётся
        assert _taken(tmp_path / "l")


def test_the_nesting_is_per_thread(tmp_path, monkeypatch):
    """Вложенность — у потока: brief соседнего потока, пока первый держит
    короткий замок, замка не получает (`busy`), а не проходит «как вложенный»."""
    _Clock(monkeypatch)
    lock = ApplyLock(str(tmp_path / "l"), clock=_Clock(monkeypatch))
    inside, go = threading.Event(), threading.Event()

    def action():
        with lock.brief(0):
            inside.set()
            go.wait(5)
    t, _ = _in_thread(action)
    assert inside.wait(5)
    try:
        def other():
            with lock.brief(0):
                return "вошёл"
        t2, box = _in_thread(other)
        t2.join(5)
        assert box and box[0][0] == "err" and box[0][1].name == "busy", box
    finally:
        go.set()
        t.join(5)


@pytest.mark.parametrize("take", ["hold", "brief"])
def test_the_lock_file_is_root_only_even_when_it_was_created_open(tmp_path, take):
    """Файл замка создал прогон юнита с правами по умолчанию (0644): core,
    беря замок, делает его 0600 — чужой пользователь хоста flock не возьмёт."""
    path = tmp_path / "l"
    path.write_bytes(b"")
    os.chmod(path, 0o644)
    lock = ApplyLock(str(path))
    if take == "hold":
        lock.hold(0)
        lock.release()
    else:
        with lock.brief(0):
            pass
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600, oct(os.stat(path).st_mode)


def test_a_new_lock_file_is_root_only(tmp_path):
    lock = ApplyLock(str(tmp_path / "new"))
    with lock.brief(0):
        pass
    assert stat.S_IMODE(os.stat(tmp_path / "new").st_mode) == 0o600



# ── замок, доживающий у короткого действия: срок и уровень GwLink ───────────
def test_the_hold_ceiling_wakes_a_waiting_begin_when_the_left_lock_is_stuck(tmp_path, monkeypatch):
    """Короткое действие под доживающим замком застряло (скрипт завис): предельный
    срок удержания отпускает замок с записью в журнал и будит ждущее начало —
    оно берёт замок в счёт своего срока, а не стоит до конца застрявшего."""
    monkeypatch.setattr(applylock, "HOLD_MAX_S", 0.3)
    lock = ApplyLock(str(tmp_path / "l"))
    lock.hold(0)
    inside, go = threading.Event(), threading.Event()

    def action():
        with lock.brief(5):
            inside.set()
            go.wait(10)
    t, _ = _in_thread(action)
    assert inside.wait(5)
    assert lock.release() is True
    t0 = time.monotonic()
    t2, box = _in_thread(lambda: lock.hold(5))
    try:
        t2.join(4)
        assert box == [("ok", None)], f"ждущее начало не проснулось по сроку удержания: {box}"
        assert time.monotonic() - t0 < 3, "начало дождалось застрявшего действия, а не срока"
        assert lock.held and _taken(tmp_path / "l")
    finally:
        go.set()
        t.join(5)
    assert lock.held and _taken(tmp_path / "l"), "доживавшее действие, кончившись, сняло замок новой транзакции"
    assert lock.release() is True and not _taken(tmp_path / "l")


def test_the_end_does_not_wait_for_a_link_apply_under_the_transaction_lock(tmp_path):
    """Конфиг линка ставится под замком идущей транзакции аплинка (скрипт ещё
    работает) — итог транзакции отвечает сразу, не дожидаясь его: срок операции
    итога короче прогона скрипта. Следующее начало ждёт доживающий замок в счёт
    своего `wait`: мало — `busy{why: ours}`, хватает — начинается после конфига линка."""
    g = _Gw(tmp_path)
    assert g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (), 0).ok
    inside, go = _blocking(g, "--link-apply", "link: syncconf\n")
    t, box = _in_thread(lambda: g.gw.link_apply(_conf(LINK), (), ()))
    assert inside.wait(5), "конфиг линка не дошёл до скрипта"
    t2 = None
    try:
        t0 = time.monotonic()
        assert g.gw.uplink_end("awg0", True).ok
        assert time.monotonic() - t0 < 2, "итог ждал конфиг линка под замком"
        assert not g.lock.held and _taken(g.lock_path), "flock снят посреди конфига линка"
        with pytest.raises(ApiError) as ei:
            g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (), 0)
        assert (ei.value.name, ei.value.data) == ("busy", {"why": "ours"}), ei.value
        t2, box2 = _in_thread(lambda: g.gw.uplink_begin(_conf(UPLINK, "uplink"), "awg0", (), 5))
        t2.join(0.3)
        assert t2.is_alive(), "новое начало не ждёт доживающий замок"
        assert [r.argv[1] for r in g.runs].count("--uplink") == 1, "второе начало запустило скрипт под чужим замком"
    finally:
        go.set()
        t.join(5)
        if t2 is not None:
            t2.join(5)
    assert box and box[0][0] == "ok" and box[0][1].ok, box
    assert box2 and box2[0][0] == "ok" and box2[0][1].ok, box2
    modes = [r.argv[1] for r in g.runs]
    assert modes.index("--link-apply") < len(modes) - 1 - modes[::-1].index("--uplink"), modes
    assert g.lock.held
    g.gw.uplink_end("awg0", True)


def test_a_lock_file_that_cannot_be_opened_is_failed_with_the_errno_word(tmp_path):
    """Файл замка не открылся (нет каталога) — `failed{why: lock}` со словом
    errno: текст ОС с путём в данные отказа не идёт."""
    lock = ApplyLock(str(tmp_path / "gone" / "l"))
    with pytest.raises(ApiError) as ei:
        lock.hold(0)
    assert (ei.value.name, ei.value.data) == ("failed", {"why": "lock", "os": "ENOENT"}), ei.value
    assert lock.held is False
