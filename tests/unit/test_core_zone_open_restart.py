"""core: вторая строка процесса открытия резерва после перезапуска core
(`core/zone/opener.py`).

Цена ошибки: core, перезапущенный посреди ожидания ключа (падение, правка
юнита), отвечает «процесс не ждёт», хотя процесс жив и ждёт файл, — ключ пакета
не доходит, открытие срывается по сроку ожидания, зона снимается и всё
начинается заново; запись пути, пережившая своё ожидание, или путь из записи не
той формы — конверт с ключом ложится туда, где его никто не ждёт.

Хост — подставной (`FakeHost`), юнит процесса — `OpenUnit`; перезапуск core —
новый модуль зоны над тем же хостом; пересоздание каталога времени работы
core при его остановке — уборка файлов под ним.
"""
from __future__ import annotations

import posixpath
from pathlib import Path

import pytest

from awgbot.core.os.jobs import Jobs
from awgbot.core.os.programs import AWG_BOT
from awgbot.core.zone import opener as O
from awgbot.core.zone.ops import Zone
from awgbot.proto.errors import ApiError
from tests.corekit import SCRIPTS, FakeHost, File, OpenUnit

pytestmark = pytest.mark.unit

STATE = Path("/var/lib/awg-core")
RUNTIME = posixpath.dirname(O.OPEN_DIR)                  # каталог времени работы core: над каталогом входа


def _note() -> str:
    return f"{RUNTIME}/{O.OPEN_WAIT_NOTE}"


LINE = '{"sealed": "abab"}'


class _Env:
    def __init__(self):
        self.host = FakeHost(scripts=(SCRIPTS,), helpers=(AWG_BOT,))
        self.host.files[AWG_BOT] = File(b"", 0o755)
        self.unit = OpenUnit(self.host)
        self.zone = self.restart()

    def restart(self, *, wiped: bool = False) -> Zone:
        """Новый процесс core: память модуля пуста, хост и юнит процесса — прежние;
        `wiped` — каталог времени работы core при остановке пересоздан пустым."""
        if wiped:
            for path in [p for p in self.host.files if p.startswith(RUNTIME + "/")]:
                del self.host.files[path]
        self.zone = Zone(self.host, Jobs(), scripts=SCRIPTS, links_dir="/var/lib/awg-test/links", state=STATE)
        return self.zone

    def start(self, await_k=True):
        self.zone.open_start('{"await_k": true}', await_k, 0, 0, 0)
        return self.unit.launches[-1]

    def why(self, call, *a):
        with pytest.raises(ApiError) as ei:
            call(*a)
        return ei.value.data.get("why")


@pytest.fixture()
def env():
    return _Env()


@pytest.mark.parametrize("restart", [False, True])
def test_the_second_line_reaches_a_waiting_process_across_a_core_restart(env, restart):
    launch = env.start()
    if restart:
        env.restart()
    assert env.zone.open_state().run == "running"
    env.zone.open_send(LINE)
    assert env.unit.line_of(launch) == LINE.encode()
    assert env.host.files[launch.line].mode == 0o600
    assert env.why(env.zone.open_send, LINE) == "not_waiting", "вторая строка легла дважды"
    assert _note() not in env.host.files


def test_a_wiped_runtime_directory_refuses_the_second_line_with_a_reason(env):
    """Каталог входа пересоздан: процесс в своей песочнице ждёт строку в прежнем —
    отказ с причиной сразу, а не строка в новый каталог до срока ожидания."""
    launch = env.start()
    env.restart(wiped=True)
    assert env.why(env.zone.open_send, LINE) == "not_waiting"
    assert env.unit.line_of(launch) is None


def test_the_note_is_private_and_outside_everything_the_process_may_write(env):
    launch = env.start()
    note = env.host.files[_note()]
    assert note.data.decode() == launch.line and note.mode == 0o600
    rw = launch.props()["ReadWritePaths"]
    assert not any(_note().startswith(p.lstrip("-").rstrip("/") + "/") for p in " ".join(rw).split()), rw
    assert not _note().startswith(O.OPEN_DIR + "/")


@pytest.mark.parametrize("how", ["stop", "start_without_line", "gone"])
def test_the_note_goes_away_with_the_wait(env, how):
    launch = env.start()
    if how == "stop":
        env.zone.open_stop()
    elif how == "start_without_line":
        env.start(await_k=False)
    else:
        env.unit.gone = True
    env.restart()
    want = "not_running" if how == "gone" else "not_waiting"
    assert env.why(env.zone.open_send, LINE) == want
    assert _note() not in env.host.files and env.unit.line_of(launch) is None


def test_a_note_of_another_shape_is_not_a_place_to_write(env):
    env.start()
    env.host.files[_note()] = File(b"/etc/awg-bot/env", 0o600)
    env.restart()
    assert env.why(env.zone.open_send, LINE) == "not_waiting"
    assert env.host.files.get("/etc/awg-bot/env") is None
