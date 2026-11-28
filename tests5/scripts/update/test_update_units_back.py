"""awg-bot.sh: юниты приложения возвращаются с прежним кодом и без снимка данных;
отметка работающего установщика после конца второй половины; `rollback
--forget` — только из терминала и по слову.

Юниты приложения (бот и служба хоста) новая версия переписывает при любом
обновлении, а снимок данных бывает только при переходе через версию
совместимости. Поэтому вторая половина каждого обновления кладёт копию юнитов
в каталог прежнего кода (`.prev-units`): она едет с ним (`.prev-code` →
`.hold-code` → `code/` снимка), откат кода без снимка (сторож, откат набора)
возвращает её — юнит, которого у прежней версии не было, снимается с
автозагрузки и убирается, — со снимком юниты возвращает он, второй раз — нет.

Цена ошибки: после отката сторожем хост в смешанном виде — юнит бота от новой
версии (с зависимостью на службу хоста), юнит службы хоста включён над кодом,
который о нём не знает; копия юнитов, переехавшая в каталог установки, —
мусор в коде следующего обновления; pid отработавшего установщика в
`update-running` до фиксации — при повторной выдаче pid бот видит идущую
установку; `--forget` без человека — путь назад снят сценарием от root.
Обвязка — tests/unit/test_update_prev_data.py (_Cross: install_unit
переписывает юнит бота и ставит юнит службы хоста).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from tests5.scripts.update.test_update_prev_data import OLD, OLD_UNIT, _Cross

pytestmark = pytest.mark.unit

NEW_UNIT = b"DUMMY new unit\n"
CORE_UNIT = b"DUMMY core unit\n"


def _line(tmp_path: Path) -> _Cross:
    """Обновление внутри линии совместимости: снимка данных нет, сторож взведён."""
    return _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")


def test_every_update_keeps_the_units_next_to_the_old_code(tmp_path):
    host = _line(tmp_path)
    host.post_update()
    saved = host.inst / ".prev-code" / ".prev-units"
    assert {p.name: p.read_text(encoding="utf-8") for p in saved.iterdir()} == {"awg-bot.service": OLD_UNIT}, \
        "копия юнитов — не те, что были до install_unit"
    assert saved.stat().st_mode & 0o777 == 0o700
    assert host.unit.read_bytes() == NEW_UNIT and host.core_unit.read_bytes() == CORE_UNIT
    assert not host.snap.exists()


def test_the_guard_without_a_snapshot_brings_the_units_back(tmp_path):
    host = _line(tmp_path)
    host.post_update()
    host.guard()                                         # отметки нет — откат на 5.0.0
    assert host.whose() == "old"
    assert host.unit.read_text(encoding="utf-8") == OLD_UNIT, "юнит бота остался от новой версии"
    assert not host.core_unit.exists(), "юнит службы хоста остался над кодом, который о нём не знает"
    log = host.log()
    assert "systemctl disable awg-core.service" in log
    assert log.index("systemctl disable awg-core.service") < log.index("systemctl daemon-reload") \
        < log.index("systemctl start awg-bot")
    assert not (host.inst / ".prev-units").exists(), "копия юнитов переехала в каталог установки"
    assert host.state()["code"] == host.before["code"]


def test_a_set_revert_without_a_snapshot_brings_the_units_back(tmp_path):
    host = _line(tmp_path)
    host.post_update(hold=True)
    host.mark(host.new)
    host.guard("--alive")                                # шаг набора на связи — прежнее в удержании
    assert (host.inst / ".hold-code" / ".prev-units" / "awg-bot.service").is_file(), "копия не уехала с кодом"
    host.calls.write_text("", encoding="utf-8")
    r = host.run("__update_revert")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.whose() == "old" and host.unit.read_text(encoding="utf-8") == OLD_UNIT and not host.core_unit.exists()
    assert "systemctl daemon-reload" in host.log() and not (host.inst / ".prev-units").exists()


def test_with_a_snapshot_the_units_come_back_once(tmp_path):
    """Переход через версию совместимости: юниты возвращает снимок, копия рядом с
    кодом второй раз их не трогает (и в каталог установки не переезжает)."""
    host = _Cross(tmp_path)
    host.post_update()
    host.live()
    host.guard()
    assert host.state() == host.before
    assert host.log().count("systemctl disable awg-core.service") == 1, host.log()
    assert not (host.inst / ".prev-units").exists()


def test_rollback_from_a_sealed_snapshot_leaves_no_copy_behind(tmp_path):
    host = _Cross(tmp_path).sealed()
    assert (host.snap / "code" / ".prev-units" / "awg-bot.service").is_file()
    r = host.run("rollback", typed="rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.state() == host.before and not (host.inst / ".prev-units").exists()
    assert host.log().count("systemctl disable awg-core.service") == 1, host.log()


def test_old_code_without_a_copy_leaves_the_units_as_they_are(tmp_path):
    """Прежний код отодвинул скрипт без этого правила — копии нет: юниты не
    трогаются, как прежде (откат возвращает код и окружение)."""
    host = _line(tmp_path)
    host.post_update()
    for p in (host.inst / ".prev-code" / ".prev-units").iterdir():
        p.unlink()
    (host.inst / ".prev-code" / ".prev-units").rmdir()
    host.guard()
    assert host.whose() == "old" and host.unit.read_bytes() == NEW_UNIT and host.core_unit.read_bytes() == CORE_UNIT
    assert "systemctl disable awg-core.service" not in host.log()


def test_units_that_did_not_change_need_no_reload(tmp_path):
    """Юниты новая версия не переписала — возвращать нечего: daemon-reload не нужен."""
    host = _line(tmp_path)
    with (tmp_path / "hook.sh").open("a", encoding="utf-8") as f:
        f.write('install_unit() { echo "install_unit" >> "$CALLS"; }\n')
    host.post_update()
    host.guard()
    assert host.whose() == "old" and host.unit.read_text(encoding="utf-8") == OLD_UNIT
    assert "systemctl daemon-reload" not in host.log()


# ── отметка работающего установщика ─────────────────────────────────────────

def _lock_taken_by_first_half(host: _Cross, pid: str = "$$") -> None:
    """Замок брала первая половина того же процесса (exec сохраняет pid)."""
    with (host.tmp / "hook.sh").open("a", encoding="utf-8") as f:
        f.write(f'if [[ "${{1:-}}" == "__post_update" ]]; then\n'
                f'    printf "%s\\n" "{pid}" > "$UPDATE_RUNNING"\nfi\n')


def test_a_guarded_second_half_clears_its_own_mark_when_it_is_done(tmp_path):
    host = _line(tmp_path)
    _lock_taken_by_first_half(host)
    r = host.post_update()
    assert (host.data / "update-guard").exists() and "Обновление завершено." in r.stdout
    assert not (host.rootdir / "update-running").exists(), "pid отработавшего установщика остался до фиксации"


def test_the_second_half_does_not_clear_a_mark_of_another_process(tmp_path):
    host = _line(tmp_path)
    _lock_taken_by_first_half(host, "4242")
    host.post_update()
    assert (host.rootdir / "update-running").read_text(encoding="utf-8") == "4242\n"


# ── rollback --forget ───────────────────────────────────────────────────────

@pytest.mark.parametrize("typed, words", [
    (None, "убрать снимок данных — только из терминала: подтвердить некому (stdin не терминал). Ничего не менялось"),
    ("yes", "слово не совпало — снимок не убран, ничего не менялось"),
    ("", "слово не совпало — снимок не убран, ничего не менялось"),
    ("rollback", "слово не совпало — снимок не убран, ничего не менялось"),
], ids=["no-terminal", "yes", "enter", "other-word"])
def test_forget_without_the_word_of_a_human_changes_nothing(tmp_path, typed, words):
    host = _Cross(tmp_path).sealed()
    was = host.state()
    r = host.run("rollback", "--forget", typed=typed)
    assert r.returncode == 1 and words in r.stderr, r.stdout + r.stderr
    assert (host.snap / "code").is_dir() and host.env_old.is_dir() and host.state() == was
    assert not (host.rootdir / "update-running").exists()


def test_forget_names_what_is_lost_before_the_word(tmp_path):
    host = _Cross(tmp_path).sealed()
    r = host.run("rollback", "--forget", typed="forget")
    assert r.returncode == 0, r.stdout + r.stderr
    warn = f"убираю снимок данных v{OLD} — вернуться на v{OLD} после этого будет нельзя"
    assert warn in r.stderr and r.stderr.index(warn) < r.stderr.index("Для подтверждения набери forget")
    assert not host.snap.exists() and not (host.rootdir / "update-running").exists()


def test_the_help_says_forget_needs_the_word():
    from tests5.kit.shell import flat
    from tests5.scripts.update.test_cli_script import _extract_func
    assert "только из терминала, набрав слово forget" in _extract_func(flat(), "usage")
