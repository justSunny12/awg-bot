"""`awg-bot rollback` и `awg-bot update` при паре серверов (install/lib/rollback.sh,
update.sh): откат занятого резервом сервера и предупреждение «пара останется,
но резерв работать не будет».

Снимок данных снят, когда все пользователи были у себя. Откат поверх
нынешнего состояния пары — свои пользователи у второго сервера, его
пользователи здесь — возвращает то состояние молча: изменённое у
своих пользователей на втором сервере не вернётся, пользователи второго
сервера, которых обслуживает этот, теряют связь. Поэтому `rollback` зовёт тот же
сторож, что `update` и `restore`, и отказывает; обход — только `--force` и
только вторым, отдельным согласием после слов о том, что сломается.

Цена ошибки: откат «по привычке» одним словом рвёт связь пользователям
второго сервера; `--force`, принявший то же слово второй раз, — согласие, не
прочитанное человеком; предупреждение о паре после набора слова — поздно.

Скрипт настоящий целиком (обвязка test_update_prev_data), Python установки —
подделка, отвечающая за `tools.rsvbusy` и `tools.rsvafter`; терминал —
псевдотерминал, ввод лежит в нём до запуска.
"""
from __future__ import annotations

import re
import subprocess

import pytest

from tests.unit import test_update_signature as sig
from tests.unit.test_reserve_fixes_shell import UPDATE, _func
from tests.unit.test_update_guard import _exe
from tests.unit.test_update_prev_data import OLD, _Cross

pytestmark = pytest.mark.unit

AWAY = "пользователи этого сервера сейчас у резерва «Beta» (away) — сначала их возврат"
GUEST = "здесь сейчас пользователи и бот «Beta» (serving) — сначала их возврат к нему"
WAIT = ("Жду журнал изменений после потери связи от «Beta» — откат станет возможным после его получения (либо "
        "отмени ожидание); откатить немедленно — AWG_RESERVE_IGNORE_WAIT=1 перед командой (изменения с резерва "
        "могут быть потеряны)")
AFTER = ("Пара с сервером «Beta» останется, но резерв работать не будет: выпуски серверов окажутся "
         "несовместимы (здесь v4.0.0, там v5.0.0). Заработает, когда этот сервер снова обновится до v5.0.0")
PROMPT = "Для подтверждения набери force rollback: "

# Python установки: сторож и предупреждение — по окружению теста, прочее не умеет
_PYTHON = r'''#!/bin/sh
[ "$1" = "-m" ] || exit 1
shift
echo "$*" >> "$TOOLS"
case "$1" in
    tools.rsvbusy)
        [ -n "${BUSY_KIND:-}" ] || exit 0
        if [ "$BUSY_KIND" = wait ] && [ "${AWG_RESERVE_IGNORE_WAIT:-}" = 1 ]; then
            echo "резерв: ожидание снято по AWG_RESERVE_IGNORE_WAIT=1 — изменения с резерва могут быть потеряны" >&2
            exit 0
        fi
        [ "${3:-}" = "--kind" ] && echo "$BUSY_KIND"
        echo "$BUSY_WHY"
        exit 3 ;;
    tools.rsvafter)
        [ -n "${AFTER:-}" ] && echo "$AFTER"
        exit 0 ;;
esac
exit 1
'''


class _Paired:
    """Зафиксированное обновление 4.2.0 → 5.0.0 на сервере в паре."""

    def __init__(self, tmp_path):
        self.host = _Cross(tmp_path).sealed()
        self.tools = tmp_path / "tools.log"
        self.tools.write_text("", encoding="utf-8")
        _exe(self.host.env_new / "bin" / "python", _PYTHON)
        self.was = self.host.state()
        self.host.calls.write_text("", encoding="utf-8")

    def run(self, *args: str, typed: str | None, kind: str = "", why: str = "", after: str = "",
            env: dict | None = None) -> subprocess.CompletedProcess:
        full = {"TOOLS": str(self.tools), "BUSY_KIND": kind, "BUSY_WHY": why, "AFTER": after, **(env or {})}
        return self.host.run("rollback", *args, typed=typed, env=full)

    def asked(self) -> list[str]:
        return [ln for ln in self.tools.read_text(encoding="utf-8").splitlines() if ln]

    def untouched(self) -> bool:
        return self.host.state() == self.was and self.host.log() == [] and (self.host.snap / "code").is_dir()

    def rolled_back(self) -> bool:
        return self.host.state() == self.host.before and not self.host.snap.exists()


# ── занятый сервер ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind, why", [("away", AWAY), ("guest", GUEST), ("wait", WAIT)])
@pytest.mark.parametrize("typed", ["rollback", None], ids=["terminal", "no-terminal"])
def test_a_busy_server_refuses_the_rollback_before_any_question(tmp_path, kind, why, typed):
    p = _Paired(tmp_path)
    r = p.run(typed=typed, kind=kind, why=why)
    assert r.returncode == 1, r.stdout + r.stderr
    assert (f"откат сейчас невозможен: {why}. Откатить всё равно — awg-bot rollback --force (скажет, что при этом "
            "сломается, и спросит отдельно). Ничего не менялось") in r.stderr, r.stderr
    assert "Для подтверждения набери" not in r.stderr and "возвращаю v" not in r.stderr, "вопрос задан до отказа"
    assert p.untouched()
    assert p.asked() == ["tools.rsvbusy откат --kind"], "сторож позван не с действием «откат»"


def test_the_wait_alone_is_lifted_by_the_same_variable_as_for_the_update(tmp_path):
    p = _Paired(tmp_path)
    r = p.run(typed="rollback", kind="wait", why=WAIT, env={"AWG_RESERVE_IGNORE_WAIT": "1"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "резерв: ожидание снято по AWG_RESERVE_IGNORE_WAIT=1 — изменения с резерва могут быть потеряны" in r.stderr
    assert PROMPT not in r.stderr and p.rolled_back()


# ── --force ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind, why, breaks", [
    ("away", AWAY, "всё, что изменилось у пользователей этого сервера на втором сервере, сюда не вернётся"),
    ("guest", GUEST, "пользователи второго сервера, которых сейчас обслуживает этот сервер, потеряют связь"),
    ("wait", WAIT, "изменения, которых этот сервер ждёт от второго, потеряются"),
    ("later", "причина будущей версии", "состояние резерва на момент обновления не совпадёт с нынешним: пользователи "
                                        "пары могут потерять связь, изменения — потеряться"),
])
def test_force_says_what_breaks_and_takes_a_second_separate_phrase(tmp_path, kind, why, breaks):
    p = _Paired(tmp_path)
    r = p.run("--force", typed="rollback\nforce rollback", kind=kind, why=why)
    assert r.returncode == 0, r.stdout + r.stderr
    err = r.stderr
    assert f"сервер занят резервом: {why}" in err and f"откат с --force пройдёт всё равно, и {breaks}" in err, err
    # порядок: обычное согласие словом — потом причина, последствие и вторая фраза
    assert err.index("Для подтверждения набери rollback: ") < err.index("сервер занят резервом: ") \
        < err.index("откат с --force пройдёт всё равно") < err.index(PROMPT), err
    assert f"rollback: --force, root, сервер занят резервом ({kind})" in r.stdout
    assert p.rolled_back() and f"готово: службы прежней версии v{OLD} запущены" in r.stdout


@pytest.mark.parametrize("typed, words", [
    ("rollback\nrollback", "фраза не совпала — откат отменён, ничего не менялось"),
    ("rollback\n", "фраза не совпала — откат отменён, ничего не менялось"),
    ("rollback\nforce  rollback", "фраза не совпала — откат отменён, ничего не менялось"),
    ("force rollback\nforce rollback", "слово не совпало — откат отменён, ничего не менялось"),
], ids=["the-same-word-twice", "enter", "not-the-phrase", "the-phrase-instead-of-the-word"])
def test_force_without_both_consents_changes_nothing(tmp_path, typed, words):
    p = _Paired(tmp_path)
    r = p.run("--force", typed=typed, kind="guest", why=GUEST)
    assert r.returncode == 1 and words in r.stderr, r.stdout + r.stderr
    assert p.untouched() and "rollback: --force" not in r.stdout


def test_force_without_a_terminal_is_refused(tmp_path):
    p = _Paired(tmp_path)
    r = p.run("--force", typed=None, kind="guest", why=GUEST)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "откат — только из терминала: подтвердить некому (stdin не терминал). Ничего не менялось" in r.stderr
    assert p.untouched()


def test_force_on_a_free_server_changes_nothing_about_the_rollback(tmp_path):
    p = _Paired(tmp_path)
    r = p.run("--force", typed="rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    assert PROMPT not in r.stderr and "занят резервом" not in r.stderr and "--force" not in r.stdout
    assert p.rolled_back()


@pytest.mark.parametrize("args", [("--yes",), ("--force", "--forget"), ("--force", "--force"), ("--forget", "--force")])
def test_rollback_takes_no_other_flags(tmp_path, args):
    p = _Paired(tmp_path)
    typed = "forget" if args[0] == "--forget" else "rollback\nforce rollback"   # --forget спрашивает своё слово
    r = p.run(*args, typed=typed, kind="guest", why=GUEST)
    if args[0] == "--forget":                                  # прежнее поведение: --forget лишних слов не смотрит
        assert r.returncode == 0 and not p.host.snap.exists()
        return
    assert r.returncode == 1 and "usage: awg-bot rollback [--force] | awg-bot rollback --forget" in r.stderr, r.stderr
    assert p.untouched()


def test_a_guard_that_cannot_run_does_not_stop_the_rollback(tmp_path):
    """Прежний код без инструмента или упавший Python — сторож не помеха, как у обновления."""
    p = _Paired(tmp_path)
    _exe(p.host.env_new / "bin" / "python", "#!/bin/sh\necho Traceback >&2\nexit 1\n")
    r = p.run(typed="rollback")
    assert r.returncode == 0 and "Traceback" not in r.stderr and p.rolled_back(), r.stdout + r.stderr


# ── пара после отката ───────────────────────────────────────────────────────

def test_the_rollback_warns_about_the_pair_before_the_word(tmp_path):
    p = _Paired(tmp_path)
    r = p.run(typed="нет", after=AFTER)
    assert r.returncode == 1 and p.untouched(), r.stdout + r.stderr
    err = r.stderr
    assert AFTER in err and err.index("возвращаю v") < err.index(AFTER) < err.index("Для подтверждения набери rollback: ")
    # версия и линия — прежнего кода из снимка: 4.2.0 с линией 4.0.0
    assert p.asked() == ["tools.rsvbusy откат --kind", f"tools.rsvafter {OLD} 4.0.0"], p.asked()


def test_without_a_warning_the_rollback_reads_as_before(tmp_path):
    p = _Paired(tmp_path)
    r = p.run(typed="rollback")
    assert r.returncode == 0 and "Пара" not in r.stderr and p.rolled_back(), r.stdout + r.stderr


# ── update: предупреждение и вопрос ─────────────────────────────────────────

WARN = ("Пара с сервером «Beta» останется, но резерв работать не будет: выпуски серверов окажутся "
        "несовместимы (здесь v5.0.0, там v4.0.0). Заработает, когда «Beta» обновится до v5.0.1")


def _update(tmp_path, monkeypatch, *, typed: str | None, warn: str = WARN) -> tuple[sig.Stage, subprocess.CompletedProcess]:
    """Настоящая cmd_update до остановки сервиса (обвязка test_update_signature, установка
    без ключей подписи); bot_tool — функцией из окружения: пишет свои аргументы и печатает `warn`."""
    stage = sig.Stage(tmp_path, keys=False)
    (tmp_path / "tmpdir").mkdir(exist_ok=True)
    monkeypatch.setattr(sig, "FUNCS", (*sig.FUNCS, "reserve_after_note", "reserve_after_gate"))
    args = tmp_path / "tool-args"
    env = {"BASH_FUNC_bot_tool%%": f'() {{ echo "$*" >> "{args}"; [ -n "{warn}" ] && echo "{warn}"; return 0; }}'}
    r = stage.run(env=env, typed=typed)
    stage.tool_args = args.read_text(encoding="utf-8").splitlines() if args.exists() else []
    return stage, r


def test_the_update_warns_and_goes_on_without_a_terminal(tmp_path, monkeypatch):
    """Обновление из чата (служба хоста, терминала нет): строка в вывод — и дальше."""
    stage, r = _update(tmp_path, monkeypatch, typed=None)
    stage.went_on(r)
    assert f"WARN {WARN}" in r.stderr and "Продолжить обновление?" not in r.stderr, r.stderr
    # версия — из архива; линия — COMPAT_FLOOR архива (в архиве теста маяка нет — пусто)
    assert stage.tool_args == [f"tools.rsvafter {sig.VERSION} "], stage.tool_args


@pytest.mark.parametrize("typed", ["y", "Y"])
def test_the_update_asks_a_human_and_goes_on_with_a_yes(tmp_path, monkeypatch, typed):
    stage, r = _update(tmp_path, monkeypatch, typed=typed)
    stage.went_on(r)
    assert r.stderr.index(f"WARN {WARN}") < r.stderr.index("Продолжить обновление? [y/N]: "), r.stderr


@pytest.mark.parametrize("typed", ["n", "", "да"], ids=["no", "enter", "another-word"])
def test_the_update_stops_untouched_without_a_yes(tmp_path, monkeypatch, typed):
    stage, r = _update(tmp_path, monkeypatch, typed=typed)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "LOG обновление отменено: код не подменён, сервис не трогали" in r.stdout
    assert stage.stopped() == [] and not (stage.inst / ".prev-code").exists(), "сервис или код тронуты после отказа"
    assert not list((tmp_path / "tmpdir").iterdir()), "распакованный архив остался"


def test_the_update_without_a_warning_asks_nothing(tmp_path, monkeypatch):
    stage, r = _update(tmp_path, monkeypatch, typed="n", warn="")
    stage.went_on(r)
    assert "Продолжить обновление?" not in r.stderr and "WARN Пара" not in r.stderr


def test_the_warning_tool_that_fails_is_not_a_hindrance():
    """Инструмента нет (прежний код) или упал — пусто и код 0, под set -e."""
    for tool in ('echo "Traceback" >&2; return 1', "return 127"):
        prog = "\n".join(["set -euo pipefail", f"bot_tool() {{ {tool}; }}", "warn() { echo \"WARN $*\"; }",
                          _func(UPDATE, "update_stdin_tty"), _func(UPDATE, "reserve_after_note"),
                          _func(UPDATE, "reserve_after_gate"), 'reserve_after_gate "5.0.0" "5.0.0"', "echo continued"])
        r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
        assert r.returncode == 0 and r.stdout == "continued\n" and r.stderr == "", r.stdout + r.stderr


def test_the_update_warns_after_the_busy_guard_and_before_the_service_is_stopped():
    body = _func(UPDATE, "cmd_update")
    assert body.index('reserve_busy_guard "обновление"') < body.index("reserve_after_gate") \
        < body.index("Удалить пользовательские данные") < body.index('systemctl stop "$SERVICE"')
    assert re.search(r'reserve_after_gate "\$newver" "\$\(compat_floor "\$src"\)"', body), \
        "версия и линия цели — не из архива тем же способом, что остальное обновление"

