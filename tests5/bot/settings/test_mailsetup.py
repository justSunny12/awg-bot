"""Мастер почтового ящика: адрес, серверы известного провайдера или по одному, порт голого имени, пароль, проверка входа
и запись, «изменить» у ответа, второе, ради чего начинали (аварии и копии на e-mail), возврат туда, откуда начали.

Цена ошибки: пароль остаётся в чате, данных диалога или журнале; ящик записан без удачного входа или вход «не прошёл»,
когда исход неизвестен; два сообщения подряд — две проверки; новый адрес оставляет серверы прежнего домена; ящик
подключён, а человек слышит «не вышло»; ответ сервера или адрес с разметкой ломают экран.
"""
from __future__ import annotations

import asyncio
import dataclasses
from typing import Any

import pytest

from awgbot.agent.notify.mail.model import PROVIDERS, Checked
from awgbot.bot import errors
from awgbot.bot.callbacks import CancelCB, SetCB
from awgbot.bot.states import EmailSetup
from awgbot.render import chat
from awgbot.render.settings import mailsetup as words
from awgbot.render.settings import terms
from tests5.bot.profiles import _card
from tests5.bot.settings._stand import MAILBOX, UID, stand

GONE = (chat.STALE_MENU, False)          # ни один маршрут не разбирает: ответ устаревшей кнопки
OK = Checked(ok=True, why="", said="")
SECRET = "DUMMY pass word"               # пробелы внутри — часть пароля
FALLBACK, CHANNEL = "notifications.email_fallback", "app.scheduler.backup_channel"


def setup(val: str = "") -> SetCB:
    return SetCB(sec="email", act="do", key="setup", val=val)


def redo(at: str) -> SetCB:
    return SetCB(sec="email", act="do", key="setup_redo", val=at)


def mailbox(h, *, check: Checked = OK) -> Any:
    mail = h.modules["notify.mail"]
    mail.answer_with("provider", lambda address: PROVIDERS.get(address.rsplit("@", 1)[-1].lower()))
    mail.answer("check", check).answer("put", MAILBOX)
    return mail


async def step(h) -> str | None:
    return await h.dp.fsm.get_context(bot=h.s.bot, chat_id=UID, user_id=UID).get_state()


async def memory(h) -> dict[str, Any]:
    return await h.dp.fsm.get_context(bot=h.s.bot, chat_id=UID, user_id=UID).get_data()


async def send(h, text: str) -> int:
    """Сообщение человека; ответ — его номер."""
    u = h.s.says(UID, text)
    await h.dp.feed_update(h.s.bot, u)
    return int(u.message.message_id)


def deleted(h) -> set[int]:
    """Удалённые по одному: так бот убирает присланный секрет (`tidy.forget_secret`)."""
    return {int(m.message_id) for m in h.s.tg.sent if m.__api_method__ == "deleteMessage"}


def fields(v: Any) -> dict[str, Any]:
    return dict(v) if isinstance(v, dict) else dataclasses.asdict(v)


async def own_servers(h) -> None:
    """Незнакомый домен: адрес, IMAP одной строкой, SMTP голым именем и его порт."""
    for said in ("admin@example.org", "imap.example.org:993", "smtp.example.org", "465"):
        await h.say(said)


async def test_a_known_provider_sets_its_servers_and_asks_the_password_with_its_hint(sockdir):
    async with stand(sockdir) as h:
        mail = mailbox(h)
        await h.press(setup())
        assert await step(h) == EmailSetup.address.state and "setup_redo" not in h.shown
        await h.say("admin@gmail.com")
        assert mail.calls_of("provider") == [{"address": "admin@gmail.com"}]
        assert await step(h) == EmailSetup.password.state
        assert "imap.gmail.com:993" in h.shown and "smtp.gmail.com:587" in h.shown and "App passwords" in h.shown


async def test_an_unknown_domain_asks_the_servers_one_by_one_and_a_bare_name_its_port(sockdir):
    async with stand(sockdir) as h:
        mailbox(h)
        await h.press(setup())
        got = []
        for said in ("admin@example.org", "imap.example.org:993", "smtp.example.org", "465"):
            await h.say(said)
            got.append(await step(h))
        assert got == [s.state for s in (EmailSetup.imap_host, EmailSetup.smtp_host, EmailSetup.smtp_port,
                                         EmailSetup.password)]
        assert "imap.example.org:993" in h.shown and "smtp.example.org:465" in h.shown and "App passwords" not in h.shown


async def test_the_password_is_checked_then_the_box_written_and_never_kept(sockdir, caplog):
    async with stand(sockdir) as h:
        mail = mailbox(h)
        await h.press(setup())
        await own_servers(h)
        mid = await send(h, f"  {SECRET}  ")
        want = {"login": "admin@example.org", "password": SECRET, "imap_host": "imap.example.org", "imap_port": 993,
                "smtp_host": "smtp.example.org", "smtp_port": 465}
        assert [fields(c["draft"]) for c in mail.calls_of("check")] == [want]
        assert [fields(c["draft"]) for c in mail.calls_of("put")] == [want]
        assert mid in deleted(h) and await step(h) is None and "set:email:do:check:" in _card.datas(h.shown)
        assert not [b for b in _card.bodies(h.s) if SECRET in b] and SECRET not in caplog.text
        assert SECRET not in repr(await memory(h)) and h.written == []


@pytest.mark.parametrize("got,shown", [
    (Checked(ok=False, why="login", said="IMAP: <auth> отказ"), "IMAP: &lt;auth&gt; отказ"),
    (Checked(ok=False, why="unreachable", said=""), "почтовый сервер не отвечает")])
async def test_a_failed_login_writes_nothing_and_keeps_the_password_asked(sockdir, got, shown):
    async with stand(sockdir) as h:
        mail = mailbox(h, check=got)
        await h.press(setup())
        await own_servers(h)
        await h.say(SECRET)
        assert mail.calls_of("put") == [] and await step(h) == EmailSetup.password.state
        assert shown in h.shown and "<auth>" not in h.shown
        mail.reset("check").answer("check", OK)
        await h.say(SECRET)
        assert len(mail.calls_of("check")) == 2 and len(mail.calls_of("put")) == 1


async def test_two_passwords_at_once_check_the_login_once(sockdir):
    async with stand(sockdir) as h:
        mail = mailbox(h)
        await h.press(setup())
        await h.say("admin@gmail.com")
        mids = await asyncio.gather(send(h, SECRET), send(h, SECRET))
        assert len(mail.calls_of("check")) == 1 and len(mail.calls_of("put")) == 1 and set(mids) <= deleted(h)


@pytest.mark.parametrize("ready,said,stays", [
    ((), "не адрес", EmailSetup.address), ((), "box@example", EmailSetup.address),
    (("admin@example.org",), "imap.example.org:0", EmailSetup.imap_host),
    (("admin@example.org",), "imap:993", EmailSetup.imap_host),
    (("admin@example.org", "imap.example.org"), "99999", EmailSetup.imap_port),
    (("admin@example.org", "imap.example.org:993"), "smtp example.org", EmailSetup.smtp_host),
    (("admin@gmail.com",), "   ", EmailSetup.password), (("admin@gmail.com",), "x" * 257, EmailSetup.password)])
async def test_an_answer_that_does_not_fit_is_asked_again(sockdir, ready, said, stays):
    async with stand(sockdir) as h:
        mail = mailbox(h)
        await h.press(setup())
        for answer in ready:
            await h.say(answer)
        asked = len(mail.calls_of("provider"))
        mid = await send(h, said)
        assert await step(h) == stays.state and "⚠️" in h.shown
        assert len(mail.calls_of("provider")) == asked and mail.calls_of("check") == []
        assert stays != EmailSetup.password or mid in deleted(h), "негодный пароль тоже не остаётся в чате"


async def test_change_returns_to_its_question_and_a_new_address_resets_the_servers(sockdir):
    async with stand(sockdir) as h:
        mailbox(h)
        await h.press(setup())
        await own_servers(h)
        await h.press(redo("imap"))
        assert await step(h) == EmailSetup.imap_host.state
        await h.say("mail.example.org:143")
        assert await step(h) == EmailSetup.password.state
        assert "mail.example.org:143" in h.shown and "smtp.example.org:465" in h.shown
        await h.press(redo("address"))
        await h.say("box@example.net")
        assert await step(h) == EmailSetup.imap_host.state and "mail.example.org" not in h.shown


async def test_a_new_address_of_a_known_provider_replaces_the_typed_servers(sockdir):
    async with stand(sockdir) as h:
        mailbox(h)
        await h.press(setup())
        await own_servers(h)
        await h.press(redo("address"))
        await h.say("box@icloud.com")
        assert await step(h) == EmailSetup.password.state
        assert "imap.mail.me.com:993" in h.shown and "imap.example.org" not in h.shown


@pytest.mark.parametrize("val,written", [("notify", [(FALLBACK, "true")]), ("backup", [(CHANNEL, "email")]), ("email", [])])
async def test_what_the_wizard_was_begun_for_comes_after_the_box(sockdir, val, written):
    async with stand(sockdir) as h:
        mail = mailbox(h)
        await h.press(setup(val))
        await h.say("admin@gmail.com")
        await h.say(SECRET)
        assert len(mail.calls_of("put")) == 1 and h.written == written


@pytest.mark.parametrize("name,data,said", [("failed", {"why": "unwritable", "file": "agent/mail.yaml", "line": 3},
                                              terms.unwritable("agent/mail.yaml", 3)),
                                            ("timeout", {}, errors.said("timeout"))])
async def test_the_second_thing_not_done_still_says_the_box_is_connected(sockdir, name, data, said):
    async with stand(sockdir) as h:
        mail = mailbox(h)
        h.settings.reset("set").refuse("set", name, data)
        await h.press(setup("notify"))
        await h.say("admin@gmail.com")
        await h.say(SECRET)
        unsure = name == "timeout"
        assert len(mail.calls_of("put")) == 1 and await step(h) is None
        assert words.alerts_off(said, unsure)[:20] in h.shown and said in h.shown


async def test_a_box_not_written_keeps_the_password_asked(sockdir):
    async with stand(sockdir) as h:
        mail = mailbox(h)
        mail.reset("put").refuse("put", "failed", {"why": "unwritable"})
        await h.press(setup())
        await h.say("admin@gmail.com")
        await h.say(SECRET)
        assert await step(h) == EmailSetup.password.state and terms.unwritable("", 0) in h.shown


async def test_an_unknown_outcome_of_the_check_is_not_a_failed_login(sockdir):
    async with stand(sockdir) as h:
        mail = mailbox(h)
        mail.reset("check").refuse("check", "timeout", {})
        await h.press(setup())
        await h.say("admin@gmail.com")
        await h.say(SECRET)
        assert mail.calls_of("put") == [] and await step(h) == EmailSetup.password.state
        *_, prompt, said = _card.bodies(h.s)            # приглашение на месте, отказ говорит вход
        assert said == errors.line("timeout") and words.failed("x", "")[:15] not in prompt
        assert CancelCB(kind="set_email").pack() in _card.datas(prompt)
        mail.reset("check").answer("check", OK)
        await h.say(SECRET)
        assert len(mail.calls_of("put")) == 1


@pytest.mark.parametrize("data", [redo("imap"), redo("password")])
async def test_change_of_a_closed_wizard_or_of_a_step_not_offered_is_stale(sockdir, data):
    async with stand(sockdir) as h:
        mailbox(h)
        if data.val == "password":
            await h.press(setup())
        await h.press(data)
        assert h.answers[-1] == GONE


@pytest.mark.parametrize("val,home", [("", "email"), ("zzz", "email"), ("email", "email"), ("notify", "notify"),
                                      ("backup", "backup")])
async def test_cancel_leads_where_the_wizard_began(sockdir, val, home):
    async with stand(sockdir) as h:
        mailbox(h)
        await h.press(setup(val))
        assert CancelCB(kind=f"set_{home}").pack() in _card.datas(h.shown)


async def test_the_connected_box_and_a_typed_address_are_escaped(sockdir):
    async with stand(sockdir) as h:
        mail = mailbox(h)
        mail.reset("box").answer("box", dataclasses.replace(MAILBOX, login="a<b>@example.org"))
        await h.press(setup())
        assert "a&lt;b&gt;@example.org" in h.shown and "a<b>" not in h.shown
        await h.say("c<d>@example.org")
        assert "c&lt;d&gt;@example.org" in h.shown and "c<d>" not in h.shown
