"""awg-bot.sh: сторож обновления и откат набора на сервере, занятом резервом.

Новая версия не вышла на связь, а за окно сторожа сюда переехали пользователи
второго сервера (или свои уехали к нему): автоматический возврат снял бы
гостевой экземпляр и зону либо вернул базу, по которой уехавшие — здешние.
Человеку `awg-bot rollback` в этих случаях отказывает без `--force` и отдельной
фразы; сторож за него не решает — взводится заново на то же окно, пока резерв
не освободится, и тогда решает как обычно. Откат набора отказывает, ничего не
меняя.

Цена ошибки: сторож, откативший занятый сервер, — пользователи второго сервера
без связи без чьего-либо решения; сторож, переставший решать после того, как
резерв освободился, — хост навсегда на версии, которая молчит; перевзвод под
именем юнита, который сейчас исполняется, — отказ systemd-run и сторож без
таймера.

Скрипт настоящий (обвязка test_update_guard); сторож занятости — подставной
интерпретатор окружения новой версии: отвечает видом и словами из файла.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.unit.test_update_guard import _exe, _guard_state, _Host

pytestmark = pytest.mark.unit

GUEST_WHY = "здесь сейчас пользователи и бот «Сервер 2» — сначала их возврат к нему"
AWAY_WHY = "пользователи этого сервера сейчас у резерва «Сервер 2» — сначала их возврат"
WAIT_WHY = "ждём правки с резерва; откатить немедленно — AWG_RESERVE_IGNORE_WAIT=1 перед командой"


class _Busy(_Host):
    """Установка под сторожем + сторож занятости резерва, которым управляет тест."""

    def __init__(self, tmp: Path, **kw):
        super().__init__(tmp, **kw)
        self.answer = tmp / "rsvbusy.answer"
        self.asked = tmp / "rsvbusy.asked"
        # bot_tool зовёт ./venv/bin/python -m tools.rsvbusy откат --kind: вид и слова — из файла, код 3;
        # файла нет — свободен. Прочие модули — «нет инструмента» (код 1), как без подделки
        for env in (self.env_new, self.env_old):
            (env / "bin").mkdir(exist_ok=True)
            _exe(env / "bin" / "python",
                 '#!/bin/sh\n[ "$2" = tools.rsvbusy ] || exit 1\n'
                 f'echo "$*" >> "{self.asked}"\n'
                 f'[ -f "{self.answer}" ] || exit 0\ncat "{self.answer}"\nexit 3\n')
        # systemd-run: имя юнита из файла занято (служба сторожа с этим именем сейчас исполняется)
        self.taken = tmp / "unit.taken"
        _exe(self.bin / "systemd-run",
             '#!/bin/sh\necho "systemd-run $*" >> "$CALLS"\n[ "${RUN_RC:-0}" = 0 ] || exit "$RUN_RC"\n'
             f'if [ -f "{self.taken}" ]; then for a in "$@"; do '
             f'[ "$a" = "--unit=$(cat "{self.taken}")" ] && exit 1; done; fi\nexit 0\n')

    def busy(self, kind: str | None, why: str = "") -> None:
        if kind is None:
            self.answer.unlink(missing_ok=True)
        else:
            self.answer.write_text(f"{kind}\n{why}\n", encoding="utf-8")

    def runs(self) -> list[str]:
        return [c for c in self.log() if c.startswith("systemd-run")]

    def untouched(self) -> None:
        assert self.whose() == "new", "код подменён под занятым резервом"
        assert (self.inst / ".prev-code" / "whose").read_text(encoding="utf-8") == "old", "прежний код снят"
        assert self.venv() == self.env_new and self.env_old.is_dir()
        assert not (self.data / "update-rolled-back").exists(), "метка отката без отката"
        log = self.log()
        assert "systemctl stop awg-bot" not in log and "systemctl start awg-bot" not in log, log


@pytest.mark.parametrize("kind,why", [("guest", GUEST_WHY), ("away", AWAY_WHY)])
def test_a_server_busy_with_the_reserve_is_not_rolled_back_but_watched_again(tmp_path, kind, why):
    host = _Busy(tmp_path)
    host.post_update()
    host.busy(kind, why)
    host.taken.write_text("awg-bot-update-guard", encoding="utf-8")   # таймер сработал: его служба исполняет сторожа
    r = host.guard()
    host.untouched()
    assert host.asked.read_text(encoding="utf-8").splitlines() == ["-m tools.rsvbusy откат --kind"]
    st = _guard_state(host)
    assert (st["VERSION"], st["PREV"], st["DEFER"]) == (host.new, host.prev, "1"), st
    assert (host.data / "update-guard").stat().st_mode & 0o777 == 0o600
    runs = host.runs()
    assert len(runs) == 2 and "--unit=awg-bot-update-guard " in runs[0], runs
    assert "--unit=awg-bot-update-guard-again " in runs[1] and "--on-active=10min" in runs[1], runs
    assert runs[1].endswith("__update_guard")
    out = r.stdout + r.stderr
    assert f"v{host.new} не вышла на связь за 10 минут, но сервер занят резервом: {why}. Откат отложен" in out
    assert "сторож проверит снова через 10 минут" in out
    assert "прежняя версия вернётся сама, когда резерв освободится" in out, "снимка данных нет — rollback не предложить"
    assert "возвращаю" not in out


def test_the_next_rearm_goes_back_to_the_first_name(tmp_path):
    """Второй таймер сработал — исполняется служба второго имени: первое свободно."""
    host = _Busy(tmp_path)
    host.post_update()
    host.busy("guest", GUEST_WHY)
    host.taken.write_text("awg-bot-update-guard", encoding="utf-8")
    host.guard()
    host.taken.write_text("awg-bot-update-guard-again", encoding="utf-8")
    host.guard()
    runs = host.runs()
    assert len(runs) == 1 and "--unit=awg-bot-update-guard " in runs[0], runs
    assert _guard_state(host)["DEFER"] == "2"
    host.untouched()


def test_every_fifth_deferral_in_a_row_is_a_warning(tmp_path):
    host = _Busy(tmp_path)
    host.post_update()
    host.busy("guest", GUEST_WHY)
    outs = [host.guard() for _ in range(5)]
    assert _guard_state(host)["DEFER"] == "5"
    for r in outs[:4]:
        assert "Откат отложен" in r.stdout and "Откат отложен" not in r.stderr, "обычный перевзвод — строкой, не предупреждением"
    assert "Откат отложен (раз подряд: 5)" in outs[4].stderr, outs[4].stdout + outs[4].stderr


def test_when_the_reserve_is_free_again_the_silent_version_is_rolled_back(tmp_path):
    host = _Busy(tmp_path)
    host.post_update()
    host.busy("guest", GUEST_WHY)
    host.guard()
    host.busy(None)
    r = host.guard()
    assert host.whose() == "old" and host.venv() == host.env_old, "резерв свободен, версия молчит — откат"
    rolled = json.loads((host.data / "update-rolled-back").read_text(encoding="utf-8"))
    assert (rolled["version"], rolled["prev"]) == (host.new, host.prev)
    assert not (host.data / "update-guard").exists()
    assert f"возвращаю v{host.prev}" in r.stdout + r.stderr


def test_when_the_version_came_alive_meanwhile_the_update_is_committed(tmp_path):
    host = _Busy(tmp_path)
    host.post_update()
    host.busy("guest", GUEST_WHY)
    host.guard()
    host.mark(host.new)
    host.guard()                                          # занятость фиксации не мешает: отметка решает раньше
    assert host.whose() == "new" and not (host.inst / ".prev-code").exists()
    assert not (host.data / "update-guard").exists()
    stops = [c for c in host.log() if c.startswith("systemctl stop") and ".timer" in c]
    assert stops == ["systemctl stop awg-bot-update-guard.timer", "systemctl stop awg-bot-update-guard-again.timer"], \
        "фиксация снимает таймер под обоими именами"


def test_waiting_for_the_reserve_journal_does_not_hold_the_rollback(tmp_path):
    """Ожидание правок журнала — про обновление вперёд: возврату оно не мешает."""
    host = _Busy(tmp_path)
    host.post_update()
    host.busy("wait", WAIT_WHY)
    host.guard()
    assert host.whose() == "old"


def test_a_guard_tool_that_does_not_answer_does_not_hold_the_rollback(tmp_path):
    """Версия, на которой не исполняется и сторож занятости, гостя не обслуживает."""
    host = _Busy(tmp_path)
    host.post_update()
    (host.env_new / "bin" / "python").unlink()
    host.guard()
    assert host.whose() == "old"


def test_service_start_sees_either_timer_as_the_guard(tmp_path):
    host = _Busy(tmp_path)
    host.post_update()
    host.guard("--start", timer_rc=0)
    asked = [c for c in host.log() if c.startswith("systemctl is-active") and ".timer" in c]
    assert asked and host.runs() == [], "живой таймер — ни взвода, ни решения"
    # первого таймера нет — спрошен второй (подделка отвечает одним кодом на оба)
    host.guard("--start", timer_rc=3)
    asked = [c for c in host.log() if c.startswith("systemctl is-active") and ".timer" in c]
    assert any("awg-bot-update-guard-again.timer" in c for c in asked), asked


def test_service_start_that_cannot_arm_a_timer_leaves_a_busy_server_alone(tmp_path):
    """Таймер взвести нечем — решают на старте службы: занятый резервом сервер
    стартует на новой версии, состояние сторожа остаётся до следующего старта."""
    host = _Busy(tmp_path)
    host.post_update()
    host.busy("guest", GUEST_WHY)
    r = host.guard("--start", run_rc=1)
    host.untouched()
    assert _guard_state(host)["DEFER"] == "1"
    assert "сторож проверит снова при следующем старте службы" in r.stderr
    host.busy(None)
    host.guard("--start", run_rc=1)
    assert host.whose() == "old", "резерв свободен — решение на старте, как прежде"


def test_a_lost_rearm_is_said_loudly_and_left_to_the_next_start(tmp_path):
    host = _Busy(tmp_path)
    host.post_update()
    host.busy("away", AWAY_WHY)
    r = host.guard(run_rc=1)
    host.untouched()
    assert (host.data / "update-guard").exists()
    assert "таймер сторожа не взведён заново (systemd-run) — проверит следующий старт службы" in r.stderr


def test_with_a_data_snapshot_the_line_names_the_manual_way(tmp_path):
    host = _Busy(tmp_path)
    host.post_update()
    snap = host.inst / ".prev-data"
    snap.mkdir()
    (snap / "meta").write_text(f"PREV={host.prev}\n", encoding="utf-8")
    host.busy("guest", GUEST_WHY)
    r = host.guard()
    assert "вернуть прежнюю версию, не дожидаясь, — awg-bot rollback --force" in r.stdout + r.stderr


# ── откат набора ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind,why", [("guest", GUEST_WHY), ("away", AWAY_WHY)])
def test_the_fleet_revert_refuses_on_a_busy_server_and_changes_nothing(tmp_path, kind, why):
    host = _Busy(tmp_path)
    host.post_update()
    host.busy(kind, why)
    host.calls.write_text("", encoding="utf-8")
    assert host.run("__update_revert", "--check").returncode == 0, "есть на что — ответ проверки прежний"
    r = host.run("__update_revert")
    assert r.returncode == 3, r.stdout + r.stderr
    host.untouched()
    assert (host.data / "update-guard").exists(), "сторож снят отказавшим откатом набора"
    assert not [c for c in host.log() if c.startswith("systemctl stop")], host.log()
    assert f"откат набора не выполнен — сервер занят резервом: {why}. Ничего не менялось" in r.stderr
    assert not (host.data / "update-running").exists(), "отметка установщика осталась после отказа"


def test_the_fleet_revert_goes_on_a_free_server(tmp_path):
    host = _Busy(tmp_path)
    host.post_update()
    host.calls.write_text("", encoding="utf-8")
    r = host.run("__update_revert")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.whose() == "old"
    stops = [c for c in host.log() if c.startswith("systemctl stop") and ".timer" in c]
    assert "systemctl stop awg-bot-update-guard-again.timer" in stops, stops
