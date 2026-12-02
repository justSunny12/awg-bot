"""Остановка процесса службы хоста посреди задания: приём закрыт сразу, задание доходит до
своего исхода, процесс выходит кодом 0; следующий процесс судит пакет по dpkg.

Порядок с опыта: развёртывание обвязки ставит пакет резолвера, установка останавливает службу
хоста посреди `apt`, юнит резолвера уже на диске — новый процесс считал развёртывание сделанным,
а пакет оставался недоустановленным. Цена ошибки: оборванный шаг пакета (или скрипта поставки)
оставляет хост наполовину переделанным, а след на диске выдаёт его за готовый.

Процесс — настоящий (`python -m awgbot core`) над подставным корнем; программа пакета —
своя: пишет «start», ждёт файла-отмашки, пишет «end», а сигнал TERM — строкой «term».
"""
from __future__ import annotations

import asyncio
import fcntl
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from awgbot.proto import codec
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.local import connect_unix

from tests5.core.route._make import HOST_SCRIPT, LINK_SCRIPT
from tests5.core.route.test_core5_route_provision import PARAMS, UNITS_WITH, UNITS_WITHOUT
from tests5.core.update import _make as mk
from tests5.kit.core import contract
from tests5.kit.core.system import CORE_STATE, FakeSystem

REPO = Path(__file__).resolve().parents[3]
WAIT_S = 60.0
APT = """#!/bin/sh
trap 'echo term >> "{marks}"' TERM
echo start >> "{marks}"
while [ ! -e "{go}" ]; do sleep 0.05; done
echo end >> "{marks}"
"""


@pytest.fixture()
def system():
    """Подставной корень под коротким путём: путь сокета у AF_UNIX — не длиннее сотни байт."""
    base = tempfile.mkdtemp(prefix="awg", dir="/tmp")
    try:
        yield FakeSystem(Path(base) / "c")
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _until(fact, what: str) -> None:
    deadline = time.monotonic() + WAIT_S
    while not fact():
        if time.monotonic() > deadline:
            raise AssertionError(f"не дождались: {what}")
        time.sleep(0.02)


class _Core:
    """Процесс службы хоста и клиент агента к его сокету."""

    def __init__(self, system: FakeSystem, tag: str) -> None:
        self.env = system.env()
        self.sock = str(system.path(self.env["AWG_CORE_SOCK"]))
        env = {k: v for k, v in os.environ.items() if not k.startswith("AWG_")}
        env.update(self.env, PYTHONPATH=str(REPO))
        self.log = open(system.base / f"core-{tag}.log", "wb")
        self.proc = subprocess.Popen([sys.executable, "-m", "awgbot", "core"], env=env, cwd=REPO,
                                     stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log)

    def call(self, op: str, *, fds: tuple[int, ...] = (), **kwargs):
        """Вызов операции новым соединением: ответ по договору либо `RemoteError` как есть."""
        mc = codec.MethodCodec(contract.op_fn(op), owner=op.split(".", 1)[0])
        plain = {k: (fds.index(v) if k in mc.fd_params else v) for k, v in kwargs.items()}

        async def go():
            peer, reading = await connect_unix(self.sock, part="agent", via="core")
            try:
                await peer.hello()
                result, extra = await peer.call(op, mc.encode_params(plain), fds=fds)
                for fd in extra:
                    os.close(fd)
                return mc.decode_result(result)
            finally:
                peer.shut()
                await asyncio.gather(reading, return_exceptions=True)
        return asyncio.run(go())

    def journal(self) -> str:
        return Path(self.log.name).read_text(encoding="utf-8", errors="replace")

    def answers(self) -> bool:
        if self.proc.poll() is not None:
            raise AssertionError(f"служба хоста вышла кодом {self.proc.returncode}: {self.journal()[-2000:]}")
        try:
            self.call("job.running")
            return True
        except RemoteError:
            return False

    def refuses_connections(self) -> bool:
        try:
            self.call("job.running")
            return False
        except RemoteError as e:
            return e.name == "unavailable"

    def stop(self) -> int:
        self.proc.send_signal(signal.SIGTERM)
        return self.proc.wait(WAIT_S)

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(WAIT_S)
        self.log.close()


def _jobs_lock_free(system: FakeSystem) -> bool:
    """Проба установщика: второй дескриптор берёт `flock` замка заданий без ожидания."""
    fd = os.open(system.path(f"{CORE_STATE}/jobs.lock"), os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False
    finally:
        os.close(fd)


def _wait_job(core: _Core, job: str):
    deadline = time.monotonic() + WAIT_S
    while time.monotonic() < deadline:
        got = core.call("job.wait", id=job, seconds=5)
        if got.ran is not None:
            return got.ran
    raise AssertionError(f"задание {job} не кончилось")


def test_a_stop_in_the_middle_of_the_package_step_waits_for_it_and_the_next_start_judges_by_dpkg(system):
    marks, go = system.base / "apt.marks", system.base / "apt.go"
    system.dir("/etc/awg-bot/core")
    system.dir("/run/awg-core", 0o750)                     # каталог сокета заводит systemd (RuntimeDirectory=)
    system.script(HOST_SCRIPT)
    system.script(LINK_SCRIPT)
    system.program("systemctl", out=UNITS_WITHOUT, has=["list-unit-files"])
    apt = system.path("/usr/sbin/apt-get")
    apt.write_text(APT.format(marks=marks, go=go), encoding="utf-8")
    apt.chmod(0o755)
    data = mk.archive()
    archive = system.base / "archive.tgz"
    archive.write_bytes(data)

    first = _Core(system, "1")
    try:
        _until(first.answers, "служба хоста поднялась")
        first.call("route.host_put", params=PARAMS)
        first.call("route.provision", keepalive="20-40")
        _until(lambda: marks.exists() and "start" in marks.read_text(), "шаг пакета начался")
        fd = os.open(archive, os.O_RDONLY)
        try:
            with pytest.raises(RemoteError) as e:
                first.call("update.apply", fds=(fd,), archive=fd, sig="", hold="", sha256=mk.sha(data))
        finally:
            os.close(fd)
        assert (e.value.name, e.value.data.get("why"), e.value.data.get("kind")) == ("busy", "job", "routeprov")
        # собранная служба хоста держит замок заданий в своём каталоге состояния — его и пробует установщик
        assert stat.S_IMODE(os.stat(system.path(f"{CORE_STATE}/jobs.lock")).st_mode) == 0o600
        assert not _jobs_lock_free(system), "замок заданий свободен посреди шага пакета"

        first.proc.send_signal(signal.SIGTERM)
        _until(first.refuses_connections, "приём закрыт")
        # остановка дошла до ожидания заданий: строка журнала называет идущий вид и сколько он идёт
        _until(lambda: re.search(r"routeprov \(\d+ ", first.journal()) is not None, "остановка ждёт задание")
        assert first.proc.poll() is None, "процесс вышел, не дождавшись задания"
        go.touch()
        assert first.proc.wait(WAIT_S) == 0
        assert marks.read_text().split() == ["start", "end"], "шаг пакета оборван остановкой"
        assert _jobs_lock_free(system), "замок заданий держится после выхода процесса"
    finally:
        go.touch()
        first.close()

    # пакет поставлен — юнит на диске; dpkg говорит «ii»: шаг пакета второй раз не нужен
    system.program("systemctl", out=UNITS_WITH, has=["list-unit-files"])
    system.program("dpkg-query", out="ii ")
    second = _Core(system, "2")
    try:
        _until(second.answers, "новый процесс поднялся")
        job = second.call("route.provision", keepalive="20-40").job
        ran = _wait_job(second, job)
        assert ran.end == "ok", ran
        [ask] = system.calls("dpkg-query")
        assert "dnsmasq" in ask.args, ask.argv
        assert marks.read_text().split() == ["start", "end"], "пакет ставился второй раз"
        assert second.stop() == 0
    finally:
        second.close()
