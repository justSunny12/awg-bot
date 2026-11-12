"""Метки установки — модулем своей установки агента (`agent/updates/self/marks.py`).

Прежний путь `domain/selfupdate/marks.py` отдаёт тот же модуль: имена и подписи
прежние, подмены атрибутов модуля доходят до тела, файлы хоста — портом над
прежними модулями файлов. Здесь — то, что перенос обязан сохранить:

- имена файлов в каталоге данных и форма записей (их читает код прежней версии
  после отката и `awg-bot.sh`);
- отметка жизни — одна на процесс, сколько бы сборок модулей ни было;
- метка отката: дописать `taken` и версию, снять только ту же, битая не ждёт,
  шлюз забирает и убирает сразу;
- проверка отката: «не узнать» — то же, что «некуда»;
- установщик занят — по номеру процесса под замком установки.

Цена ошибки: отметка жизни второй сборкой — фиксация обновления, которого процесс
не видел; другая форма метки — прежняя версия после отката не узнаёт свою
метку и молчит об отмене обновления; метка следующего отката, снятая доставкой
прежнего уведомления, — администратор не узнает о втором откате.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

import pytest

from awgbot.agent.updates.github.release import UpdateError
from awgbot.agent.updates.self import _markhost
from awgbot.agent.updates.self import marks as body
from awgbot.common import config
from awgbot.domain.selfupdate import marks

pytestmark = pytest.mark.unit

PRIOR_NAMES = """
INSTALLED_DIGEST_FILE UPDATE_GUARD_FILE UPDATE_OK_FILE RUNNING_FILE ROLLED_MARK_FILE DIGEST_KEY DIGEST_PREV_KEY
DIGEST_PREV_MAX GUARD_MINUTES_KEY GUARD_MINUTES_DEFAULT GUARD_MINUTES_RANGE _alive_lock _alive_done data_path
guard_armed guard_minutes rolled_minutes rolled_mark rolled_mark_take drop_rolled_mark rolled_pending
pop_rolled_mark revert_check adopt_release_digest adopt_installed_digest mark_alive _commit_now install_busy
_shift_digest _data_dir
""".split()


# ── подставной хост ──────────────────────────────────────────────────────────

@dataclass
class Host:
    """Файлы — словарь «путь → текст»; журнал `calls` — что и в каком порядке звали."""
    files: dict[str, str] = field(default_factory=dict)
    calls: list[tuple[Any, ...]] = field(default_factory=list)
    installed: str = "4.9.0"
    window: Any = None
    pids: dict[int, type[BaseException] | None] = field(default_factory=dict)
    write_fails: bool = False
    revert: bool | BaseException = True
    commit_fails: bool = False

    def wired(self) -> _markhost.Host:
        st = self

        class Files:
            def exists(self, path):
                return path in st.files

            def read_text(self, path):
                st.calls.append(("read_text", path))
                if path not in st.files:
                    raise FileNotFoundError(path)
                return st.files[path]

            def read_dict(self, path):
                try:
                    got = json.loads(st.files[path])
                except (KeyError, ValueError):
                    return {}
                return got if isinstance(got, dict) else {}

            def load(self, path):
                if path not in st.files:
                    raise FileNotFoundError(path)
                return json.loads(st.files[path])

            def write_json(self, path, value):
                st.calls.append(("write_json", path))
                if st.write_fails:
                    raise OSError(28, "DUMMY")
                st.files[path] = json.dumps(value)

            def write_atomic(self, path, text):
                st.calls.append(("write_atomic", path))
                if st.write_fails:
                    raise OSError(28, "DUMMY")
                st.files[path] = text

            def remove(self, path):
                st.calls.append(("remove", path))
                if path not in st.files:
                    raise FileNotFoundError(path)
                del st.files[path]

            def signal0(self, pid):
                err = st.pids.get(pid, ProcessLookupError)
                if err is not None:
                    raise err()

        class Conf:
            def db_path(self):
                return "/DUMMY/data/bot.db"

            def installed(self):
                return st.installed

            def setting(self, key):
                st.calls.append(("setting", key))
                return st.window

            def now_iso(self):
                return "2026-11-11T12:00:00+03:00"

        class Core:
            def alive(self):
                st.calls.append(("alive",))
                if st.commit_fails:
                    raise UpdateError("DUMMY")

            def revert_ready(self):
                if isinstance(st.revert, BaseException):
                    raise st.revert
                return st.revert

        return _markhost.Host(files=Files(), conf=Conf(), core=Core())


def path(name: str) -> str:
    return os.path.join("/DUMMY/data", name)


@pytest.fixture
def host(monkeypatch) -> Host:
    st = Host()
    monkeypatch.setattr(_markhost, "_host", st.wired())
    monkeypatch.setattr(body, "_alive_done", False)
    return st


# ── прежний путь ─────────────────────────────────────────────────────────────

def test_the_prior_path_is_the_same_module_with_every_prior_name():
    assert marks is body
    assert [n for n in PRIOR_NAMES if not hasattr(marks, n)] == []


def test_without_the_host_port_the_marks_say_so(monkeypatch):
    monkeypatch.setattr(_markhost, "_host", None)
    with pytest.raises(RuntimeError):
        body.guard_armed()


def test_the_prior_path_wires_the_host_port_over_the_prior_modules(tmp_path, monkeypatch):
    """Порт прежнего пути — настоящие файлы каталога базы и настройки в момент вызова."""
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "bot.db")
    assert body.data_path("x") == str(tmp_path / "x")
    assert not marks.guard_armed()
    (tmp_path / marks.UPDATE_GUARD_FILE).write_text("VERSION=DUMMY\n", encoding="utf-8")
    assert marks.guard_armed()


# ── имена файлов и форма записей ─────────────────────────────────────────────

def test_the_file_names_and_keys_are_the_prior_ones():
    assert (body.INSTALLED_DIGEST_FILE, body.UPDATE_GUARD_FILE, body.UPDATE_OK_FILE, body.RUNNING_FILE,
            body.ROLLED_MARK_FILE) == ("installed-digest", "update-guard", "update-ok", "update-running",
                                       "update-rolled-back")
    assert (body.DIGEST_KEY, body.DIGEST_PREV_KEY, body.GUARD_MINUTES_KEY) == (
        "update_installed_digest", "update_installed_digest_prev", "updates.guard_minutes")


def test_the_alive_mark_is_the_version_and_the_moment_then_the_commit(host):
    host.files[path("update-guard")] = "VERSION=DUMMY\n"
    assert body.mark_alive("probe") is True
    assert host.files[path("update-ok")] == "4.9.0 2026-11-11T12:00:00+03:00\n"
    assert [c[0] for c in host.calls] == ["write_atomic", "alive"], "фиксация — после отметки"


def test_no_guard_no_mark_and_no_commit(host):
    assert body.mark_alive("probe") is False
    assert path("update-ok") not in host.files and host.calls == []


def test_a_failed_write_lets_the_next_sign_try_again(host):
    host.files[path("update-guard")] = "VERSION=DUMMY\n"
    host.write_fails = True
    assert body.mark_alive("first") is False
    host.write_fails = False
    assert body.mark_alive("second") is True and body.mark_alive("third") is False


def test_a_refused_commit_keeps_the_mark(host, caplog):
    host.files[path("update-guard")] = "VERSION=DUMMY\n"
    host.commit_fails = True
    assert body.mark_alive("probe") is True and path("update-ok") in host.files
    assert "DUMMY" in caplog.text


def test_patches_on_the_prior_path_reach_the_body(host, monkeypatch):
    """Функции зовут друг друга по имени модуля: подмена на прежнем пути — та же."""
    commits: list[int] = []
    monkeypatch.setattr(marks, "_commit_now", lambda: commits.append(1))
    monkeypatch.setattr(marks, "guard_armed", lambda data_dir=None: True)
    assert body.mark_alive("probe") is True and commits == [1]
    monkeypatch.setattr(marks, "_alive_done", False)
    monkeypatch.setattr(marks, "rolled_mark", lambda data_dir=None: {"at": "A"})
    assert body.rolled_pending() is True


# ── метка отката сторожем ────────────────────────────────────────────────────

MARK = {"version": "5.0.1", "prev": "5.0.0", "at": "2026-11-11T11:02:30+03:00", "minutes": 3}


def test_taking_the_mark_adds_taken_and_the_version_and_keeps_the_rest(host):
    host.files[path("update-rolled-back")] = json.dumps(MARK)
    assert body.rolled_mark() == MARK and body.rolled_pending()
    assert body.rolled_mark_take(MARK, "v5.0.1") is True
    assert json.loads(host.files[path("update-rolled-back")]) == {**MARK, "taken": True, "tag": "v5.0.1"}


def test_a_mark_that_cannot_be_taken_says_false(host):
    host.write_fails = True
    assert body.rolled_mark_take(MARK, "v5.0.1") is False


def test_delivery_drops_only_the_same_mark(host):
    host.files[path("update-rolled-back")] = json.dumps({**MARK, "at": "LATER"})
    body.drop_rolled_mark(MARK["at"])
    assert path("update-rolled-back") in host.files, "снята метка следующего отката"
    body.drop_rolled_mark("LATER")
    assert path("update-rolled-back") not in host.files
    body.drop_rolled_mark("LATER")                        # уже нет — тихо


def test_a_broken_mark_is_not_pending_and_the_gateway_leaves_it(host):
    host.files[path("update-rolled-back")] = "{"
    assert body.rolled_mark() == {} and not body.rolled_pending()
    assert body.pop_rolled_mark() == {} and path("update-rolled-back") in host.files


def test_the_gateway_takes_the_mark_and_removes_it(host):
    host.files[path("update-rolled-back")] = json.dumps(MARK)
    assert body.pop_rolled_mark() == MARK and path("update-rolled-back") not in host.files


@pytest.mark.parametrize("value, got", [(3, 3), (2, 2), (60, 60), (1, None), (61, None), ("3", None),
                                        (True, None), (None, None)])
def test_the_window_of_the_mark_follows_the_rule(value, got):
    assert body.rolled_minutes({} if value is None else {"minutes": value}) == got


@pytest.mark.parametrize("value, got", [(None, 10), (5, 5), (" 7 ", 7), (1, 10), (False, 10), ("x", 10)])
def test_the_guard_window_is_read_from_the_setting_at_call_time(host, value, got):
    host.window = value
    assert body.guard_minutes() == got and ("setting", body.GUARD_MINUTES_KEY) in host.calls


# ── проверка отката, установщик занят ────────────────────────────────────────

@pytest.mark.parametrize("answer, rc", [(True, 0), (False, 2), (UpdateError("DUMMY"), 2)])
def test_revert_check_cannot_know_is_nowhere(host, answer, rc):
    host.revert = answer
    assert body.revert_check() == rc


@pytest.mark.parametrize("text, pid_err, busy", [
    ("4242\n", None, True), ("4242\n", PermissionError, True), ("4242\n", ProcessLookupError, False),
    ("4242\n", OSError, False), ("1\n", None, False), ("", None, False), ("x\n", None, False)])
def test_install_busy_by_the_pid_under_the_install_lock(host, text, pid_err, busy):
    host.files[path("update-running")] = text
    host.pids[4242] = pid_err
    host.pids[1] = None
    assert body.install_busy() is busy


def test_no_running_file_is_not_busy(host):
    assert body.install_busy() is False


# ── digest установки ─────────────────────────────────────────────────────────

class _Db:
    def __init__(self, **state: str) -> None:
        self.state = dict(state)

    def get_state(self, key: str) -> str | None:
        return self.state.get(key)

    def set_state(self, key: str, value: str) -> None:
        self.state[key] = value


def test_the_installed_digest_of_this_version_goes_to_the_base_and_the_file_away(host):
    host.files[path("installed-digest")] = "4.9.0 " + "AB" * 32 + "\n"
    db = _Db()
    assert body.adopt_installed_digest(db) is True
    assert db.state[body.DIGEST_KEY] == "4.9.0 " + "ab" * 32 and path("installed-digest") not in host.files


def test_a_foreign_installed_digest_is_dropped_without_the_base(host):
    host.files[path("installed-digest")] = "4.8.0 " + "ab" * 32
    db = _Db()
    assert body.adopt_installed_digest(db) is False
    assert body.DIGEST_KEY not in db.state and path("installed-digest") not in host.files


def test_a_rollback_returns_the_kept_digest_of_this_version(host):
    db = _Db(update_installed_digest="5.0.0 " + "cd" * 32, update_installed_digest_prev="4.9.0 " + "ab" * 32)
    assert body.adopt_installed_digest(db) is False
    assert db.state[body.DIGEST_KEY] == "4.9.0 " + "ab" * 32
    assert db.state[body.DIGEST_PREV_KEY] == "5.0.0 " + "cd" * 32


# ── отметка жизни — одна на процесс ──────────────────────────────────────────

def test_two_assemblies_over_one_base_mark_alive_once(services, db, tmp_path, monkeypatch):
    """Модуль своей установки экземпляра, сборка агента над ним и другой экземпляр над
    той же базой — одна отметка на процесс."""
    from awgbot.domain.services import Services, agentports_updates_self, agentwire
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "bot.db")
    monkeypatch.setattr(marks, "_alive_done", False)
    commits: list[int] = []
    monkeypatch.setattr(marks, "_commit_now", lambda: commits.append(1))
    (tmp_path / "update-guard").write_text("VERSION=DUMMY\n", encoding="utf-8")
    first = agentports_updates_self.module(services)
    other = agentwire.build(services).updates_self
    third = agentports_updates_self.module(Services(db))
    assert first is not other and first is not third
    assert first.alive("probe") is True
    assert other.alive("probe") is False and third.alive("probe") is False and commits == [1]
    assert (tmp_path / "update-ok").read_text(encoding="utf-8").split()[0] == config.INSTALLED_VERSION
