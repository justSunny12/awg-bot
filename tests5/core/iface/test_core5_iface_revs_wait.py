"""Ожидание правки конфига (`Revs.wait`, за `iface.conf_wait`) без опроса файла и его обрыв
началом остановки службы хоста.

Цена ошибки: ожидание, которое перечитывает конфиг по шагу, — чтение файла и отпечаток раз в
секунду на интерфейс круглосуточно; правка, о которой наблюдение промолчало и которую не видно
на исходе срока, — стёртый руками пир не возвращается; ожидание, не оборванное остановкой, —
каждое обновление ждёт срок длинного чтения остановленного агента.
"""
from __future__ import annotations

import threading
import time

import pytest

from awgbot.core.iface import revs as revs_mod
from awgbot.core.iface.model import QUIET_S
from awgbot.core.iface.revs import ABSENT, Revs, rev_of
from awgbot.core.os import watch
from awgbot.core.os.halt import Halt

from tests5.core.iface import _make as mk

IFACE = "awg0"
WAIT_S = 10.0


@pytest.fixture(params=["inotify", "poll"])
def mode(request, monkeypatch):
    """Наблюдение ядром (только Linux) и сверка отметок без него."""
    if request.param == "poll":
        monkeypatch.setattr(watch, "_libc", lambda: None)
    elif watch._libc() is None:
        pytest.skip("наблюдение ядром есть только на Linux")
    return request.param


class _Conf:
    """Файл конфига в каталоге наблюдения; чтения его службой хоста — счётчиком и событием."""

    def __init__(self, folder) -> None:
        self.path = folder / f"{IFACE}.conf"
        self.path.write_bytes(b"[Interface]\n")
        self.reads = 0
        self.read_once = threading.Event()

    def read(self, iface: str) -> bytes | None:
        assert iface == IFACE
        self.reads += 1
        self.read_once.set()
        try:
            return self.path.read_bytes()
        except FileNotFoundError:
            return None

    def reset(self) -> None:
        self.reads = 0
        self.read_once.clear()


def _issued(revs: Revs) -> str:
    """Отметка, выданная ответом: с ней следующее ожидание ждёт правки, а не отвечает сразу."""
    return revs.wait(IFACE, None, 1).rev


def _in_thread(revs: Revs, seen: str, seconds: float):
    box: dict = {}

    def go() -> None:
        box["got"] = revs.wait(IFACE, seen, seconds)
        box["at"] = time.monotonic()
    t = threading.Thread(target=go, daemon=True)
    t.start()
    return t, box


def test_a_wait_without_an_edit_reads_the_config_on_entry_and_at_the_term_only(tmp_path, mode):
    conf = _Conf(tmp_path)
    revs = Revs(conf.read, str(tmp_path), scale=0.05)
    rev = _issued(revs)
    conf.reset()
    got = revs.wait(IFACE, rev, 2)
    assert got.rev == rev and (got.foreign, got.known) == (False, True), got
    assert conf.reads <= 2, f"конфиг перечитан {conf.reads} раз за срок без правки"


def test_an_edit_during_the_wait_wakes_it_before_the_term(tmp_path, mode, monkeypatch):
    conf = _Conf(tmp_path)
    revs = Revs(conf.read, str(tmp_path), scale=0.05)
    rev = _issued(revs)
    waiting = mk.waiting(monkeypatch)
    t, box = _in_thread(revs, rev, WAIT_S)
    assert waiting.wait(WAIT_S), "ожидание не началось"
    edited = time.monotonic()
    conf.path.write_bytes(b"[Interface]\n# hand edit\n")
    t.join(WAIT_S + 5)
    got = box["got"]
    assert got.rev != rev and (got.foreign, got.known) == (True, True), got
    assert box["at"] - edited < WAIT_S / 2, "правка не разбудила ожидание — ответ по сроку"


class _Deaf:
    """Наблюдение, которое правку проспало: молчит до срока по подставным часам; правка
    случается, пока оно спит."""

    def __init__(self, clock: list[float], edit) -> None:
        self.clock, self.edit, self.waits = clock, edit, []

    def __call__(self, folder, names=None, **kw):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        pass

    def wait(self, seconds: float, *, quiet: float = 0.0) -> bool:
        self.waits.append(seconds)
        self.edit()
        self.clock[0] += seconds
        return False


def test_an_edit_the_watch_missed_is_seen_at_the_term(tmp_path, monkeypatch):
    conf = _Conf(tmp_path)
    now = [100.0]
    revs = Revs(conf.read, str(tmp_path), clock=lambda: now[0])
    deaf = _Deaf(now, lambda: conf.path.write_bytes(b"[Interface]\n# missed edit\n"))
    monkeypatch.setattr(revs_mod, "Watch", deaf)      # и до первой отметки: часы подставные
    rev = _issued(revs)
    got = revs.wait(IFACE, rev, 10)
    assert deaf.waits == [10.0], f"ожидание не целым сроком: {deaf.waits}"
    assert got.rev != rev and (got.foreign, got.known) == (True, True), got


class _Script:
    """Наблюдение по сценарию: ожидание со своим шагом над файлом делает его и будит через секунду
    подставных часов; шаги кончились — молчит весь срок."""

    def __init__(self, clock: list[float], *steps) -> None:
        self.clock, self.steps, self.waits = clock, list(steps), []

    def __call__(self, folder, names=None, **kw):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        pass

    def wait(self, seconds: float, *, quiet: float = 0.0) -> bool:
        self.waits.append(seconds)
        if self.steps:
            self.steps.pop(0)()
            self.clock[0] += min(seconds, 1.0)
            return True
        self.clock[0] += seconds
        return False


def _scripted(tmp_path, monkeypatch, *steps):
    conf = _Conf(tmp_path)
    now = [100.0]
    revs = Revs(conf.read, str(tmp_path), clock=lambda: now[0])
    script = _Script(now, *steps)
    monkeypatch.setattr(revs_mod, "Watch", script)    # и до первой отметки: часы подставные
    rev = _issued(revs)
    return conf, revs, rev, script


def test_a_file_gone_and_back_during_the_wait_is_one_answer_with_the_final_file(tmp_path, monkeypatch):
    """Замена удалением и записью во время ожидания: побудка застаёт «файла нет», тишина — новый
    файл, следующая тишина — покой. Ответ один, отметкой итогового файла: промежуточное «конфига
    нет» агент не сверяет и не пересобирает файл поверх идущей замены."""
    final = b"[Interface]\n# replaced\n"
    conf = None

    def gone() -> None:
        conf.path.unlink()

    def back() -> None:
        conf.path.write_bytes(final)
    conf, revs, rev, script = _scripted(tmp_path, monkeypatch, gone, back)
    got = revs.wait(IFACE, rev, 10)
    assert got.rev == rev_of(final) and (got.foreign, got.known) == (True, True), got
    assert script.waits == [10.0, QUIET_S, QUIET_S], f"тишина не продлена новой отметкой: {script.waits}"


def test_a_replacement_caught_on_entry_goes_through_the_same_quiet(tmp_path, monkeypatch):
    """Файл удалён и ещё не записан, когда ожидание входит: расхождение с выданной отметкой — правка,
    застигнутая посередине; ответ — после тишины, отметкой итогового файла, а не «файла нет»."""
    final = b"[Interface]\n# replaced on entry\n"
    conf = None

    def back() -> None:
        conf.path.write_bytes(final)
    conf, revs, rev, script = _scripted(tmp_path, monkeypatch, back)
    conf.path.unlink()
    got = revs.wait(IFACE, rev, 10)
    assert got.rev == rev_of(final) and (got.foreign, got.known) == (True, True), got
    assert script.waits == [QUIET_S, QUIET_S], f"расхождение на входе ответило без тишины: {script.waits}"


@pytest.mark.parametrize("seen", [None, "ab" * 32], ids=["none", "never-issued"])
def test_a_first_look_answers_without_waiting_at_all(tmp_path, monkeypatch, seen):
    """Сверять не с чем — нынешняя отметка сразу, без ожидания и без тишины."""
    conf, revs, rev, script = _scripted(tmp_path, monkeypatch)
    conf.path.write_bytes(b"[Interface]\n# other\n")
    got = revs.wait(IFACE, seen, 10)
    assert script.waits == [], f"первый взгляд ждал: {script.waits}"
    assert got.rev == rev_of(b"[Interface]\n# other\n") and (got.foreign, got.known) == (True, False), got


def test_an_issued_mark_is_known_only_for_its_interface_and_a_check_starts_no_track(tmp_path):
    conf = _Conf(tmp_path)
    revs = Revs(conf.read, str(tmp_path))
    rev = _issued(revs)
    assert revs.issued(IFACE, rev)
    assert not revs.issued(IFACE, None) and not revs.issued(IFACE, ABSENT) and not revs.issued(IFACE, "ab" * 32)
    assert not revs.issued("awg9", rev), "отметка одного интерфейса знает другой"
    assert set(revs._tracks) == {IFACE}, "проверка завела ход выдуманному имени"


def test_halt_during_a_long_wait_answers_at_once_with_the_same_mark(tmp_path, mode):
    conf = _Conf(tmp_path)
    halt = Halt()
    revs = Revs(conf.read, str(tmp_path), halt=halt)
    rev = _issued(revs)
    conf.reset()
    t, box = _in_thread(revs, rev, WAIT_S)
    assert conf.read_once.wait(WAIT_S), "ожидание не началось"
    halted = time.monotonic()
    halt.set()
    t.join(WAIT_S / 2)
    assert not t.is_alive(), "остановка не оборвала ожидание правки"
    assert box["at"] - halted < 1.0, "ответ на остановку не сразу"
    got = box["got"]
    assert got.rev == rev and (got.foreign, got.known) == (False, True), got
