"""Агент: восстановление из резервной копии запускает служба хоста (`update.restore`).

Модуль копий зовёт её портом, прежний слой (`launch_restore`) и операция договора
`backups.restore_start` — прежними именами и подписями; процессов из процесса
приложения больше нет (сторож процессов — без исключения для запуска вне своей группы).
Служба хоста — в том же процессе над подставным хостом.

Цена ошибки:
- запасной запуск из процесса приложения пережил переход — агент без прав root его не
  исполнит, а исключение сторожа держит дверь открытой;
- отказ службы хоста дошёл до человека кодом или словом `core`, а не причиной;
- служба хоста прежней сборки (без операции) — восстановление из чата «запустилось», а
  ничего не идёт; или отложенная копия пропала и кнопку не нажать снова;
- гостевой экземпляр дошёл до службы хоста хоста резерва.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from awgbot.agent.backups import _restore
from awgbot.agent.backups import model as bm
from awgbot.common import config as cfg
from awgbot.core import server as core_server
from awgbot.core.files import api as files_api
from awgbot.core.files.ops import Files
from awgbot.core.iface.ops import AWG_DIR
from awgbot.core.update import api as update_api
from awgbot.core.update import model as M
from awgbot.core.update import ops as U
from awgbot.core.update.ops import Update
from awgbot.domain.backup.restore import BackupRestoreMixin
from awgbot.domain.fleet import restore as fleet_restore
from awgbot.infra import coreclient
from awgbot.agent.updates.github import release as ghrel
from awgbot.domain import updinstall as install
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import ApiError
from awgbot.proto.hello import Greeter
from awgbot.proto.ops import ops_of
from awgbot.proto.transport.inproc import InProc
from tests.backupsstand import Stand
from tests.corekit import FakeHost, File, installer_units
from tests.unit import test_arch_processes

pytestmark = pytest.mark.unit

BK = f"{U.DATA_DIR}/{U.BACKUPS}"
COPY = f"{BK}/{_restore.RESTORE_PENDING}"
REL = f"{BK}/{fleet_restore.RELEASE_FILE}"
ROOT = Path(__file__).resolve().parents[2]
PHRASE = "DUMMY-phrase-of-the-copies"
FP = "aaaaaaaaaaaa"


def _files(core) -> None:
    core.host.files[COPY] = File(b"DUMMY-copy", 0o600)
    core.host.files[REL] = File(b"DUMMY-release", 0o600)


def _words(call) -> str:
    with pytest.raises(ghrel.UpdateError) as ei:
        call()
    text = str(ei.value)
    assert "core" not in text.lower(), f"слово core дошло до человека: {text}"
    return text


class _Core:
    """Служба хоста теста: группа update над подставным хостом. `api` — её договор
    (прежняя сборка — без операции восстановления), `data_dir` — каталог данных."""

    def __init__(self, api: type = update_api.Api, data_dir: str = U.DATA_DIR) -> None:
        self.host = FakeHost(helpers=(U.AWG_BOT,))
        self.host.files[U.AWG_BOT] = File(b"", 0o755)
        d = Dispatcher(classes=core_server.CLASSES, primary=core_server.PRIMARY,
                       greeter=Greeter("core", parts=core_server.PARTS), actor_rules=None)
        d.add("update", api, Update(self.host, data_dir=data_dir))
        d.add("files", files_api.Api, Files(self.host, AWG_DIR))    # копия берёт файлы хоста у службы хоста
        self.link = InProc(d, client="agent", part="agent", via="core")
        self.link.hello()
        self.calls: list[str] = []

    def call(self, method, params=None, *, actor=None, idem=None, dl=None, fds=()):
        self.calls.append(method)
        return self.link.call(method, params, actor=actor, idem=idem, dl=dl, fds=fds)


def _former_api() -> type:
    """Договор группы update службы хоста прежней сборки: те же операции, без `restore`."""
    ops = {name: fn for name, fn in ops_of(update_api.Api, "update").items() if name != "restore"}
    return type("Api", (), ops)


@pytest.fixture
def use_core(core_inproc):
    """Поставить свою службу хоста вместо службы фикстуры; по выходу — вернуть её."""
    def put(core) -> None:
        coreclient.use(core)
    yield put
    coreclient.use(core_inproc)


# ── прежний слой зовёт службу хоста ──────────────────────────────────────────

def test_the_facade_hands_the_files_to_the_host_service(core_inproc):
    _files(core_inproc)
    assert install.restore(COPY, REL, "4.1.0") is None
    assert core_inproc.calls == ["update.restore"]
    assert [u.args for u in installer_units(core_inproc.host)] == [("restore", "--yes", "--release", REL, COPY)]


def test_launch_restore_keeps_its_name_and_signature_and_goes_to_the_host_service(core_inproc):
    _files(core_inproc)
    BackupRestoreMixin.launch_restore(COPY, REL)
    BackupRestoreMixin.launch_restore(COPY)
    assert [u.args for u in installer_units(core_inproc.host)] == [("restore", "--yes", "--release", REL, COPY),
                                                                   ("restore", "--yes", COPY)]


# ── отказы словами ───────────────────────────────────────────────────────────

def _busy(core) -> None:
    core.host.files[f"{U.DATA_DIR}/{U.RUNNING}"] = File(b"4242\n", 0o644)
    core.host.files["/proc/4242"] = File(b"", 0o555)


@pytest.mark.parametrize("why, make, args", [
    (M.RESTORE_COPY, lambda c: None, ("/etc/shadow", "", "")),
    (M.RESTORE_RELEASE, lambda c: c.host.links.__setitem__(REL, "/etc/shadow"), (COPY, REL, "")),
    (M.RESTORE_VERSION, lambda c: None, (COPY, REL, "v4.1.0")),
    (M.INSTALL_BUSY, _busy, (COPY, "", "")),
], ids=["copy", "release", "version", "install_busy"])
def test_every_denial_of_the_host_service_comes_with_its_words(core_inproc, why, make, args):
    _files(core_inproc)
    make(core_inproc)
    text = _words(lambda: install.restore(*args))
    assert text.endswith(install._RESTORE_DENIED[why]) and why not in text
    assert installer_units(core_inproc.host) == []
    assert len(set(install._RESTORE_DENIED.values())) == len(install._RESTORE_DENIED) == 4


def test_a_unit_that_was_not_set_says_what_was_started_and_which_program_refused(core_inproc):
    from awgbot.core.os.host import Done
    _files(core_inproc)
    core_inproc.host.on(("systemd-run",), Done(1, "", "Failed to start transient service unit\n"))
    text = _words(lambda: install.restore(COPY, "", ""))
    assert text.startswith(install._WHAT["restore"]) and "systemd-run" in text and "transient" in text


def test_the_guest_instance_does_not_reach_the_host_service(core_inproc, monkeypatch):
    _files(core_inproc)
    monkeypatch.setattr(cfg, "GUEST", True)
    assert _words(lambda: install.restore(COPY, "", "")) == install.GUEST_RESTORE
    assert _words(lambda: BackupRestoreMixin.launch_restore(COPY)) == install.GUEST_RESTORE
    assert core_inproc.calls == [] and installer_units(core_inproc.host) == []


# ── служба хоста прежней сборки ──────────────────────────────────────────────

def test_a_host_service_without_the_operation_refuses_in_words_and_starts_nothing(use_core):
    """Служба хоста прежней сборки (идёт обновление, а она ещё не перезапущена): отказ
    словами «запуск восстановления … отказала», ничего не запущено, процесса из
    приложения нет; восстановление из терминала от неё не зависит."""
    core = _Core(_former_api())
    _files(core)
    use_core(core)
    text = _words(lambda: install.restore(COPY, "", ""))
    assert text.startswith(install._WHAT["restore"]) and "unknown_op" in text
    assert core.calls == ["update.restore"] and core.host.events == []


# ── модуль копий: порт службы хоста, прежнее поведение кнопки ────────────────

@pytest.fixture
def st(tmp_path):
    s = Stand(tmp_path)
    yield s
    s.close()


def _why(call) -> dict:
    with pytest.raises(ApiError) as e:
        call()
    assert e.value.name == "failed", e.value
    return dict(e.value.data)


@pytest.mark.parametrize("named, passed", [("4.9.1", "4.9.1"), ("v4.9.1", "4.9.1"), ("4.9.0.12", "4.9.0.12"),
                                           ("DUMMY", ""), ("", "")])
def test_the_module_names_the_files_and_the_version_of_the_release_to_the_port(st, named, passed):
    """Модуль зовёт порт службы хоста файлами и версией выпуска копии (номером версии
    без «v»; не разобрать — не названа), а не командой; один раз."""
    plan = {"release": {"kind": "up", "version": named, "digest": "sha256:DUMMY"}}
    st.w.release_plan = {"kind": "up", "version": named, "error": "", "release": object()}
    st.bk.stash(FP, b"DUMMY-copy", plan, "")
    st.bk.restore_prepare(FP)
    assert st.bk.restore_start(FP) is None
    pending = st.root / "backups" / _restore.RESTORE_PENDING
    assert [c for c in st.w.calls if c[0] == "restore"] == [("restore", str(pending), "/nonexistent/DUMMY-release.tgz",
                                                             passed)]


def test_without_a_release_the_module_names_no_version(st):
    plan = {"release": {"kind": "same", "version": "4.9.0"}}
    st.bk.stash(FP, b"DUMMY-copy", plan, "")
    st.bk.restore_prepare(FP)
    st.bk.restore_start(FP)
    pending = st.root / "backups" / _restore.RESTORE_PENDING
    assert [c for c in st.w.calls if c[0] == "restore"] == [("restore", str(pending), "", "")]


@pytest.fixture
def real(services, monkeypatch, tmp_path):
    """Настоящий прежний слой; каталог копий — `backups` каталога данных теста, как на
    хосте: тот же каталог служба хоста теста считает каталогом копий."""
    from awgbot.domain.selfupdate import marks
    from awgbot.infra import awg
    (tmp_path / "data" / U.BACKUPS).mkdir(parents=True)
    monkeypatch.setattr(cfg, "BACKUP_DIR", tmp_path / "data" / U.BACKUPS)
    monkeypatch.setattr(cfg, "DB_PATH", services.db.path)
    monkeypatch.setattr(awg, "read_local", lambda p: (_ for _ in ()).throw(awg.AwgError("DUMMY")))
    monkeypatch.setattr(marks, "install_busy", lambda: False)
    services.backup_set_passphrase(PHRASE)
    return services


def _prepared(real) -> tuple[str, Path]:
    bk = real.agent.backups
    made = bk.make()
    fd = os.open(cfg.BACKUP_DIR / made.names[0], os.O_RDONLY)
    insp = bk.inspect(fd, made.names[0])
    bk.restore_prepare(insp.fp)
    return insp.fp, cfg.BACKUP_DIR / _restore.RESTORE_PENDING


def test_the_button_path_reaches_the_host_service_and_its_unit(real, use_core):
    """Весь путь на настоящем слое: копия → осмотр → подготовка → `restore_start` →
    порт → фасад → служба хоста → временный юнит установленного скрипта с файлом копии;
    флаг «запущено» — тот же, что у кнопки в чате, отложенная копия ушла."""
    core = _Core(data_dir=str(cfg.BACKUP_DIR.parent))
    use_core(core)
    fp, pending = _prepared(real)
    core.host.files[str(pending)] = File(pending.read_bytes(), 0o600)   # файл агента — и на подставном хосте
    real.agent.backups.restore_start(fp)
    assert core.calls == ["files.export", "update.restore"]   # файлы хоста копии — выгрузкой службы хоста
    assert [u.args for u in installer_units(core.host)] == [("restore", "--yes", str(pending))]
    assert real._restore_running is True and real.restore_stashed(fp) is None


def test_with_a_former_host_service_the_button_can_be_pressed_again(real, use_core):
    """Служба хоста без операции: `restore_start` — `failed{why: launch}` со словами
    отказа, флаг снят, отложенная копия на месте — подготовка и запуск повторяются, когда
    служба хоста перезапустится новой сборкой."""
    use_core(_Core(_former_api()))
    fp, pending = _prepared(real)
    data = _why(lambda: real.agent.backups.restore_start(fp))
    assert data["why"] == bm.LAUNCH and "unknown_op" in data["detail"] and "core" not in data["detail"].lower()
    assert not real._restore_running and real.restore_stashed(fp) is not None
    core = _Core(data_dir=str(cfg.BACKUP_DIR.parent))
    use_core(core)
    real.agent.backups.restore_prepare(fp)
    core.host.files[str(pending)] = File(pending.read_bytes(), 0o600)
    real.agent.backups.restore_start(fp)
    assert [u.args for u in installer_units(core.host)] == [("restore", "--yes", str(pending))]


# ── процессов из приложения нет ──────────────────────────────────────────────

def test_no_launch_outside_the_host_service_is_left_for_the_restore():
    """Модуль запуска вне своей группы снят вместе со строкой исключения сторожа
    процессов; его никто не импортирует."""
    assert not (ROOT / "awgbot" / "infra" / "detach.py").exists()
    assert "awgbot/infra/detach.py" not in test_arch_processes.ALLOWED
    for path in (ROOT / "awgbot").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "infra import detach" not in text and "infra.detach" not in text, path
        assert "spawn_detached" not in text, path
