"""Окно сторожа обновления в текстах и сроках Python: то же значение, что у
awg-bot.sh (`updates.guard_minutes`, 2…60, иначе 10).

Уведомление об отмене обновления сервером, причина отката набора, причина отказа
агента и предел ожидания агентом снятия сторожа берут окно из настройки, а не
литерал «10 минут».

Цена ошибки: окно поменяли, а чат по-прежнему пишет «не вышел на связь за 10
минут» — неправда в самом важном сообщении после отката; агент, который ждёт
снятия сторожа 11 минут при окне в 30, отвечает серверу «готово» раньше, чем
прежняя версия ушла в удержание, — фиксация набора опережает удержание.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from awgbot.common import settings
from awgbot.domain.notices import fleet as notes
from awgbot.domain.selfupdate import marks
from awgbot.runtime.linkclient import upd as lc_upd

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def window(monkeypatch):
    """Задать updates.guard_minutes (None — ключа нет) в кэше настроек."""
    def put(value):
        conf = dict(settings._cache.get("updates", {}))
        conf.pop("guard_minutes", None)
        if value is not None:
            conf["guard_minutes"] = value
        monkeypatch.setitem(settings._cache, "updates", conf)
    return put


@pytest.mark.parametrize("value, want", [
    (None, 10), (10, 10), (2, 2), (60, 60), ("25", 25), (" 7 ", 7),
    (1, 10), (61, 10), (True, 10), ("abc", 10), ("5.5", 10), (5.5, 10), ("", 10), (-3, 10),
])
def test_the_window_follows_the_rule_of_the_script(window, value, want):
    window(value)
    assert marks.guard_minutes() == want


def test_the_shipped_template_says_ten():
    import yaml
    conf = yaml.safe_load((ROOT / "conf" / "updates.yaml").read_text(encoding="utf-8"))
    assert conf["guard_minutes"] == marks.GUARD_MINUTES_DEFAULT == 10 and conf["guard_boot_minutes"] == 5


def test_the_server_notice_and_the_reasons_name_the_set_window(window):
    window(3)
    assert notes.server_rolled_back("v5.0.1", "5.0.0") == (
        "⚠️ Обновление до v5.0.1 отменено: обновлённый сервер AWG не вышел на связь за 3 минуты — вернул v5.0.0. "
        "Журнал: <code>journalctl -u awg-bot -o short-iso</code>")
    assert notes.server_silent() == "обновлённый сервер AWG не вышел на связь за 3 минуты"
    assert notes.agent_silent() == "обновлённый агент не вышел на связь за 3 минуты"
    window(21)
    assert notes.server_silent().endswith("за 21 минуту")
    window(None)
    assert notes.server_silent() == "обновлённый сервер AWG не вышел на связь за 10 минут"


def test_a_window_named_by_the_caller_wins():
    assert notes.agent_silent(45).endswith("за 45 минут")


def test_the_fleet_line_without_a_reason_names_the_set_window(window):
    """Строка живого сообщения набора: причины в ходе нет — окно из настройки."""
    from awgbot.bot.texts import fleet as tfleet
    window(30)
    line = tfleet._server_line({"state": "rolled_back", "failed_on": "main", "prev": "5.0.0", "steps": []}, "5.0.0", {})
    assert line.endswith("за 30 минут"), line


def test_the_agent_waits_for_the_guard_its_window_and_a_minute(window):
    window(None)
    assert lc_upd.settle_max_s() == 11 * 60, "по умолчанию — как прежде"
    window(30)
    assert lc_upd.settle_max_s() == 31 * 60


def test_no_text_names_the_guard_window_by_a_literal():
    for rel in ("awgbot/domain/notices/fleet.py", "awgbot/bot/texts/fleet.py", "awgbot/domain/gateway/upd.py",
                "awgbot/domain/fleet/server.py", "install/lib/update.sh"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        # строка, разорванная между частями f-строки («…за "\n f"10 минут»), — тоже литерал
        assert not re.search(r"на связь за[\s\"f]*\d+\s*минут", text), f"{rel}: срок сторожа литералом"
    assert not re.search(r"SETTLE_MAX_S\s*=\s*\d", (ROOT / "awgbot/runtime/linkclient/upd.py").read_text(encoding="utf-8"))
