"""Копия 4.2.x и след перенесённого раздела настроек: app.yaml копии выпуска 4.2.x может
нести копию раздела `reserve`, оставленную переносом 4.2.0 (с меткой переноса и
комментарием над ней). Шаг схемы копии 4.x (`legacy42.migrate_copy` — им идут и
терминал, `tools.restore_merge --migrate`, и осмотр из чата) снимает её тем же правилом,
что вторая половина обновления в живом app.yaml (`common.movedconf`); остальное в файле —
байт в байт; файл без раздела, раздел без метки и копия, чей шаг отказал, не трогаются.

Цена ошибки: после восстановления копии 4.2.x раздел возвращается в живой app.yaml, а
шаг обновления, который его убирал, уже не придёт — мёртвые настройки, которые
администратор правит, а бот не читает; правило, снявшее раздел без метки или
переписавшее остальной файл, — потеря настроек копии.
"""
from __future__ import annotations

import functools
from pathlib import Path

import pytest

from awgbot.agent.backups import legacy42
from awgbot.common import movedconf
from awgbot.infra.db.schema.ddl import statements
from tests.integration import _copy42 as c42
from tests.unit.test_settings_move_section import APP_420, APP_AFTER

pytestmark = pytest.mark.integration

# раздел так, как его оставил перенос 4.2.0: комментарий над ним, сам раздел с меткой
BLOCK = APP_420[APP_420.index(movedconf.COMMENTS[0]):APP_420.index("routing:")]
UNMARKED = "".join(ln for ln in BLOCK.splitlines(keepends=True) if not ln.lstrip().startswith(movedconf.MARK))


def _copy(tmp_path: Path, app: str | None) -> Path:
    copy = c42.unpack("users", tmp_path / "copy")
    if app is not None:
        (copy / legacy42.APP).write_text(app, encoding="utf-8")
    return copy


def _step(copy: Path) -> legacy42.CopyFacts:
    return legacy42.migrate_copy(str(copy), admin_id=c42.env_admin("users"), schema=statements())


@functools.cache
def _own_app() -> str:
    return c42.member("users", "state/conf/app.yaml").decode("utf-8")


def test_the_step_drops_the_moved_section_and_leaves_the_rest_byte_for_byte(tmp_path):
    copy = _copy(tmp_path, APP_420)
    assert _step(copy).ok
    assert (copy / legacy42.APP).read_bytes() == APP_AFTER.encode("utf-8")


def _merged(tmp_path: Path, app: str) -> bytes:
    """app.yaml копии после шага и слияния настроек с текущими (текущие — те же
    настройки самой копии): то, что встанет живым."""
    copy = _copy(tmp_path, app)
    assert _step(copy).ok
    conf = tmp_path / "conf"
    conf.mkdir()
    (conf / "app.yaml").write_text(_own_app(), encoding="utf-8")
    from awgbot.agent.backups.merge import files
    files.merge_app_yaml(str(copy), str(conf), True)
    return (copy / legacy42.APP).read_bytes()


def test_after_the_merge_the_settings_of_the_copy_are_those_of_a_copy_without_the_section(tmp_path):
    """app.yaml самой копии с разделом в конце: после слияния — байт в байт то же, что у
    копии без раздела (разбор для записи переписывает отступы списков одинаково — его
    делает и слияние)."""
    with_section = _merged(tmp_path / "a", _own_app() + BLOCK)
    without = _merged(tmp_path / "b", _own_app())
    assert with_section == without and b"\nreserve:" not in with_section


def test_a_copy_without_the_section_keeps_its_file(tmp_path):
    copy = _copy(tmp_path, None)
    raw = (copy / legacy42.APP).read_bytes()
    assert _step(copy).ok and (copy / legacy42.APP).read_bytes() == raw


def test_a_section_without_the_mark_is_left_as_it_is(tmp_path):
    copy = _copy(tmp_path, _own_app() + UNMARKED)
    assert "reserve:" in UNMARKED and f"{movedconf.MARK}:" not in UNMARKED
    assert _step(copy).ok
    assert (copy / legacy42.APP).read_text(encoding="utf-8") == _own_app() + UNMARKED


def test_a_refused_step_leaves_the_settings_as_they_were(tmp_path):
    import sqlite3
    from awgbot.agent.kernel.steps import s001
    copy = _copy(tmp_path, APP_420)
    con = sqlite3.connect(str(c42.base_of(copy)))
    con.execute(f"INSERT INTO {s001.FORMER} (key, value) VALUES ('zz_nobody_knows', 'DUMMY')")
    con.commit()
    con.close()
    assert not _step(copy).ok
    assert (copy / legacy42.APP).read_text(encoding="utf-8") == APP_420


def test_the_terminal_step_drops_it_and_a_second_pass_changes_nothing(tmp_path):
    from tools import restore_merge
    copy = _copy(tmp_path, APP_420)
    assert restore_merge.main(["--migrate", str(copy)]) == 0
    assert (copy / legacy42.APP).read_text(encoding="utf-8") == APP_AFTER
    assert restore_merge.main(["--migrate", str(copy)]) == 0          # база уже на шагах — повтор ничего не меняет
    assert (copy / legacy42.APP).read_text(encoding="utf-8") == APP_AFTER


def test_a_settings_file_the_writer_does_not_parse_is_left_and_the_step_passes(tmp_path):
    """Повтор ключа после ручной правки: разбор для записи отказывает — файл как был, шаг
    базы не срывается (отказ скажет слияние, которое разбирает файл само)."""
    broken = APP_420.replace("routing:\n", "routing:\n  x: 2\n")
    copy = _copy(tmp_path, broken)
    assert _step(copy).ok
    assert (copy / legacy42.APP).read_text(encoding="utf-8") == broken


# ── правило само по себе ─────────────────────────────────────────────────────

def test_the_rule_without_the_mark_condition_drops_any_section(tmp_path):
    """Вторая половина обновления снимает раздел и без метки — как снимала прежде."""
    app = tmp_path / "app.yaml"
    app.write_text(APP_AFTER + UNMARKED, encoding="utf-8")
    assert movedconf.drop_reserve_copy(app, marked_only=True) is False
    assert movedconf.drop_reserve_copy(app) is True and app.read_text(encoding="utf-8") == APP_AFTER
    assert movedconf.drop_reserve_copy(app) is False


@pytest.mark.parametrize("text", ["", "- a\n- b\n", "role: [\n"])
def test_a_file_without_a_section_for_the_settings_is_not_touched(tmp_path, text):
    app = tmp_path / "app.yaml"
    app.write_text(text, encoding="utf-8")
    assert movedconf.drop_reserve_copy(app) is False and app.read_text(encoding="utf-8") == text
    assert movedconf.drop_reserve_copy(tmp_path / "missing.yaml") is False
