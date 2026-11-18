"""Настройки процесса (`kernel/conf.py`): действует принятое значение; файлы — как их написал человек.

Что принять, решает модуль `settings`; ядро держит принятое (`Table.accept`) и отдаёт файлы как лежат
(`Table.files`, `Table.broken`) — так `settings` называет администратору незнакомый ключ и сломанный
файл. Цена ошибки: значение, не прошедшее правила, начинает действовать; правка руками с опечаткой
сбрасывает рабочую настройку на умолчание посреди работы; сломанный руками файл роняет старт или
переписывается молча; запись владельца теряет комментарии человека.
"""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from . import _make


@dataclass(frozen=True)
class _Limits:
    kind: str


@dataclass(frozen=True)
class Decl:
    key: str
    default: object
    limits: _Limits = _Limits("int")
    file: str = "agent/health.yaml"
    hot: bool = True
    secret: bool = False


STEP = Decl("app.health.step", 60)
HOUR = Decl("app.health.hour", 4, hot=False)
NAME = Decl("app.health.label", "", _Limits("str"))


@pytest.fixture
def root(tmp_path):
    (tmp_path / "agent").mkdir()
    (tmp_path / "agent" / "health.yaml").write_text("# шаг замера\nhealth:\n  step: 30  # секунд\n  stepp: 1\n",
                                                    encoding="utf-8")
    (tmp_path / "agent" / "unknown-4.2.yaml").write_text("old:\n  key: 1\n", encoding="utf-8")
    return tmp_path


def conf(root):
    return _make.conf(root, (STEP, HOUR, NAME))


def test_before_the_first_acceptance_the_declared_default_is_in_force(root):
    c = conf(root)
    assert c.get(STEP) == 60, "значение из файла действует, хотя его ещё никто не принял"


def test_files_are_given_as_they_lie_with_unknown_keys_and_without_files_out_of_layout(root):
    files = conf(root).files()
    assert dict(files) == {"agent/health.yaml": {"app.health.step": 30, "app.health.stepp": 1}}, \
        "незнакомый ключ спрятан или прочитан файл вне раскладки"


def test_an_accepted_value_is_in_force_and_a_key_left_out_keeps_the_previous_one(root):
    c = conf(root)
    c.accept({"app.health.step": 30})
    assert c.get(STEP) == 30
    c.accept({})                                   # правка руками не прошла правила — ключа нет в принятом
    assert c.get(STEP) == 30, "непринятая правка сбросила прежнее принятое значение"
    c.accept({"app.health.step": 45})
    assert c.get(STEP) == 45


def test_a_cold_setting_keeps_its_start_value_until_restart(root):
    c = conf(root)
    c.accept({"app.health.hour": 5})
    c.accept({"app.health.hour": 7})
    assert c.get(HOUR) == 5, "значение без `hot` сменилось без перезапуска"


def test_a_broken_file_is_named_and_not_read_and_nothing_is_raised(root):
    (root / "agent" / "health.yaml").write_text("health: [step: 30\n", encoding="utf-8")
    c = conf(root)
    assert "agent/health.yaml" not in c.files()
    assert "agent/health.yaml" in c.broken() and c.broken()["agent/health.yaml"], "сломанный файл не назван"


def test_the_owners_write_keeps_comments_and_is_in_force_at_once(root):
    c = conf(root)
    c.accept({"app.health.step": 30})
    c.put(STEP, 90)
    assert c.get(STEP) == 90
    text = (root / "agent" / "health.yaml").read_text(encoding="utf-8")
    assert "# шаг замера" in text and "# секунд" in text and "90" in text, "запись потеряла комментарии человека"
    assert c.files()["agent/health.yaml"]["app.health.step"] == 90


def test_a_write_into_a_file_broken_by_hand_is_refused_and_leaves_the_file(root):
    broken = "health: [step: 30\n"
    (root / "agent" / "health.yaml").write_text(broken, encoding="utf-8")
    c = conf(root)
    with pytest.raises(OSError):
        c.put(STEP, 90)
    assert (root / "agent" / "health.yaml").read_text(encoding="utf-8") == broken, "файл человека переписан"
    assert c.get(STEP) == 60
