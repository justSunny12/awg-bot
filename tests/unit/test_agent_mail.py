"""Модуль почты агента (`notify.mail`) на подставных транспорте, настройках и
модуле подписок: ящик, проверка, отметка проверки, отправка, такт писем с кодом
выхода из приостановки; пароль — ни в ответе, ни в отказе, ни в базе вне
своего ключа, ни в журнале.

Цена ошибки: ящик «настроен» без пароля или сервера — письма уходят в отказ
молча; проверка черновика, записанная как итог ящика, — экран показывает чужой
ответ; пароль в ответе, тексте отказа, исходе идемпотентности или журнале — он
уходит клиенту, второму серверу и в файлы журнала; ящик, который читают без
живого кода, — лишний вход на почтовый сервер раз в минуту; ответ на непринятый
код — подтверждение подбирающему, что ящик живой.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.idem import DbIdem
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.notify.mail import store as mail_store
from awgbot.agent.notify.mail.model import (LOGIN, NO_BOX, SEND, UNREACHABLE, Box, CheckMark, Draft, ResumeReport,
                                            ResumeWhere)
from awgbot.agent.notify.mail.ops import HIDDEN
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Meta, Request
from tests.mailstand import BOX, PASSWORD, Stand

pytestmark = pytest.mark.unit


@pytest.fixture
def st(tmp_path):
    s = Stand(tmp_path / "a.db")
    yield s
    s.close()


def _why(e: pytest.ExceptionInfo[ApiError]) -> object:
    return (e.value.name, e.value.data.get("why"))


# ── ящик ─────────────────────────────────────────────────────────────────────

def test_the_box_answer_has_no_password_and_the_password_lies_in_its_key(st):
    st.plant()
    box = st.mail.box()
    assert box == Box(login=BOX.login, imap_host=BOX.imap_host, imap_port=993, smtp_host=BOX.smtp_host,
                      smtp_port=587)
    assert st.key(mail_store.PASSWORD) == PASSWORD and st.key(mail_store.LOGIN) == BOX.login


@pytest.mark.parametrize("hole", ["login", "password", "imap_host", "smtp_host"])
def test_a_box_set_up_not_to_the_end_is_no_box(st, hole):
    st.plant(Draft(**{**BOX.__dict__, hole: ""}))
    assert st.mail.box() is None and st.mail.draft() is None


def test_put_strips_names_writes_servers_and_drops_the_last_check(st):
    st.mail.mark(True)
    got = st.mail.put(Draft(login="  box@example.org ", password=" pw with spaces ", imap_host=" imap.example.org",
                            imap_port=143, smtp_host="smtp.example.org ", smtp_port=465))
    assert got == Box(login="box@example.org", imap_host="imap.example.org", imap_port=143,
                      smtp_host="smtp.example.org", smtp_port=465)
    assert st.key(mail_store.PASSWORD) == " pw with spaces ", "пароль пишется как есть"
    conf = st.settings.now
    assert (conf.imap_host, conf.imap_port, conf.smtp_host, conf.smtp_port) == ("imap.example.org", 143,
                                                                                  "smtp.example.org", 465)
    assert st.mail.last_check().state == "none", "записанный ящик ещё не проверялся"


def test_the_address_for_codes_defaults_to_the_box_only_when_not_set(st):
    st.plant()
    assert st.settings.now.resume_address == BOX.login
    from dataclasses import replace
    st.settings.now = replace(st.settings.now, resume_address="codes@example.org")
    st.mail.put(Draft(**{**BOX.__dict__, "login": "other@example.org"}))
    assert st.settings.now.resume_address == "codes@example.org", "свой адрес для кодов затёрт"


def test_forget_clears_the_box_and_the_mark_and_says_whether_there_was_one(st):
    assert st.mail.forget() is False
    st.plant()
    st.mail.mark(False, "отказ")
    assert st.mail.forget() is True
    assert st.mail.box() is None and st.mail.last_check().state == "none"
    assert (st.key(mail_store.LOGIN), st.key(mail_store.PASSWORD), st.key(mail_store.CHECK)) == ("", "", "")
    assert st.settings.forgot == 2


# ── проверка ─────────────────────────────────────────────────────────────────

def test_check_of_no_box_is_a_refusal_and_leaves_no_mark(st):
    with pytest.raises(ApiError) as e:
        st.mail.check()
    assert _why(e) == ("failed", NO_BOX) and not st.transport.checks
    assert st.key(mail_store.CHECK) is None


def test_check_of_the_box_is_remembered_and_a_failure_is_an_answer(st):
    st.plant()
    st.transport.check_fail = (LOGIN, "IMAP rejected the login")
    got = st.mail.check()
    assert (got.ok, got.why, got.detail) == (False, LOGIN, "IMAP rejected the login")
    mark = st.mail.last_check()
    assert mark == CheckMark(state="fail", at="2026-11-11T12:00:00+03:00", detail="IMAP rejected the login")
    assert st.key(mail_store.CHECK) == "fail|2026-11-11T12:00:00+03:00|IMAP rejected the login", "вид отметки прежний"
    st.transport.check_fail = ("", "")
    st.tick(60)
    assert st.mail.check().ok
    assert st.key(mail_store.CHECK) == "ok|2026-11-11T12:01:00+03:00"
    assert st.mail.last_check() == CheckMark(state="ok", at="2026-11-11T12:01:00+03:00", detail="")


def test_check_of_a_draft_goes_with_the_draft_and_is_not_remembered(st):
    st.plant()
    other = Draft(**{**BOX.__dict__, "login": "draft@example.org"})
    st.transport.check_fail = ("", "server said no")
    got = st.mail.check(other)
    assert not got.ok and got.why == UNREACHABLE, "отказ без слова — «до сервера не дойти»"
    assert st.transport.checks[-1] == other
    assert st.mail.last_check().state == "none", "проверка черновика записана итогом ящика"


def test_the_password_echoed_by_the_server_is_hidden_in_the_answer_and_the_mark(st):
    st.plant()
    st.transport.check_fail = (LOGIN, f"AUTH failed for {PASSWORD}")
    got = st.mail.check()
    assert PASSWORD not in got.detail and HIDDEN in got.detail
    assert PASSWORD not in st.key(mail_store.CHECK)
    st.transport.send_fail = f"rejected {PASSWORD}"
    with pytest.raises(ApiError) as e:
        st.mail.send("s", "b", [])
    assert PASSWORD not in repr(e.value.data)


def test_a_very_short_password_is_not_hidden_from_server_words(st):
    st.plant(Draft(**{**BOX.__dict__, "password": "pw"}))
    st.transport.check_fail = (LOGIN, "bad pw")
    assert st.mail.check().detail == "bad pw"


def test_the_server_answer_is_clipped_to_the_contract(st):
    st.plant()
    st.transport.check_fail = (UNREACHABLE, "x" * 1000)
    assert len(st.mail.check().detail) == 300 and len(st.mail.last_check().detail) == 300


# ── отправка ─────────────────────────────────────────────────────────────────

def test_send_test_mails_the_box_itself_with_the_letter_of_the_assembly_and_marks_it(st):
    with pytest.raises(ApiError) as e:
        st.mail.send_test()
    assert _why(e) == ("failed", NO_BOX)
    st.plant()
    assert st.mail.send_test() is True
    assert st.transport.sent == [(BOX.login, BOX.login, "probe-subject", "probe-body", [])]
    assert st.mail.last_check().state == "ok"


def test_a_failed_test_letter_is_the_last_check(st):
    st.plant()
    st.transport.send_fail = "SMTP said no"
    with pytest.raises(ApiError) as e:
        st.mail.send_test()
    assert _why(e) == ("failed", SEND) and e.value.data["detail"] == "SMTP said no"
    assert st.mail.last_check() == CheckMark(state="fail", at="2026-11-11T12:00:00+03:00", detail="SMTP said no")


def test_send_carries_files_marks_success_and_keeps_the_mark_on_failure(st):
    with pytest.raises(ApiError) as e:
        st.mail.send("s", "b", [])
    assert _why(e) == ("failed", NO_BOX)
    st.plant()
    assert st.mail.send("subject", "body", ["/tmp/a.bin"]) is True
    assert st.transport.sent == [(BOX.login, BOX.login, "subject", "body", ["/tmp/a.bin"])]
    assert st.mail.last_check().state == "ok", "письмо ушло — ящик рабочий"
    st.transport.send_fail = "gone"
    st.tick(60)
    with pytest.raises(ApiError) as e:
        st.mail.send("subject", "body", [])
    assert _why(e) == ("failed", SEND)
    assert st.mail.last_check().state == "ok", "отказ письма модуля — не итог проверки ящика"


# ── куда слать код и запасной канал ─────────────────────────────────────────

def test_resume_where_needs_the_box_and_the_switch_and_names_the_own_address(st):
    from dataclasses import replace
    assert st.mail.resume_where() == ResumeWhere(enabled=False, address="")
    st.plant()
    assert st.mail.resume_where() == ResumeWhere(enabled=True, address=BOX.login)
    st.settings.now = replace(st.settings.now, resume_address="  codes@example.org ", resume_on=False)
    assert st.mail.resume_where() == ResumeWhere(enabled=False, address="codes@example.org")
    st.settings.now = replace(st.settings.now, resume_address="", resume_on=True, smtp_host="")
    assert st.mail.resume_where() == ResumeWhere(enabled=False, address=BOX.login), \
        "адрес — логин ящика и у ящика, настроенного не до конца"


def test_fallback_needs_the_switch_and_the_box(st):
    from dataclasses import replace
    st.settings.now = replace(st.settings.now, fallback_on=True)
    assert st.mail.fallback_on() is False
    st.plant()
    assert st.mail.fallback_on() is True
    st.settings.now = replace(st.settings.now, fallback_on=False)
    assert st.mail.fallback_on() is False


# ── такт писем с кодом ───────────────────────────────────────────────────────

def test_the_box_is_read_only_while_a_code_is_live(st):
    st.plant()
    st.transport.letters = ["DUMMYCODE"]
    assert st.mail.resume_tick() == ResumeReport(read=0, resumed=0)
    assert st.transport.polls == 0 and st.resumer.live_asked == 1


@pytest.mark.parametrize("why", ["no_box", "switched_off"])
def test_the_box_is_not_read_without_a_box_or_with_the_switch_off(st, why):
    from dataclasses import replace
    st.resumer.codes["DUMMYCODE"] = 7
    if why == "switched_off":
        st.plant()
        st.settings.now = replace(st.settings.now, resume_on=False)
    assert st.mail.resume_tick() == ResumeReport(read=0, resumed=0) and st.transport.polls == 0


def test_codes_go_to_the_subscription_module_and_only_accepted_ones_get_an_answer(st):
    st.plant()
    st.resumer.codes["DUMMYCODE"] = 7
    st.transport.letters = ["WRONGCODE", "DUMMYCODE"]
    assert st.mail.resume_tick() == ResumeReport(read=2, resumed=1)
    assert st.resumer.asked == ["WRONGCODE", "DUMMYCODE"]
    assert st.transport.replied == ["DUMMYCODE"], "ответ ушёл на непринятый код"


def test_a_role_without_subscriptions_never_reads_the_box(tmp_path):
    s = Stand(tmp_path / "gw.db", resumer=False)
    try:
        s.plant()
        s.transport.letters = ["DUMMYCODE"]
        assert s.mail.resume_tick() == ResumeReport(read=0, resumed=0) and s.transport.polls == 0
    finally:
        s.close()


def test_an_unreadable_box_is_a_refusal_without_the_password(st):
    st.plant()
    st.resumer.codes["DUMMYCODE"] = 7
    st.transport.poll_fail = f"IMAP timeout for {PASSWORD}"
    with pytest.raises(ApiError) as e:
        st.mail.resume_tick()
    assert _why(e) == ("failed", UNREACHABLE) and PASSWORD not in repr(e.value.data)
    assert st.mail.last_check().state == "none", "такт писем итог проверки не трогает"


# ── пароль на проводе: ответы, исходы, журналы ──────────────────────────────

def _dispatcher(st):
    journal = ActionLog(st.kernel)
    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}), greeter=None,
                   actor_rules={"bot": ("telegram:",)}, idem=DbIdem(st.kernel), on_act=journal.on_act,
                   read_scope=st.kernel.snapshot)
    d.add("notify.mail", mail_api.Api, st.mail)
    return d


def test_the_password_stays_in_its_key_through_the_wire(st, caplog):
    d = _dispatcher(st)
    s = Session("bot")
    draft = {"login": BOX.login, "password": PASSWORD, "imap_host": BOX.imap_host, "imap_port": 993,
             "smtp_host": BOX.smtp_host, "smtp_port": 587}
    caplog.set_level(logging.DEBUG)
    st.transport.check_fail = (LOGIN, f"no for {PASSWORD}")
    answers = []
    for n, (method, params) in enumerate([("notify.mail.put", {"draft": draft}),
                                          ("notify.mail.check", {"draft": draft}),
                                          ("notify.mail.check", {}),
                                          ("notify.mail.box", {}),
                                          ("notify.mail.last_check", {}),
                                          ("notify.mail.resume_where", {})], 1):
        resp, _ = d.handle(s, Request(method, params, Meta("telegram:100", idem=f"k{n}"), n))
        answers.append(resp)
    assert answers[0].error is None and answers[0].result["login"] == BOX.login
    assert all(PASSWORD not in repr((r.result, r.error)) for r in answers)
    rows = st.dump()
    holding = [r for r in rows if any(PASSWORD in str(v) for v in r)]
    assert [r[0] for r in holding] == [mail_store.PASSWORD], holding
    assert st.kernel.conn().execute("SELECT COUNT(*) FROM action_log").fetchone()[0] >= 2, "журнал действий пуст"
    assert st.kernel.conn().execute("SELECT COUNT(*) FROM kernel_idem").fetchone()[0] >= 2, "исходы не хранились"
    assert not [r for r in caplog.records if PASSWORD in r.getMessage()]

