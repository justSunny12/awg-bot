"""Самопроверка обвязки тестов модуля настроек (`_make.py`): файлы части пишутся так, как их читает ядро.

Цена ошибки: тест «значение вне правил не действует» зелёный оттого, что обвязка положила значение
не под тот путь файла, и модуль его просто не увидел.
"""
from __future__ import annotations

from awgbot.agent.kernel.conf import Files
from awgbot.agent.notify.eventq import model as eventq_model
from awgbot.agent.settings import model as settings_model

from . import _make


def test_written_values_are_read_back_by_the_kernel_under_their_keys(tmp_path):
    _make.write(tmp_path, {settings_model.MONITOR_MINUTES: 5, eventq_model.QUIET_START: 21, _make.PEER: None,
                           _make.MODE: "slow"},
                extra={"agent/schedule.yaml": {"scheduler.monitor_minutez": 7}}, comment="DUMMY")
    files = Files(tmp_path)
    files.declare(_make.declared())
    got = files.files()
    assert got["agent/schedule.yaml"]["app.scheduler.monitor_minutes"] == 5
    assert got["agent/schedule.yaml"]["app.scheduler.monitor_minutez"] == 7, "незнакомый ключ лёг не туда"
    assert got["agent/notifications.yaml"]["quiet_hours.quiet_hours_start"] == 21
    assert got["agent/health.yaml"]["app.health.mode"] == "slow"
    assert got["agent/health.yaml"]["app.health.peer"] is None
    assert files.broken() == {}
    assert (tmp_path / "agent" / "schedule.yaml").read_text(encoding="utf-8").startswith("# DUMMY")


def test_the_toy_declarations_do_not_clash_with_the_declarations_of_the_area():
    keys = [d.key for d in _make.declared()]
    assert len(keys) == len(set(keys)), "игрушечный ключ совпал с объявлением области"


def test_the_owners_fake_runs_the_check_and_records_the_reaction():
    owners = _make.owners_fake(checks={"app.health.mode": lambda text: text.upper()}, stand_ref=[])
    assert owners.checked("app.health.mode", "slow") == "SLOW"
    assert owners.checked("app.health.step", "30") is None
    owners.changed("app.health.step")                          # стенда нет — только запись вызова
    assert owners.calls_of("changed") == [{"key": "app.health.step"}]
