"""Итог проверки ящика до записи (мастер почты) в шапке «✉️ E-mail».

Модуль почты запоминает итог проверки только записанного ящика; прежде шапка показывала последний ответ
сервера, каким бы ящиком ни входили. Неудачный итог мастера бот держит в данных диалога, и шапка берёт
его, пока отметка модуля не новее:
- отметки нет — итог мастера;
- отметка старше — итог мастера; новее или того же момента — отметка (проверка кнопкой после мастера);
- момент итога мастера не прочитать — отметка; момент отметки не прочитать — итог мастера;
- итога мастера нет или он не той формы — отметка как есть;
- шаг мастера: неудачный вход ничего не пишет и кладёт итог в данные диалога; удачный — пишет ящик,
  проверяет записанный и данных диалога не трогает.

Цена ошибки: шапка «🟢» над ящиком, который только что не принял пароль, — или «🔴» навсегда после
удачной проверки.
"""
from __future__ import annotations

import pytest

from awgbot.agent.notify.mail.model import Box, Checked
from awgbot.bot.screens import mail as mails
from tests.conftest import FakeState

pytestmark = pytest.mark.unit

HELD = ["fail", "2026-03-01T10:00:00+00:00", "IMAP: отказ"]


@pytest.mark.parametrize("last, want", [
    (("", "", ""), tuple(HELD)),
    (("ok", "2026-03-01T09:59:00+00:00", ""), tuple(HELD)),
    (("ok", "2026-03-01T14:59:00+05:00", ""), tuple(HELD)),          # в другом поясе — минутой раньше
    (("ok", "2026-03-01T10:00:00+00:00", ""), ("ok", "2026-03-01T10:00:00+00:00", "")),
    (("ok", "2026-03-01T10:00:01+00:00", ""), ("ok", "2026-03-01T10:00:01+00:00", "")),
    (("fail", "не момент", "x"), tuple(HELD)),
])
def test_the_header_takes_the_later_of_the_two(last, want):
    assert mails.latest(last, HELD) == want


@pytest.mark.parametrize("draft", [None, [], ["fail", "x"]])
def test_without_a_draft_result_the_mark_is_as_is(draft):
    last = ("ok", "2026-03-01T10:00:00+00:00", "")
    assert mails.latest(last, draft) == last


def test_an_unreadable_draft_moment_yields_to_the_mark():
    last = ("ok", "2026-03-01T10:00:00+00:00", "")
    assert mails.latest(last, ["fail", "не момент", "x"]) == last


async def test_the_draft_result_comes_from_the_dialog():
    st = FakeState()
    assert await mails.draft_of(None) is None and await mails.draft_of(st) is None
    await st.update_data(**{mails.DRAFT_CHECK: HELD})
    assert await mails.draft_of(st) == HELD


class _Mail:
    def __init__(self, ok: bool) -> None:
        self.ok, self.done = ok, []

    async def check(self, draft=None):
        self.done.append(("check", None if draft is None else draft.login))
        return Checked(ok=self.ok or draft is None, why="" if self.ok else "login", detail="" if self.ok else "отказ")

    async def put(self, draft):
        self.done.append(("put", draft.login))
        return Box(login=draft.login, imap_host=draft.imap_host, imap_port=draft.imap_port,
                   smtp_host=draft.smtp_host, smtp_port=draft.smtp_port)


DATA = {"email_address": "box@example.org", "imap_host": "imap.example.org", "imap_port": 993,
        "smtp_host": "smtp.example.org", "smtp_port": 587}


async def test_a_failed_login_writes_nothing_and_keeps_its_result_in_the_dialog():
    from types import SimpleNamespace
    mail, st = _Mail(ok=False), FakeState()
    note = await mails.connect(SimpleNamespace(mail=mail), st, DATA, "DUMMY")
    assert mail.done == [("check", "box@example.org")]
    held = await mails.draft_of(st)
    assert held[0] == "fail" and held[2] == "отказ" and mails._moment(held[1]) is not None
    assert note.startswith("⚠️ Ящик не подключён — вход не прошёл (отказ)")


async def test_a_good_login_is_written_and_checked_again():
    from types import SimpleNamespace
    mail, st = _Mail(ok=True), FakeState()
    note = await mails.connect(SimpleNamespace(mail=mail), st, DATA, "DUMMY")
    assert mail.done == [("check", "box@example.org"), ("put", "box@example.org"), ("check", None)]
    assert await st.get_data() == {}
    assert note == f"✅ Ящик <code>box@example.org</code> подключён\n{mails.CHECKED}"
