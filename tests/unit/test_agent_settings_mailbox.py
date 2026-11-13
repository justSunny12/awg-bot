"""Аварии на e-mail без подключённого ящика: правило у модуля настроек агента и слова отказа у бота.

- включить аварии на e-mail без ящика нельзя: `failed{why: no_mailbox}`, файл не тронут; выключить —
  можно; с ящиком — пишется; сборка без порта ящика (не назвала) — правила нет;
- прочие тумблеры и прочие ключи от ящика не зависят;
- слова отказа — те же, что у вопроса раздела «🔔 Уведомления» при проверке заранее;
- бот: отказ записи `no_mailbox` — свой вид отказа, а не «значение не прошло таблицу».

Цена ошибки: аварии, включённые без ящика, — человек думает, что подстрахован, а письму некуда
уйти; отказ, принятый за «не прошло таблицу», — экран молча ничего не делает вместо вопроса.
"""
from __future__ import annotations

import pytest

from awgbot.agent.settings import model as m
from awgbot.agent.settings.ops import MAIL_FALLBACK, Settings
from awgbot.bot import texts
from awgbot.bot.sections import conf
from awgbot.bot.texts import refusals
from awgbot.proto.errors import ApiError

pytestmark = pytest.mark.unit


class Files:
    def __init__(self) -> None:
        self.held: dict[str, object] = {}

    def read(self, key: str) -> tuple[bool, object]:
        return (key in self.held, self.held.get(key))

    def write(self, key: str, value: object) -> None:
        self.held[key] = value


def _settings(mailbox):
    files = Files()
    return Settings(conf=files, mailbox=mailbox), files


def test_the_alarms_are_not_switched_on_without_a_mailbox():
    s, files = _settings(lambda: False)
    with pytest.raises(ApiError) as e:
        s.set(MAIL_FALLBACK, "true")
    assert (e.value.name, e.value.data) == ("failed", {"why": m.NO_MAILBOX})
    assert files.held == {}


def test_switching_off_needs_no_mailbox():
    s, files = _settings(lambda: False)
    assert s.set(MAIL_FALLBACK, "false") == m.Value(MAIL_FALLBACK, "bool", "false")
    assert files.held == {MAIL_FALLBACK: False}


@pytest.mark.parametrize("mailbox", [lambda: True, None])
def test_with_a_mailbox_or_without_the_port_the_alarms_are_written(mailbox):
    s, files = _settings(mailbox)
    s.set(MAIL_FALLBACK, "true")
    assert files.held == {MAIL_FALLBACK: True}


def test_other_switches_do_not_ask_for_the_mailbox():
    asked: list[bool] = []

    def mailbox() -> bool:
        asked.append(True)
        return False
    s, files = _settings(mailbox)
    s.set("quiet_hours.quiet_hours_enabled", "true")
    s.set("email.resume_enabled", "true")
    assert files.held == {"quiet_hours.quiet_hours_enabled": True, "email.resume_enabled": True} and asked == []


def test_a_value_out_of_the_table_is_refused_before_the_mailbox_is_asked():
    s, _ = _settings(lambda: pytest.fail("ящик спросили раньше таблицы"))
    with pytest.raises(ApiError) as e:
        s.set(MAIL_FALLBACK, "yes")
    assert e.value.name == "invalid"


def test_the_words_are_those_of_the_question_of_the_section():
    said = refusals.said("failed", {"why": m.NO_MAILBOX}, "settings.set")
    assert said is not None and said.text == texts.email_not_configured("notify") and not said.markup


async def test_the_bot_tells_this_refusal_apart(monkeypatch):
    class Agent:
        class settings:
            @staticmethod
            def set(key, value):
                raise ApiError("failed", {"why": m.NO_MAILBOX})

    class Legacy:
        agent = Agent()
    with pytest.raises(conf.NoMailbox):
        await conf.write(Legacy(), MAIL_FALLBACK, True)


def test_outside_an_event_there_is_no_client_and_a_given_client_is_itself():
    from awgbot.bot.agent import AgentClient
    from tests.fakeagent import FakeAgent
    assert conf.client_of(object()) is None
    client = AgentClient.connect(FakeAgent("client"))
    assert conf.client_of(client) is client
