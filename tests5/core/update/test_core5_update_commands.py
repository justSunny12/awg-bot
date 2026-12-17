"""Служебные команды установщика: `alive`, `commit`, `revert` — временным юнитом без ожидания;
`revert_ready`, `prev_sweep` — обычным запуском с ожиданием итога; `restore` — восстановление
из резервной копии временным юнитом на установленном коде.

Цена ошибки: фиксация или откат обычным запуском — установщик останавливает агента и службу
хоста посреди собственного вызова и обрывает сам себя; «не узнать, есть ли на что откатиться»
принято за «нет» — администратору не предлагают откат, когда он возможен, а за «да» — откат
останавливает сервис и не находит прежней версии; строка уборки не по форме принята за
«снимка нет» — ложное «`awg-bot rollback` больше недоступен»; восстановление файла мимо
каталога копий — агент без прав root читает руками root что угодно; восстановление посреди
установки — два сценария над одним каталогом кода.
"""
from __future__ import annotations

import os
import threading
from datetime import datetime

import pytest

from awgbot.core.update.model import PrevData
from awgbot.core.update.ops import CHECK_S, SWEEP_S

from tests5.core.update import _make as mk
from tests5.kit.core import outcome
from tests5.kit.core.system import alive


@pytest.fixture()
def host(core_system, core_env):
    mk.installer(core_system)
    mk.delivery(core_system, core_env)
    return core_system


# ── alive, commit, revert ────────────────────────────────────────────────────
WORDS = {"alive": ("__update_guard", "--alive"), "commit": ("__update_commit",), "revert": ("__update_revert",)}


@pytest.mark.parametrize("op", sorted(WORDS))
def test_the_set_commands_go_as_transient_units_without_waiting(host, core_as, op):
    """Установщик останавливает агента и службу хоста — поэтому вне них, и итога никто не ждёт."""
    host.program("awg-bot", hang=True, install=False)        # дошёл бы до установщика напрямую — вызов завис бы
    assert core_as("agent").call(f"update.{op}") is None
    [unit] = mk.spawns(host)
    assert mk.command(host, unit) == WORDS[op], unit.argv
    assert host.calls("awg-bot") == [], "служебная команда запущена напрямую, а не временным юнитом"


@pytest.mark.parametrize("op", sorted(WORDS))
@pytest.mark.parametrize("how", ["refused", "absent", "no_installer"])
def test_a_set_command_whose_unit_did_not_start_is_failed(host, core_as, op, how):
    if how == "refused":
        host.program(mk.SPAWN, err="Failed to start transient service unit\n", code=1)
    elif how == "absent":
        host.uninstall(mk.SPAWN)
    else:
        mk.no_installer(host)
    outcome.assert_refusal(core_as("agent").refused(f"update.{op}"), "failed")
    if how == "no_installer":
        assert host.calls(mk.SPAWN) == []


# ── revert_ready ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("code, want", [(0, True), (2, False)])
def test_revert_ready_answers_by_the_code_of_the_installer_check(host, core_as, code, want):
    """Проверка ничего не останавливает — обычный запуск с ожиданием кода, не юнит."""
    host.program("awg-bot", code=code, install=False)
    assert core_as("agent").call("update.revert_ready") is want
    [run] = host.calls("awg-bot")
    assert run.args == ("__update_revert", "--check"), run.argv
    assert mk.spawns(host) == [], "проверка отката ушла временным юнитом — её итог некому прочесть"


@pytest.mark.parametrize("code", [1, 3, 127])
def test_revert_ready_that_cannot_tell_refuses_instead_of_answering_no(host, core_as, code):
    host.program("awg-bot", err="DUMMY: нужен root\n", code=code, install=False)
    outcome.assert_refusal(core_as("agent").refused("update.revert_ready"), "failed")


def test_revert_ready_without_the_installer_is_a_refusal(host, core_as):
    mk.no_installer(host)
    outcome.assert_refusal(core_as("agent").refused("update.revert_ready"), "failed")


def test_a_silent_revert_check_is_killed_and_refused(host, core_scaled, core_as):
    core_scaled(CHECK_S)
    host.program("awg-bot", hang=True, install=False)
    err = core_as("agent").refused("update.revert_ready")
    outcome.assert_refusal(err, "failed")
    [run] = host.calls("awg-bot")
    assert not alive(run.pid), "проверка отката, снятая по сроку, осталась жить"


def test_a_silent_check_that_ignores_term_is_killed_anyway(host, core_scaled, core_as):
    core_scaled(CHECK_S)
    host.program("awg-bot", hang=True, ignore_term=True, install=False)
    outcome.assert_refusal(core_as("agent").refused("update.revert_ready"), "failed")
    [run] = host.calls("awg-bot")
    assert not alive(run.pid), "программа, глухая к SIGTERM, не добита"


# ── prev_sweep ───────────────────────────────────────────────────────────────
OLD = mk.older()
EPOCH = 1794000000


def _moment(value):
    return None if value is None else int(datetime.fromisoformat(value).timestamp())


@pytest.mark.parametrize("line, state, version, until", [
    ("none", "none", "", None),
    ("busy", "busy", "", None),
    (f"pending {OLD}", "pending", OLD, None),
    (f"kept {OLD} {EPOCH}", "kept", OLD, EPOCH),
    (f"kept {OLD}.3 {EPOCH}", "kept", f"{OLD}.3", EPOCH),
    (f"dropped {OLD}", "dropped", OLD, None),
    ("dropped ?", "dropped", "", None),
    ("pending ?", "pending", "", None),
    (f"kept ? {EPOCH}", "kept", "", EPOCH),
])
def test_every_line_of_the_sweep_becomes_the_model(host, core_as, line, state, version, until):
    """Обычный запуск с ожиданием итога: одна строка — одно состояние; срок — только у `kept`."""
    host.program("awg-bot", out=line + "\n", install=False)
    got = core_as("agent").call("update.prev_sweep")
    assert isinstance(got, PrevData) and (got.state, got.version, _moment(got.until)) == (state, version, until), got
    [run] = host.calls("awg-bot")
    assert run.args == ("__prev_data_sweep",) and mk.spawns(host) == [], run.argv


@pytest.mark.parametrize("out", [
    "", "\n", "ok", "none 4.2.0", "busy 1", "pending", "dropped", "kept", f"kept {OLD}", f"kept {OLD} скоро",
    f"kept {OLD} -5", f"dropped {OLD} {EPOCH}", f"pending {OLD} x", "none\nnone", f"dropped {OLD}\nkept {OLD} 1",
    f"Dropped {OLD}", f"dropped  {OLD}", "DUMMY: нужен root",
])
def test_a_sweep_line_out_of_shape_is_failed_output_not_an_answer(host, core_as, out):
    host.program("awg-bot", out=out, install=False)
    outcome.assert_refusal(core_as("agent").refused("update.prev_sweep"), "failed", "output")


@pytest.mark.parametrize("code, out", [(1, ""), (2, f"dropped {OLD}\n"), (127, "")],
                         ids=["code-1", "code-2-with-a-line", "code-127"])
def test_a_failing_sweep_is_a_refusal_even_with_a_line(host, core_as, code, out):
    host.program("awg-bot", out=out, err="DUMMY\n", code=code, install=False)
    outcome.assert_refusal(core_as("agent").refused("update.prev_sweep"), "failed")


def test_a_sweep_without_the_installer_starts_nothing(host, core_as):
    mk.no_installer(host)
    outcome.assert_refusal(core_as("agent").refused("update.prev_sweep"), "failed")
    assert host.calls() == []


def test_a_silent_sweep_is_killed_and_refused(host, core_scaled, core_as):
    core_scaled(SWEEP_S)
    host.program("awg-bot", hang=True, install=False)
    outcome.assert_refusal(core_as("agent").refused("update.prev_sweep"), "failed")
    assert not alive(host.calls("awg-bot")[0].pid)


# ── restore ──────────────────────────────────────────────────────────────────
def _unit_name(unit) -> str:
    """Имя юнита из запуска `systemd-run --unit=…`."""
    [name] = [a.split("=", 1)[1] for a in unit.args if a.startswith("--unit=")]
    return name


def _staged(host, unit):
    """Путь, который служба хоста отдала сценарию восстановления (последнее слово команды)."""
    words = mk.command(host, unit)
    assert words[:2] == ("restore", "--yes") and len(words) == 3, words
    return host.logical(words[2])


def test_restore_starts_the_installed_script_with_the_copy_as_a_transient_unit(host, core_as):
    """Агент называет файл копии; программу и аргументы составляет служба хоста, а сценарию
    уходит её собственная копия файла: каталог копий — агента, и подменить его после вызова
    значит подменить то, что прочтёт root."""
    copy = mk.backup(host)
    data = host.read(copy)                         # подлинник служба хоста убирает, когда юнит поставлен
    got = core_as("agent").call("update.restore", copy=copy)
    [unit] = mk.spawns(host)
    assert got == _unit_name(unit), "ответ не называет юнит сценария восстановления"
    staged = _staged(host, unit)
    assert staged != copy and os.path.dirname(os.path.dirname(staged)) == "/tmp", staged
    assert os.path.basename(staged) == os.path.basename(copy), "имя копии сменилось — сценарий узнаёт копию по имени"
    assert host.read(staged) == data and host.mode(staged) == 0o600
    assert host.mode(os.path.dirname(staged)) == 0o700
    assert any("CLEANUP" in a and host.logical(a.split("=", 2)[-1]) == staged for a in unit.args), \
        f"сценарию не названо, что убрать за собой: {unit.args}"
    assert host.calls("awg-bot") == [], "восстановление пошло обычным запуском и ждёт сам себя"


def _bad_copy(system, kind):
    good = mk.backup(system)
    if kind == "outside":
        system.file("/tmp/awg-bot-backup-DUMMY.tar.gz", b"DUMMY\n", 0o600)
        return "/tmp/awg-bot-backup-DUMMY.tar.gz"
    if kind == "subdir":
        system.file(f"{mk.BACKUPS}/sub/x.tar.gz", b"DUMMY\n", 0o600)
        return f"{mk.BACKUPS}/sub/x.tar.gz"
    if kind == "dotdot":
        system.file("/etc/shadow", b"DUMMY\n", 0o600)
        return f"{mk.BACKUPS}/../../../../etc/shadow"
    if kind == "link":
        system.file("/etc/shadow", b"DUMMY\n", 0o600)
        system.link(f"{mk.BACKUPS}/link.tar.gz", "/etc/shadow")
        return f"{mk.BACKUPS}/link.tar.gz"
    if kind == "directory":
        system.dir(f"{mk.BACKUPS}/folder.tar.gz")
        return f"{mk.BACKUPS}/folder.tar.gz"
    if kind == "missing":
        return f"{mk.BACKUPS}/absent.tar.gz"
    if kind == "relative":
        return os.path.basename(good)
    if kind == "the_directory":
        return mk.BACKUPS
    raise AssertionError(kind)


@pytest.mark.parametrize("kind", ["outside", "subdir", "dotdot", "link", "directory", "missing", "relative",
                                  "the_directory"])
def test_a_file_not_right_in_the_backup_directory_is_denied_copy_before_anything(host, core_as, kind):
    copy = _bad_copy(host, kind)
    outcome.assert_refusal(core_as("agent").refused("update.restore", copy=copy), "denied", "copy")
    assert host.calls() == [], "отвергнутый путь дошёл до программы"


def test_restore_while_an_installer_holds_the_lock_is_busy_update(host, core_as):
    mk.live_installer(host)
    copy = mk.backup(host)
    outcome.assert_refusal(core_as("agent").refused("update.restore", copy=copy), "busy", "update")
    assert mk.spawns(host) == []


def test_restore_while_an_archive_is_being_handed_over_is_busy_update(host, core_as):
    """Своя проверка архива держит замок так же, как живой установщик."""
    import tempfile
    mk.gated(host, "spawn")
    data = mk.archive()
    f = tempfile.TemporaryFile()
    f.write(data)
    f.flush()
    fd = os.dup(f.fileno())
    f.close()
    os.lseek(fd, 0, os.SEEK_SET)
    t = threading.Thread(target=lambda: core_as("agent").call("update.apply", archive=fd, sig=mk.sign(data), hold="",
                                                               sha256=mk.sha(data)), daemon=True)
    t.start()
    try:
        host.wait_started(mk.SPAWN)
        outcome.assert_refusal(core_as("agent").refused("update.restore", copy=mk.backup(host)), "busy", "update")
    finally:
        host.open_gate("spawn")
        t.join(30)
        os.close(fd)
    assert len(mk.spawns(host)) == 1, "восстановление ушло юнитом посреди установки"


def test_a_dead_mark_does_not_hold_the_restore(host, core_as):
    host.file(mk.MARK, f"{mk.dead_pid()}\n")
    got = core_as("agent").call("update.restore", copy=mk.backup(host))
    [unit] = mk.spawns(host)
    assert got == _unit_name(unit) and got.startswith("awg-bot-restore-")


@pytest.mark.parametrize("how", ["refused", "absent", "no_installer"])
def test_a_restore_unit_that_was_not_set_is_failed_and_frees_the_lock(host, core_as, how):
    if how == "refused":
        host.program(mk.SPAWN, err="Failed to start transient service unit\n", code=1)
    elif how == "absent":
        host.uninstall(mk.SPAWN)
    else:
        mk.no_installer(host)
    copy = mk.backup(host)
    outcome.assert_refusal(core_as("agent").refused("update.restore", copy=copy), "failed")
    assert core_as("agent").call("update.state").busy is False, "отказ запуска не отпустил замок установки"


def _tmp_dirs(host):
    """Каталоги во временном каталоге хоста (свои каталоги службы хоста — там)."""
    return sorted(p.name for p in host.path("/tmp").iterdir() if p.is_dir())


@pytest.mark.parametrize("how", ["refused", "absent"])
def test_a_restore_unit_that_was_not_set_leaves_no_copy_of_the_file(host, core_as, how):
    if how == "refused":
        host.program(mk.SPAWN, err="Failed to start transient service unit\n", code=1)
    else:
        host.uninstall(mk.SPAWN)
    before = _tmp_dirs(host)
    copy = mk.backup(host)
    outcome.assert_refusal(core_as("agent").refused("update.restore", copy=copy), "failed")
    assert _tmp_dirs(host) == before, "юнит не поставлен, а копия файла восстановления осталась"
    assert mk.files_holding(host, host.read(copy)) == [copy]


def test_the_backup_directory_swapped_for_a_link_after_the_call_does_not_reach_the_script(host, core_as, tmp_path):
    """Сценарий читает копию службы хоста: подмена каталога копий ссылкой, когда юнит уже
    поставлен, на прочитанное root не влияет."""
    copy = mk.backup(host)
    data = host.read(copy)
    core_as("agent").call("update.restore", copy=copy)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / os.path.basename(copy)).write_bytes(b"DUMMY planted\n")
    os.rename(host.path(mk.BACKUPS), tmp_path / "moved")
    host.link(mk.BACKUPS, str(elsewhere))
    [unit] = mk.spawns(host)
    assert host.read(_staged(host, unit)) == data


def test_a_backup_directory_that_is_a_link_is_denied_copy(host, core_as, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "awg-bot-backup-DUMMY.tar.gz").write_bytes(b"DUMMY\n")
    host.remove(mk.BACKUPS)
    host.link(mk.BACKUPS, str(elsewhere))
    err = core_as("agent").refused("update.restore", copy=f"{mk.BACKUPS}/awg-bot-backup-DUMMY.tar.gz")
    outcome.assert_refusal(err, "denied", "copy")
    assert host.calls() == []


@pytest.mark.parametrize("kind", ["fifo", "link_to_device"])
def test_a_copy_that_is_a_pipe_or_a_link_is_denied_without_hanging(host, core_as, kind):
    path = f"{mk.BACKUPS}/awg-bot-backup-PIPE.tar.gz"
    host.dir(mk.BACKUPS)
    if kind == "fifo":
        os.mkfifo(host.path(path))
    else:
        host.link(path, "/dev/null")
    outcome.assert_refusal(core_as("agent").refused("update.restore", copy=path), "denied", "copy")
    assert host.calls() == []


PENDING = "restore-pending.tgz.enc"
PLAN = "restore-pending.plan.json"


def test_a_copy_from_the_chat_goes_with_its_plan_and_both_leave_the_backup_directory(host, core_as):
    """Копию из чата сценарий узнаёт по имени и сверяет план рядом с ней; прежде он и убирал оба
    файла — теперь их подлинники убирает служба хоста, когда юнит поставлен."""
    copy = mk.backup(host, PENDING)
    host.file(f"{mk.BACKUPS}/{PLAN}", '{"copy_key": "DUMMY", "plan": "DUMMY"}', 0o600)
    data = host.read(copy)
    core_as("agent").call("update.restore", copy=copy)
    [unit] = mk.spawns(host)
    staged = _staged(host, unit)
    assert os.path.basename(staged) == PENDING and host.read(staged) == data
    assert host.read(f"{os.path.dirname(staged)}/{PLAN}") == b'{"copy_key": "DUMMY", "plan": "DUMMY"}', \
        "план не лёг рядом с копией"
    assert not host.exists(copy) and not host.exists(f"{mk.BACKUPS}/{PLAN}"), "подлинники остались в каталоге копий"


@pytest.mark.parametrize("kind", ["other_name", "no_plan", "plan_without_key", "plan_not_json", "plan_too_deep",
                                  "hard_link", "foreign_owner"])
def test_only_the_prepared_copy_with_its_keyed_plan_is_taken(host, core_as, kind, monkeypatch):
    """Служба хоста берёт только копию, приготовленную агентом под одноразовым ключом, с ключом в плане,
    файлами агента без второй жёсткой ссылки: иначе root прочёл бы файл, на который агент лишь сослался."""
    copy = mk.backup(host, PENDING)
    if kind == "other_name":
        copy = mk.backup(host, "awg-bot-backup-DUMMY.tar.gz")
    elif kind == "no_plan":
        host.remove(f"{mk.BACKUPS}/{PLAN}")
    elif kind == "plan_without_key":
        host.file(f"{mk.BACKUPS}/{PLAN}", '{"plan": "DUMMY"}', 0o600)
    elif kind == "plan_not_json":
        host.file(f"{mk.BACKUPS}/{PLAN}", "DUMMY", 0o600)
    elif kind == "plan_too_deep":                      # вложенность глубже стека разборщика
        host.file(f"{mk.BACKUPS}/{PLAN}", "[" * 200_000 + "]" * 200_000, 0o600)
    elif kind == "hard_link":
        os.link(host.path(copy), host.path(f"{mk.BACKUPS}/elsewhere.bin"))
    else:
        from awgbot.core.os import host as host_mod
        real = os.getuid()
        for cls in vars(host_mod).values():
            if isinstance(cls, type) and "owner" in vars(cls) and cls.__name__ != "Host":
                monkeypatch.setattr(cls, "owner", lambda self, path: real + 1)
    outcome.assert_refusal(core_as("agent").refused("update.restore", copy=copy), "denied", "copy")
    assert mk.spawns(host) == [] and host.exists(copy), "отвергнутая копия ушла сценарию или убрана"


def test_a_plan_that_is_a_link_denies_the_copy_from_the_chat(host, core_as):
    copy = mk.backup(host, PENDING)
    host.file("/etc/shadow", b"DUMMY\n", 0o600)
    host.link(f"{mk.BACKUPS}/{PLAN}", "/etc/shadow")
    outcome.assert_refusal(core_as("agent").refused("update.restore", copy=copy), "denied", "copy")
    assert mk.spawns(host) == [] and host.exists(copy), "отвергнутая копия из чата убрана"
