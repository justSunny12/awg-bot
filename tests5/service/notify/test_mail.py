"""Ящик установки (`notify.mail`): учётная запись, проверка входа, письма, порт `Mailer`.

Цена ошибки: пароль ящика уходит в ответ, отказ или журнал; ответ почтового сервера с паролем
показывается в чате как есть; аварии на e-mail включаются без ящика и молчат, когда Telegram лежит;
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
def st(tmp_path, net):
    stand = _make.mail_stand(tmp_path, net=net)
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
    assert st.api.box() is None
    assert st.api.last_check().state == "none"
    assert st.api.resume_where().address == ""
    err = _refusal(st.api.send_test)
    assert (err.name, err.data.get("why")) == ("failed", "no_box")
    err = _refusal(st.api.send, "copy", "DUMMY", "DUMMY", [])
    assert err.data.get("why") == "no_box"
    err = _refusal(st.api.check)
    assert err.data.get("why") == "no_box"
    assert st.api.unread_take() == [], "без ящика непрочитанное — не пусто"


def test_put_stores_the_box_and_uses_its_credentials_to_send(st, net):
    saved = draft()
    box = st.api.put(saved)
    assert st.api.box() == box
    _no_password(box, st.api.box())
    assert (box.login, box.smtp_port) == (LOGIN, 587)
    assert st.api.send_test() is True
    (sent,) = net.sent()
    assert sent["box"] == saved, "отправка не использует записанный ящик"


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


def test_the_box_that_passed_the_check_just_now_is_stored_as_checked(st):
    st.api.check(draft())
    assert st.api.last_check().state == "none", "проверка до записи — не о записанном ящике"
    st.api.put(draft())
    mark = st.api.last_check()
    assert mark.state == "ok" and mark.at is not None
    st.api.put(draft())
    assert st.api.last_check().state == "none", "одна проверка — одна запись"


@pytest.mark.parametrize("other", [{"password": "DUMMY-other-word"}, {"smtp_port": 465}, {"login": "other@example.org"}])
def test_a_check_of_another_box_does_not_vouch_for_the_stored_one(st, other):
    st.api.check(draft())
    st.api.put(draft(**other))
    assert st.api.last_check().state == "none"


def test_a_settings_failure_midway_leaves_no_password_at_the_old_servers(st, net):
    """Серверы — файл настроек, учётная запись — база: запись настроек отказала посередине — ящик без
    пароля, а не новый пароль при прежних серверах (письмо понесло бы его прежнему провайдеру)."""
    st.api.put(draft())
    real = st.conf.put

    def put(decl, value):
        if decl is mail_model.SMTP_HOST:
            raise OSError("DUMMY: settings file not written")
        real(decl, value)
    st.conf.put = put
    with pytest.raises(OSError):
        st.api.put(draft(password="DUMMY-new-5678", imap_host="imap.example.net", smtp_host="smtp.example.net"))
    assert st.api.box() is None, "ящик остался при прежних серверах"
    err = _refusal(st.api.send_test)
    assert (err.name, err.data.get("why")) == ("failed", "no_box")
    assert net.sent() == []


def test_a_settings_file_that_cannot_be_written_leaves_the_working_box(st, net, monkeypatch):
    """Файл настроек сломан руками, не записано ничего: «не сохранено» — значит, прежний ящик по-прежнему шлёт письма."""
    from awgbot.agent.kernel.errors import ConfUnwritable
    st.api.put(draft())
    box = st.api.box()

    def broken(_decl, _value):
        raise ConfUnwritable("agent/mail.yaml", 2)
    monkeypatch.setattr(st.conf, "put", broken)
    with pytest.raises(ConfUnwritable):
        st.api.put(draft(login="new@example.net", password="DUMMY-new-5678", imap_host="imap.example.net"))
    assert st.api.box() == box and box is not None
    st.api.send_test()
    assert len(net.sent()) == 1, "работавший ящик остался без пароля"


def test_a_new_box_keeps_the_code_address_already_set(st):
    st.api.put(draft())
    st.api.put(draft(login="other@example.org"))
    assert st.api.resume_where().address == LOGIN, "смена ящика переписала заданный адрес для кода"
    st.conf.put(mail_model.RESUME_ADDRESS, "codes@example.org")
    st.api.put(draft(login="third@example.org"))
    assert st.api.resume_where().address == "codes@example.org", "смена ящика переписала заданный адрес для кода"


def test_an_empty_code_address_is_filled_with_the_new_login(st):
    st.api.put(draft())
    st.conf.put(mail_model.RESUME_ADDRESS, "")
    st.api.put(draft(login="other@example.org"))
    assert st.conf.get(mail_model.RESUME_ADDRESS) == "other@example.org", "пустой адрес для кода не заполнен логином"


def test_forget_removes_the_box_and_says_if_there_was_one(st, net):
    st.api.put(draft())
    assert st.api.forget() is True
    assert st.api.box() is None and st.api.last_check().state == "none"
    assert st.api.forget() is False
    err = _refusal(st.api.send_test)
    assert (err.name, err.data.get("why")) == ("failed", "no_box")
    assert net.sent() == []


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


def test_an_attachment_from_the_backups_goes_with_its_name_and_content(tmp_path, net):
    copies = tmp_path / "backups"
    copies.mkdir()
    copy = copies / "awg-DUMMY.tar.gz"
    copy.write_bytes(b"DUMMY-copy")
    st = _make.mail_stand(tmp_path, net=net, copies=copies)
    st.api.put(draft())
    assert st.api.send("copy", "DUMMY", "DUMMY", [str(copy)]) is True
    (sent,) = net.sent()
    assert sent["files"] == (("awg-DUMMY.tar.gz", b"DUMMY-copy"),), "резервная копия ушла не тем вложением"


def test_without_the_backups_folder_named_no_file_is_attached(tmp_path, net):
    stray = tmp_path / "awg-DUMMY.tar.gz"
    stray.write_bytes(b"DUMMY")
    st = _make.mail_stand(tmp_path, net=net)
    st.api.put(draft())
    err = _refusal(st.api.send, "copy", "DUMMY", "DUMMY", [str(stray)])
    assert (err.name, err.data.get("why")) == ("failed", "no_file") and net.sent() == []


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
    (call,) = net.sent()
    assert call["to"] == "a@example.org", "ответ ушёл не отправителю письма"


def test_reply_to_a_letter_not_of_the_last_take_is_not_sent(st, net):
    """Ответ — только отправителю письма из последней выдачи: адрес из чужого письма ответом не станет."""
    from awgbot.agent.notify.mail.model import Letter
    st.api.put(draft())
    assert st.api.reply(Letter(n=1, subject="CODE-DUMMY1", sender="x@example.org"), "resumed", "DUMMY", "DUMMY") \
        is False
    assert net.sent() == []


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


# ── письмо по событию: порт Mailer ─────────────────────────────────

@pytest.fixture
def on(tmp_path, net):
    """Установка с интерфейсом, аварии на e-mail включены: письмо по событию пробуется."""
    return _make.mail_stand(tmp_path, net=net, settings={mail_model.FALLBACK.key: True})


def test_with_the_mail_fallback_off_a_letter_by_event_does_not_go(st, net):
    st.api.put(draft())
    assert _make.mailer_of(st).alert("DUMMY", "") is False, "письмо по событию при выключенных авариях"
    assert net.calls == []


def test_a_letter_by_event_carries_the_words_given_by_the_queue(on, net):
    on.api.put(draft())
    mailer = _make.mailer_of(on)
    assert mailer.alert("DUMMY-event", "") is True
    (sent,) = net.sent()
    assert "DUMMY-event" in sent["body"], "письмо по событию не несёт слов события"
    assert sent["subject"].strip()


def test_a_letter_that_did_not_go_answers_no_so_the_queue_retries(on, net):
    on.api.put(draft())
    net.fail = _make.NetFail("unreachable", "DUMMY")
    assert _make.mailer_of(on).alert("DUMMY", "") is False, \
        "неушедшее письмо отвечено «ушло» — очередь не повторит"


def test_a_letter_by_event_without_a_box_does_not_go(on, net):
    assert _make.mailer_of(on).alert("DUMMY", "") is False
    assert net.calls == []


def test_a_letter_late_by_its_term_says_when_the_event_was(on, net):
    on.api.put(draft())
    _make.mailer_of(on).alert("DUMMY", "2026-01-15T12:00:00+03:00")
    _make.mailer_of(on).alert("DUMMY", "")
    late, now = net.sent()
    assert late["body"] != now["body"], "письмо по сроку не говорит, когда было событие"
    assert "2026-01-15T12:00:00+03:00" in late["body"], "поставщику слов не передан момент события"


# ── замечание при запуске: автопроверка ящика ────────────────────────────────

def test_a_box_that_does_not_let_in_is_a_start_remark_when_the_resume_by_mail_is_on(st, net):
    st.api.put(draft())
    net.fail = _make.NetFail("login", f"535 auth failed for {LOGIN} with {PASSWORD}")
    (remark,) = st.remarks()
    assert (remark.code, remark.data.get("check")) == ("mail_resume_broken", "login"), \
        "ящик для писем с кодом не впускает, а замечания при запуске нет"
    assert "535" in str(remark.data.get("said"))
    _no_password(remark)
    assert st.api.last_check().state == "fail", "итог автопроверки не запомнен"


def test_a_box_that_lets_in_gives_no_remark(st, net):
    st.api.put(draft())
    assert st.remarks() == ()
    assert net.ops() == ["check"] and st.api.last_check().state == "ok"


@pytest.mark.parametrize("box, resume", [(False, True), (True, False)])
def test_without_a_box_or_with_the_resume_by_mail_off_the_box_is_not_checked_at_start(tmp_path, net, box, resume):
    st = _make.mail_stand(tmp_path, net=net, settings={mail_model.RESUME_ON.key: resume})
    if box:
        st.api.put(draft())
    net.fail = _make.NetFail("unreachable", "DUMMY")
    assert st.remarks() == () and net.calls == [], "ящик проверен на старте, хотя выход письмом не нужен"


# ── правила договора ─────────────────────────────────────────────────────────

def test_the_password_is_a_secret_on_the_way_in():
    from typing import get_type_hints
    from awgbot.proto.types import Hidden
    meta = get_type_hints(Draft, include_extras=True)["password"].__metadata__
    assert any(isinstance(m, Hidden) for m in meta), "пароль ящика идёт в журнал действий"


def test_module_operations_are_not_on_the_wire():
    from awgbot.agent.access.model import rule_of
    from awgbot.agent.notify.mail import api as mail_api
    for op in ("fallback_on", "send", "unread_take", "reply"):
        r = rule_of(getattr(mail_api.Api, op))
        assert r is not None and r.roles == frozenset() and not r.anyone, f"{op} виден с провода"


def test_the_contract_does_not_expose_mailbox_credentials():
    from awgbot.agent.notify.mail import api as mail_api
    from awgbot.proto.ops import ops_of

    assert not hasattr(mail_api.Api, "secret")
    assert "notify.mail.secret" not in ops_of(mail_api.Api, "notify.mail")
    assert all("secret" not in served for served in mail_api.SERVED.values())


def test_forget_switches_the_mail_fallback_off_with_the_box(tmp_path, net):
    """Оставшийся тумблер сверка файлов назвала бы правкой, которую не приняла, — и повторяла бы на каждом старте."""
    st = _make.mail_stand(tmp_path, net=net, settings={mail_model.FALLBACK.key: True})
    st.api.put(draft())
    st.api.forget()
    assert (mail_model.FALLBACK.key, False) in st.conf.puts
