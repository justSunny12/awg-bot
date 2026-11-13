"""«✉️ E-mail» и «🛡 SSH-доступ» через диспетчер роли над настоящим агентом (как в сборке процесса).

- «🔍 Проверить» — действие модуля почты агента от `telegram:<номер>` администратора, раздел после
  него собран над агентом (одной пачкой экрана почты); «🗑 Отключить» — тоже действие агента;
- смена порта SSH из чата — действие `sshaccess.port_change` в журнале агента, раздел после неё —
  над агентом;
- действие фильтра (включение) — действие модуля фильтра агента от нажавшего, раздел после него —
  над агентом.

Цена ошибки: мост, который не видит клиента агента в данных события, молча рисует раздел прежним
слоем — байты те же, но экран держит прежний слой живым; действие мимо журнала — кто отключил ящик
или сменил порт, не найти.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import SetCB
from awgbot.bot.screens import firewall as fws
from awgbot.bot.screens import mail as mails
from awgbot.common import config
from awgbot.proto.types import Port
from tests.botagent import dispatcher_of
from tests.botkit import Chat
from tests.screens.shots_admin_common import _FwHost

pytestmark = pytest.mark.integration


def _journal(services) -> list[tuple[str, str]]:
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1] != "identity.label_put"]


@pytest.fixture()
def chat(services):
    services.ensure_admin_client()                # администратор установки — участник с ролью, как после старта
    return Chat(dispatcher_of("client", services), config.ADMIN_ID)


@pytest.fixture()
def spied(monkeypatch):
    built: list[str] = []
    real_mail, real_fw = mails.section, fws.view

    async def mail_spy(agent, *args):
        built.append("mail")
        return await real_mail(agent, *args)

    async def fw_spy(agent, bot_username=""):
        built.append("fw")
        return await real_fw(agent, bot_username)
    monkeypatch.setattr(mails, "section", mail_spy)
    monkeypatch.setattr(fws, "view", fw_spy)
    return built


async def test_check_and_forget_go_to_the_agent_and_the_section_is_built_over_it(services, chat, spied):
    from awgbot.agent.notify.mail.model import Checked
    services.email_save("box@example.org", "DUMMY", "imap.example.org", 993, "smtp.example.org", 587)
    services.agent.mail.check = lambda draft=None: Checked(ok=True, why="", detail="")
    await chat.press(SetCB(sec="email", act="do", key="check").pack())
    await chat.press(SetCB(sec="email", act="do", key="forget!").pack())
    actor = f"telegram:{config.ADMIN_ID}"
    assert _journal(services) == [(actor, "notify.mail.check"), (actor, "notify.mail.forget")]
    assert spied == ["mail", "mail"], "раздел после действия собрал прежний слой"
    assert services.email_account() is None


async def test_the_port_change_is_journaled_and_the_section_after_it_is_built_over_the_agent(services, chat, spied):
    host = _FwHost()
    agent = services.agent
    agent.firewall.state, agent.sshaccess.port, agent.sshaccess.owner = host.fw_state, host.ssh_port, host.ssh_owner
    agent.sshaccess.port_busy = lambda port: ""
    agent.sshaccess.port_change = lambda port: Port(host.port(port))
    await chat.press(SetCB(sec="fw", act="edit", key="port").pack())
    await chat.say("2200")
    assert _journal(services) == [(f"telegram:{config.ADMIN_ID}", "sshaccess.port_change")]
    assert host.st["ssh_port"] == 2200
    assert spied == ["fw", "fw", "fw"], "приглашение, приём и раздел после смены — над агентом"


async def test_a_filter_action_goes_to_the_agent_and_the_section_after_it_over_the_agent(services, chat, spied):
    host = _FwHost(allow=["203.0.113.5"], raw_allow=["203.0.113.5"])
    host.install(services)
    await chat.press(SetCB(sec="fw", act="do", key="on").pack())
    assert host.st["enabled"] is True                 # включил модуль фильтра агента (подмена тела)
    assert _journal(services) == [(f"telegram:{config.ADMIN_ID}", "firewall.enable")]
    assert spied == ["fw"]
