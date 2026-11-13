"""Хост глазами core (core/os/host.py) и подставной хост тестов (tests/corekit.py).

Цена ошибки: core — единственная часть, работающая от root. Программа не из
перечня, пропущенная до запуска, — строка соседа становится командой root;
потомок, переживший срок, — висящий процесс от root на каждом такте;
унаследованное окружение или дескриптор — чужой `PATH` подсовывает свою
программу, а ключи и сокеты core уходят к утилите; файл, записанный не
подменой, после сбоя питания наполовину пуст (таблица файервола или конфиг
интерфейса не поднимаются); права по umask — секрет читает кто угодно, запись
по символьной ссылке — root перезаписывает чужой файл. Подставной хост,
пропускающий то, на чём падает настоящий, — модуль зелёный в тестах и
ломается на хосте.
"""
import inspect
import os
import subprocess
import time
from pathlib import Path

import pytest

from awgbot.core.os import host as hostmod
from awgbot.core.os.host import TAIL, Done, Host, LinuxHost, tail
from awgbot.core.os.programs import PATH_ENV
from awgbot.proto import frame
from awgbot.proto.errors import ApiError
from tests.corekit import Event, FakeHost

pytestmark = pytest.mark.unit

_PROGS = {"true", "false", "sh", "cat", "sleep", "env"}


@pytest.fixture
def host():
    return LinuxHost(programs=_PROGS)


def _wire(err: ApiError) -> bytes:
    """Отказ так, как он уходит клиенту: строкой провода."""
    return frame.dump(frame.Response(1, error=err).to_wire())


def _gone(pid: int, within: float = 3.0) -> bool:
    """Процесса больше нет (осиротевшего потомка подбирает init — не мгновенно)."""
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.02)
    return False


def _reap(*pids: int) -> None:
    for pid in pids:
        try:
            os.kill(pid, 9)
        except (ProcessLookupError, PermissionError):
            pass


def _pids(path) -> list[int]:
    text = path.read_text() if path.exists() else ""
    return [int(x) for x in text.split()]


# ── команда до запуска ──────────────────────────────────────────────────────

@pytest.mark.parametrize("argv", [
    ["touch", "{f}"],                                   # не из перечня
    [],
    ["sh", "-c", "echo x > {f}", b"bytes"],            # не строка: Popen принял бы байты
    ["sh", "-c", "echo x > {f}", 7],
    ["sh", "-c", "echo x > {f}", "a\0b"],
], ids=["not_listed", "empty", "bytes", "int", "nul"])
def test_bad_command_is_refused_before_anything_runs(host, tmp_path, argv):
    """Негодная команда — ошибка вызывающего кода, процесс не появляется."""
    f = tmp_path / "ran"
    argv = [a.format(f=f) if isinstance(a, str) else a for a in argv]
    with pytest.raises(ValueError):
        host.run(argv, timeout=5)
    assert not f.exists(), "команда исполнилась, хотя была отказана"


def test_listed_program_runs_by_bare_name(host):
    assert host.run(["sh", "-c", "echo hi"], timeout=5) == Done(0, "hi\n", "")


def test_script_runs_only_from_named_folders(tmp_path):
    """Скрипт поставки — полным путём из названного каталога; соседний каталог,
    `..` и двойная косая — отказ до запуска."""
    h = LinuxHost(scripts=("/bin/",), programs=_PROGS)
    assert h.run(["/bin/sh", "-c", "echo ok"], timeout=5).out == "ok\n"
    f = tmp_path / "ran"
    for head in ("/usr/bin/env", "/bin/../usr/bin/env", "/bin//sh", "//bin/sh", "/bin/./sh", "/binx/sh"):
        with pytest.raises(ValueError):
            h.run([head, "sh", "-c", f"echo x > {f}"] if head.endswith("env") else [head, "-c", f"echo x > {f}"],
                  timeout=5)
        assert not f.exists(), f"скрипт {head!r} исполнился вне каталогов поставки"


def test_script_path_is_refused_when_no_folders_named(host):
    with pytest.raises(ValueError):
        host.run(["/bin/sh", "-c", "true"], timeout=5)


@pytest.mark.parametrize("folder", ["/bin", "bin/", "", "opt/awg/"])
def test_script_folder_must_be_absolute_with_trailing_slash(folder):
    """Каталог без косой на конце пустил бы `/opt/awg-evil/x` под `/opt/awg`."""
    with pytest.raises(ValueError):
        LinuxHost(scripts=(folder,))


@pytest.mark.parametrize("timeout", [0, -1, 0.0, float("nan")])
def test_timeout_must_be_positive(host, tmp_path, timeout):
    f = tmp_path / "ran"
    with pytest.raises(ValueError):
        host.run(["sh", "-c", f"echo x > {f}"], timeout=timeout)
    assert not f.exists(), "запуск без годного срока всё же исполнился"


# ── срок ────────────────────────────────────────────────────────────────────

def test_timeout_kills_program_and_its_children(host, tmp_path):
    """Не уложилась — `failed{why: timeout}`, сняты и сама программа, и её
    фоновый потомок; вызов возвращается за время порядка срока."""
    f = tmp_path / "pids"
    script = f"sleep 30 >/dev/null 2>&1 & echo $$ $! > {f}; sleep 10"
    started = time.monotonic()
    try:
        with pytest.raises(ApiError) as ei:
            host.run(["sh", "-c", script], timeout=0.5)
        took = time.monotonic() - started
        assert ei.value.name == "failed"
        assert ei.value.data["cmd"] == "sh" and ei.value.data["why"] == "timeout", ei.value.data
        assert took < 5, f"вызов шёл {took:.1f} с при сроке 0,5 с"
        pids = _pids(f)
        assert len(pids) == 2, f"программа не успела записать номера: {pids}"
        sh_pid, child = pids
        assert _gone(sh_pid), "программа пережила срок"
        assert _gone(child), "фоновый потомок программы пережил срок"
    finally:
        _reap(*_pids(f))


def test_timeout_failure_carries_output_tail(host):
    with pytest.raises(ApiError) as ei:
        host.run(["sh", "-c", "echo progress >&2; sleep 10"], timeout=0.5)
    assert ei.value.data["tail"] == "progress", ei.value.data


def test_timeout_gives_the_program_a_term_first_so_its_trap_runs(host, tmp_path):
    """Снятие по сроку — сначала SIGTERM группе: скрипт обвязки успевает
    ловушкой вернуть то, что держит (копию конфига с ключом, правило), и
    выйти сам; сразу SIGKILL оставил бы это на хосте."""
    f = tmp_path / "trap"
    script = f"trap 'echo cleaned > {f}; echo bye >&2; exit 1' TERM; sleep 10"
    with pytest.raises(ApiError) as ei:
        host.run(["sh", "-c", script], timeout=0.5)
    assert ei.value.data["why"] == "timeout", ei.value.data
    assert f.exists() and f.read_text() == "cleaned\n", "ловушка TERM не отработала — программу сняли сразу KILL"
    assert ei.value.data["tail"].endswith("bye"), f"вывод ловушки не дошёл в хвост отказа: {ei.value.data}"


def test_a_program_that_ignores_term_is_killed_after_the_grace(host, tmp_path, monkeypatch):
    """Программа TERM не слушает — через `TERM_GRACE_S` её снимает KILL:
    вызов возвращается, а не висит до конца программы."""
    monkeypatch.setattr(hostmod, "TERM_GRACE_S", 0.3)
    f = tmp_path / "pids"
    started = time.monotonic()
    try:
        with pytest.raises(ApiError) as ei:
            host.run(["sh", "-c", f"trap '' TERM; echo $$ > {f}; sleep 10"], timeout=0.5)
        took = time.monotonic() - started
        assert ei.value.data["why"] == "timeout", ei.value.data
        assert 0.75 <= took < 5, f"вызов шёл {took:.2f} с: ни ожидания после TERM, ни KILL"
        assert _gone(_pids(f)[0]), "программа, глухая к TERM, пережила снятие"
    finally:
        _reap(*_pids(f))


def test_interrupt_while_waiting_kills_program(host, tmp_path, monkeypatch):
    """Отмена ожидания (KeyboardInterrupt, отмена потока) снимает программу с
    потомками и пробрасывается: висящих процессов от root не остаётся."""
    f = tmp_path / "pids"
    real = subprocess.Popen.communicate
    calls = []

    def communicate(self, *a, **kw):
        calls.append(1)
        if len(calls) == 1:
            deadline = time.monotonic() + 5
            while len(_pids(f)) < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
            raise KeyboardInterrupt
        return real(self, *a, **kw)

    monkeypatch.setattr(subprocess.Popen, "communicate", communicate)
    try:
        with pytest.raises(KeyboardInterrupt):
            host.run(["sh", "-c", f"sleep 30 >/dev/null 2>&1 & echo $$ $! > {f}; sleep 10"], timeout=20)
        sh_pid, child = _pids(f)
        assert _gone(sh_pid), "программа осталась жить после отмены"
        assert _gone(child), "потомок программы остался жить после отмены"
    finally:
        _reap(*_pids(f))


# ── окружение, каталог, ввод, дескрипторы ───────────────────────────────────

def test_program_sees_only_system_path_and_c_locale(host, monkeypatch):
    """Переменные процесса core к программе не попадают."""
    monkeypatch.setenv("AWG_TEST_LEAK", "secret")
    monkeypatch.setenv("LANG", "ru_RU.UTF-8")
    lines = set(host.run(["env"], timeout=5).out.splitlines())
    assert lines == {f"PATH={PATH_ENV}", "LANG=C", "LC_ALL=C"}, lines


def test_caller_named_variables_are_added(host, monkeypatch):
    monkeypatch.setenv("AWG_TEST_LEAK", "secret")
    lines = set(host.run(["env"], timeout=5, env={"WG_HIDE_KEYS": "never"}).out.splitlines())
    assert lines == {f"PATH={PATH_ENV}", "LANG=C", "LC_ALL=C", "WG_HIDE_KEYS=never"}, lines


def _impostor(tmp_path):
    """Каталог с программой из перечня, которой нет в системных каталогах:
    ссылка на системный `echo` под чужим именем."""
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "awg-test-impostor").symlink_to("/bin/echo")
    return folder


def test_program_is_not_searched_in_callers_path(tmp_path, monkeypatch):
    """`PATH` процесса core на поиск не влияет: программа ищется только в
    системных каталогах."""
    folder = _impostor(tmp_path)
    monkeypatch.setenv("PATH", f"{folder}:{os.environ.get('PATH', '')}")
    h = LinuxHost(programs={"awg-test-impostor"})
    with pytest.raises(ApiError) as ei:
        h.run(["awg-test-impostor", "ran"], timeout=5)
    assert ei.value.name == "unavailable" and ei.value.data == {"cmd": "awg-test-impostor"}


def test_path_named_by_caller_does_not_move_program_search(tmp_path, monkeypatch):
    """Программа ищется только в системных каталогах (`PATH_ENV`). `PATH` в
    окружении вызывающего — ошибка вызывающего кода до запуска (как и `LANG`,
    `LC_ALL`: их задаёт хост): иначе модуль core, передавший окружение с
    соседского провода, запустит от root чужой файл под именем программы из
    перечня. `PATH` самого процесса core на поиск тоже не влияет."""
    folder = _impostor(tmp_path)
    h = LinuxHost(programs={"awg-test-impostor"})
    for key in ("PATH", "LANG", "LC_ALL"):
        with pytest.raises(ValueError):
            h.run(["awg-test-impostor", "ran"], timeout=5, env={key: str(folder)})
    for bad in ({"lower": "x"}, {"A B": "x"}, {"": "x"}, {"OK": "a\0b"}, {"1X": "x"}):
        with pytest.raises(ValueError):
            h.run(["awg-test-impostor", "ran"], timeout=5, env=bad)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ.get('PATH', '')}")
    with pytest.raises(ApiError) as ei:
        h.run(["awg-test-impostor", "ran"], timeout=5)
    assert ei.value.name == "unavailable", "программа найдена по PATH процесса, а не по системному"


def test_working_directory_is_root(host, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert host.run(["sh", "-c", "pwd -P"], timeout=5).out == "/\n"


def test_without_stdin_program_reads_nothing(host):
    """Без названного ввода программа читает пустоту, а не ввод процесса core:
    подменяем дескриптор 0 трубой с данными — к программе он не доходит."""
    r, w = os.pipe()
    os.write(w, b"leak from core stdin\n")
    os.close(w)
    saved = os.dup(0)
    try:
        os.dup2(r, 0)
        out = host.run(["cat"], timeout=5).out
    finally:
        os.dup2(saved, 0)
        os.close(saved)
        os.close(r)
    assert out == "", f"программа прочла ввод процесса core: {out!r}"


def test_stdin_bytes_reach_program_exactly(host):
    data = b"line1\n\x00\xff tail without newline"
    assert host.run(["sh", "-c", "cat | od -An -tx1"], timeout=5, stdin=data).out.split() == \
        [f"{b:02x}" for b in data]


@pytest.mark.skipif(not os.path.isdir("/dev/fd"), reason="нет /dev/fd")
def test_core_descriptors_do_not_reach_program(host, tmp_path):
    """Наследуемый дескриптор процесса core (ключ, сокет) программе не виден."""
    fd = os.open(tmp_path / "secret", os.O_WRONLY | os.O_CREAT, 0o600)
    high = 57
    try:
        os.dup2(fd, high, inheritable=True)
        names = host.run(["sh", "-c", "ls /dev/fd"], timeout=5).out.split()
    finally:
        os.close(high)
        os.close(fd)
    assert {"0", "1", "2"} <= set(names), f"/dev/fd не перечислился: {names}"
    assert str(high) not in names, f"дескриптор core {high} дошёл до программы: {names}"


# ── итог и отказ ────────────────────────────────────────────────────────────

def test_code_outside_ok_is_failed_with_stderr_tail(host):
    with pytest.raises(ApiError) as ei:
        host.run(["sh", "-c", "echo out; echo boom >&2; exit 3"], timeout=5)
    assert ei.value.name == "failed"
    assert ei.value.data == {"cmd": "sh", "code": 3, "tail": "boom"}, ei.value.data


def test_tail_falls_back_to_stdout_when_stderr_is_empty(host):
    with pytest.raises(ApiError) as ei:
        host.run(["sh", "-c", "echo only-out; exit 2"], timeout=5)
    assert ei.value.data == {"cmd": "sh", "code": 2, "tail": "only-out"}, ei.value.data


def test_extra_ok_code_is_returned_as_result(host):
    assert host.run(["false"], timeout=5, ok=(0, 1)) == Done(1, "", "")
    with pytest.raises(ApiError):
        host.run(["false"], timeout=5)


def test_long_output_tail_is_capped_and_keeps_the_end(host):
    data = b"x" * (TAIL * 3) + b"\nLAST LINE"
    with pytest.raises(ApiError) as ei:
        host.run(["sh", "-c", "cat >&2; exit 1"], timeout=5, stdin=data)
    t = ei.value.data["tail"]
    assert len(t) <= TAIL and t.endswith("LAST LINE"), (len(t), t[-20:])
    assert len(_wire(ei.value)) < 3 * TAIL, "отказ несёт вывод целиком"


def test_broken_output_bytes_do_not_break_the_failure(host):
    """Битые байты вывода не мешают отказу уйти строкой провода."""
    with pytest.raises(ApiError) as ei:
        host.run(["sh", "-c", "cat >&2; exit 1"], timeout=5, stdin=b"\xff\xfe\xed\xa0\x80bad")
    line = _wire(ei.value)
    assert b"bad" in line


def test_tail_of_lone_surrogate_is_wire_safe():
    t = tail("ok \udcff end")
    assert t.endswith("end")
    t.encode("utf-8")                                  # не поднимает UnicodeEncodeError


def test_missing_program_is_unavailable(tmp_path):
    h = LinuxHost(programs={"awg-test-no-such-program"})
    with pytest.raises(ApiError) as ei:
        h.run(["awg-test-no-such-program"], timeout=5)
    assert ei.value.name == "unavailable" and ei.value.data == {"cmd": "awg-test-no-such-program"}


def test_a_script_that_cannot_be_started_is_failed_spawn_with_the_errno_word(tmp_path):
    """Скрипт есть, а запустить нельзя (нет права исполнения): `failed{why:
    spawn}` со словом errno — текст ОС называет путь, ему в отказе не место."""
    if os.geteuid() == 0:
        pytest.skip("root запускает и без права исполнения")
    script = tmp_path / "plain.sh"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    script.chmod(0o644)
    h = LinuxHost(scripts=(f"{tmp_path}/",), programs=())
    with pytest.raises(ApiError) as ei:
        h.run([str(script)], timeout=5)
    assert (ei.value.name, ei.value.data) == ("failed", {"cmd": "plain.sh", "why": "spawn", "os": "EACCES"}), ei.value


def test_missing_script_is_unavailable_and_wire_safe(tmp_path):
    """Имя скрипта попадает в отказ; непарный суррогат в нём не ломает строку
    провода (иначе вместо `unavailable` клиент получит `internal`)."""
    h = LinuxHost(scripts=(f"{tmp_path}/",), programs=())
    with pytest.raises(ApiError) as ei:
        h.run([f"{tmp_path}/gone.sh"], timeout=5)
    assert ei.value.name == "unavailable" and ei.value.data == {"cmd": "gone.sh"}
    with pytest.raises(ApiError) as ei:
        h.run([f"{tmp_path}/gone\udcff.sh"], timeout=5)
    assert ei.value.name == "unavailable"
    _wire(ei.value)


# ── файлы ───────────────────────────────────────────────────────────────────

@pytest.fixture
def umask():
    saved = os.umask(0o022)
    os.umask(saved)
    yield lambda m: os.umask(m)
    os.umask(saved)


def _mode(path) -> int:
    return os.stat(path).st_mode & 0o7777


@pytest.mark.parametrize("mask", [0o077, 0o000, 0o022])
@pytest.mark.parametrize("mode", [0o600, 0o640, 0o644, 0o700])
def test_write_sets_exactly_named_mode_regardless_of_umask(host, tmp_path, umask, mask, mode):
    umask(mask)
    p = tmp_path / "conf"
    host.write(str(p), b"data", mode=mode)
    assert p.read_bytes() == b"data"
    assert _mode(p) == mode, f"права {oct(_mode(p))} вместо {oct(mode)} при umask {oct(mask)}"


def test_write_replaces_existing_file_atomically(host, tmp_path):
    """Подмена: прежний файл не переписывается на месте — открытый читатель
    дочитывает старое, новое появляется целиком под тем же именем."""
    p = tmp_path / "conf"
    p.write_bytes(b"old contents")
    os.chmod(p, 0o644)
    with open(p, "rb") as reader:
        host.write(str(p), b"new", mode=0o600)
        assert reader.read() == b"old contents", "файл переписан на месте, а не подменён"
    assert p.read_bytes() == b"new" and _mode(p) == 0o600
    assert sorted(os.listdir(tmp_path)) == ["conf"], os.listdir(tmp_path)


@pytest.mark.parametrize("broken", ["fsync", "replace"])
def test_failed_write_keeps_old_file_and_leaves_no_temp(host, tmp_path, monkeypatch, broken):
    p = tmp_path / "conf"
    p.write_bytes(b"old contents")

    def boom(*a, **kw):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(hostmod.os, broken, boom)
    with pytest.raises(OSError):
        host.write(str(p), b"new contents")
    monkeypatch.undo()
    assert p.read_bytes() == b"old contents", "сбой записи испортил прежний файл"
    assert sorted(os.listdir(tmp_path)) == ["conf"], f"остался временный файл: {os.listdir(tmp_path)}"


def _staged(p) -> str:
    return os.path.join(os.path.dirname(p), f".{os.path.basename(p)}.{os.getpid()}.tmp")


def test_own_leftover_temp_file_is_replaced_and_the_write_goes_through(host, tmp_path):
    """Остаток своего же процесса, убитого посреди записи (после перезагрузки
    номера процессов служб повторяются, и новый core получает тот же): обычный
    файл того же владельца убирается, запись проходит. Прежде он отказывал
    навсегда — каждая правка пиров этого интерфейса падала, пока файл не
    удалят руками."""
    p = tmp_path / "conf"
    p.write_bytes(b"old")
    planted = _staged(str(p))
    with open(planted, "wb") as f:
        f.write(b"half-written by a killed core")
    host.write(str(p), b"new", mode=0o600)
    assert p.read_bytes() == b"new", "запись не прошла поверх своего остатка"
    assert _mode(p) == 0o600
    assert sorted(os.listdir(tmp_path)) == ["conf"], f"остаток пережил запись: {os.listdir(tmp_path)}"


def test_foreign_owned_temp_file_is_refused_not_overwritten(host, tmp_path, monkeypatch):
    """Временный файл на этом месте принадлежит другому пользователю — его
    подложили: root его не убирает и не пишет (отказ `OSError`), цель и
    подложенный файл не тронуты. Чужой владелец изображён подменой номера
    своего пользователя (`geteuid`) — файл тогда не «свой»."""
    p = tmp_path / "conf"
    p.write_bytes(b"old")
    planted = _staged(str(p))
    with open(planted, "wb") as f:
        f.write(b"someone else")
    me = os.geteuid()
    monkeypatch.setattr(hostmod.os, "geteuid", lambda: me + 1)
    with pytest.raises(OSError):
        host.write(str(p), b"new")
    monkeypatch.undo()
    assert p.read_bytes() == b"old"
    with open(planted, "rb") as f:
        assert f.read() == b"someone else", "чужой временный файл переписан или убран"


def test_directory_in_place_of_temp_file_is_refused(host, tmp_path):
    """Не обычный файл (каталог) на месте временного — отказ, каталог цел."""
    p = tmp_path / "conf"
    p.write_bytes(b"old")
    os.mkdir(_staged(str(p)))
    (Path(_staged(str(p))) / "inside").write_bytes(b"keep")
    with pytest.raises(OSError):
        host.write(str(p), b"new")
    assert p.read_bytes() == b"old"
    assert (Path(_staged(str(p))) / "inside").read_bytes() == b"keep"


@pytest.mark.parametrize("dangling", [False, True])
def test_symlink_in_place_of_temp_file_is_not_followed(host, tmp_path, dangling):
    """Ссылка на месте временного файла — отказ: root не пишет по ссылке ни в
    существующий чужой файл, ни создавая новый."""
    victim = tmp_path / "victim"
    if not dangling:
        victim.write_bytes(b"victim")
    p = tmp_path / "conf"
    os.symlink(victim, _staged(str(p)))
    with pytest.raises(OSError):
        host.write(str(p), b"payload")
    if dangling:
        assert not victim.exists(), "запись по ссылке создала файл"
    else:
        assert victim.read_bytes() == b"victim", "запись по ссылке переписала чужой файл"
    assert not p.exists()


def test_read_returns_whole_file_within_limit(host, tmp_path):
    p = tmp_path / "f"
    p.write_bytes(b"0123456789")
    assert host.read(str(p), limit=10) == b"0123456789"
    with pytest.raises(ApiError) as ei:
        host.read(str(p), limit=9)
    assert ei.value.name == "limit" and ei.value.data == {"why": "file", "max": 9}


def test_read_missing_file_is_file_not_found(host, tmp_path):
    with pytest.raises(FileNotFoundError):
        host.read(str(tmp_path / "none"))


def test_remove_reports_whether_file_was_there(host, tmp_path):
    p = tmp_path / "f"
    p.write_bytes(b"x")
    assert host.remove(str(p)) is True
    assert not p.exists()
    assert host.remove(str(p)) is False


def test_exists_sees_dangling_symlink(host, tmp_path):
    """Битая ссылка — занятое имя: `exists` её видит, иначе модуль решит, что
    места нет, и запишет туда."""
    p = tmp_path / "link"
    os.symlink(tmp_path / "nowhere", p)
    assert host.exists(str(p)) is True
    assert host.exists(str(tmp_path / "nothing")) is False


_BAD_PATHS = ["relative/file", "./f", "/etc/../tmp/f", "/etc/./f", "/etc//f", "/etc/f/", "/etc/f\0x", ""]


@pytest.mark.parametrize("path", _BAD_PATHS)
@pytest.mark.parametrize("op", ["read", "write", "remove", "exists"])
def test_bad_path_is_refused_by_every_file_operation(host, op, path):
    call = {"read": lambda: host.read(path), "write": lambda: host.write(path, b"x"),
            "remove": lambda: host.remove(path), "exists": lambda: host.exists(path)}[op]
    with pytest.raises(ValueError):
        call()


def test_leading_double_slash_is_refused(host, tmp_path):
    """Путь «без повторов» (шапка `absolute`): начальная двойная косая —
    тоже повтор; POSIX оставляет `//` при нормализации, и путь, сверенный с
    перечнем разрешённых каталогов по началу строки, расходится с файлом."""
    (tmp_path / "f").write_bytes(b"x")
    path = "/" + str(tmp_path / "f")
    accepted = []
    for op, call in (("read", lambda: host.read(path)), ("write", lambda: host.write(path, b"x")),
                     ("exists", lambda: host.exists(path)), ("remove", lambda: host.remove(path))):
        try:
            call()
        except ValueError:
            continue
        accepted.append(op)
    assert accepted == [], f"путь {path!r} принят операциями {accepted}"


# ── подставной хост ─────────────────────────────────────────────────────────

def test_fake_host_matches_host_protocol_signatures():
    """Подставной хост — те же методы с теми же сигнатурами, что протокол:
    модуль, проверенный на нём, вызывает настоящий так же."""
    names = [n for n, v in vars(Host).items() if callable(v) and not n.startswith("_")]
    assert set(names) == {"run", "read", "write", "remove", "exists", "regular", "names", "mkdir", "chmod", "rmdir",
                          "mode", "link", "owner", "take", "open", "place", "rename"}
    for n in names:
        want = inspect.signature(getattr(Host, n))
        assert inspect.signature(getattr(FakeHost, n)) == want, n
        assert inspect.signature(getattr(LinuxHost, n)) == want, n
    _: Host = FakeHost()


@pytest.mark.parametrize("make", [lambda tmp: (LinuxHost(), str(tmp / "taken.tgz")),
                                  lambda tmp: (FakeHost(), "/tmp/taken.tgz")], ids=["linux", "fake"])
def test_take_copies_a_neighbours_descriptor_into_a_new_private_file(tmp_path, make):
    """Архив соседа приходит дескриптором: файл ложится новым, с названными
    правами, целиком и с начала — где бы ни стояла позиция дескриптора (она у
    него общая с соседом); сам дескриптор остаётся открытым — им владеет вызывающий."""
    h, path = make(tmp_path)
    data = os.urandom(3 * 1024 * 1024 + 17)
    src = tmp_path / "src"
    src.write_bytes(data)
    fd = os.open(src, os.O_RDONLY)
    try:
        os.lseek(fd, 1000, os.SEEK_SET)
        assert h.take(fd, path, limit=len(data), mode=0o600) == len(data)
        with h.open(path) as f:
            assert f.read() == data
        assert h.mode(path) == 0o600
        os.fstat(fd)                                     # не закрыт
        with pytest.raises(FileExistsError):             # занятое имя не переписывается
            h.take(fd, path, limit=len(data))
        with h.open(path) as f:
            assert f.read() == data
    finally:
        os.close(fd)


@pytest.mark.parametrize("make", [lambda tmp: (LinuxHost(), str(tmp / "taken.tgz")),
                                  lambda tmp: (FakeHost(), "/tmp/taken.tgz")], ids=["linux", "fake"])
def test_take_refuses_what_is_over_the_limit_or_not_a_file_and_leaves_nothing(tmp_path, make):
    """Больше предела — отказ до первого чтения; канал вместо файла — отказ
    (его чтение могло бы не кончиться); файла после отказа нет."""
    h, path = make(tmp_path)
    src = tmp_path / "src"
    src.write_bytes(b"x" * 101)
    fd = os.open(src, os.O_RDONLY)
    r, w = os.pipe()
    try:
        with pytest.raises(ApiError) as ei:
            h.take(fd, path, limit=100)
        assert ei.value.name == "limit" and ei.value.data == {"why": "file", "max": 100}
        with pytest.raises(ApiError) as ei:
            h.take(r, path, limit=100)
        assert ei.value.name == "invalid" and ei.value.data["why"] == "fd_kind"
        assert not h.exists(path)
        with pytest.raises(FileNotFoundError):
            h.open(path)
    finally:
        for x in (fd, r, w):
            os.close(x)


def test_take_stops_at_the_limit_when_the_file_grows_while_it_is_read(tmp_path, monkeypatch):
    """Размер сверен до чтения, а файл соседа вырос: копия обрывается на
    пределе и не остаётся на диске."""
    from awgbot.core.os import host as H
    src = tmp_path / "src"
    src.write_bytes(b"x" * 300)
    monkeypatch.setattr(H, "regular_size", lambda fd, limit: 0)
    monkeypatch.setattr(H, "COPY_CHUNK", 64)
    fd = os.open(src, os.O_RDONLY)
    try:
        with pytest.raises(ApiError) as ei:
            LinuxHost().take(fd, str(tmp_path / "out"), limit=100)
        assert ei.value.name == "limit"
        assert not (tmp_path / "out").exists()
    finally:
        os.close(fd)


def test_take_does_not_follow_a_link_planted_at_its_name(tmp_path):
    """Имя в общем каталоге заняли ссылкой на чужой файл: запись по ней не идёт."""
    victim = tmp_path / "victim"
    victim.write_bytes(b"keep")
    (tmp_path / "out").symlink_to(victim)
    src = tmp_path / "src"
    src.write_bytes(b"new")
    fd = os.open(src, os.O_RDONLY)
    try:
        with pytest.raises(OSError):
            LinuxHost().take(fd, str(tmp_path / "out"), limit=100)
    finally:
        os.close(fd)
    assert victim.read_bytes() == b"keep"


def test_mode_link_and_owner_answer_none_for_what_is_not_there(tmp_path):
    """Права прежнего файла (подмена чужого конфига их сохраняет), цель ссылки и
    владелец (чей бинарь у процесса, чей это процесс): нет пути — `None`, не отказ."""
    h = LinuxHost()
    f = tmp_path / "conf"
    f.write_text("x")
    f.chmod(0o640)
    link = tmp_path / "exe"
    link.symlink_to(f)
    assert h.mode(str(f)) == 0o640 and h.mode(str(tmp_path / "нет")) is None
    assert h.link(str(link)) == str(f) and h.link(str(f)) is None and h.link(str(tmp_path / "нет")) is None
    assert h.owner(str(f)) == os.getuid() and h.owner(str(tmp_path / "нет")) is None
    for call in (h.mode, h.link, h.owner):
        with pytest.raises(ValueError):
            call("relative/path")
    fake = FakeHost()
    fake.write("/etc/x", b"1", mode=0o640)
    fake.links["/proc/1/exe"], fake.owners["/proc/1"] = "/sbin/init", 0
    assert (fake.mode("/etc/x"), fake.mode("/etc/y")) == (0o640, None)
    assert (fake.link("/proc/1/exe"), fake.link("/proc/2/exe")) == ("/sbin/init", None)
    assert (fake.owner("/proc/1"), fake.owner("/proc/2")) == (0, None)
    for call in (fake.mode, fake.link, fake.owner):
        with pytest.raises(ValueError):
            call("relative/path")


def test_names_lists_a_directory_sorted_and_nothing_for_a_missing_one(host, tmp_path):
    """Имена в каталоге (уборка временных файлов на старте core): по порядку;
    каталога нет или на его месте файл — пусто, а не отказ."""
    (tmp_path / "b.conf").write_bytes(b"")
    (tmp_path / "a.conf").write_bytes(b"")
    (tmp_path / "sub").mkdir()
    assert host.names(str(tmp_path)) == ("a.conf", "b.conf", "sub")
    assert host.names(str(tmp_path / "нет")) == ()
    assert host.names(str(tmp_path / "a.conf")) == ()
    with pytest.raises(ValueError):
        host.names("relative/dir")


def test_mkdir_makes_one_level_with_the_named_mode(tmp_path):
    """Каталог файла загрузки таблицы файервола: права — названные (umask не
    вмешивается), повтор ничего не меняет."""
    h = LinuxHost()
    d = tmp_path / "nftables.d"
    old = os.umask(0o077)
    try:
        h.mkdir(str(d), mode=0o755)
    finally:
        os.umask(old)
    assert d.is_dir() and (d.stat().st_mode & 0o777) == 0o755
    (d / "keep").write_text("x")
    h.mkdir(str(d))
    assert (d / "keep").exists(), "повтор тронул существующий каталог"
    with pytest.raises(FileNotFoundError):
        h.mkdir(str(tmp_path / "нет" / "глубже"))


def test_mkdir_refuses_a_file_or_a_link_in_place_of_the_directory(tmp_path):
    """На месте каталога — файл или ссылка: писать туда файл таблицы нельзя
    (ссылка увела бы запись в чужое место)."""
    h = LinuxHost()
    f = tmp_path / "file"
    f.write_text("x")
    with pytest.raises(FileExistsError):
        h.mkdir(str(f))
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    with pytest.raises(FileExistsError):
        h.mkdir(str(link))
    with pytest.raises(ValueError):
        h.mkdir("relative/dir")


def test_fake_host_mkdir_is_journaled_and_refuses_a_file():
    h = FakeHost()
    h.mkdir("/etc/nftables.d")
    assert h.events == [Event("mkdir", path="/etc/nftables.d", mode=0o755)] and "/etc/nftables.d" in h.dirs
    h.write("/etc/x", b"")
    with pytest.raises(FileExistsError):
        h.mkdir("/etc/x")


def test_fake_host_journal_keeps_order_of_writes_and_runs():
    h = FakeHost(programs={"nft"})
    h.write("/etc/awg/fw.nft", b"table inet t {}", mode=0o640)
    h.run(["nft", "-f", "/etc/awg/fw.nft"], timeout=10, stdin=b"in", env={"X": "1"})
    h.remove("/etc/awg/fw.nft")
    assert h.events == [
        Event("write", path="/etc/awg/fw.nft", data=b"table inet t {}", mode=0o640),
        Event("run", argv=("nft", "-f", "/etc/awg/fw.nft"), stdin=b"in", env={"X": "1"}, timeout=10),
        Event("remove", path="/etc/awg/fw.nft"),
    ]
    assert h.kinds() == ["write", "run", "remove"]
    assert h.commands() == [("nft", "-f", "/etc/awg/fw.nft")]


def test_fake_host_answers_by_longest_prefix_then_latest():
    h = FakeHost(programs={"nft", "ip"})
    h.on(("nft",), Done(0, "any", ""))
    h.on(("nft", "-j", "list"), Done(0, "list", ""))
    h.on(("nft",), Done(0, "any2", ""))
    assert h.run(["nft", "-j", "list", "ruleset"], timeout=1).out == "list"
    assert h.run(["nft", "-f", "-"], timeout=1).out == "any2"
    assert h.run(["ip", "link"], timeout=1) == Done(0, "", ""), "без правила — пустой успех"


def test_fake_host_raises_given_exception_and_calls_function():
    h = FakeHost(programs={"nft", "awg"})
    h.on(("nft",), ApiError("failed", {"cmd": "nft", "why": "timeout", "tail": ""}))
    h.on(("awg",), lambda argv, stdin: Done(0, f"{argv[1]}:{stdin!r}", ""))
    with pytest.raises(ApiError) as ei:
        h.run(["nft", "list"], timeout=1)
    assert ei.value.data["why"] == "timeout"
    assert h.run(["awg", "show"], timeout=1, stdin=b"k").out == "show:b'k'"
    assert h.commands() == [("nft", "list"), ("awg", "show")], "отказанный запуск тоже в журнале"


def test_fake_host_failure_is_the_same_as_real_one(host):
    """Код не из `ok` у подставного — тот же отказ, что у настоящего."""
    with pytest.raises(ApiError) as real:
        host.run(["sh", "-c", "echo out; echo boom >&2; exit 3"], timeout=5)
    fake = FakeHost(programs=_PROGS)
    fake.on(("sh",), Done(3, "out\n", "boom\n"))
    with pytest.raises(ApiError) as faked:
        fake.run(["sh", "-c", "anything"], timeout=5)
    assert (faked.value.name, faked.value.data) == (real.value.name, real.value.data)
    assert fake.run(["sh"], timeout=5, ok=(0, 3)).code == 3


@pytest.mark.parametrize("argv", [["touch", "/x"], [], ["nft", b"x"], ["nft", "a\0"], ["/opt/awg/x.sh"]])
def test_fake_host_refuses_commands_like_real_one(argv):
    h = FakeHost(programs={"nft"})
    with pytest.raises(ValueError):
        h.run(argv, timeout=1)
    assert h.events == [], "отказанная до запуска команда попала в журнал"


def test_fake_host_checks_timeout_and_script_folders():
    with pytest.raises(ValueError):
        FakeHost(scripts=("/opt/awg",))
    h = FakeHost(scripts=("/opt/awg/",), programs=())
    h.run(["/opt/awg/x.sh"], timeout=1)
    for argv in (["/opt/awg/../x.sh"], ["/opt/awg//x.sh"], ["/opt/other/x.sh"]):
        with pytest.raises(ValueError):
            h.run(argv, timeout=1)
    with pytest.raises(ValueError):
        h.run(["/opt/awg/x.sh"], timeout=0)
    assert h.commands() == [("/opt/awg/x.sh",)]


def test_fake_host_files_behave_like_real_ones():
    h = FakeHost()
    with pytest.raises(FileNotFoundError):
        h.read("/etc/none")
    h.write("/etc/f", b"0123456789", mode=0o640)
    assert h.files["/etc/f"].mode == 0o640
    assert h.read("/etc/f", limit=10) == b"0123456789"
    with pytest.raises(ApiError) as ei:
        h.read("/etc/f", limit=9)
    assert ei.value.name == "limit" and ei.value.data == {"why": "file", "max": 9}
    assert h.exists("/etc/f") is True
    assert h.remove("/etc/f") is True and h.remove("/etc/f") is False
    assert h.exists("/etc/f") is False
    with pytest.raises(TypeError):
        h.write("/etc/f", "text")                      # type: ignore[arg-type]


@pytest.mark.parametrize("path", _BAD_PATHS)
def test_fake_host_refuses_bad_paths_like_real_one(path):
    h = FakeHost()
    for call in (lambda: h.read(path), lambda: h.write(path, b"x"), lambda: h.remove(path), lambda: h.exists(path)):
        with pytest.raises(ValueError):
            call()
    assert h.events == [] and h.files == {}


def test_programs_core_may_run_are_exactly_these():
    """Перечень программ core: каждая новая — осознанно, строкой в programs.py.
    `ipset` — только ради прежней обвязки транзита (взять наученное и снять);
    `dnsmasq` и `systemctl` — проверка конфига списков резолвера и его рестарт;
    `ping` — пинг шлюза по линку (ICMP требует прав); `dig` и `avahi-browse` —
    вопросы своему резолверу и обзор mDNS на шлюзе (агент процессов не запускает);
    `apt-get` — только пакеты гостевой зоны резерва, заданием; `ss`, `sshd` и
    `omv-confdbadm` — порт sshd хоста: кто слушает, проверка конфига, база OMV;
    `smartctl`, `vcgencmd` и `modinfo` — факты о хосте: вердикт SMART, слово
    питания платы, версия модуля ядра AWG. `systemd-run` — только команды
    установщика временным юнитом (они останавливают и сам core) и процесс
    открытия резерва; `openssl` — только сертификат вебхука гостя; `modprobe` и
    `sysctl` — зонды кворума (модуль AWG, пересылка выключена в их пространстве).
    Установщик — помощником, полным путём."""
    from awgbot.core.os.programs import PROGRAMS
    assert PROGRAMS == frozenset({"apt-get", "awg", "awg-quick", "avahi-browse", "dig", "dnsmasq", "ip", "ipset", "iptables",
                                  "modinfo", "modprobe", "nft", "omv-confdbadm", "openssl", "ping", "smartctl", "ss",
                                  "sshd", "sysctl", "systemctl", "systemd-run", "vcgencmd"}), sorted(PROGRAMS)
    from awgbot.core.os import programs
    assert programs.AWG_BOT == "/usr/local/bin/awg-bot" and programs.AWG_BOT not in programs.LAN_HELPERS
