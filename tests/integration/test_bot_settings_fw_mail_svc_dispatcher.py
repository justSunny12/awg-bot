"""«🛡 SSH-доступ», мастер почты и «🔁 Перезапуск AWG» через диспетчер роли над настоящим агентом (как в
сборке процесса).

- открытие «🛡 SSH-доступ» кнопкой собирает раздел над агентом (одной пачкой), а не прежним слоем;
- мастер почты: проверка ящика до записи, запись и проверка записанного — действия модуля почты от
  `telegram:<номер>` приславшего; неудачный вход ничего не пишет, а шапка раздела показывает его итог,
  пока отметка модуля не новее (следующая проверка кнопкой её сменяет);
- перезапуск AWG сервера — действие модуля здоровья от нажавшего; отказ службы хоста — первой строкой
  раздела её словами.

Цена ошибки: раздел, собранный прежним слоем при живом агенте, держит прежний слой живым; шапка, не
показавшая отказ входа нового ящика, говорит «🟢» о ящике, который только что не принял пароль;
перезапуск AWG мимо журнала — кто оборвал соединения пользователей, не найти.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import SetCB
from awgbot.bot.screens import firewall as fws
from awgbot.common import config
from tests.botagent import dispatcher_of
from tests.botkit import Chat
from tests.screens.shots_admin_common import _FwHost

pytestmark = pytest.mark.integration

ACTOR = f"telegram:{config.ADMIN_ID}"
FAIL = "IMAP: [AUTHENTICATIONFAILED] Invalid credentials"


def _journal(services) -> list[tuple[str, str]]:
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1] != "identity.label_put"]


@pytest.fixture()
def chat(services):
    services.ensure_admin_client()                # администратор установки — участник с ролью, как после старта
    return Chat(dispatcher_of("client", services), config.ADMIN_ID)


def _bodies(chat: Chat) -> list[str]:
    return [c.body or "" for c in chat.calls if c.head.startswith(("+ send", "= edit"))]


async def test_opening_the_section_builds_it_over_the_agent(services, chat, monkeypatch):
    built: list[str] = []
    real = fws.view

    async def spy(agent, bot_username=""):
        built.append(bot_username)
        return await real(agent, bot_username)
    monkeypatch.setattr(fws, "view", spy)
    _FwHost().install(services)
    await chat.press(SetCB(sec="fw").pack())
    assert built == ["test_bot"], "раздел собрал прежний слой или без имени бота для ссылок"


def _mail_world(services, monkeypatch, ok: bool):
    """Ящик уже подключён и проверен давно; вход нового ящика — удачный или отказ сервера."""
    from awgbot.infra import mail
    services.email_save("old@example.org", "DUMMY", "imap.example.org", 993, "smtp.example.org", 587)
    services.db.set_state(services._MAIL_CHECK_KEY, "ok|2026-01-01T00:00:00+00:00")

    def imap(acc):
        if not ok and acc.login == "box@example.org":
            raise mail.MailError(FAIL)
    monkeypatch.setattr(mail, "check_imap", imap)
    monkeypatch.setattr(mail, "check_smtp", lambda acc: None)


async def _wizard(chat: Chat) -> None:
    await chat.press(SetCB(sec="email", act="do", key="setup").pack())
    for text in ("box@example.org", "imap.example.org:993", "smtp.example.org:587", "DUMMY-password"):
        await chat.say(text)


async def test_a_failed_draft_writes_nothing_and_the_header_shows_it_until_a_newer_check(services, chat,
                                                                                       monkeypatch):
    _mail_world(services, monkeypatch, ok=False)
    await _wizard(chat)
    assert services.email_account().login == "old@example.org", "неудачный вход записал новый ящик"
    assert _journal(services) == [(ACTOR, "notify.mail.check")]
    last = _bodies(chat)[-1]
    assert last.startswith("⚠️ Ящик не подключён — вход не прошёл") and "🔴" in last and FAIL in last, last
    # проверка записанного ящика кнопкой — новее итога мастера: шапка снова по отметке модуля
    await chat.press(SetCB(sec="email", act="do", key="check").pack())
    last = _bodies(chat)[-1]
    assert "🔴" not in last and "🟢" in last, last


async def test_a_good_draft_is_written_and_checked_again(services, chat, monkeypatch):
    _mail_world(services, monkeypatch, ok=True)
    await _wizard(chat)
    assert services.email_account().login == "box@example.org"
    assert _journal(services) == [(ACTOR, "notify.mail.check"), (ACTOR, "notify.mail.put"),
                                  (ACTOR, "notify.mail.check")]
    assert _bodies(chat)[-1].startswith("✅ Ящик <code>box@example.org</code> подключён\n"
                                        "IMAP и SMTP отвечают, вход выполнен")


@pytest.mark.parametrize("ok", [True, False])
async def test_the_awg_restart_is_the_health_module_action(services, chat, monkeypatch, ok):
    from awgbot.proto.errors import ApiError
    done: list[str] = []

    def restart():
        done.append("restart")
        if not ok:
            raise ApiError("unavailable", {"via": "core", "detail": "awg-quick: интерфейс не поднялся"})
    monkeypatch.setattr(services.agent.health, "restart_awg", restart)
    monkeypatch.setattr(services, "restart_service", lambda: pytest.fail("перезапуск прежним слоем"))
    await chat.press(SetCB(sec="svc", act="do", key="awg!").pack())
    assert done == ["restart"] and _journal(services) == [(ACTOR, "health.restart_awg")]
    first = _bodies(chat)[-1].split("\n", 1)[0]
    assert first == ("✅ AWG перезапущен" if ok else "⚠️ AWG не перезапущен: awg-quick: интерфейс не поднялся"), first
