"""Ввод длиннее предела договора агента — переспрос словами шага, а не «внутренняя ошибка».

- пределы бот берёт из самих типов договора (`bot/inputs.ceiling`): число не повторяется в боте вторым
  местом; имена устройства и профиля, запись и число записей списка входа, сервер и пароль почты,
  значение настройки — равны пределам договора;
- мастер почты: сервер длиннее предела (одной строкой с портом и без) — прежний переспрос «сервер и
  порт» на том же шаге; пароль длиннее предела — переспрос на шаге пароля, ящик не проверяется и не
  пишется;
- список входа: записей больше, чем договор берёт за раз, — переспрос «пришли частями» до агента;
  ровно предел — дальше, к агенту;
- адрес сервера в ссылках длиннее значения настройки — прежний переспрос «нужен IP или доменное имя».

Цена ошибки: длинный ввод уходит в кодек клиента агента, тот отказывает `invalid` без слов, и человек
видит «внутренняя ошибка» вместо того, что исправить.
"""
from __future__ import annotations

import pytest

from awgbot.agent.devices import model as devices_model
from awgbot.agent.firewall import model as fw_model
from awgbot.agent.notify.mail import model as mail_model
from awgbot.agent.settings import model as settings_model
from awgbot.agent.users import model as users_model
from awgbot.bot import inputs, texts
from awgbot.bot.handlers import mailwizard
from awgbot.bot.handlers import settings as sh
from awgbot.bot.handlers.settingscore import values as core
from awgbot.bot.screens import firewall as fws
from awgbot.common import config
from tests.conftest import FakeMessage, FakeState

pytestmark = pytest.mark.e2e
ADMIN = config.ADMIN_ID


def _msg(bot, text):
    return FakeMessage(text=text, chat_id=ADMIN, user_id=ADMIN, bot=bot)


def _said(m) -> list[str]:
    return [str(s[1]) for s in m.sent if s[0] == "answer"]


def test_the_ceilings_are_the_contract_limits():
    assert inputs.DEVICE_NAME_MAX == inputs.ceiling(devices_model.Name) == 64
    assert inputs.PROFILE_NAME_MAX == inputs.ceiling(users_model.Name) == 64
    assert (fws.ENTRY_MAX, fws.ENTRIES_MAX) == (inputs.ceiling(fw_model.Entry), inputs.ceiling(fw_model.Entries))
    assert (mailwizard.HOST_MAX, mailwizard.PASSWORD_MAX) == (inputs.ceiling(mail_model.Host),
                                                             inputs.ceiling(mail_model.Password))
    assert inputs.ceiling(settings_model.Text) == 512


async def _to_imap(services, fake_bot, st):
    await st.set_state("EmailSetup:address")
    await sh.email_address(_msg(fake_bot, "box@corp.example"), st, services)


@pytest.mark.parametrize("tail", [":993", ""], ids=["with-port", "bare"])
async def test_a_mail_server_longer_than_the_contract_is_asked_again_on_the_same_step(services, fake_bot, tail):
    st = FakeState()
    await _to_imap(services, fake_bot, st)
    host = "i" * (mailwizard.HOST_MAX - len(".example")) + "x.example"
    assert len(host) == mailwizard.HOST_MAX + 1
    m = _msg(fake_bot, host + tail)
    await sh.email_imap_host(m, st, services)
    assert await st.get_state() == "EmailSetup:imap_host"
    assert "imap_host" not in await st.get_data()
    assert _said(m)[-1] == texts.EMAIL_BAD_HOST


async def test_a_mail_server_at_the_contract_limit_is_taken(services, fake_bot):
    st = FakeState()
    await _to_imap(services, fake_bot, st)
    host = "i" * (mailwizard.HOST_MAX - len(".example")) + ".example"
    await sh.email_imap_host(_msg(fake_bot, host + ":993"), st, services)
    assert (await st.get_data())["imap_host"] == host


async def test_a_password_longer_than_the_contract_is_asked_again_and_nothing_is_checked(services, fake_bot,
                                                                                       monkeypatch):
    checked: list = []
    monkeypatch.setattr(services, "email_check", lambda acc=None: (checked.append(acc), (True, "ок"))[1])
    st = FakeState()
    await st.set_state("EmailSetup:password")
    await st.update_data(email_address="box@corp.example", imap_host="imap.corp.example", imap_port=993,
                         smtp_host="smtp.corp.example", smtp_port=587)
    m = _msg(fake_bot, "p" * (mailwizard.PASSWORD_MAX + 1))
    await sh.email_password(m, st, services)
    assert await st.get_state() == "EmailSetup:password"
    assert checked == []
    assert _said(m)[-1] == f"⚠️ Пароль длиннее {mailwizard.PASSWORD_MAX} знаков. Пришли пароль ещё раз"


def test_more_entries_than_the_contract_takes_at_once_are_asked_in_parts():
    many = [f"192.0.2.{i}" for i in range(1, fws.ENTRIES_MAX + 2)]
    assert fws.input_problem(many) == fws.too_many(fws.ENTRIES_MAX)
    assert fws.input_problem(many[:fws.ENTRIES_MAX]) is None


def test_a_server_host_longer_than_a_setting_value_is_the_old_reask():
    raw = ".".join(["a" * 60] * 9)                       # годное по форме имя, длиннее значения настройки
    assert len(raw) > inputs.ceiling(settings_model.Text)
    assert core._validate_server_value("app.network.server_host", raw) == (False, "нужен IP или доменное имя")
    assert core._validate_server_value("app.network.server_host", ".".join(["a" * 60] * 4)) == (True, "")


async def test_the_unresolved_names_list_reads_the_firewall_module_of_the_agent(services, monkeypatch):
    """Вид «весь список» неразрешённых имён — чтением модуля фильтра у агента (тот же ответ, что у
    раздела), а не прежним экраном."""
    from dataclasses import replace
    from awgbot.bot.lists.kinds import server as kinds
    from awgbot.bot.screens import bridge
    from tests.botagent import Thin
    from tests.fakeagent_samples.firewall import SAMPLES
    services.ensure_admin_client()
    monkeypatch.setattr(services.agent.firewall, "state",
                        lambda: replace(SAMPLES["state"], unresolved=["DUMMY.example.org"]))
    monkeypatch.setattr(services, "firewall_screen", lambda: (_ for _ in ()).throw(AssertionError("прежний слой")))

    async def view():
        assert bridge.get("agent") is not None
        return await kinds.fwunres(services, 0, "", ADMIN)
    got = await Thin(services, ADMIN)(view)
    assert got.rows == ["<code>DUMMY.example.org</code>"] and got.count == "1"


async def test_the_list_view_outside_an_event_keeps_the_old_read(services, monkeypatch):
    from awgbot.bot.lists.kinds import server as kinds
    monkeypatch.setattr(services, "firewall_screen", lambda: {"unresolved": ["DUMMY.example.org"]})
    got = await kinds.fwunres(services, 0, "", ADMIN)
    assert got.rows == ["<code>DUMMY.example.org</code>"]
