"""Слова отказов почты и порта входа у бота — те же байты, что у прежних обёрток.

Таблица на образцах: каждый код (операция, причина) из `bot/texts/refusals/{mail,sshaccess}.py`
прогоняется через прежнюю обёртку (тест-письмо и проверка ящика, смена порта) над модулем, который
отказывает этим кодом, — её слова и слова бота совпадают; строка через `error_text` клиента агента —
тоже. Порт, о котором говорят «уже выбран» и «уже занят», модуль кладёт в данные отказа.

Отказ службы хоста при смене порта бот говорит общими словами («служба хоста не отвечает»), а не
сырым ответом порта, как прежняя обёртка: так у всех отказов `unavailable{via: core}`.

Цена ошибки: администратор, перешедший на раздел над агентом, слышит не то, что слышал вчера, —
или «внутреннюю ошибку» вместо причины.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from awgbot.agent.notify.mail.model import Draft
from awgbot.agent.sshaccess.model import BUSY, SAME, SSHD
from awgbot.bot import errors
from awgbot.bot.agent.refusal import tag
from awgbot.bot.texts import refusals
from awgbot.bot.texts.refusals import common
from awgbot.bot.texts.refusals import mail as mail_words
from awgbot.bot.texts.refusals import sshaccess as ssh_words
from awgbot.domain.mailmix import MailMixin
from awgbot.domain.services.sshaccess import SshAccessMixin
from awgbot.domain.services.types import ServiceError
from awgbot.infra.mail import MailError
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.types import Port

pytestmark = pytest.mark.unit

BOX = Draft(login="box@example.org", password="DUMMY", imap_host="imap.example.org", imap_port=Port(993),
            smtp_host="smtp.example.org", smtp_port=Port(587))
PORT = 2222


class _Mailbox:
    """Модуль почты глазами прежней обёртки: ящик есть или нет, письмо отвергается кодом."""

    def __init__(self, why: str, data: dict) -> None:
        self.why, self.data = why, data

    def draft(self):
        return None if self.why == "no_box" else BOX

    def deliver(self, *_a, **_k):
        raise ApiError("failed", {"why": self.why, **self.data})

    def check(self, draft=None):
        raise ApiError("failed", {"why": self.why, **self.data})


class _OldMail(MailMixin):
    def __init__(self, why: str, data: dict) -> None:
        self._stub = _Mailbox(why, data)

    @property
    def _mail(self):
        return self._stub


class _OldSsh(SshAccessMixin):
    def __init__(self, why: str, data: dict) -> None:
        def refuse(*_a, **_k):
            raise ApiError("failed", {"why": why, **data})

        def owner():
            return SimpleNamespace(kind="", where="", port=None, detail="", files=[])
        self.agent = SimpleNamespace(sshaccess=SimpleNamespace(port_change=refuse, port_busy=refuse, owner=owner))


def _old_mail_words(op: str, why: str, data: dict) -> str:
    old = _OldMail(why, data)
    if op == "notify.mail.check":
        ok, detail = old.email_check()
        assert not ok
        return detail
    with pytest.raises(MailError) as e:
        old.email_send_test()
    return str(e.value)


# данные отказа, которые модуль кладёт к причине
MAIL_DATA = {"no_box": {}, "send": {"detail": "SMTP 535 <bad> credentials"}}
SSH_DATA = {SAME: {"port": PORT}, BUSY: {"port": PORT, "by": "nginx"},
            SSHD: {"detail": "sshd -t: Bad configuration option"}}


@pytest.mark.parametrize("op, why", sorted(mail_words.WORDS))
def test_the_mail_words_of_the_bot_are_the_words_of_the_old_wrapper(op, why):
    data = MAIL_DATA[why]
    said = refusals.said("failed", {"why": why, **data}, op)
    assert said is not None and said.text == _old_mail_words(op, why, data)
    if op == "notify.mail.send_test":
        refused = tag(RemoteError("failed", {"why": why, **data}, via="agent"), op)
        assert errors.error_text(refused) == _old_mail_words(op, why, data)


@pytest.mark.parametrize("op, why", sorted(ssh_words.WORDS))
def test_the_port_words_of_the_bot_are_the_words_of_the_old_wrapper(op, why):
    data = SSH_DATA[why]
    with pytest.raises(ServiceError) as old:
        _OldSsh(why, data).ssh_port_change(PORT)
    said = refusals.said("failed", {"why": why, **data}, op)
    assert said is not None and said.text == str(old.value)
    refused = tag(RemoteError("failed", {"why": why, **data}, via="agent"), op)
    assert errors.error_html(refused) == errors.error_html(old.value)


def test_a_sshd_refusal_without_words_says_the_code_like_the_old_wrapper():
    with pytest.raises(ServiceError) as old:
        _OldSsh(SSHD, {}).ssh_port_change(PORT)
    assert refusals.said("failed", {"why": SSHD}, "sshaccess.port_change").text == str(old.value) == "failed"


def test_a_silent_host_service_at_the_port_change_is_the_common_words():
    refused = tag(RemoteError("unavailable", {"via": "core", "detail": "DUMMY-core-refusal"}, via="agent"),
                  "sshaccess.port_change")
    assert errors.error_line(refused) == common.CORE_DOWN


def test_both_areas_are_in_the_registry_and_each_code_has_one_area():
    keys = set(mail_words.WORDS) | set(ssh_words.WORDS)
    assert keys <= set(refusals.WORDS)
    assert not set(mail_words.WORDS) & set(ssh_words.WORDS)
