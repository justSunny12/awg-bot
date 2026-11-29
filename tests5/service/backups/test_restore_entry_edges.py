"""Края входа слияния копии: агент работает — отказ до любой работы; сборка не пишет живых настроек и секретов;
живая база не открылась — отказ, а не слияние «как будто её нет»; сигнал, обрыв stdout и негодный журнал
результата убирают всё, что вход положил; расшифрованная копия лежит в каталоге данных и не переживает запуск;
член архива больше предела службы хоста — отказ; аргументы — двумя дескрипторами.

Цена ошибки: слияние при работающем агенте судит по базе, которую тот пишет; шаг, записавший живой файл
настроек или секретов, меняет сервер до того, как сценарий решил его менять, и отказ этого уже не вернёт;
расшифрованная база в общем `/tmp` или результат после сигнала — ключи и люди сервера там, где их не ждут.
"""
from __future__ import annotations

import os
import signal
from pathlib import Path
from typing import Any

import pytest

from awgbot.agent import restore as entry
from awgbot.agent.backups import merging as bk
from awgbot.agent.kernel.conf import Files
from awgbot.agent.kernel.errors import DbFileError
from awgbot.agent.kernel.merging import Merging
from awgbot.agent.kernel.wiring import Built
from awgbot.agent.subscription.model import THRESHOLDS
from awgbot.proto.errors import RemoteError
from tests5.service.backups._entry import refusal, rig, steps

assert rig                                          # фикстура обвязки — в пространстве имён модуля

SECRET = "GW_BOT_TOKEN_1"


class _Agent:
    """Клиент сокета агента: привет — ответ `reply` (исключение — отказ)."""
    reply: Exception | None = None

    def __init__(self, path: str, **_kw: Any) -> None:
        self.closed = False

    def greet(self) -> None:
        if self.reply is not None:
            raise self.reply

    def close(self) -> None:
        self.closed = True


@pytest.mark.parametrize("reply", [None, RemoteError("denied", {"why": "hello"})])
def test_a_running_agent_refuses_stop_before_any_work(rig, monkeypatch, reply):
    Path(rig.conf.sock).write_bytes(b"")
    monkeypatch.setattr(_Agent, "reply", reply)
    monkeypatch.setattr(entry, "SyncClient", _Agent)
    rc, out, err = rig.run(rig.prepare())
    assert (rc, out, refusal(err)["code"]) == (1, b"", "stop")
    assert rig.news() == []


def test_a_socket_left_by_a_stopped_agent_does_not_stop_the_merge(rig, monkeypatch):
    Path(rig.conf.sock).write_bytes(b"")
    monkeypatch.setattr(_Agent, "reply", RemoteError("unavailable", {"why": "connect"}))
    monkeypatch.setattr(entry, "SyncClient", _Agent)
    rc, _out, err = rig.run(rig.prepare())
    assert rc == 0, err


def _live_files(rig: Any) -> tuple[Path, Path]:
    conf = rig.etc / "agent/subscription.yaml"
    files = Files(rig.etc)
    files.declare([THRESHOLDS])
    files.put(THRESHOLDS, [(4320, "DUMMY-3d")])
    secrets = rig.etc / "agent/secrets.env"
    secrets.write_text(f"{SECRET}=DUMMY\n")
    os.chmod(secrets, 0o600)
    return conf, secrets


@pytest.mark.parametrize("write", ["conf.put", "conf.drop", "secrets.put", "secrets.drop"])
def test_a_step_writing_live_settings_or_secrets_drops_the_entry_and_leaves_them(rig, monkeypatch, write):
    conf, secrets = _live_files(rig)
    before = {p: (p.read_bytes(), os.stat(p).st_mtime_ns) for p in (conf, secrets)}
    made: list[Any] = []
    real_env = entry.server_role.EnvFile

    def env(*a: Any, **kw: Any) -> Any:
        made.append(real_env(*a, **kw))
        return made[-1]
    monkeypatch.setattr(entry.server_role, "EnvFile", env)
    real = entry.assemble
    box: list[Any] = []

    def assemble(c: Any, kernel: Any, clock: Any) -> Any:
        box.append(real(c, kernel, clock))
        return box[-1]
    monkeypatch.setattr(entry, "assemble", assemble)

    def step(m: Merging) -> None:
        files = box[-1].base.conf
        if write == "conf.put":
            files.put(THRESHOLDS, [(60, "DUMMY-1h")])
        elif write == "conf.drop":
            files.drop(THRESHOLDS)
        elif write == "secrets.put":
            made[-1].put(SECRET, "DUMMY-other")
        else:
            made[-1].drop(SECRET)
    steps(monkeypatch, Built("probe", object, None, merge={"main": step}))
    rc, out, err = rig.run(rig.prepare(same=False))
    assert (rc, out, refusal(err)["code"]) == (1, b"", "merge")
    assert {p: (p.read_bytes(), os.stat(p).st_mtime_ns) for p in (conf, secrets)} == before
    assert rig.news() == []


def test_a_live_base_not_opening_on_the_other_line_refuses_merge(rig, monkeypatch):
    real = entry.open_ro

    def open_ro(path: Any) -> Any:
        if Path(path) == rig.live:
            raise DbFileError("not a database")
        return real(path)
    monkeypatch.setattr(entry, "open_ro", open_ro)
    rc, _out, err = rig.run(rig.prepare(same=False))
    assert (rc, refusal(err)) == (1, {"code": "merge", "detail": "DbFileError"})
    assert rig.news() == []


def test_the_decrypted_copy_lies_in_the_data_folder_and_no_work_folder_outlives_the_run(rig, monkeypatch):
    stale = rig.data / (entry.WORK + "old")
    stale.mkdir()
    (stale / bk.COPY_DB).write_bytes(b"left")
    seen: list[list[str]] = []
    steps(monkeypatch, Built("probe", object, None, merge={"main": lambda m: seen.append(
        sorted(p.name for d in rig.data.glob(entry.WORK + "*") for p in d.iterdir()))}))
    rc, _out, err = rig.run(rig.prepare(same=False))
    assert rc == 0, err
    assert seen == [[bk.COPY_DB]], "копия′ — не в каталоге данных или прежний каталог не убран"
    assert list(rig.data.glob(entry.WORK + "*")) == []


def test_an_exit_by_signal_cleans_the_result_and_the_work_folder(rig, monkeypatch):
    def stop(m: Merging) -> None:
        m.put("agent/schedule.yaml", b"x")
        raise SystemExit(128 + signal.SIGTERM)
    steps(monkeypatch, Built("probe", object, None, merge={"main": stop}))
    with pytest.raises(SystemExit):
        rig.run(rig.prepare(same=False))
    assert rig.news() == [] and list(rig.data.glob(entry.WORK + "*")) == []


def test_sigterm_and_sighup_become_an_exit(monkeypatch):
    got: dict[int, Any] = {}
    monkeypatch.setattr(entry.signal, "signal", lambda sig, fn: got.__setitem__(sig, fn))
    entry.signals()
    assert set(got) == {signal.SIGTERM, signal.SIGHUP}
    with pytest.raises(SystemExit):
        got[signal.SIGTERM](signal.SIGTERM, None)


class _Broken:
    def write(self, data: bytes) -> int:
        raise BrokenPipeError("closed")

    def flush(self) -> None:
        pass


def test_a_broken_stdout_cleans_the_result_and_says_merge_last(rig):
    rc, _out, err = rig.run(rig.prepare(), out=_Broken())
    assert (rc, refusal(err)["code"]) == (1, "merge")
    assert rig.news() == []


def test_a_journal_not_turned_to_delete_refuses_merge():
    class Con:
        def execute(self, sql: str) -> Any:
            return self

        def fetchone(self) -> tuple[str]:
            return ("wal",)
    with pytest.raises(bk.Refused) as e:
        entry._delete_journal(Con())
    assert e.value.code == "merge"


def test_a_member_of_the_copy_over_the_limit_of_the_host_refuses_unpack(rig):
    rc, _out, err = rig.run(rig.prepare(extra={"awg/awg0.conf": b"x" * (bk.MEMBER_MAX + 1)}))
    assert (rc, refusal(err)["code"]) == (1, "unpack")


@pytest.mark.parametrize("argv, want", [
    (["--copy-fd", "3", "--plan-fd", "4"], (3, 4)),
    (["--plan-fd", "7", "--copy-fd", "5"], (5, 7)),
    ([], None), (["--copy-fd", "3"], None), (["--copy-fd", "x", "--plan-fd", "4"], None),
    (["--copy-fd", "3", "--copy-fd", "4"], None), (["--copy-fd", "3", "--plan-fd", "4", "--x"], None),
])
def test_the_copy_and_the_plan_come_by_two_descriptors(argv, want):
    if want is None:
        with pytest.raises(ValueError):
            entry.fds(argv)
    else:
        assert entry.fds(argv) == want


def test_main_reads_the_copy_and_the_plan_from_their_descriptors(monkeypatch):
    got: list[tuple[bytes, bytes]] = []
    monkeypatch.setattr(entry, "settings", lambda env: object())
    monkeypatch.setattr(entry, "signals", lambda: None)
    monkeypatch.setattr(entry, "run", lambda conf, raw, plan, out, err, clock: got.append((raw, plan)) or 0)
    copy_r, copy_w = os.pipe()
    plan_r, plan_w = os.pipe()
    os.write(copy_w, b"sealed")
    os.write(plan_w, b"{}")
    os.close(copy_w)
    os.close(plan_w)
    assert entry.main(["--copy-fd", str(copy_r), "--plan-fd", str(plan_r)]) == 0
    assert got == [(b"sealed", b"{}")]
