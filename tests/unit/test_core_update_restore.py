"""core: запуск восстановления из резервной копии (`update.restore`).

Агент называет данные — файл копии, скачанный выпуск копии и его версию; программу
и аргументы составляет core: установленный `awg-bot restore --yes [--release <архив>]
<копия>` из своего перечня программ, временным юнитом вне групп процессов частей.
Хост — подставной (`FakeHost`).

Цена ошибки:
- root-скрипт читает файл, который агент назвал мимо каталога копий (ссылкой, обходом
  каталогов, подкаталогом), — агент без прав root читает руками root что угодно;
- команду восстановления составил вызывающий — агент запускает от root свою программу;
- запуск в группе процессов core или агента — остановка служб посреди восстановления
  снимает его самого;
- отказ не освобождает замок — установка и следующее восстановление «заняты» до
  перезапуска core;
- гостевой экземпляр или процесс открытия резерва запускает восстановление хоста.
"""
from __future__ import annotations

import hashlib
import os
import re
import threading
from pathlib import Path

import pytest

from awgbot.agent.backups import _restore
from awgbot.common import timeouts
from awgbot.core.os.host import Done, LinuxHost
from awgbot.core.os.programs import AWG_BOT, PROGRAMS
from awgbot.core.update import api as update_api
from awgbot.core.update import model as M
from awgbot.core.update import ops as U
from awgbot.core.update.ops import Update
from awgbot.domain.fleet import restore as fleet_restore
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.proto.transport.inproc import InProc
from tests.botscript import core_value
from tests.corekit import FakeHost, File, core_over, installer_units, release_tgz

pytestmark = pytest.mark.unit

BK = f"{U.DATA_DIR}/{U.BACKUPS}"
COPY = f"{BK}/{_restore.RESTORE_PENDING}"
REL = f"{BK}/{fleet_restore.RELEASE_FILE}"
RUNNING = f"{U.DATA_DIR}/{U.RUNNING}"


def _box(*, installer: bool = True, keys: Path | None = None) -> tuple[FakeHost, Update]:
    host = FakeHost(helpers=(AWG_BOT,))
    if installer:
        host.files[AWG_BOT] = File(b"", 0o755)
    host.files[COPY] = File(b"DUMMY-copy", 0o600)
    host.files[REL] = File(b"DUMMY-release", 0o600)
    return host, (Update(host) if keys is None else Update(host, keys_dir=keys))


def _denied(call) -> dict:
    with pytest.raises(ApiError) as ei:
        call()
    assert ei.value.name == "denied", ei.value
    return dict(ei.value.data)


# ── договор ──────────────────────────────────────────────────────────────────

def test_the_operation_is_an_action_of_the_apply_class_with_data_only():
    """Действие класса «применение»: постановка юнита в него укладывается, итога
    восстановления никто не ждёт. Аргументы — только данные: два пути и версия."""
    fn = ops_of(update_api.Api, "update")["restore"]
    assert kind_of(fn) == "act" and time_ms(fn) == timeouts.CLASS_MS["apply"]
    assert U.SPAWN_S * 1000 < timeouts.CLASS_MS["apply"]
    assert list(fn.__annotations__) == ["copy", "release", "version", "return"]


# ── что запускается ──────────────────────────────────────────────────────────

def test_the_installed_script_goes_as_a_transient_unit_with_the_copy():
    """Программа — установщик из перечня core (`AWG_BOT`), не путь от агента;
    временный юнит `systemd-run --collect` — вне групп процессов core и агента;
    окружения сверх своего нет; ничего не пишется и не убирается."""
    host, up = _box()
    assert up.restore(COPY, "", "") is None
    (unit,) = installer_units(host)
    assert unit.args == ("restore", "--yes", COPY) and unit.env == {} and unit.timeout == U.SPAWN_S
    assert unit.unit.startswith(U.UNIT_RESTORE + "-") and unit.unit != U.UNIT_RESTORE + "-"
    (run,) = [e for e in host.events if e.kind == "run"]
    assert run.argv[0] == "systemd-run" and "systemd-run" in PROGRAMS
    assert run.argv[1:3] == ("--collect", "--quiet") and run.env == {} and run.stdin is None
    assert run.argv[run.argv.index(f"--unit={unit.unit}") + 1] == AWG_BOT
    assert host.kinds() == ["run"], "запуск восстановления что-то записал или убрал на хосте"


def test_the_release_of_the_copy_goes_as_the_installed_script_reads_it(caplog):
    """Переход на выпуск копии — тем же разбором, что у установленного скрипта
    (`--release <архив>` перед файлом копии, как его кладёт и терминальный путь);
    версия выпуска — только в журнал core. Архив выпуска core не открывает: что в
    нём (выпуск до службы хоста или с ней), для запуска не значит ничего — вторую
    половину скрипт выпуска получает от установленного скрипта прежним путём."""
    host, up = _box()
    with caplog.at_level("INFO", logger="awgbot.core"):
        up.restore(COPY, REL, "4.1.0")
    (unit,) = installer_units(host)
    assert unit.args == ("restore", "--yes", "--release", REL, COPY) and unit.env == {}
    assert host.kinds() == ["run"] and host.files[REL].data == b"DUMMY-release"
    assert "4.1.0" in caplog.text and unit.unit in caplog.text
    assert BK not in caplog.text, "в журнал ушёл путь каталога копий, а не имя файла"


def test_each_restore_gets_its_own_unit_name():
    host, up = _box()
    up.restore(COPY, "", "")
    up.restore(COPY, REL, "")
    names = [u.unit for u in installer_units(host)]
    assert len(set(names)) == 2 and all(n.startswith(U.UNIT_RESTORE + "-") for n in names)


# ── правило файлов ───────────────────────────────────────────────────────────

def _put(host: FakeHost, path: str) -> None:
    if path.startswith("/") and os.path.normpath(path) == path:
        host.files[path] = File(b"DUMMY", 0o600)


@pytest.mark.parametrize("path", [
    "/tmp/restore-pending.tgz.enc",                          # вне каталога копий
    f"{U.DATA_DIR}/restore-pending.tgz.enc",                 # каталог данных, не копий
    f"{BK}/restore/pending-aaaaaaaaaaaa.bin",                # подкаталог каталога копий
    f"{BK}/../bot.db",                                       # обход каталогов
    f"{BK}/./restore-pending.tgz.enc",
    f"{BK}//restore-pending.tgz.enc",
    f"{BK}/.hidden",
    f"{BK}/..",
    "restore-pending.tgz.enc",                               # не полный путь
    "",                                                      # у выпуска пусто — перехода нет; у копии — отказ
    f"{BK}/restore-pending.tgz.enc\0x",
], ids=["outside", "data-dir", "subdir", "dotdot", "dot", "double-slash", "hidden", "parent", "relative", "empty",
        "nul"])
@pytest.mark.parametrize("arg", ["copy", "release"])
def test_a_file_not_right_in_the_backup_directory_is_denied_before_anything(path, arg):
    host, up = _box()
    if arg == "release" and not path:
        up.restore(COPY, path, "")
        assert [u.args for u in installer_units(host)] == [("restore", "--yes", COPY)]
        return
    _put(host, path)
    data = _denied(lambda: up.restore(path, REL, "") if arg == "copy" else up.restore(COPY, path, ""))
    assert data == {"why": M.RESTORE_COPY if arg == "copy" else M.RESTORE_RELEASE}
    assert host.events == [] and installer_units(host) == []


@pytest.mark.parametrize("kind", ["link", "dir", "missing", "linked-dir"])
@pytest.mark.parametrize("arg", ["copy", "release"])
def test_a_link_a_directory_or_no_file_is_denied(kind, arg):
    """Ссылка на месте файла (на чужой файл), каталог, нет файла, каталог копий —
    ссылка: root-скрипт не читает ничего, кроме обычного файла в самом каталоге."""
    host, up = _box()
    path = COPY if arg == "copy" else REL
    if kind == "link":
        host.links[path] = "/etc/shadow"
    elif kind == "dir":
        del host.files[path]
        host.dirs.add(path)
    elif kind == "missing":
        del host.files[path]
    else:
        host.links[BK] = "/etc"
    data = _denied(lambda: up.restore(COPY, REL, ""))
    assert data == {"why": M.RESTORE_COPY if arg == "copy" or kind == "linked-dir" else M.RESTORE_RELEASE}
    assert host.events == []


def test_the_names_the_agent_uses_are_taken_and_the_directory_is_the_scripts_one():
    """Файл копии из чата и выпуск копии агент кладёт под этими именами в каталог копий
    каталога данных — тот же, что у скрипта поставки и у агента на хосте."""
    for name in (_restore.RESTORE_PENDING, fleet_restore.RELEASE_FILE):
        assert U._NAME.fullmatch(name), name
    assert core_value("DATA_DIR") == U.DATA_DIR and core_value("BACKUP_DIR") == f"$DATA_DIR/{U.BACKUPS}"
    update_sh = Path(__file__).resolve().parents[2] / "install" / "lib" / "update.sh"
    assert f'"$DATA_DIR/{U.RUNNING}"' in update_sh.read_text(encoding="utf-8")


# ── версия ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("version", ["v4.1.0", "4.1", "4.1.0;rm -rf /", "4.1.0\n", "1.2.3.4.5", "4.1.0 ", "a.b.c"])
def test_a_version_not_by_form_is_denied(version):
    host, up = _box()
    assert _denied(lambda: up.restore(COPY, REL, version)) == {"why": M.RESTORE_VERSION}
    assert host.events == []


@pytest.mark.parametrize("version", ["4.2.0", "4.9.0.12", "10.0.1"])
def test_a_version_by_form_is_taken(version):
    host, up = _box()
    up.restore(COPY, REL, version)
    assert len(installer_units(host)) == 1


# ── замок установки ──────────────────────────────────────────────────────────

def test_a_live_installer_under_the_install_lock_is_install_busy():
    host, up = _box()
    host.files[RUNNING] = File(b"4242\n", 0o644)
    host.files["/proc/4242"] = File(b"", 0o555)
    assert _denied(lambda: up.restore(COPY, "", "")) == {"why": M.INSTALL_BUSY}
    assert installer_units(host) == []
    del host.files["/proc/4242"]                              # установщик кончился — замок свободен
    up.restore(COPY, "", "")
    assert len(installer_units(host)) == 1


@pytest.mark.parametrize("mark", [b"", b"1\n", b"0", b"not-a-pid", b"4242 extra", b"\xff\xfe"])
def test_a_mark_without_a_live_installer_does_not_hold_the_restore(mark):
    host, up = _box()
    host.files[RUNNING] = File(mark, 0o644)
    up.restore(COPY, "", "")
    assert len(installer_units(host)) == 1


def test_an_install_being_checked_holds_the_restore_and_the_lock_is_released(tmp_path):
    """Установка проверяет архив и ставит юнит — восстановление «занято»; после неё —
    запускается. Ждём событий, не времени."""
    host, up = _box(keys=tmp_path / "no-keys")              # без ключей архив принят по sha256
    data = release_tgz()
    blob = tmp_path / "blob"
    blob.write_bytes(data)
    inside, go = threading.Event(), threading.Event()

    def slow(argv, stdin):
        if "update" in argv:
            inside.set()
            assert go.wait(30)
        return Done(0, "", "")
    host.on(("systemd-run",), slow)
    fd = os.open(blob, os.O_RDONLY)
    t = threading.Thread(target=lambda: up.apply(fd, "", "", hashlib.sha256(data).hexdigest()))
    t.start()
    try:
        assert inside.wait(30)
        assert _denied(lambda: up.restore(COPY, "", "")) == {"why": M.INSTALL_BUSY}
    finally:
        go.set()
        t.join(30)
    up.restore(COPY, "", "")
    assert [u.args[0] for u in installer_units(host)] == ["update", "restore"]


# ── отказ запуска ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("answer, data", [
    (Done(1, "", "Failed to start transient service unit: Unit exists\n"), {"cmd": "systemd-run", "code": 1}),
    (ApiError("unavailable", {"cmd": "systemd-run"}), {"cmd": "systemd-run", "why": "absent"}),
    (ApiError("failed", {"cmd": "systemd-run", "why": "timeout", "tail": ""}),
     {"cmd": "systemd-run", "why": "timeout"}),
], ids=["refused", "absent", "timeout"])
def test_a_unit_that_was_not_set_is_failed_and_frees_the_lock(answer, data):
    host, up = _box()
    host.on(("systemd-run",), answer)
    with pytest.raises(ApiError) as ei:
        up.restore(COPY, REL, "")
    assert ei.value.name == "failed" and data.items() <= ei.value.data.items(), ei.value
    assert host.kinds() == ["run"] and COPY in host.files and REL in host.files, "файлы агента тронуты"
    host.on(("systemd-run",), Done(0, "", ""))
    up.restore(COPY, REL, "")                                 # замок отпущен
    assert len(installer_units(host)) == 2


def test_without_the_installer_nothing_is_started():
    host, up = _box(installer=False)
    with pytest.raises(ApiError) as ei:
        up.restore(COPY, "", "")
    assert ei.value.name == "failed" and ei.value.data == {"cmd": "awg-bot", "why": "absent"}
    assert host.events == []


# ── провод и кто вправе звать ────────────────────────────────────────────────

def _wire(tmp_path, client: str = "agent"):
    host = FakeHost(helpers=(AWG_BOT,))
    host.files[AWG_BOT] = File(b"", 0o755)
    host.files[COPY] = File(b"DUMMY-copy", 0o600)
    built = core_over(host, tmp_path / "desired")
    ip = InProc(built.dispatcher, client=client, part=client, via="core")
    ip.hello()
    return host, remote(update_api.Api, "update", ip)


def test_over_the_wire_the_agent_starts_it_and_a_denial_names_its_reason(tmp_path):
    host, stub = _wire(tmp_path)
    assert stub.restore(COPY, "", "") is None
    assert [u.args for u in installer_units(host)] == [("restore", "--yes", COPY)]
    with pytest.raises(RemoteError) as ei:
        stub.restore("/etc/shadow", "", "")
    assert ei.value.name == "denied" and ei.value.data == {"why": M.RESTORE_COPY} and ei.value.via == "core"


def test_a_path_over_its_limit_does_not_leave_the_caller(tmp_path):
    host, stub = _wire(tmp_path)
    for args in ((f"{BK}/" + "a" * M.PATH_MAX, "", ""), (COPY, "", "1" * 40)):
        with pytest.raises(ValueError):
            stub.restore(*args)
    assert host.events == []


@pytest.mark.parametrize("client", ["guest", "open"])
def test_only_the_agent_of_the_host_may_start_a_restore(tmp_path, client):
    """Гостевой агент и процесс открытия резерва этой операции не видят."""
    host, stub = _wire(tmp_path, client)
    with pytest.raises(RemoteError) as ei:
        stub.restore(COPY, "", "")
    assert ei.value.name == "unknown_op", ei.value
    assert host.events == []


# ── обычный файл у хоста ─────────────────────────────────────────────────────

def test_regular_is_a_file_itself_not_a_link_a_directory_or_a_pipe(tmp_path):
    h = LinuxHost()
    f = tmp_path / "file"
    f.write_bytes(b"DUMMY")
    (tmp_path / "link").symlink_to(f)
    (tmp_path / "dir").mkdir()
    os.mkfifo(tmp_path / "fifo")
    assert h.regular(str(f)) is True
    for name in ("link", "dir", "fifo", "missing"):
        assert h.regular(str(tmp_path / name)) is False, name
    with pytest.raises(ValueError):
        h.regular("relative/path")
    fake = FakeHost()
    fake.files["/x/file"] = File(b"", 0o600)
    fake.files["/x/link"] = File(b"", 0o600)
    fake.links["/x/link"] = "/x/file"
    fake.dirs.add("/x/dir")
    assert (fake.regular("/x/file"), fake.regular("/x/link"), fake.regular("/x/dir"), fake.regular("/x/no")) == \
        (True, False, False, False)
    with pytest.raises(ValueError):
        fake.regular("relative/path")


def test_the_version_form_matches_the_version_numbers_of_the_delivery():
    """Номер версии поставки (`__version__`) проходит форму core — запуск с переходом
    на выпуск своей линии не упирается в неё."""
    from awgbot.common import version
    assert U._VERSION.fullmatch(version.current()), version.current()
    assert re.fullmatch(r"[0-9.]+", version.current())
