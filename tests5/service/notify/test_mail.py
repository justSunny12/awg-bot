"""Ящик установки (`notify.mail`): учётная запись, проверка входа, письма, порты `Egress` и `Mailer`.

Цена ошибки: пароль ящика уходит в ответ, отказ или журнал; ответ почтового сервера с паролем
показывается в чате как есть; аварии на e-mail включаются без ящика и молчат, когда Telegram лежит;
шлюз без выхода наружу копит минутные попытки письма; тема письма шлюза без бота говорит о Telegram;
неудачная отправка не видна в отметке проверки, и администратор думает, что ящик рабочий.
"""
from __future__ import annotations

import pytest

from awgbot.agent.notify.mail import model as mail_model
from awgbot.agent.notify.mail.model import Draft
from awgbot.proto.errors import ApiError

from . import _make

PASSWORD = "DUMMY-pass-1234"
LOGIN = "box@example.org"


def draft(**over) -> Draft:
    data = dict(login=LOGIN, password=PASSWORD, imap_host="imap.example.org", imap_port=993,
                smtp_host="smtp.example.org", smtp_port=587)
    data.update(over)
    return Draft(**data)                                   # type: ignore[arg-type]


@pytest.fixture
def net():
    return _make.FakeNet()


@pytest.fixture
def egress():
    return _make.Egress(ready=True)


@pytest.fixture
def st(tmp_path, net, egress):
    stand = _make.mail_stand(tmp_path, net=net, egress=egress)
    stand.act_as("telegram:100200300")
    return stand


def _refusal(fn, *args, **kw) -> ApiError:
    with pytest.raises(ApiError) as e:
        fn(*args, **kw)
    return e.value


def _no_password(*things: object) -> None:
    for thing in things:
        assert PASSWORD not in repr(thing), f"пароль ящика ушёл наружу: {thing!r}"


# ── учётная запись ───────────────────────────────────────────────────────────

def test_without_a_box_reads_say_so_and_sending_is_refused(st):
    assert st.api.box() is None and st.api.secret() is None
    assert st.api.last_check().state == "none"
    assert st.api.resume_where().address == ""
    err = _refusal(st.api.send_test)
    assert (err.name, err.data.get("why")) == ("failed", "no_box")
    err = _refusal(st.api.send, "copy", "DUMMY", "DUMMY", [])
    assert err.data.get("why") == "no_box"
    err = _refusal(st.api.check)
    assert err.data.get("why") == "no_box"
    assert st.api.unread_take() == [], "без ящика непрочитанное — не пусто"


def test_put_stores_the_box_and_only_secret_gives_the_password(st):
    box = st.api.put(draft())
    _no_password(box, st.api.box())
    assert (box.login, box.smtp_port) == (LOGIN, 587)
    got = st.api.secret()
    assert got is not None and got.password == PASSWORD, "модулям не отдан ящик с паролем"


def test_the_code_address_defaults_to_the_box_itself(st):
    st.api.put(draft())
    where = st.api.resume_where()
    assert where.address == LOGIN, "адрес для писем с кодом по умолчанию — не сам ящик"


def test_put_resets_the_check_mark(st, net):
    st.api.put(draft())
    st.api.send_test()
    assert st.api.last_check().state == "ok"
    st.api.put(draft(smtp_port=465))
    assert st.api.last_check().state == "none", "запись ящика не сбросила отметку проверки"


def test_forget_removes_the_box_and_says_if_there_was_one(st):
    st.api.put(draft())
    assert st.api.forget() is True
    assert st.api.box() is None and st.api.secret() is None and st.api.last_check().state == "none"
    assert st.api.forget() is False


# ── проверка входа ───────────────────────────────────────────────────────────

def test_check_of_a_draft_does_not_store_it(st, net):
    got = st.api.check(draft())
    assert got.ok is True and got.why == ""
    assert st.api.box() is None, "проверка до записи записала ящик"


def test_a_failed_check_is_an_answer_with_a_code_and_the_server_words_without_the_password(st, net):
    st.api.put(draft())
    net.fail = _make.NetFail("login", f"535 auth failed for {LOGIN} with {PASSWORD}")
    got = st.api.check()
    assert (got.ok, got.why) == (False, "login"), "неудачный вход — не ответом с кодом причины"
    assert "535" in got.said, "ответ сервера потерян"
    _no_password(got)
    mark = st.api.last_check()
    assert mark.state == "fail" and mark.at, "итог проверки записанного ящика не запомнен"
    _no_password(mark)


# ── письма ───────────────────────────────────────────────────────────────────

def test_a_sent_letter_marks_the_box_working(st, net):
    st.api.put(draft())
    assert st.api.send("copy", "DUMMY", "DUMMY", []) is True
    (sent,) = net.sent()
    assert sent["to"] in ("", LOGIN), "письмо без адресата ушло не на сам ящик"
    assert st.api.last_check().state == "ok", "удачная отправка не отметила ящик рабочим"


def test_a_failed_send_is_a_refusal_with_code_and_masked_detail_and_a_check_result(st, net):
    st.api.put(draft())
    net.fail = _make.NetFail("unreachable", f"connect failed, password {PASSWORD}")
    err = _refusal(st.api.send_test)
    assert (err.name, err.data.get("why"), err.data.get("check")) == ("failed", "send", "unreachable")
    _no_password(err.data)
    assert st.api.last_check().state == "fail", "отказ тестового письма — не итог проверки"


def test_an_attachment_outside_the_backups_is_refused(st, net, tmp_path):
    st.api.put(draft())
    stray = tmp_path / "stray.txt"
    stray.write_text("DUMMY", encoding="utf-8")
    err = _refusal(st.api.send, "copy", "DUMMY", "DUMMY", [str(stray)])
    assert (err.name, err.data.get("why")) == ("failed", "no_file"), "письмо вложило файл вне каталога копий"
    assert net.sent() == []


def test_unread_letters_are_taken_once(st, net):
    st.api.put(draft())
    net.letters = [("CODE-DUMMY1", "a@example.org"), ("CODE-DUMMY2", "b@example.org")]
    got = st.api.unread_take()
    assert [(x.n, x.subject, x.sender) for x in got] == [(1, "CODE-DUMMY1", "a@example.org"),
                                                         (2, "CODE-DUMMY2", "b@example.org")]
    assert st.api.unread_take() == [], "письмо отдано второй раз"


def test_a_box_that_cannot_be_read_is_a_refusal(st, net):
    st.api.put(draft())
    net.fail = _make.NetFail("tls", "handshake failed")
    err = _refusal(st.api.unread_take)
    assert (err.data.get("why"), err.data.get("check")) == ("read", "tls")


def test_reply_goes_to_the_sender_of_the_taken_letter(st, net):
    st.api.put(draft())
    net.letters = [("CODE-DUMMY1", "a@example.org")]
    (letter,) = st.api.unread_take()
    assert st.api.reply(letter, "resumed", "DUMMY", "DUMMY") is True
    (call,) = [c.args for c in net.calls if c.op == "reply"]
    assert call["to"] == "a@example.org", "ответ ушёл не отправителю письма"


# ── настройка «аварии на e-mail» ─────────────────────────────────────────────

def test_the_mail_fallback_is_not_switched_on_without_a_box(st):
    check = st.built.setting_checks[mail_model.FALLBACK.key]
    with pytest.raises(ApiError) as e:
        check("true")
    assert (e.value.name, e.value.data.get("why")) == ("failed", "no_mailbox")
    st.api.put(draft())
    check("true")                                           # с ящиком — проходит
    check("false")


def test_fallback_on_needs_both_the_setting_and_the_box(tmp_path, net):
    st = _make.mail_stand(tmp_path, net=net, settings={mail_model.FALLBACK.key: True})
    assert st.api.fallback_on() is False, "аварии на e-mail «включены» без ящика"
    st.api.put(draft())
    assert st.api.fallback_on() is True
    st.conf.change(mail_model.FALLBACK.key, False)
    assert st.api.fallback_on() is False


# ── письмо по событию: порты Mailer и Egress ─────────────────────────────────

def test_a_letter_by_event_carries_the_words_given_by_the_queue(st, net):
    st.api.put(draft())
    mailer = _make.mailer_of(st.api)
    assert mailer.alert("DUMMY-событие", "", False) is True
    (sent,) = net.sent()
    assert "DUMMY-событие" in sent["body"], "письмо по событию не несёт слов события"
    assert sent["subject"].strip()


def test_the_subject_of_a_gateway_without_a_bot_is_its_own(st, net):
    st.api.put(draft())
    mailer = _make.mailer_of(st.api)
    mailer.alert("DUMMY", "", False)
    mailer.alert("DUMMY", "", True)
    with_bot, without_bot = (s["subject"] for s in net.sent())
    assert with_bot != without_bot, "тема письма шлюза без бота та же, что у установки с ботом"


def test_without_a_way_out_the_letter_is_not_tried(st, net, egress):
    st.api.put(draft())
    egress.is_ready = False
    assert _make.mailer_of(st.api).alert("DUMMY", "", False) is False
    assert egress.asked >= 1 and net.calls == [], "письмо пробовали без выхода наружу"


def test_a_letter_that_did_not_go_answers_no_so_the_queue_retries(st, net):
    st.api.put(draft())
    net.fail = _make.NetFail("unreachable", "DUMMY")
    assert _make.mailer_of(st.api).alert("DUMMY", "", False) is False, \
        "неушедшее письмо отвечено «ушло» — очередь не повторит"


def test_a_letter_by_event_without_a_box_does_not_go(st, net):
    assert _make.mailer_of(st.api).alert("DUMMY", "", False) is False
    assert net.calls == []


def test_the_server_way_out_is_always_open():
    assert _make.mail_always().ready() is True


def test_a_letter_late_by_its_term_says_when_the_event_was(st, net):
    st.api.put(draft())
    _make.mailer_of(st.api).alert("DUMMY", "2026-01-15T12:00:00+03:00", False)
    _make.mailer_of(st.api).alert("DUMMY", "", False)
    late, now = net.sent()
    assert late["body"] != now["body"], "письмо по сроку не говорит, когда было событие"


# ── правила договора ─────────────────────────────────────────────────────────

def test_the_password_is_a_secret_on_the_way_in():
    from typing import get_type_hints
    from awgbot.proto.types import Hidden
    meta = get_type_hints(Draft, include_extras=True)["password"].__metadata__
    assert any(isinstance(m, Hidden) for m in meta), "пароль ящика идёт в журнал действий"


def test_secret_and_module_operations_are_not_on_the_wire():
    from awgbot.agent.access.model import rule_of
    from awgbot.agent.notify.mail import api as mail_api
    for op in ("secret", "fallback_on", "send", "unread_take", "reply"):
        r = rule_of(getattr(mail_api.Api, op))
        assert r is not None and r.roles == frozenset() and not r.anyone, f"{op} виден с провода"
