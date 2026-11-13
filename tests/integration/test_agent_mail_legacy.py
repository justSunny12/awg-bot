"""Модуль почты агента под прежним слоем: сборка у обеих ролей, порт
транспорта над `infra.mail` и `infra.email_resume`, такт писем с кодом выхода
из приостановки через прежний слой подписок.

Цена ошибки: у шлюза модуль почты с модулем подписок — шлюз читает ящик ради
кодов, которых у него не бывает; подмена транспорта, не дошедшая до модуля, —
тесты входят на настоящий почтовый сервер или проходят мимо кода; такт,
снявший приостановку, но потерявший уведомление, — пользователь не узнаёт,
что доступ вернулся.
"""
from __future__ import annotations

import imaplib

import pytest

from awgbot.agent.notify.mail.model import LOGIN, UNREACHABLE, Draft
from awgbot.domain.services import agentports_mail
from awgbot.infra import email_resume, mail
from awgbot.proto import events as ev
from tests import eventkit, eventto

pytestmark = pytest.mark.integration

BOX = Draft(login="box@example.org", password="DUMMY-mail-password", imap_host="imap.example.org", imap_port=993,
            smtp_host="smtp.example.org", smtp_port=587)


def _save(svc, box: Draft = BOX) -> None:
    svc.email_save(box.login, box.password, box.imap_host, box.imap_port, box.smtp_host, box.smtp_port)


class _Imap:
    """Ящик с непрочитанными письмами в INBOX; считает соединения."""
    opened = 0
    subjects: list[str] = []

    def __init__(self, *a, **k):
        type(self).opened += 1
        self._box = None

    def login(self, u, p):
        pass

    def select(self, box):
        if box != "INBOX":
            raise imaplib.IMAP4.error("no such mailbox")
        self._box = box
        return "OK", [b"1"]

    def search(self, charset, criterion):
        nums = b" ".join(str(i + 1).encode() for i in range(len(self.subjects)))
        return "OK", [nums]

    def fetch(self, num, spec):
        subject = self.subjects[int(num) - 1]
        return "OK", [(b"1 (BODY[HEADER] {}", f"Subject: {subject}\r\nFrom: user@example.org\r\n\r\n".encode())]

    def store(self, num, flag, val):
        pass

    def logout(self):
        pass


@pytest.fixture
def imap(monkeypatch):
    replies: list[str] = []
    _Imap.opened, _Imap.subjects = 0, []
    monkeypatch.setattr(mail.net4, "IMAP4_SSL4", _Imap)
    monkeypatch.setattr(email_resume, "send_success_reply", lambda acc, to: replies.append(to))
    _Imap.replies = replies
    return _Imap


# ── сборка ───────────────────────────────────────────────────────────────────

def test_the_server_mail_module_is_the_one_of_its_agent_with_the_subscription_port(services):
    m = agentports_mail.mail_of(services)
    assert m is services.agent.mail is agentports_mail.mail_of(services)
    assert m._resumer is agentports_mail.resumer_for(services)


def test_the_gateway_builds_the_mail_module_alone_without_subscriptions(tmp_path, imap):
    from awgbot.domain.gateway import GatewayServices
    from awgbot.infra.db import Database
    db = Database(str(tmp_path / "gw.db"))
    db.init_schema()
    try:
        gw = GatewayServices(db)
        m = agentports_mail.mail_of(gw)
        assert m is agentports_mail.mail_of(gw) and m._resumer is None
        # своя сборка агента у шлюза есть (идентичность, права), но почте она не нужна — и не собирается ради неё
        assert "agent" not in vars(gw), "почта шлюза собрала агента"
        assert not hasattr(gw.agent, "subscription") and not hasattr(gw.agent, "mail"), "у шлюза — модули сервера"
        _save(gw)
        assert gw.email_account().password == BOX.password and gw.email_resume_enabled()
        imap.subjects = ["DUMMYCODE"]
        assert gw.email_resume_poll() == [] and imap.opened == 0, "шлюз читает ящик ради кодов"
    finally:
        db.close()


# ── такт писем с кодом над прежним слоем подписок ────────────────────────────

def test_the_tick_lifts_the_pause_by_the_code_and_hands_over_the_notifications(services, imap, make_active_client):
    from awgbot.agent.blocks import ClientBlock
    cid = make_active_client("Vac", tg_id=555, period_kind="year").id
    services.add_device(cid, "phone")
    _save(services)
    assert services.email_resume_poll() == [] and imap.opened == 0, "ящик читали без живого кода"
    ok, _reserved, _notes, code = services.enter_pause(cid, 7)
    assert ok and code
    imap.subjects = ["WRONGCODE", code]
    assert services.email_resume_poll() == []                      # о снятой — событием, не уведомлением
    assert imap.opened == 1 and imap.replies == ["user@example.org"], "ответ — только на принятый код"
    told = eventkit.queued(services, ev.evt_subscription_resumed, "email_code")
    assert [tg for e in told for tg in eventto.accounts(services, e)] == [555], told
    assert not int(services.db.get_client(cid).block_reason) & int(ClientBlock.PAUSED)
    assert services.email_resume_poll() == [] and imap.opened == 1, "код одноразовый — ящик больше не читается"


def test_an_unreadable_box_in_the_tick_is_a_mail_error(services, monkeypatch):
    monkeypatch.setattr(services.db, "any_active_resume_code", lambda: True)

    def down(*a, **k):
        raise OSError("connection refused")
    monkeypatch.setattr(mail.net4, "IMAP4_SSL4", down)
    _save(services)
    with pytest.raises(mail.MailError) as e:
        services.email_resume_poll()
    assert "connection refused" in str(e.value)


# ── транспорт ────────────────────────────────────────────────────────────────

def test_the_transport_names_a_refused_login_and_an_unreachable_server(monkeypatch):
    t = agentports_mail.Transport()

    def refused(acc):
        raise mail.MailError("refused") from imaplib.IMAP4.error("auth")

    def down(acc):
        raise mail.MailError("down") from OSError("timeout")
    monkeypatch.setattr(mail, "check_smtp", lambda acc: None)
    monkeypatch.setattr(mail, "check_imap", refused)
    assert (t.check(BOX).why, t.check(BOX).detail) == (LOGIN, "refused")
    monkeypatch.setattr(mail, "check_imap", down)
    assert t.check(BOX).why == UNREACHABLE
    monkeypatch.setattr(mail, "check_imap", lambda acc: None)
    assert t.check(BOX).ok


def test_the_transport_attaches_files_by_name_and_only_when_there_are_any(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(mail, "send_mail", lambda acc, to, subject, body, **kw: calls.append((acc.password, kw)))
    path = tmp_path / "copy.tar.enc"
    path.write_bytes(b"\x00DUMMY")
    t = agentports_mail.Transport()
    assert t.send(BOX, BOX.login, "s", "b", []) is None
    assert t.send(BOX, BOX.login, "s", "b", [str(path)]) is None
    assert calls == [(BOX.password, {}), (BOX.password, {"attachments": [("copy.tar.enc", b"\x00DUMMY")]})]
    monkeypatch.setattr(mail, "send_mail", lambda *a, **kw: (_ for _ in ()).throw(mail.MailError("not sent")))
    assert t.send(BOX, BOX.login, "s", "b", []) == "not sent"
