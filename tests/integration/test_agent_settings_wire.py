"""Модуль настроек агента в сборках и на проводе, и бот поверх него.

- модуль собран у сервера, у гостевого экземпляра и у шлюза; запись открыта классу бота (перечень
  действий бота), терминалу — нет; читает и пишет только администратор: пользователь и посторонний
  получают `denied`; запись из чата идёт в журнал действий от аккаунта нажавшего;
- отказы проходят провод своими кодами: число вне пределов — `invalid{why: range, lo, hi}`, файл не
  разбирается на запись — `failed{why: unwritable}` со словами хранилища, значение не записано;
- правка файла руками видна чтению, как только её подхватит наблюдатель каталога настроек;
- бот: запись тумблера, цикла и числа идёт через модуль настроек агента; отказ таблицы агента при
  вводе числа — прежний переспрос с пределами, отказ файла — прежними словами («Не сохранено: …» у
  ввода, общая всплывашка у кнопки).

Цена ошибки: запись настройки мимо агента — в обход таблицы допустимого и журнала действий; отказ
агента, показанный не прежними словами, — человек не поймёт, что ввести.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from awgbot.agent import serve
from awgbot.agent.identity.model import BindingRef
from awgbot.agent.settings import _ranges
from awgbot.agent.settings import model as m
from awgbot.bot import texts, ui
from awgbot.bot.agent import AgentClient, ApiError, scope
from awgbot.bot.handlers import settingscore as core
from awgbot.bot.sections import conf
from awgbot.common import config, settings
from awgbot.proto.transport.inproc import InProc
from awgbot.runtime import conf_watcher
from tests.conftest import FakeCallback, FakeMessage, FakeState, restore_settings

pytestmark = pytest.mark.integration

TG = 4242
KEY = "app.monitoring.alert_streak"


def _admin(services) -> AgentClient:
    services.agent.identity.admin_put([BindingRef(provider="telegram", subject=str(TG), label="A", handle="")])
    return AgentClient.connect(serve.inproc(services.agent))


def _journal(agent):
    with agent.kernel.tx() as cur:
        return [tuple(r) for r in cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY id")]


# ── сборки и права ──────────────────────────────────────────────────────────

def test_the_module_is_in_the_server_guest_and_gateway_builds(services, tmp_path, monkeypatch):
    from awgbot.domain.gateway import GatewayServices
    from awgbot.infra.db import Database
    from awgbot.runtime import linkclient
    assert "settings" in [name for name, _api, _impl in serve.modules(services.agent)]
    assert "settings.set" in serve.BOT_ACTS and "settings.set" not in serve.ACTS
    monkeypatch.setattr(linkclient, "enabled", lambda: False)
    d = Database(str(tmp_path / "gw.db"))
    d.init_schema()
    try:
        gw = GatewayServices(d).agent
        assert "settings" in [name for name, _api, _impl in serve.modules(gw)]
        assert gw.settings.get([KEY])[0].key == KEY
    finally:
        d.close()


async def test_the_admin_reads_and_writes_from_the_chat_and_the_write_is_journaled(services):
    agent = _admin(services)
    with scope(f"telegram:{TG}", "1:2:x"):
        before = (await agent.settings.get([KEY]))[0]
        got = await agent.settings.set(KEY, "7")
        after = (await agent.settings.get([KEY]))[0]
    assert got == after == m.Value(KEY, "int", "7") and before.key == KEY
    assert settings.get_int(KEY, 0) == 7
    assert (f"telegram:{TG}", "settings.set", "ok") in _journal(services.agent)


@pytest.mark.parametrize("who", ["user", "stranger"])
async def test_a_non_admin_neither_reads_nor_writes(services, who):
    agent = _admin(services)
    uid = 5150
    if who == "user":
        code = services.create_client("Ксюша", 3, "year").invite_code
        services.activate_client(code, uid)
    with scope(f"telegram:{uid}", "1:2:x"):
        for call in (lambda: agent.settings.get([KEY]), lambda: agent.settings.set(KEY, "7")):
            with pytest.raises(ApiError) as e:
                await call()
            assert (e.value.name, e.value.data.get("why")) == ("denied", "role")


def test_the_terminal_class_cannot_write(services):
    services.agent.identity.admin_put([BindingRef(provider="cli", subject="root", label="", handle="")])
    cli = InProc(serve.dispatcher(services.agent), client="cli", part="cli", via=serve.PART)
    cli.hello()
    with pytest.raises(ApiError) as e:
        cli.call("settings.set", {"key": KEY, "value": "7"}, actor="cli:root", idem="k1")
    assert e.value.name == "unknown_op"
    assert cli.call("settings.get", {"keys": [KEY]}, actor="cli:root")[0][0]["key"] == KEY


# ── отказы по проводу ───────────────────────────────────────────────────────

async def test_refusals_travel_with_their_codes(services, monkeypatch):
    agent = _admin(services)
    with scope(f"telegram:{TG}", "1:2:x"):
        with pytest.raises(ApiError) as e:
            await agent.settings.set(KEY, "101")
    assert (e.value.name, e.value.data["why"], e.value.data["lo"], e.value.data["hi"]) == ("invalid", m.RANGE, 1, 100)

    def broken(key, value):
        raise settings.SettingsWriteError("DUMMY: файл не разбирается")
    monkeypatch.setattr(settings, "set_value", broken)
    with scope(f"telegram:{TG}", "1:3:x"):
        with pytest.raises(ApiError) as e:
            await agent.settings.set(KEY, "9")
    assert (e.value.name, e.value.data["why"], e.value.data["detail"]) == \
        ("failed", m.UNWRITABLE, "DUMMY: файл не разбирается")
    assert settings.get_int(KEY, 0) != 9


# ── правка руками ───────────────────────────────────────────────────────────

def test_a_hand_edit_is_seen_by_the_read_once_the_watcher_picks_it_up(services, tmp_path):
    src = Path(config.CONF_DIR) if Path(config.CONF_DIR, "app.yaml").exists() else Path(__file__).parents[2] / "conf"
    d = tmp_path / "conf"
    d.mkdir()
    (d / "app.yaml").write_text((src / "app.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    settings.init(d)
    try:
        module = services.agent.settings
        data = yaml.safe_load((d / "app.yaml").read_text(encoding="utf-8"))
        data.setdefault("monitoring", {})["alert_streak"] = 17
        (d / "app.yaml").write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
        assert module.get([KEY])[0].text != "17", "кэш перечитался сам, без наблюдателя"
        handler = conf_watcher._Handler()
        handler.on_modified(type("E", (), {"is_directory": False, "src_path": str(d / "app.yaml")})())
        assert handler._timer is not None
        handler._timer.cancel()
        handler._fire()                                   # то, что сделал бы таймер наблюдателя
        assert module.get([KEY])[0] == m.Value(KEY, "int", "17")
    finally:
        restore_settings()


# ── бот поверх модуля ───────────────────────────────────────────────────────

class _Hooks:
    def __init__(self):
        self.rendered = []

    async def render(self, cb, services, sec):
        self.rendered.append(sec)

    async def screen(self, services, sec):
        return f"screen {sec}", None

    def email_offer_kb(self, sec):
        raise AssertionError("не тот тумблер")


def _press(bot):
    nav = FakeMessage(chat_id=config.ADMIN_ID, user_id=config.ADMIN_ID, bot=bot)
    return FakeCallback(message=nav, user_id=config.ADMIN_ID, bot=bot)


async def test_the_bot_toggle_and_cycle_write_through_the_agent_module(services, fake_bot, monkeypatch):
    written = []
    real = type(services.agent.settings).set

    def spy(self, key, value):
        written.append((key, value))
        return real(self, key, value)
    monkeypatch.setattr(type(services.agent.settings), "set", spy)
    before = settings.get_bool("quiet_hours.quiet_hours_enabled", True)
    await core.toggle_bool(_press(fake_bot), services, _Hooks(), "quiet_hours.quiet_hours_enabled", "notify")
    assert settings.get_bool("quiet_hours.quiet_hours_enabled", True) is (not before)
    from awgbot.bot import roles, sections
    cb = _press(fake_bot)
    await sections.handle(cb, ("email", "cycle", "email.poll_interval_sec", ""), services, FakeState(), roles.MAIN)
    assert written == [("quiet_hours.quiet_hours_enabled", conf.encode(not before)),
                       ("email.poll_interval_sec", str(settings.get_int("email.poll_interval_sec", 0)))]


async def test_a_number_the_agent_refuses_is_asked_again_with_the_prior_words(services, fake_bot, monkeypatch):
    monkeypatch.setitem(_ranges.RULES, KEY, _ranges.Rule("int", 1, 3))      # агент строже ввода бота
    old = settings.get(KEY)
    st = FakeState()
    await st.update_data(key=KEY, sec="mon")
    msg = FakeMessage(text="5", chat_id=config.ADMIN_ID, user_id=config.ADMIN_ID, bot=fake_bot)
    await core.receive_value(msg, st, services, _Hooks(), "root")
    assert settings.get(KEY) == old
    sent = [s[1] for s in msg.sent if s[0] == "answer"]
    assert sent and sent[-1] == texts.settings_bad_value(KEY), sent


async def test_an_unwritable_file_keeps_the_prior_words(services, fake_bot, monkeypatch):
    def broken(key, value):
        raise settings.SettingsWriteError("DUMMY: файл не разбирается")
    monkeypatch.setattr(settings, "set_value", broken)
    cb = _press(fake_bot)
    hooks = _Hooks()
    await core.toggle_bool(cb, services, hooks, "quiet_hours.quiet_hours_enabled", "notify")
    assert cb.answers == [(ui.toast(settings.SettingsWriteError("DUMMY")), True)] and hooks.rendered == []
    st = FakeState()
    await st.update_data(key=KEY, sec="mon")
    msg = FakeMessage(text="5", chat_id=config.ADMIN_ID, user_id=config.ADMIN_ID, bot=fake_bot)
    await core.receive_value(msg, st, services, hooks, "root")
    note = ui.fail("Не сохранено", "DUMMY: файл не разбирается")
    assert any(s[0] == "answer" and note in (s[1] or "") for s in msg.sent), msg.sent


def test_the_bot_view_of_a_value_is_what_the_file_gave():
    for raw in (True, False, 0, 7, 0.5, "", "vpn.example.org", None, ["203.0.113.7"], {"a": 1}):
        from awgbot.agent.settings.ops import value_of
        assert conf.decode(value_of("a.b", True, raw)) == raw
    assert conf.decode(m.Value("a.b", "absent", "")) is conf.ABSENT
    snap = conf.Conf({"a.on": "off", "a.n": "x", "a.t": True})
    assert (snap.get_bool("a.on", True), snap.get_bool("a.t"), snap.get_bool("a.none", True)) == (False, True, True)
    assert (snap.get_int("a.n", 5), snap.get_int("a.none", 3), snap.get("a.none", "d")) == (5, 3, "d")
