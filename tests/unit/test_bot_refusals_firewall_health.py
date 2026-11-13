"""Слова действий «🛡 SSH-доступ», мастера почты и «🔁 Перезапуск AWG» у бота — те же байты, что у
прежних обёрток.

- отказы модуля фильтра по паре «операция + причина» (`bot/texts/refusals/firewall.py`): список пуст,
  последний адрес, запись не адрес — против прежних отказов обёртки (их проверки до модуля);
- отказ службы хоста по данным (`host`): каждая операция службы, вид и причина — против прежнего
  «что не вышло: почему» (`agentports_firewall.words` / `guard_error`), в том числе отказ
  подтверждения «таблица не принята», аргумент не по договору и гостевой экземпляр;
- итог проверки входа и всплывашки кнопок из ответа модуля (`TrialEnd`) — против прежних текстов над
  записью пробы, на каждом исходе и канале;
- причина неудачного перезапуска AWG и строка удачного входа мастера — против прежних обёрток;
- предел записи списка входа у бота — предел договора.

Цена ошибки: администратор, перешедший на раздел над агентом, слышит не то, что слышал вчера, —
или «внутреннюю ошибку» вместо причины.
"""
from __future__ import annotations

import typing
from types import SimpleNamespace

import pytest

from awgbot.agent.firewall.model import By, TrialEnd
from awgbot.bot import errors
from awgbot.bot.agent.refusal import tag
from awgbot.bot.screens import firewall as fws
from awgbot.bot.texts.refusals import firewall as fwwords
from awgbot.bot.texts.refusals import health as health_words
from awgbot.bot.texts.settings import firewall as fwtexts
from awgbot.domain import fwtrial
from awgbot.domain.notices import firewall as notes
from awgbot.domain.services import agentports_firewall as fwports
from awgbot.domain.services.firewall import FirewallMixin
from awgbot.domain.services.types import ServiceError
from awgbot.proto.errors import ApiError
from tests.fakeagent import MOMENT

pytestmark = pytest.mark.unit


def _said(op: str, name: str, data: dict) -> str:
    e = ApiError(name, data)
    tag(e, op)
    return errors.error_text(e)


# ── отказы модуля по паре «операция + причина» ──────────────────────────────

def test_an_empty_list_is_refused_with_the_old_words(monkeypatch):
    from awgbot.common import settings
    monkeypatch.setattr(settings, "get", lambda k, d=None: [] if k == "app.firewall.ssh_allow" else d)
    with pytest.raises(ServiceError) as old:
        FirewallMixin().firewall_enable()
    assert _said("firewall.enable", "failed", {"why": "no_address"}) == str(old.value) == fwwords.NO_ADDRESS_WORDS


def test_the_last_address_is_refused_with_the_old_words(monkeypatch):
    from awgbot.common import settings
    from awgbot.infra import nftguard
    monkeypatch.setattr(settings, "get", lambda k, d=None: ["203.0.113.7"] if k == "app.firewall.ssh_allow" else d)
    monkeypatch.setattr(nftguard, "enabled", lambda: True)
    with pytest.raises(ServiceError) as old:
        FirewallMixin().firewall_allow_remove("203.0.113.7")
    assert _said("firewall.allow_remove", "failed", {"why": "last_address"}) == str(old.value)


@pytest.mark.parametrize("raw", ["мусор", "1.2.3.4/33", "a" * 300])
def test_a_bad_entry_is_named_with_the_old_words(raw):
    from awgbot.common.nets import classify
    with pytest.raises(ServiceError) as old:
        FirewallMixin().firewall_allow_add(f"203.0.113.7 {raw}")
    try:
        classify(raw)
    except ValueError as e:
        detail = str(e)
    assert _said("firewall.allow_add", "failed", {"why": "entry", "entry": raw, "detail": detail}) == str(old.value)
    # длиннее предела договора — бот называет её сам, теми же словами
    if len(raw) > fws.ENTRY_MAX:
        assert fws.input_problem(["203.0.113.7", raw]) == str(old.value)
    else:
        assert fws.input_problem(["203.0.113.7", raw]) is None


def test_empty_input_is_named_with_the_old_words():
    with pytest.raises(ServiceError) as old:
        FirewallMixin().firewall_allow_add(" , ")
    assert fws.input_problem(fws.entries_of(" , ")) == str(old.value)


def test_the_entry_limit_is_the_contract_limit():
    from awgbot.agent.firewall import model
    from awgbot.proto.types import Max
    limits = [m.n for m in typing.get_args(model.Entry)[1:] if isinstance(m, Max)]
    assert limits == [fws.ENTRY_MAX]


# ── отказ службы хоста по данным ─────────────────────────────────────────────

CASES = [(op, code, why, detail)
         for op in (*fwports.WHAT, "host_unknown")
         for code, why in (("unavailable", ""), ("busy", ""), ("invalid", "no_accepted"), ("invalid", "range"),
                           ("invalid", "shape"), ("invalid", "unknown"), ("failed", "nft"), ("invalid", "argument"),
                           ("unavailable", "guest"))
         for detail in ("", "nft -f -: Operation not permitted")]


@pytest.mark.parametrize("op, code, why, detail", CASES)
def test_host_words_are_the_old_words(op, code, why, detail):
    assert fwwords.host_words(op, code, why, detail) == fwports.words(op, code, why, detail)


@pytest.mark.parametrize("op, code, why, detail", CASES[::7])
def test_a_host_refusal_in_the_answer_is_said_as_before(op, code, why, detail):
    down = ApiError("unavailable", {"via": "core", "op": op, "code": code, "why": why, "detail": detail})
    refused = ApiError("failed", {"why": "not_accepted", "op": op, "code": code, "host_why": why, "detail": detail})
    for e in (down, refused):
        assert fwwords.host(e.name, e.data) == str(fwports.guard_error(e))


def test_a_refusal_not_of_the_host_has_no_host_words():
    assert fwwords.host("failed", {"why": "trial_gone"}) is None
    assert fwwords.host("unavailable", {"via": "agent"}) is None


# ── итог проверки входа ──────────────────────────────────────────────────────

def _end(outcome: str, by: str, ended_by: str | None, was, now) -> TrialEnd:
    return TrialEnd(id=4, outcome=outcome, kind="on" if was is None else "list", allow=["203.0.113.7", "2001:db8::1"],
                    was=was, now=now, by=By(channel=by, user="root" if by == "terminal" else ""),
                    ended_by=By(channel=ended_by, user="") if ended_by else None, msg=0, told=False, until=MOMENT)


ENDS = [_end(outcome, by, ended_by, was, now)
        for outcome in ("confirmed", "rolled", "expired", "cut")
        for by in ("terminal", "chat", "api")
        for ended_by in (None, "chat", "terminal")
        for was, now in ((None, None), (["198.51.100.0/24"], ["198.51.100.0/24"]), (["198.51.100.0/24"], None))]


@pytest.mark.parametrize("end", ENDS, ids=lambda e: f"{e.outcome}-{e.by.channel}-{e.ended_by and e.ended_by.channel}")
def test_the_outcome_text_is_the_old_text_over_the_record(end):
    # запись прежней формы — та, что прежняя обёртка собирала из итога, когда записи в хранилище нет
    rec = fwtrial.record(SimpleNamespace(store=SimpleNamespace(last=lambda: None)), end)
    assert fwtexts.trial_end_text(end) == notes.trial_outcome(end.outcome, rec)


@pytest.mark.parametrize("outcome", ["confirmed", "rolled", "expired", "cut", fwtrial.NONE])
def test_the_button_toasts_are_the_old_toasts(outcome):
    assert fwtexts.trial_confirm_toast(outcome) == notes.confirm_toast(outcome)
    assert fwtexts.trial_rollback_toast(outcome) == notes.rollback_toast(outcome)


def test_no_check_is_said_as_before():
    assert fwtexts.trial_end_text(None) == fwtexts.TRIAL_NONE == notes.trial_outcome(fwtrial.NONE, {})


# ── перезапуск AWG и мастер почты ────────────────────────────────────────────

@pytest.mark.parametrize("data", [{"via": "core", "detail": "awg-quick: интерфейс не поднялся"}, {"via": "core"}])
def test_the_restart_reason_is_the_old_reason(data):
    from awgbot.domain.services.health import HealthMixin

    def refuse():
        raise ApiError("unavailable", data)
    old = HealthMixin()
    old.agent = SimpleNamespace(health=SimpleNamespace(restart_awg=refuse))
    assert old.restart_awg() == (False, health_words.restart_why(data))


def test_the_good_login_line_is_the_old_line():
    from awgbot.agent.notify.mail.model import Checked
    from awgbot.bot.screens import mail as mail_screen
    from awgbot.domain.mailmix import MailMixin

    class Old(MailMixin):
        _mail = SimpleNamespace(check=lambda draft=None: Checked(ok=True, why="", detail=""))
    assert Old().email_check() == (True, mail_screen.CHECKED)
