"""Команды терминала поверх сокета агента (tools/call.py, admin.py, apikey.py) —
против живого сокета над агентом теста.

- `call`: операция по сокету от `cli:root`, ответ — JSON; операция, закрытая
  терминалу, — отказ с кодом 1 и именем операции; соединение, которое агент
  не принял (не root), — код 3;
- `admin code`: код печатается один раз, в журнале действий строка без кода,
  в журналах процесса кода нет; при назначенном администраторе без флага —
  отказ, `--add` выпускает код; повтор действия после обрыва под тем же
  ключом отдаёт прежний код, второго действия нет;
- `apikey`: выпуск владельцу профиля (ключ — один раз), список, отзыв;
  профиль без владельца — отказ без ключа.

Цена ошибки: код или ключ в журнале — доступ администратора у любого, кто
читает журнал; повтор после обрыва, исполненный дважды, гасит код, который
человек уже переписывает; команда, молча ничего не сделавшая, — человек
думает, что доступ восстановлен.
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
from typing import Any, AsyncIterator

import pytest

from awgbot.agent import serve
from awgbot.agent.identity.model import BindingRef
from awgbot.proto.errors import RemoteError
from awgbot.runtime import agentsock
from tests.protokit import sock_dir
from tools import admin, agentcli, apikey, call

pytestmark = pytest.mark.integration

ADMIN_TG = "100"


class _Clock:
    """Часы и сон `Patient` без настоящего ожидания: сон двигает часы."""

    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


@contextlib.asynccontextmanager
async def _live(services, monkeypatch, *, root: bool = True) -> AsyncIterator[str]:
    """Сокет агента теста; «root» — процесс теста (настоящий uid 0 здесь не нужен)."""
    me = os.geteuid()
    monkeypatch.setattr(serve, "classify", lambda cred: "cli" if root and cred.uid == me else None)
    with sock_dir() as d:
        path = os.path.join(d, "run", "agent.sock")
        assert await agentsock.ensure(services, path)
        try:
            yield path
        finally:
            await asyncio.wait_for(agentsock.shutdown(), 10)


async def _run(fn, *args, **kw) -> int:
    """Команда терминала — синхронная: в потоке, пока цикл обслуживает сокет."""
    return await asyncio.to_thread(fn, *args, **kw)


def _link(path: str, clock: _Clock | None = None) -> agentcli.Keyed:
    c = clock or _Clock()
    return agentcli.connect(path, sleep=c.sleep, clock=c.now)


def _journal(services) -> list[tuple[str, str, str, str]]:
    with services.agent.kernel.tx() as cur:
        return [tuple(r) for r in cur.execute("SELECT actor, op, target, outcome FROM action_log ORDER BY id")]


def _appoint(services) -> None:
    """Назначенный администратор: участник с ролью, привязкой Telegram и (её получает
    первый администратор) привязкой терминала; его профиль."""
    services.agent.identity.admin_put([BindingRef("telegram", ADMIN_TG, "A", "a")])
    services.agent.users.admin_ensure()


def _code_of(out: str) -> str:
    lines = [ln for ln in out.splitlines() if ln.strip()]
    assert len(lines) == 2, lines
    code = lines[0].rsplit(" ", 1)[-1]
    assert code.startswith("A") and len(code) > 8, lines
    return code


# ── call ────────────────────────────────────────────────────────────────────

async def test_call_runs_the_operation_as_the_terminal_and_prints_json(services, monkeypatch, capsys):
    async with _live(services, monkeypatch) as path:
        rc = await _run(call.main, ["access.whoami"], caller=_link(path))
    out = capsys.readouterr()
    assert rc == agentcli.RC_OK, out.err
    assert json.loads(out.out)["actor"] == agentcli.ACTOR


async def test_call_for_scripts_prints_one_line_and_refusals_as_json(services, monkeypatch, capsys):
    async with _live(services, monkeypatch) as path:
        ok = await _run(call.main, ["access.whoami", "--json"], caller=_link(path))
        bad = await _run(call.main, ["identity.get", "participant=1", "--json"], caller=_link(path))
    lines = capsys.readouterr().out.splitlines()
    assert ok == agentcli.RC_OK and bad == agentcli.RC_REFUSED
    assert len(lines) == 2 and json.loads(lines[0])["actor"] == agentcli.ACTOR
    assert json.loads(lines[1])["error"]["name"] == "denied"


async def test_an_operation_closed_to_the_terminal_is_refused_by_name(services, monkeypatch, capsys):
    async with _live(services, monkeypatch) as path:
        rc = await _run(call.main, ["identity.get", "participant=1"], caller=_link(path))
    out = capsys.readouterr()
    assert rc == agentcli.RC_REFUSED
    assert "identity.get" in out.err and out.out == ""


async def test_a_connection_the_agent_does_not_admit_is_absent(services, monkeypatch, capsys):
    async with _live(services, monkeypatch, root=False) as path:
        rc = await _run(call.main, ["access.whoami"], caller=_link(path))
    out = capsys.readouterr()
    assert rc == agentcli.RC_ABSENT and path in out.err and out.out == ""


# ── admin code ──────────────────────────────────────────────────────────────

async def test_the_first_admin_code_is_printed_once_and_logged_nowhere(services, monkeypatch, capsys, caplog):
    caplog.set_level("DEBUG")
    async with _live(services, monkeypatch) as path:
        rc = await _run(admin.main, ["code"], caller=_link(path))
    out = capsys.readouterr()
    assert rc == agentcli.RC_OK, out.err
    code = _code_of(out.out)
    assert out.out.count(code) == 1 and code not in out.err
    assert all(code not in r.getMessage() for r in caplog.records), "код администратора в журнале процесса"
    rows = [r for r in _journal(services) if r[1] == admin.OP]
    assert rows == [(agentcli.ACTOR, admin.OP, "", "ok")], rows
    assert all(code not in "".join(r) for r in _journal(services))


async def test_without_a_flag_an_appointed_admin_is_refused_and_add_issues_a_code(services, monkeypatch, capsys):
    _appoint(services)
    async with _live(services, monkeypatch) as path:
        refused = await _run(admin.main, ["code"], caller=_link(path))
        first = capsys.readouterr()
        monkeypatch.setattr(agentcli, "hostname", lambda: "srv-test")
        added = await _run(admin.main, ["code", "--add"], caller=_link(path), stdin=_Tty("srv-test\n"))
    out = capsys.readouterr()
    assert refused == agentcli.RC_REFUSED and first.out == "" and "--add" in first.err
    assert added == agentcli.RC_OK, out.err
    _code_of(out.out)
    assert "srv-test" in out.err, "приглашение не назвало имя сервера"
    outcomes = [r[3] for r in _journal(services) if r[1] == admin.OP]
    assert outcomes == ["failed", "ok"], outcomes


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


class _LostAnswer:
    """Вызывающая сторона, у которой ответ на первое действие теряется после
    исполнения (обрыв соединения после отправки)."""

    def __init__(self, inner) -> None:
        self.inner = inner
        self.keys: list[Any] = []
        self.lost = False

    @property
    def via(self) -> str:
        return self.inner.via

    def call(self, method, params=None, **kw):
        self.keys.append((method, kw.get("idem")))
        got = self.inner.call(method, params, **kw)
        if not self.lost:
            self.lost = True
            self.first = got
            raise RemoteError("unavailable", {"op": method, "why": "io"}, via="agent")
        return got


async def test_a_repeat_after_a_lost_answer_shows_no_secret_and_runs_no_second_act(services, monkeypatch, capsys):
    """Ответ с кодом потерян по дороге: повтор под тем же ключом второй раз не исполняется, а код —
    секрет на один показ — под ключом не хранится: команда отказывает и говорит выпустить новый."""
    async with _live(services, monkeypatch) as path:
        c = _Clock()
        from awgbot.proto.transport.patient import Patient
        from awgbot.proto.transport.sync import SyncClient
        lossy = _LostAnswer(Patient(SyncClient(path, part=agentcli.PART, via=agentcli.VIA), clock=c.now, sleep=c.sleep))
        rc = await _run(admin.main, ["code"], caller=agentcli.Keyed(lossy, path, sleep=c.sleep))
    out = capsys.readouterr()
    assert rc == agentcli.RC_REFUSED, out.out
    assert len(lossy.keys) == 2 and lossy.keys[0] == lossy.keys[1] and lossy.keys[0][1], lossy.keys
    assert lossy.first[0]["code"] not in out.out + out.err, "секрет отдан повтором"
    assert [r[1] for r in _journal(services)].count(admin.OP) == 1, "повтор исполнен вторым действием"


# ── apikey ──────────────────────────────────────────────────────────────────

async def test_a_key_is_issued_to_a_profile_owner_once_listed_and_revoked(services, monkeypatch, capsys, caplog):
    caplog.set_level("DEBUG")
    _appoint(services)
    profile = services.agent.users.admin()
    async with _live(services, monkeypatch) as path:
        issued = await _run(apikey.main, ["issue", str(profile.id)], caller=_link(path))
        out = capsys.readouterr()
        key_text = next(ln for ln in out.out.splitlines() if ln.startswith("awg_"))
        # секрет — всё после второго «_»: в base64url он сам может нести «_»
        kid, secret = key_text.split("_", 2)[1:]
        listed = await _run(apikey.main, ["list"], caller=_link(path))
        lst = capsys.readouterr()
        revoked = await _run(apikey.main, ["revoke", kid], caller=_link(path))
        rev = capsys.readouterr()
        again = await _run(apikey.main, ["revoke", kid], caller=_link(path))
        rev2 = capsys.readouterr()
    assert issued == listed == revoked == agentcli.RC_OK, (out.err, lst.err, rev.err)
    assert out.out.count(key_text) == 1
    assert key_text not in lst.out and lst.out.startswith(kid), lst.out
    assert all(secret not in r.getMessage() for r in caplog.records), "секрет ключа в журнале"
    assert all(key_text not in "".join(r) for r in _journal(services))
    assert kid in rev.out
    assert again == agentcli.RC_REFUSED and rev2.out == ""
    assert services.agent.identity.apikey_list()[0].revoked_at is not None


async def test_a_profile_without_an_owner_gets_no_key(services, monkeypatch, capsys):
    _appoint(services)
    created = services.agent.users.create("Вера", 0)
    async with _live(services, monkeypatch) as path:
        rc = await _run(apikey.main, ["issue", "Вера"], caller=_link(path))
    out = capsys.readouterr()
    assert rc == agentcli.RC_REFUSED and out.out == ""
    assert created.profile.participant is None
    assert services.agent.identity.apikey_list() == []
