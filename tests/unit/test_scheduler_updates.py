"""Уведомление «доступна следующая версия»: буква v и снятие «В меню» у
прошлого финишера."""
from __future__ import annotations

import types


from awgbot.bot import texts
from awgbot.runtime import scheduler as sched


def test_versions_carry_v_prefix():
    from awgbot.render import updates as words
    assert "· сейчас v2.4.2.8" in words.available("v2.4.2.9", "", "2.4.2.8")
    assert "⬆️ <b>Доступна v2.4.2.9</b>" in words.available("v2.4.2.9", "", "2.4.2.8")
    # тег уже с буквой — не удваиваем
    assert "vv" not in words.available("v2.4.2.9", "", "v2.4.2.8")


async def test_notify_update_available_dismisses_previous_finisher(monkeypatch, tmp_path):
    from awgbot.common import config
    from awgbot.proto import events as ev
    from tests import eventkit
    calls = []
    services = types.SimpleNamespace(agent=types.SimpleNamespace(events=eventkit.queue_at(tmp_path / "ev.db")))

    async def dismiss(bot, services_, keep=None):
        calls.append(("dismiss", len(eventkit.queued(services))))

    monkeypatch.setattr("awgbot.bot.handlers.common.dismiss_update_reports", dismiss)
    monkeypatch.setattr(config, "INSTALLED_VERSION", "2.4.2.8")
    nxt = types.SimpleNamespace(tag="v2.4.2.9", body="- x")
    await sched.notify_update_available(object(), services, nxt)
    assert calls == [("dismiss", 0)], "окна прошлых обновлений не сняты до выпуска"
    [event] = eventkit.queued(services, ev.evt_softwareUpdate_available)
    assert event.fields["version"] == "2.4.2.9" and event.fields["installed"] == "2.4.2.8", event.fields


def test_updates_sections_show_current_version_with_v():
    """Голое «2.4.2.12» Telegram рисует ссылкой на IP — версия с буквой v."""
    from awgbot.bot.texts import fleet as ft
    plan = {"release": "2.4.2.12", "server": "2.4.2.12", "gateways": [], "run": {}}
    assert ft.fleet_section(plan).splitlines()[0] == "⬆️ <b>Обновления</b> · v2.4.2.12 🟢 актуальна"
    assert "vv" not in ft.fleet_section({**plan, "release": "v2.4.2.12", "server": "v2.4.2.12"})


def test_admin_panel_title_carries_hostname(monkeypatch):
    monkeypatch.setattr(texts.admin, "_HOSTNAME", "vps-1")   # имя хоста кэшируется на процесс
    out = texts.admin_panel({"ok": True})
    assert out.startswith("🛠 <b>vps-1</b> 🟢"), out
