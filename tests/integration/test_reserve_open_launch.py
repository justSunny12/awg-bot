"""Запуск процесса открытия на резерве (domain/services/reserve/inbound.py
`_rsvopen_launch`, `_rsvopen_exit`, `_tick_taking`): хранилище гостя бот
монтирует сам — в пространстве хоста и до запуска юнита; юнит ставит служба
хоста — каталоги из ReadWritePaths создаются заранее и помечены «-»; песочница —
ProtectSystem=strict, каталог данных резерва закрыт временной ФС, виден только
пакет второй стороны; stderr процесса — в STATE_DIR/rsvopen.err (0600), и его
хвост идёт в причину, если процесс завершился, не дойдя до итога.

Зона подставлена, процесс открытия — у подставной службы хоста (фикстура `host`
из test_reserve_hosting): тест решает, чем кончилось монтирование и с каким
кодом вышел процесс.

Цена ошибки: tmpfs, смонтированный внутри юнита, хосту не виден — гость
стартует на пустом каталоге, переезд «прошёл», а бота основы нет; путь в
ReadWritePaths без «-», которого ещё нет, — юнит падает кодом 226 до первой
строки процесса, и резерв ждёт итога 35 минут, пока основа считает переезд
идущим; база резерва, видимая процессу, — данные второй стороны рядом с
чужим токеном; процесс, убитый OOM, без проверки кода — те же 35 минут
тишины; проверка кода после `done` — уже обслуживающая зона снимается
из-за завершившегося, как положено, процесса.
"""
from __future__ import annotations

import logging
from pathlib import Path

import pytest

from awgbot.core.zone import opener as O
from awgbot.core.zone import ops as Z
from awgbot.infra import rsvzone

from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_move import notices, sent
from tests.corekit import File
from tests.integration.test_reserve_hosting import K_HEX, _taking, host, stdin_lines, waits_for_line

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["host"]


def _props(cmd: list[str]) -> dict[str, list[str]]:
    """Свойства `-p KEY=VALUE` команды systemd-run: ключ → все значения."""
    out: dict[str, list[str]] = {}
    for i, c in enumerate(cmd[:-1]):
        if c == "-p":
            k, _, v = cmd[i + 1].partition("=")
            out.setdefault(k, []).append(v)
    return out


# ── запуск: хранилище, каталоги, песочница ──────────────────────────────────

def test_the_store_is_mounted_by_the_bot_before_the_open_process_starts(host):
    _taking(host)
    assert host.zone.events == ["store", "popen"], \
        f"хранилище смонтировано не до юнита — внутри него tmpfs хосту не виден: {host.zone.events}"


def test_the_writable_dirs_exist_before_the_unit_starts(host, core_inproc):
    """ReadWritePaths с несуществующим путём роняет юнит кодом 226 — каталоги
    служба хоста создаёт до запуска, с правами только для владельца."""
    _taking(host)
    events = core_inproc.host.events
    launch_at = next(i for i, e in enumerate(events) if e.kind == "run" and e.argv[0] == "systemd-run")
    made = {e.path: (i, e.mode) for i, e in enumerate(events) if e.kind == "mkdir"}
    for d in (Z.VAR_DIR, Z.STATE_DIR):
        assert d in made and made[d][0] < launch_at, f"на момент запуска каталога {d} нет"
        assert made[d][1] == 0o700, oct(made[d][1])


def test_a_store_that_does_not_mount_refuses_the_go_and_launches_nothing(host):
    host.zone.fail_on["store"] = "нужен root"
    why = host.svc.reserve_go_req_in(7, "button")
    assert "хранилище гостя не смонтировано" in why and "нужен root" in why, why
    assert not host.spawn.popen, "процесс открытия запущен без хранилища — гость стартует на пустом каталоге"
    assert host.svc.reserve_in() == "idle", "зона осталась занятой отказом монтирования"


def test_a_state_dir_that_cannot_be_made_refuses_the_go(host, core_inproc):
    core_inproc.host.files[str(Path(Z.STATE_DIR).parent)] = File(b"DUMMY", 0o644)   # на месте каталога — файл
    why = host.svc.reserve_go_req_in(7, "button")
    assert "не создан" in why and Z.STATE_DIR in why, why
    assert not host.spawn.popen and host.svc.reserve_in() == "idle"


def test_the_unit_is_sandboxed_strictly_with_optional_writable_paths(host):
    _taking(host)
    p = _props(host.spawn.popen[0]["cmd"])
    assert p["ProtectSystem"] == ["strict"], p.get("ProtectSystem")
    rw = p["ReadWritePaths"][0].split()
    # юниты гостя и пространство ставит core по `zone.take`: /etc/systemd и /run/netns процессу открытия не нужны;
    # каталог входа у службы хоста — процесс удаляет прочитанный вход
    want = [f"-{Z.RUN_DIR}", f"-{Z.VAR_DIR}", f"-{Z.STATE_DIR}", f"-{O.OPEN_DIR}"]
    assert rw == want, f"пути записи юнита: {rw}"
    assert all(x.startswith("-") for x in rw), "путь без «-», которого нет, — юнит падает кодом 226"
    data = O.APP_DATA_DIR
    assert p["TemporaryFileSystem"] == [f"{data}:ro"], "каталог данных резерва (база, WAL, стороны линков) открыт процессу"
    assert p["BindReadOnlyPaths"] == [f"-{data}/reserve/guest.pkg -{data}/reserve/jrn"], \
        f"процессу видны только пакет и журнал второй стороны на чтение: {p.get('BindReadOnlyPaths')}"
    assert not any(v.endswith("bot.db") for v in p.get("InaccessiblePaths", [])), \
        "прежнее закрытие одной базы оставляет открытыми её WAL и копии"


def test_the_stderr_of_the_open_process_goes_to_a_private_file(host, core_inproc):
    _taking(host)
    err = f"{Z.STATE_DIR}/{O.ERR_NAME}"
    assert _props(host.spawn.popen[0]["cmd"])["StandardError"] == [f"append:{err}"], "stderr процесса уходит в никуда"
    f = core_inproc.host.files.get(err)
    assert f is not None, "файла stderr процесса открытия нет"
    assert f.mode == 0o600, oct(f.mode)


def test_the_stderr_file_from_the_previous_opening_is_truncated(host, core_inproc):
    err = f"{Z.STATE_DIR}/{O.ERR_NAME}"
    core_inproc.host.files[err] = File("старая ошибка прошлого открытия\n".encode(), 0o600)
    _taking(host)
    assert core_inproc.host.files[err].data == b"", "хвост прошлого открытия попадёт в причину этого"


# ── вход процесса и конверт второй строкой ──────────────────────────────────

def test_the_launch_with_await_k_waits_for_the_second_line_and_the_plain_launch_does_not(host):
    host.svc._rsvopen_launch({"await_k": True}, keep_stdin=True)
    run = host.spawn.popen[-1]
    assert stdin_lines(run) == ['{"await_k": true}'] and waits_for_line(run), \
        "процесс не ждёт конверт — получит вход без ключа"
    host.svc._rsvopen_launch({"k": K_HEX})
    run = host.spawn.popen[-1]
    assert not waits_for_line(run), "без ожидания конверта процессу второй строки не назначено"


def test_the_second_line_is_written_once(host):
    svc = host.svc
    svc._rsvopen_launch({"await_k": True}, keep_stdin=True)
    run = host.spawn.popen[-1]
    assert svc._rsvopen_send({"sealed": "ab" * 10}) == ""
    assert stdin_lines(run) == ['{"await_k": true}', '{"sealed": "abababababababababab"}']
    assert "не ждёт" in svc._rsvopen_send({"sealed": "cd" * 10}), "вторая запись после первой не отклонена"
    assert len(stdin_lines(run)) == 2


def test_the_second_line_is_refused_when_no_process_waits_for_it(host):
    svc = host.svc
    assert "не ждёт" in svc._rsvopen_send({"sealed": "ab" * 10}), "конверт без процесса"
    svc._rsvopen_launch({"k": K_HEX})
    assert "не ждёт" in svc._rsvopen_send({"sealed": "ab" * 10}), "процесс с ключом во входе конверта не ждёт"
    assert len(stdin_lines(host.spawn.popen[-1])) == 1


def test_a_dead_process_on_the_second_line_is_a_reason_not_an_exception(host, caplog):
    """Процесс открытия умер до второй строки: причина уходит основе и админу
    по-русски, без кодовых слов службы хоста; сами её слова — в журнал, иначе
    разбирать сбой нечем."""
    caplog.set_level(logging.DEBUG)
    svc = host.svc
    svc._rsvopen_launch({"await_k": True}, keep_stdin=True)
    host.spawn.stdin_error = BrokenPipeError(32, "Broken pipe")
    why = svc._rsvopen_send({"sealed": "ab" * 10})
    assert why == "ключ процессу открытия не передан — процесс уже завершился", why
    assert "not_running" not in why and "denied" not in why, f"кодовое слово в причине: {why}"
    assert "not_running" in caplog.text and "не передан" in caplog.text, f"отказа службы хоста нет в журнале: {caplog.text}"
    assert len(stdin_lines(host.spawn.popen[-1])) == 1, "конверт лёг мёртвому процессу"


# ── код завершения: такт ────────────────────────────────────────────────────

@pytest.mark.parametrize("step", ["launched", "clone_up", "record_set"])
def test_a_process_that_exited_without_a_result_ends_the_hosting_at_once_with_the_code_and_the_tail(host, step):
    svc = host.svc
    _taking(host)
    host.zone.status = {"step": step}
    host.spawn.err("Traceback (most recent call last):", "  File x", "MemoryError")
    host.spawn.rc = 226
    eventkit.take(svc)
    acts = svc.reserve_in_tick()
    assert svc.reserve_in() == "idle", "процесс мёртв, а резерв ждёт итога 35 минут"
    assert host.zone.names()[-2:] == ["teardown", "wipe"], "данные основы остались в хранилище"
    down = [a[2]["reason"] for a in acts if a[:2] == ("send", "down")]
    assert down and "код 226" in down[0], down
    (failed,) = eventkit.queued(svc, ev.evt_reserveSwitch_hosting_failed)
    assert failed.variant == "aborted" and not notices(acts), (failed, acts)
    text = failed.fields["reason"]
    assert "процесс открытия завершился без итога (код 226)" in text, text
    assert "Traceback (most recent call last): · File x · MemoryError" in text, f"хвоста stderr нет в причине: {text}"


def test_the_tail_is_the_last_three_lines_at_most_200_chars(host):
    svc = host.svc
    _taking(host)
    host.spawn.err("первая", "вторая", "", "третья", "x" * 400)
    host.spawn.rc = 1
    acts = svc.reserve_in_tick()
    reason = svc.rsv_get("rsv_in").get("reason") or ""
    assert "первая" not in reason and "вторая" not in reason, f"в причине больше трёх строк: {reason}"
    tail = reason.split(": ", 1)[1]
    assert tail.startswith("третья · x") and len(tail) == 200, f"хвост {len(tail)} символов: {tail[:40]}…"
    assert sent(acts).count("down") == 1


def test_an_empty_stderr_gives_the_code_without_a_tail(host):
    _taking(host)
    host.spawn.rc = 137
    host.svc.reserve_in_tick()
    assert host.svc.rsv_get("rsv_in").get("reason") == "процесс открытия завершился без итога (код 137)"


def test_a_process_that_exited_zero_without_done_is_still_without_a_result(host):
    """Код 0, а шага done нет — итога всё равно нет: ждать его некому."""
    _taking(host)
    host.zone.status = {"step": "clone_up"}
    host.spawn.rc = 0
    host.svc.reserve_in_tick()
    assert host.svc.reserve_in() == "idle" and "(код 0)" in host.svc.rsv_get("rsv_in").get("reason", "")


def test_a_running_process_changes_nothing(host):
    svc = host.svc
    _taking(host)
    host.zone.status = {"step": "clone_up"}
    host.spawn.rc = None
    acts = svc.reserve_in_tick()
    assert svc.reserve_in() == "taking" and "down" not in sent(acts)
    assert "teardown" not in host.zone.names()


def test_after_done_the_exit_code_is_not_looked_at(host):
    """Процесс дошёл до done и вышел (любым кодом) — зона уже обслуживает,
    снимать её из-за завершения процесса нельзя."""
    svc = host.svc
    _taking(host)
    host.zone.status = {"step": "done"}
    host.spawn.rc = 1
    acts = svc.reserve_in_tick()
    assert svc.reserve_in() == "taking" and "down" not in sent(acts), "обслуживающая зона снята по коду процесса"
    assert host.zone.names() == ["serve"], host.zone.names()


def test_the_fail_step_wins_over_the_exit_code(host):
    """Процесс сам сказал fail и вышел с кодом 1: причина — его, не «без итога»."""
    _taking(host)
    host.zone.status = {"step": "fail", "reason": "доли не сошлись"}
    host.spawn.rc = 1
    acts = host.svc.reserve_in_tick()
    assert [a[2]["reason"] for a in acts if a[:2] == ("send", "down")] == ["доли не сошлись"]


def test_the_exit_is_reported_once(host):
    _taking(host)
    host.spawn.rc = 1
    assert "down" in sent(host.svc.reserve_in_tick())
    assert host.svc.reserve_in_tick() == [], "отказ по коду процесса повторяется на каждом такте"


def test_after_an_agent_restart_the_exit_code_is_still_known(host):
    """Агент перезапустился — его памяти о процессе нет, а юнит у службы хоста
    остался: код завершения известен и теперь, срыв — сразу, а не по сроку;
    правило «итог важнее кода» — прежнее."""
    _taking(host)
    for name in ("_rsvopen_watch", "_rsvopen_stdin_open"):
        host.svc.__dict__.pop(name, None)
    host.zone.status = {"step": "clone_up"}
    assert host.svc._rsvopen_exit() == (None, ""), "процесс идёт — кода нет"
    host.spawn.rc = 137
    acts = host.svc.reserve_in_tick()
    assert host.svc.reserve_in() == "idle", "после перезапуска агента мёртвый процесс ждали бы до срока"
    downs = [a[2]["reason"] for a in acts if a[:2] == ("send", "down")]
    assert len(downs) == 1 and "137" in downs[0], downs


def test_after_an_agent_restart_a_done_still_wins_over_the_code(host):
    _taking(host)
    host.svc.__dict__.pop("_rsvopen_watch", None)
    host.zone.status = {"step": "done", "record": "skipped"}
    host.spawn.rc = 0
    acts = host.svc.reserve_in_tick()
    assert host.svc.reserve_in() == "taking" and "down" not in sent(acts)


def test_a_host_service_that_does_not_answer_is_not_an_exit(host, core_inproc):
    """Служба хоста не прочла свойства юнита — «не узнать», а не «процесс умер»."""
    from awgbot.proto.errors import ApiError
    _taking(host)
    host.zone.status = {"step": "clone_up"}
    host.spawn.rc = 1
    core_inproc.host.on(("systemctl", "show", O.OPEN_SERVICE), ApiError("failed", {"cmd": "systemctl", "why": "timeout"}))
    assert host.svc._rsvopen_exit() == (None, "")
    host.svc.reserve_in_tick()
    assert host.svc.reserve_in() == "taking"


def _status_then(host, monkeypatch, first: dict, then: dict) -> None:
    """open.status меняется между чтением такта и кодом завершения: первое чтение — `first`,
    дальше — `then` (процесс записал итог и вышел в этом окне)."""
    seq = {"n": 0}

    def status():
        seq["n"] += 1
        return dict(first if seq["n"] == 1 else then)
    monkeypatch.setattr(rsvzone, "open_status", status)


def test_a_done_written_right_before_the_exit_is_a_result_not_a_failure(host, monkeypatch):
    """Гонка «прочитали open.status → спросили код юнита»: процесс записал done между ними
    и вышел с кодом 0 — это итог, зона обслуживает, а не «завершился без итога (код 0)»."""
    svc = host.svc
    _taking(host)
    _status_then(host, monkeypatch, {"step": "record_fact"}, {"step": "done", "record": "skipped"})
    host.spawn.rc = 0
    acts = svc.reserve_in_tick()
    assert svc.reserve_in() == "taking" and "down" not in sent(acts), acts
    assert "teardown" not in host.zone.names() and "serve" in host.zone.names(), host.zone.names()


def test_a_fail_written_right_before_the_exit_gives_its_own_reason(host, monkeypatch):
    svc = host.svc
    _taking(host)
    _status_then(host, monkeypatch, {"step": "record_set"}, {"step": "fail", "reason": "факт записи не подтвердился за 30 минут"})
    host.spawn.rc = 1
    acts = svc.reserve_in_tick()
    assert [a[2]["reason"] for a in acts if a[:2] == ("send", "down")] == ["факт записи не подтвердился за 30 минут"]
