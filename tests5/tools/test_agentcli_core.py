"""Отказ службы хоста, который передал агент (`unavailable{via: core}`), у инструментов терминала — ответ агента, а не
«агента нет»; и `firewall off` у зависшего агента.

Свойства: такой отказ связь `Keyed` не повторяет и в `Absent` не превращает (те же причины транспорта — о связи
агента со службой хоста); слова отказа называют службу хоста и как её проверить, код 1; чтения `firewall status`
и `status` пишут «не узнать — служба хоста не отвечает» на месте факта, прочее состояние печатается, код 0;
осмотр копии в `restore` — отказ кодом 1. `firewall off`: сокета нет или агент останавливается — совет запустить
его, сокет на месте, а соединения нет — перезапустить.

Цена ошибки: при остановленной или замороженной службе хоста человек слышит «агент не отвечает» (код 3) или
«исход неизвестен» о чтении и чинит исправного агента; `start` работающему зависшему агенту ничего не делает.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError, RemoteError
from tests5.tools.test_firewall_cli import SOCK, Fw, Gone, _caller
from tests5.tools.test_restore_cli import PHRASE, Bk, Tty
from tests5.tools.test_restore_cli import _caller as _restore_caller
from tests5.tools.test_restore_cli import copy  # noqa: F401 — фикстура
from tests5.tools.test_status_cli import _cli, server  # noqa: F401 — фикстура
from tools import agentcli
from tools import firewall as fw_cli
from tools import restore as restore_cli
from tools import status as status_cli

pytestmark = pytest.mark.unit

CHECK = f"systemctl status {agentcli.CORE_SERVICE}"


def _core_gone(why: str = "connect", op: str = "fw.host_state") -> ApiError:
    return ApiError("unavailable", {"via": "core", "op": op, "code": "unavailable", "why": why, "detail": ""})


class Script:
    """Связь, которая отвечает одним отказом и считает вызовы."""
    via = "agent"

    def __init__(self, error: RemoteError) -> None:
        self.error = error
        self.calls = 0

    def call(self, method, params=None, **_kw):
        self.calls += 1
        raise self.error


@pytest.mark.parametrize("why", ["connect", "unsent", "absent", "io"])
def test_a_refusal_of_the_host_service_is_the_answer_of_the_agent_without_a_retry(why):
    link = Script(RemoteError("unavailable", _core_gone(why).data, via="agent"))
    keyed = agentcli.Keyed(link, SOCK, sleep=lambda _s: None)  # type: ignore[arg-type]
    with pytest.raises(RemoteError) as got:
        keyed.call("firewall.table")
    assert not isinstance(got.value, agentcli.Absent) and agentcli.core_gone(got.value)
    assert link.calls == 1, "отказ службы хоста повторён, как обрыв связи с агентом"
    words = agentcli.refusal("firewall.table", got.value)
    assert CHECK in words and agentcli.SERVICE not in words


def test_a_live_refusal_of_the_host_service_is_not_its_silence():
    live = RemoteError("unavailable", {"via": "core", "op": "fw.host_state", "code": "failed", "why": "io"},
                       via="agent")
    assert not agentcli.core_gone(live)
    assert not agentcli.core_gone(RemoteError("unavailable", {"why": "connect"}, via="agent"))


def test_firewall_status_without_the_host_service_says_unknown_on_its_reads(capsys):
    fw = Fw()
    for op in ("resolved", "table", "rivals"):
        fw.fail[op] = _core_gone()
    rc = fw_cli.main(["status"], caller=_caller(fw), role=lambda: "server")
    out = capsys.readouterr()
    assert rc == agentcli.RC_OK and not out.err, out.err
    unknown = [ln for ln in out.out.splitlines() if ln.endswith(f"не узнать — {agentcli.CORE_SILENT}")]
    assert len(unknown) == 3, out.out
    assert agentcli.SERVICE not in out.out


def test_firewall_off_without_the_host_service_is_a_refusal_naming_it(capsys):
    fw = Fw()
    fw.fail["disable"] = _core_gone(op="fw.host_put")
    rc = fw_cli.main(["off"], caller=_caller(fw), role=lambda: "server")
    err = capsys.readouterr().err
    assert rc == agentcli.RC_REFUSED and CHECK in err, err
    assert fw.ops().count("disable") == 1


def test_status_without_the_host_service_says_unknown_on_its_read(server, capsys, monkeypatch):  # noqa: F811
    server.assembled.of("identity").api.admin_ensure()

    def silent():
        raise _core_gone(op="unit.adapter_state")
    monkeypatch.setattr(server.assembled.of("channels.telegram").api, "adapter", silent)
    rc = status_cli.main([], caller=_cli(server), role=lambda: "server")
    out = capsys.readouterr()
    assert rc == agentcli.RC_OK and not out.err
    assert out.out.splitlines() == [f"бот: не узнать — {agentcli.CORE_SILENT}"]


def test_restore_without_the_host_service_is_a_refusal_and_nothing_starts(capsys, copy):  # noqa: F811
    bk = Bk(inspect=_core_gone(op="backups.inspect"))
    rc = restore_cli.main([str(copy)], caller=_restore_caller(bk), tty=Tty([PHRASE], [restore_cli.WORD]))
    err = capsys.readouterr().err
    assert rc == agentcli.RC_REFUSED and CHECK in err, err
    assert bk.calls == ["inspect"]


def test_off_on_a_hung_agent_says_restart_and_on_a_missing_one_start(capsys, tmp_path):
    sock = tmp_path / "agent.sock"
    sock.touch()                                     # сокет на месте, соединения нет — процесс жив, но завис
    rc = fw_cli.main(["off"], caller=agentcli.Keyed(Gone(), str(sock)), role=lambda: "server")  # type: ignore[arg-type]
    hung = capsys.readouterr().err
    assert rc == agentcli.RC_ABSENT and f"systemctl restart {agentcli.SERVICE}" in hung, hung
    rc = fw_cli.main(["off"], caller=agentcli.Keyed(Gone(), SOCK), role=lambda: "server")  # type: ignore[arg-type]
    missing = capsys.readouterr().err
    assert rc == agentcli.RC_ABSENT and f"systemctl start {agentcli.SERVICE}" in missing, missing
    assert "restart" not in missing
