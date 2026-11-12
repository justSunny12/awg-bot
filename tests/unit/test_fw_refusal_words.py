"""Слова отказов службы хоста о файерволе — те же, что прежде.

Таблицу и пробу ведёт модуль агента и отвечает кодом с операцией службы хоста;
прежний слой и команда терминала переводят его в слова одной функцией. Здесь
она сверяется с прежним переводом (его копия — `_old_core` ниже) на каждом виде
отказа и каждой операции, по обоим путям кода: отказ модуля (`unavailable`) и
непринятая таблица при подтверждении (`failed{not_accepted}`); и с чтениями
пакета `nftguard`, которые остались на прежнем переводе.

Цена ошибки: администратор в чате и терминале видит другие слова, чем видел, —
или имя кода вместо фразы.
"""
from __future__ import annotations

import pytest

from awgbot.agent.firewall.model import NOT_ACCEPTED
from awgbot.agent.firewall.ops import Refused
from awgbot.core.fw.model import TRY_MAX, TRY_MIN
from awgbot.domain.services import agentports_firewall
from awgbot.infra import coreclient, nftguard
from awgbot.proto.errors import ApiError, RemoteError

pytestmark = pytest.mark.unit

# прежний перевод (infra/nftguard/apply.py до переезда пробы в модуль агента) — копия для сверки
_OLD_WHY = {
    ("unavailable", None): "служба хоста не отвечает",
    ("busy", None): "служба хоста занята",
    ("invalid", "no_accepted"): "принятой таблицы ещё нет — её ставит бот при запуске",
    ("invalid", "range"): f"срок проверки — от {TRY_MIN} до {TRY_MAX} секунд",
    ("invalid", "shape"): "значение настроек файервола не по форме (подробности — в журнале awg-core)",
    ("invalid", "unknown"): "такого набора в таблице нет",
}


def _old_core(what, call):
    try:
        return call()
    except RemoteError as e:
        data = getattr(e, "data", {}) or {}
        why, cmd, tail = data.get("why"), data.get("cmd"), data.get("tail")
        said = _OLD_WHY.get((e.name, why)) or _OLD_WHY.get((e.name, None))
        if said:
            text = f"{what}: {said}"
        else:
            text = f"{what}: служба хоста отказала ({e.name}{', ' + str(why) if why else ''})"
        if cmd:
            text += f" — {cmd}" + (f": {tail}" if tail else "")
        raise nftguard.GuardError(text) from None
    except ValueError as e:
        raise nftguard.GuardError(f"{what}: {e}") from None


CASES = [
    RemoteError("unavailable", {}, via="core"),
    RemoteError("unavailable", {"why": "socket"}, via="core"),
    RemoteError("busy", {"retry": True, "why": "executor"}, via="core"),
    RemoteError("invalid", {"why": "no_accepted"}, via="core"),
    RemoteError("invalid", {"why": "range"}, via="core"),
    RemoteError("invalid", {"why": "shape"}, via="core"),
    RemoteError("invalid", {"why": "unknown"}, via="core"),
    RemoteError("invalid", {"why": "other"}, via="core"),
    RemoteError("failed", {"cmd": "nft", "code": 1, "tail": "Error: syntax error"}, via="core"),
    RemoteError("failed", {"cmd": "nft", "code": 1}, via="core"),
    RemoteError("failed", {"why": "exec", "cmd": "nft", "tail": "x"}, via="core"),
    RemoteError("failed", {}, via="core"),
    ValueError("порт вне диапазона"),
]
OPS = {
    "host_put": lambda port: port.host_put(object()),
    "host_try": lambda port: port.host_try(object(), 60),
    "host_try_end": lambda port: port.host_try_end(),
    "host_state": lambda port: port.host_state(),
}
WHAT = {"host_put": "таблица файервола", "host_try": "пробная таблица файервола",
        "host_try_end": "снятие пробы файервола", "host_state": "состояние файервола"}


class _Fw:
    def __init__(self, err):
        self.err = err

    def __getattr__(self, name):
        def call(*_a):
            raise self.err
        return call


def _old(what, err) -> str:
    with pytest.raises(nftguard.GuardError) as ei:
        _old_core(what, lambda: (_ for _ in ()).throw(err))
    return str(ei.value)


def _refused(monkeypatch, op, err) -> Refused:
    monkeypatch.setattr(coreclient, "fw", lambda: _Fw(err))
    with pytest.raises(Refused) as ei:
        OPS[op](agentports_firewall.core())
    return ei.value


@pytest.mark.parametrize("op", sorted(OPS))
@pytest.mark.parametrize("err", CASES, ids=lambda e: f"{type(e).__name__}-{getattr(e, 'name', '')}-{e}")
def test_a_module_refusal_is_told_as_before(monkeypatch, op, err):
    from awgbot.agent.firewall.ops import Firewall
    r = _refused(monkeypatch, op, err)
    assert r.op == op
    want = _old(WHAT[op], err)
    assert agentports_firewall.words(r.op, r.code, r.why, r.detail) == want
    e = Firewall.refusal(None, r)                                   # отказ модуля — как его отдаёт договор
    assert agentports_firewall.is_refusal(e)
    assert str(agentports_firewall.guard_error(e)) == want


@pytest.mark.parametrize("err", CASES, ids=lambda e: f"{type(e).__name__}-{getattr(e, 'name', '')}-{e}")
def test_a_refused_accept_on_confirm_is_told_as_before(monkeypatch, err):
    r = _refused(monkeypatch, "host_put", err)
    e = ApiError("failed", {"why": NOT_ACCEPTED, "code": r.code, "host_why": r.why, "detail": r.detail, "op": r.op})
    assert agentports_firewall.is_refusal(e)
    assert str(agentports_firewall.guard_error(e)) == _old("таблица файервола", err)


@pytest.mark.parametrize("err", CASES, ids=lambda e: f"{type(e).__name__}-{getattr(e, 'name', '')}-{e}")
def test_the_reads_left_in_the_package_are_told_as_before(monkeypatch, err):
    monkeypatch.setattr(coreclient, "fw", lambda: _Fw(err))
    with pytest.raises(nftguard.GuardError) as ei:
        nftguard.table_present()
    assert str(ei.value) == _old("состояние файервола", err)


def test_the_guest_is_refused_with_its_own_words(monkeypatch):
    from awgbot.common import config
    from awgbot.infra.nftguard.apply import GUEST_REFUSED
    monkeypatch.setattr(config, "GUEST", True)
    with pytest.raises(Refused) as ei:
        agentports_firewall.core().host_put(object())
    assert agentports_firewall.words(ei.value.op, ei.value.code, ei.value.why, ei.value.detail) == GUEST_REFUSED


def test_codes_that_are_not_host_refusals_are_not_translated():
    assert not agentports_firewall.is_refusal(ApiError("failed", {"why": "trial_gone"}))
    assert not agentports_firewall.is_refusal(ApiError("unavailable", {"via": "agent"}))
