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


def test_the_owners_write_of_a_cold_setting_absent_at_start_is_in_force_at_once(root):
    """Ключ без `hot`, которого при старте в файле не было: правку руками держит умолчание старта, а своя запись
    действует сразу — её делает тот, кто значение тут же и читает."""
    c = conf(root)
    c.accept({"app.health.step": 30}, absent=("app.health.hour",))
    c.accept({"app.health.hour": 7})
    assert c.get(HOUR) == 4, "правка руками ключа без `hot`, которого при старте не было, вступила в силу"
    c.put(HOUR, 9)
    assert c.get(HOUR) == 9, "своя запись ключа без `hot`, которого при старте не было, ждёт перезапуска"
    c.accept({"app.health.hour": 11})
    assert c.get(HOUR) == 9, "правка руками после своей записи сменила значение без перезапуска"


def test_the_owners_write_of_a_cold_setting_present_at_start_takes_effect_at_once(root):
    c = conf(root)
    c.accept({"app.health.hour": 5}, absent=("app.health.hour",))
    assert c.get(HOUR) == 5, "значение файла при старте уступило умолчанию"
    c.accept({"app.health.hour": 7})
    assert c.get(HOUR) == 5, "правка руками ключа без `hot` вступила в силу до перезапуска"
    c.put(HOUR, 9)
    assert c.get(HOUR) == 9, "своя запись ключа без `hot`, лежавшего в файле при старте, ждёт перезапуска (П-202)"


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


# ── что настройкам называет вход процесса и модуль settings ──────────────────

def test_the_zone_is_asked_of_the_settings_module_at_every_read(root):
    c = conf(root)
    assert c.tz() == ""
    zone = ["Europe/Moscow"]
    c.zone_by(lambda: zone[0])
    assert c.tz() == "Europe/Moscow"
    zone[0] = "UTC+5"
    assert c.tz() == "UTC+5", "пояс запомнен, а не спрошен"


def test_listeners_of_the_owners_write_hear_its_key_and_a_failing_one_does_not_undo_it(root):
    c = conf(root)
    heard: list[str] = []

    def bad(key: str) -> None:
        raise RuntimeError("DUMMY")

    c.on_put(bad)
    c.on_put(heard.append)
    c.put(STEP, 90)
    assert heard == ["app.health.step"] and c.get(STEP) == 90, "отказ слушателя отменил запись или следующего"
    c.accept({"app.health.step": 15})
    assert heard == ["app.health.step"], "принятие значений названо слушателям своей записи"


def test_quiet_hours_lie_in_the_agents_notifications_file():
    """Тихие часы объявляет агент: файл — каталога агента, раздел — тот же, что был в файле показа."""
    from awgbot.agent.kernel.conf import place
    from awgbot.agent.notify.eventq.model import QUIET_END, QUIET_ON, QUIET_START
    from awgbot.common import conflayout

    for decl in (QUIET_ON, QUIET_START, QUIET_END):
        assert place(decl) == ("agent/notifications.yaml", decl.key), f"{decl.key}: не там, где его объявили"
        assert conflayout.locate(decl.key)[0] == decl.file


def test_drop_takes_the_key_out_of_its_file_keeps_the_rest_and_the_default_is_in_force(root):
    c = conf(root)
    heard: list[str] = []
    c.on_put(heard.append)
    c.put(NAME, "x")
    assert c.drop(NAME) is True and c.get(NAME) == "", "после снятия действует не умолчание"
    lying = c.files()["agent/health.yaml"]
    assert "app.health.label" not in lying and lying["app.health.step"] == 30, "снят не тот ключ"
    text = (root / "agent" / "health.yaml").read_text(encoding="utf-8")
    assert "# шаг замера" in text and "# секунд" in text, "снятие потеряло комментарии человека"
    assert heard == ["app.health.label", "app.health.label"], "снятие не названо слушателям своей записи"
    assert c.drop(NAME) is False and c.drop(HOUR) is False, "снят ключ, которого в файле нет"
    assert heard == ["app.health.label", "app.health.label"]


def test_drop_from_a_file_broken_by_hand_is_refused_and_leaves_the_file(root):
    broken = "health: [step: 30\n"
    (root / "agent" / "health.yaml").write_text(broken, encoding="utf-8")
    with pytest.raises(OSError):
        conf(root).drop(STEP)
    assert (root / "agent" / "health.yaml").read_text(encoding="utf-8") == broken


def test_the_write_reaches_the_disk_before_and_after_the_swap(root, monkeypatch):
    """Подмена файла настроек — как у файла секретов: fsync нового файла до подмены, fsync каталога после;
    иначе потеря питания на шлюзе оставляет пустой файл на месте настроек."""
    import os
    import stat

    from awgbot.agent.kernel import conf as conf_mod
    path = root / "agent" / "health.yaml"
    order: list[str] = []
    real_fsync, real_replace = os.fsync, os.replace

    def fsync(fd: int) -> None:
        order.append("dir" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file")
        real_fsync(fd)

    def replace(src, dst) -> None:
        order.append("replace")
        real_replace(src, dst)

    monkeypatch.setattr(conf_mod.os, "fsync", fsync)
    monkeypatch.setattr(conf_mod.os, "replace", replace)
    conf(root).put(STEP, 90)
    assert order == ["file", "replace", "dir"], "файл не на диске до подмены или каталог — после"
    assert path.read_text(encoding="utf-8").count("90") == 1
