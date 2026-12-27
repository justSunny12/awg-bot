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
from tests5.core.route.test_core5_route_provision import NO_PACKAGE, PARAMS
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
    system.program("dpkg-query", **NO_PACKAGE)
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
        assert marks.read_text().split() == ["start", "end"] * 2, "шаг пакета оборван остановкой"
        assert _jobs_lock_free(system), "замок заданий держится после выхода процесса"
    finally:
        go.touch()
        first.close()

    # пакет поставлен; dpkg говорит «ii»: шаг пакета второй раз не нужен
    system.program("dpkg-query", out="ii ")
    second = _Core(system, "2")
    try:
        _until(second.answers, "новый процесс поднялся")
        job = second.call("route.provision", keepalive="20-40").job
        ran = _wait_job(second, job)
        assert ran.end == "ok", ran
        asks = system.calls("dpkg-query")
        assert asks and all("dnsmasq-base" in a.args for a in asks), [a.argv for a in asks]
        assert marks.read_text().split() == ["start", "end"] * 2, "пакет ставился второй раз"
        assert second.stop() == 0
    finally:
        second.close()


# ── остановка не ждёт длинных чтений остановленного агента ─────────────────────
# Обновление останавливает агента, затем службу хоста; у неё в этот момент висят его длинные
# чтения — ожидание правки конфига (всегда) и ожидание итога задания. Цена ошибки: каждое
# обновление ждёт их срок (до 10 и до 50 с) без всякой пользы.
STOP_FAST_S = 3.0


def _codec(op: str) -> codec.MethodCodec:
    return codec.MethodCodec(contract.op_fn(op), owner=op.split(".", 1)[0])


async def _hang(sock: str, op: str, **kwargs):
    """Длинное чтение `op` на своём соединении. Отдаётся, когда служба хоста ответила на вызов,
    посланный тем же соединением следом: значит, приняла и чтение. Ответ — задача чтения,
    соединение и его читатель."""
    peer, reading = await connect_unix(sock, part="agent", via="core")
    await peer.hello()
    task = asyncio.ensure_future(peer.call(op, _codec(op).encode_params(kwargs)))
    await peer.call("job.running", _codec("job.running").encode_params({}))
    return task, peer, reading


async def _drop(task, peer, reading) -> None:
    peer.shut()
    await asyncio.gather(task, reading, return_exceptions=True)


def _base_dirs(system: FakeSystem) -> None:
    system.dir("/etc/awg-bot/core")
    system.dir("/run/awg-core", 0o750)


def test_b_stop_does_not_wait_for_config_waits_of_a_gone_client_and_of_a_connected_one(system):
    from awgbot.core.iface.model import WATCH_MAX
    from tests5.core.iface import _make as iface_mk

    _base_dirs(system)
    system.file(f"{iface_mk.AWG_DIR}/awg0.conf", iface_mk.conf_text(), 0o600)
    core = _Core(system, "w")
    try:
        _until(core.answers, "служба хоста поднялась")
        rev = core.call("iface.conf_wait", iface="awg0", seen=None, seconds=1).rev

        async def go():
            gone = await _hang(core.sock, "iface.conf_wait", iface="awg0", seen=rev, seconds=WATCH_MAX)
            await _drop(*gone)                              # клиент ушёл, чтение осталось у службы хоста
            held = await _hang(core.sock, "iface.conf_wait", iface="awg0", seen=rev, seconds=WATCH_MAX)
            started = time.monotonic()
            core.proc.send_signal(signal.SIGTERM)
            code = await asyncio.to_thread(core.proc.wait, WAIT_S)
            took = time.monotonic() - started
            await _drop(*held)
            return code, took
        code, took = asyncio.run(go())
        assert code == 0, core.journal()[-2000:]
        assert took < STOP_FAST_S, f"остановка ждала ожидание правки конфига: {took:.1f} с"
    finally:
        core.close()


def test_c_stop_answers_a_job_wait_at_once_but_still_waits_for_the_job(system):
    marks, go_file = system.base / "apt.marks", system.base / "apt.go"
    _base_dirs(system)
    system.script(HOST_SCRIPT)
    system.script(LINK_SCRIPT)
    system.program("dpkg-query", **NO_PACKAGE)
    apt = system.path("/usr/sbin/apt-get")
    apt.write_text(APT.format(marks=marks, go=go_file), encoding="utf-8")
    apt.chmod(0o755)
    core = _Core(system, "j")
    try:
        _until(core.answers, "служба хоста поднялась")
        core.call("route.host_put", params=PARAMS)
        job = core.call("route.provision", keepalive="20-40").job
        _until(lambda: marks.exists() and "start" in marks.read_text(), "шаг пакета начался")

        async def go():
            held = await _hang(core.sock, "job.wait", id=job, seconds=50)
            started = time.monotonic()
            core.proc.send_signal(signal.SIGTERM)
            # строка «ждёт задания» пишется после закрытия приёма — а оно ждёт начатые чтения
            await asyncio.to_thread(_until, lambda: re.search(r"routeprov \(\d+ ", core.journal()) is not None,
                                    "остановка ждёт задание")
            took = time.monotonic() - started
            await asyncio.wait_for(asyncio.gather(held[0], return_exceptions=True), STOP_FAST_S)
            await _drop(*held)
            return took
        took = asyncio.run(go())
        assert took < STOP_FAST_S, f"остановка ждала ожидание итога задания: {took:.1f} с"
        assert core.proc.poll() is None, "процесс вышел, не дождавшись задания"
        go_file.touch()
        assert core.proc.wait(WAIT_S) == 0
        assert marks.read_text().split() == ["start", "end"] * 2, "шаг пакета оборван остановкой"
    finally:
        go_file.touch()
        core.close()


def test_d_closing_the_job_intake_does_not_stall_the_event_loop(system, monkeypatch):
    """Замок реестра заданий держит вход задания, а тот ждёт замок установщика до двух секунд;
    закрытие приёма заданий в цикле событий стопорило бы на это время весь процесс."""
    import threading

    from awgbot.core import main

    _base_dirs(system)
    built = {}
    real = main.base_of

    def base_of(conf):
        built["base"] = real(conf)
        return built["base"]
    monkeypatch.setattr(main, "base_of", base_of)
    conf = main.configured(system.env())
    ran, released, taken = threading.Event(), threading.Event(), threading.Event()
    box = {}

    def hold(lock) -> None:
        with lock:
            taken.set()
            box["ran_while_held"] = ran.wait(WAIT_S / 6)
        released.set()

    async def go():
        stop = asyncio.Event()
        serving = asyncio.ensure_future(main.serve(conf, stop))
        sock = Path(main.under(conf.root, conf.sock))
        while not sock.exists():
            if serving.done():
                serving.result()
            await asyncio.sleep(0.02)
        box["sock_mode"] = stat.S_IMODE(sock.lstat().st_mode)
        threading.Thread(target=hold, args=(built["base"].jobs._lock,), daemon=True).start()
        await asyncio.to_thread(taken.wait, WAIT_S)
        stop.set()

        async def other() -> None:
            await asyncio.sleep(0.1)
            ran.set()
        await asyncio.gather(other(), serving)
    asyncio.run(go())
    assert box["sock_mode"] == 0o660, "сокет службы хоста открыт не только владельцу и группе агента"
    assert released.is_set()
    assert box["ran_while_held"], "цикл событий стоял, пока замок реестра заданий был занят"
