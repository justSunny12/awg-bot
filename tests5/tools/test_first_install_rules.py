"""Первая установка сервера с настоящими правилами доступа: собранная роль сервера, диспетчер провода агента, актор
терминала `cli:root` классом `cli`, администратора нет. Путь установки — токен бота, затем первый код администратора;
файервол до администратора закрыт, и отказ называет, как его назначить.

Цена ошибки: токен бота или первый код закрыты терминалу до администратора — установку не довести, администратора не
назначить никогда; файервол открыт терминалу до администратора или чату — правило шире роли.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve
from awgbot.agent.channels.telegram.model import Adapter
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.idem import DbIdem
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.inproc import InProc
from tests5.roles._make import Rig, assemble
from tools import adapter, admin, agentcli, firewall

pytestmark = pytest.mark.unit

SOCK = "/nonexistent/awg-agent/agent.sock"
TOKEN = "123456789:" + "DUMMY" * 7
BOT = Adapter(on=True, number=123456789, handle="awg_test_bot", name="Test")
FW_READS = ("filter", "resolved", "rivals", "table")


class Tty:
    def __init__(self, *secrets: str) -> None:
        self.secrets = list(secrets)

    def secret(self, prompt: str) -> str:
        return self.secrets.pop(0)

    def line(self, prompt: str) -> str:
        raise EOFError


@pytest.fixture
def rig(tmp_path, monkeypatch) -> Rig:
    built = assemble(tmp_path, monkeypatch, role="server")
    # смену токена исполняет бот на новом токене — его в сборке нет; правило операции — настоящее
    put: list[str] = []

    def adapter_put(token: str) -> Adapter:
        put.append(token)
        return BOT
    monkeypatch.setattr(built.assembled.of("channels.telegram").api, "adapter_put", adapter_put)
    built.calls["put"] = {"tokens": put}
    return built


def _link(rig: Rig, cls: str) -> InProc:
    found = serve.dispatcher(rig.assembled, idem=DbIdem(rig.kernel),
                             log=ActionLog(rig.kernel, target_of=rig.assembled.guard.target_of))
    client = InProc(found, client=cls, part=cls, via=serve.PART)
    client.hello()
    return client


def _cli(rig: Rig) -> agentcli.Keyed:
    return agentcli.Keyed(_link(rig, "cli"), SOCK, sleep=lambda _s: None)


def _refused(fn, *args, **kw) -> RemoteError:
    with pytest.raises(RemoteError) as caught:
        fn(*args, **kw)
    return caught.value


def test_before_the_admin_the_token_and_the_first_code_pass_from_the_terminal(rig, capsys):
    assert rig.assembled.of("identity").api.admin() is None
    rc = adapter.main(["put"], caller=_cli(rig), tty=Tty(TOKEN))
    assert rc == agentcli.RC_OK and rig.calls["put"]["tokens"] == [TOKEN]
    capsys.readouterr()
    rc = admin.main(["code"], caller=_cli(rig))
    out = capsys.readouterr().out
    assert rc == agentcli.RC_OK and len(out.splitlines()) == 2, "первый код не напечатан"


def test_before_the_admin_the_firewall_is_closed_to_the_terminal_and_the_refusal_names_the_code(rig, capsys):
    cli = _link(rig, "cli")
    for op in (*FW_READS, "disable"):
        e = _refused(cli.call, f"firewall.{op}", {}, actor=agentcli.ACTOR)
        assert (e.name, e.data.get("why")) == ("denied", "role"), op
    rc = firewall.main(["status"], caller=_cli(rig), role=lambda: "server")
    err = capsys.readouterr().err
    assert rc == agentcli.RC_REFUSED and "awg-bot admin code" in err


def test_before_the_admin_the_chat_reaches_neither_the_token_nor_the_firewall(rig):
    bot = _link(rig, "bot")
    actor = "telegram:5"
    assert _refused(bot.call, "channels.telegram.adapter_put", {"token": TOKEN}, actor=actor).name == "unknown_op"
    assert _refused(bot.call, "identity.admin_code", {"mode": "first"}, actor=actor).name == "unknown_op"
    for op in FW_READS:
        e = _refused(bot.call, f"firewall.{op}", {}, actor=actor)
        assert (e.name, e.data.get("why")) == ("denied", "role"), op
    assert rig.calls["put"]["tokens"] == []


def test_once_the_admin_exists_the_terminal_passes_the_firewall_by_role(rig):
    rig.assembled.of("identity").api.admin_ensure()
    cli = _link(rig, "cli")
    for op in FW_READS:
        try:
            cli.call(f"firewall.{op}", {}, actor=agentcli.ACTOR)
        except RemoteError as e:                 # служба хоста в сборке не отвечает — это уже не правило доступа
            assert e.name != "denied", (op, e.data)
