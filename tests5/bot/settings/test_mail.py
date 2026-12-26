"""«✉️ E-mail»: ящик и итог его входа, проверка и тест-письмо, отключение почты вопросом, адрес для кода, опрос ящика и
длина кода выбором слоем.

Цена ошибки: администратор видит «проверен», а вход не прошёл; неудачная проверка сказана как сбой бота; почта стёрта
вторым касанием или без вопроса; «↩️ Сам ящик» молча пишет поверх; кнопка прежнего выпуска перебирает опрос по кругу;
ответ почтового сервера с разметкой ломает экран.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.backups.model import CHANNEL
from awgbot.agent.notify.mail.model import Box, CheckMark, Checked, ResumeWhere
from awgbot.bot import errors
from awgbot.bot.callbacks import CancelCB, SetCB
from awgbot.proto.types import Moment
from awgbot.render import chat
from awgbot.render.textfmt.atoms import Toast
from tests5.bot.profiles import _card
from tests5.bot.settings._stand import MAILBOX, stand

BOX = MAILBOX
AT = Moment("2026-11-05T14:05:00+03:00")
POLL, CODE, ADDRESS = "email.poll_interval_sec", "email.resume_code_len", "email.resume_address"
STALE = (Toast.stale, True)              # обработчик раздела: кнопка с тем, чего уже не предлагают
GONE = (chat.STALE_MENU, False)          # ни один маршрут не разбирает: ответ устаревшей кнопки


def do(key: str) -> SetCB:
    return SetCB(sec="email", act="do", key=key)


def boxed(h, *, mark: CheckMark = CheckMark("ok", AT, ""), on: bool = True, address: str = BOX.login, box: Box = BOX) -> None:
    mail = h.modules["notify.mail"]
    mail.reset("box").answer("box", box).reset("last_check").answer("last_check", mark)
    mail.reset("resume_where").answer("resume_where", ResumeWhere(on, address))


async def test_without_a_box_only_connecting_is_offered(sockdir):
    async with stand(sockdir) as h:
        h.modules["notify.mail"].reset("box").answer("box", None)
        await h.press(SetCB(sec="email"))
        datas = _card.datas(h.shown)
        assert "Ящик не подключён" in h.shown and "set:email:do:setup:email" in datas
        assert not [d for d in datas if d.startswith(("set:email:toggle", "set:email:do:check", "set:email:do:test"))]


async def test_a_box_shows_its_servers_the_last_login_and_the_way_out_of_a_pause(sockdir):
    async with stand(sockdir, **{POLL: "300", CODE: "12"}) as h:
        boxed(h)
        await h.press(SetCB(sec="email"))
        shown, datas = h.shown, _card.datas(h.shown)
        assert "imap.example.org:993" in shown and "smtp.example.org:465" in shown and "<tg-time" in shown
        assert "раз в 5 мин" in shown and "12 символов" in shown
        assert {"set:email:do:check:", "set:email:do:test:", "set:email:do:forget:", "set:email:do:setup:email",
                "set:email:toggle:email.resume_enabled:off", f"set:email:edit:{ADDRESS}:", f"set:email:pick:{POLL}:",
                f"set:email:pick:{CODE}:"} <= set(datas)


async def test_the_way_out_switched_off_hides_its_rows(sockdir):
    async with stand(sockdir) as h:
        boxed(h, on=False)
        await h.press(SetCB(sec="email"))
        datas = _card.datas(h.shown)
        assert "set:email:toggle:email.resume_enabled:on" in datas
        assert not [d for d in datas if d.startswith(("set:email:edit", "set:email:pick"))]


@pytest.mark.parametrize("mark,said,dated", [
    (CheckMark("ok", None, ""), "🟢 проверен", False),
    (CheckMark("fail", AT, "IMAP: <auth> отказ"), "🔴 IMAP: &lt;auth&gt; отказ", False),
    (CheckMark("fail", AT, ""), "🔴 проверка не прошла", False),
    (CheckMark("none", None, ""), "🟡 ещё не проверялся", False)])
async def test_the_login_row_names_the_last_check_and_escapes_the_server(sockdir, mark, said, dated):
    async with stand(sockdir) as h:
        boxed(h, mark=mark, box=replace(BOX, login="a<b>@example.org"))
        await h.press(SetCB(sec="email"))
        assert said in h.shown and ("<tg-time" in h.shown) is dated
        assert "a&lt;b&gt;@example.org" in h.shown and "a<b>" not in h.shown


@pytest.mark.parametrize("got,toast", [
    (Checked(ok=True, why="", said=""), "Вход по IMAP и SMTP прошёл"),
    (Checked(ok=False, why="login", said="IMAP: <auth> отказ"), "⚠️ Вход не прошёл: IMAP: <auth> отказ"),
    (Checked(ok=False, why="unreachable", said=""), "⚠️ Вход не прошёл: почтовый сервер не отвечает")])
async def test_a_check_is_an_answer_even_when_the_login_fails(sockdir, got, toast):
    async with stand(sockdir) as h:
        boxed(h)
        h.modules["notify.mail"].answer("check", got)
        await h.press(do("check"))
        assert h.answers == [(toast, False)] and len(h.modules["notify.mail"].calls_of("check")) == 1
        assert "set:email:do:check:" in _card.datas(h.shown)


async def test_a_check_with_an_unknown_outcome_is_not_said_to_have_failed(sockdir):
    async with stand(sockdir) as h:
        boxed(h)
        h.modules["notify.mail"].refuse("check", "timeout", {})
        await h.press(do("check"))
        [(said, alert)] = h.answers
        assert said == errors.toast("timeout") and alert and "не прошёл" not in said


@pytest.mark.parametrize("refusal,said", [
    ({"why": "send", "check": "refused", "detail": "SMTP 535 <bad>"}, "Тест-письмо не ушло: SMTP 535 <bad>"),
    ({"why": "send", "check": "tls", "detail": ""},
     "Тест-письмо не ушло: защищённое соединение с почтовым сервером не установлено")])
async def test_a_test_letter_that_did_not_go_is_refused_in_words(sockdir, refusal, said):
    async with stand(sockdir) as h:
        boxed(h)
        h.modules["notify.mail"].refuse("send_test", "failed", refusal)
        await h.press(do("test"))
        assert h.answers == [(said, True)] and "set:email:do:test:" in _card.datas(h.shown)


async def test_a_test_letter_that_went_says_so(sockdir):
    async with stand(sockdir) as h:
        boxed(h)
        h.modules["notify.mail"].answer("send_test", True)
        await h.press(do("test"))
        assert h.answers == [("Письмо ушло — проверь входящие", False)]


@pytest.mark.parametrize("key,op", [("check", "check"), ("test", "send_test")])
async def test_a_box_gone_meanwhile_rereads_the_section_without_words(sockdir, key, op):
    async with stand(sockdir) as h:
        h.modules["notify.mail"].reset("box").answer("box", None).refuse(op, "failed", {"why": "no_box"})
        await h.press(do(key))
        assert h.answers == [("", False)] and "Ящик не подключён" in h.shown


async def test_forgetting_asks_first_and_the_second_touch_is_stale(sockdir):
    async with stand(sockdir) as h:
        boxed(h)
        mail = h.modules["notify.mail"]
        mail.answer("forget", True)
        await h.press(do("forget"))
        assert "Отключить почту?" in h.shown and mail.calls_of("forget") == []
        assert {"set:email:do:forget!:", CancelCB(kind="set_email").pack()} <= set(_card.datas(h.shown))
        mail.reset("box").answer("box", None)
        await h.press(do("forget!"))
        await h.press(do("forget!"))
        assert len(mail.calls_of("forget")) == 1
        assert h.answers[-2:] == [("✅ Почта отключена", False), GONE]
        assert "Ящик не подключён" in h.shown


async def test_forgetting_without_the_question_is_stale(sockdir):
    async with stand(sockdir) as h:
        boxed(h)
        await h.press(do("forget!"))
        assert h.answers == [GONE] and h.modules["notify.mail"].calls_of("forget") == []


@pytest.mark.parametrize("stored,written,toast", [("codes@example.org", [(ADDRESS, "")], "Адрес для кода — сам ящик"),
                                                  (None, [], "Код и так приходит на сам ящик"),
                                                  ("Admin@Example.org", [], "Код и так приходит на сам ящик")])
async def test_the_box_itself_as_the_address_writes_only_when_there_is_another(sockdir, stored, written, toast):
    conf = {} if stored is None else {ADDRESS: stored}
    async with stand(sockdir, **conf) as h:
        boxed(h, address=stored or BOX.login)
        await h.press(SetCB(sec="email", act="edit", key=ADDRESS))
        assert "↩️ Сам ящик" in h.shown and await h.waiting()
        await h.press(do("resume_self"))
        assert h.written == written and h.answers[-1] == (toast, False) and not await h.waiting()


async def test_the_box_itself_not_written_says_why_and_keeps_the_input(sockdir):
    async with stand(sockdir, **{ADDRESS: "codes@example.org"}) as h:
        boxed(h, address="codes@example.org")
        await h.press(SetCB(sec="email", act="edit", key=ADDRESS))
        h.settings.reset("set").refuse("set", "failed", {"why": "unwritable"})
        await h.press(do("resume_self"))
        assert h.answers[-1][1] and "Не сохранено" in h.answers[-1][0] and await h.waiting()


async def test_an_address_the_owner_refuses_is_asked_again(sockdir):
    async with stand(sockdir) as h:
        boxed(h)
        await h.press(SetCB(sec="email", act="edit", key=ADDRESS))
        h.settings.reset("set").refuse("set", "failed", {"why": "address"})
        await h.say("не адрес")
        assert "Не похоже на адрес почты" in h.shown and await h.waiting()


@pytest.mark.parametrize("key,stored,word,shown,toast", [
    (POLL, "60", "900", "раз в 15 мин", "Опрос ящика: раз в 1 мин → раз в 15 мин"),
    (POLL, "90", "300", "раз в 5 мин", "Опрос ящика: раз в 90 с → раз в 5 мин"),
    (CODE, "8", "6", "6 символов", "Длина кода: 8 → 6")])
async def test_a_pick_opens_its_layer_and_writes_the_chosen_word(sockdir, key, stored, word, shown, toast):
    async with stand(sockdir, **{key: stored}) as h:
        boxed(h)
        await h.press(SetCB(sec="email", act="pick", key=key))
        assert h.written == [] and f"set:email:pick:{key}:{word}" in _card.datas(h.shown)
        await h.press(SetCB(sec="email", act="pick", key=key, val=word))
        assert h.written == [(key, word)] and h.answers[-1] == (toast, False) and shown in h.shown


async def test_a_poll_written_by_hand_not_in_minutes_is_shown_in_seconds(sockdir):
    async with stand(sockdir, **{POLL: "90"}) as h:
        boxed(h)
        await h.press(SetCB(sec="email"))
        assert "раз в 90 с" in h.shown and "1 мин" not in h.shown


@pytest.mark.parametrize("data,said", [(f"set:email:cycle:{POLL}:", GONE), (f"set:email:cycle:{CODE}:", GONE),
                                       (f"set:email:pick:{POLL}:120", STALE), ("set:email:toggle:email.resume_enabled:", STALE)])
async def test_buttons_of_the_former_release_and_words_not_offered_are_stale(sockdir, data, said):
    """Действия, которого больше нет, не разбирает ни один маршрут — ответ устаревшей кнопки; слово, которого кнопка
    не вправе нести, отвергает обработчик раздела."""
    async with stand(sockdir) as h:
        boxed(h)
        await h.press(data)
        assert h.answers == [said] and h.written == []


async def test_the_way_out_switches_by_the_word_it_carries(sockdir):
    async with stand(sockdir) as h:
        boxed(h)
        await h.press(SetCB(sec="email", act="toggle", key="email.resume_enabled", val="off"))
        assert h.written == [("email.resume_enabled", "false")] and h.answers == [("Выход из паузы письмом: выкл", False)]


@pytest.mark.parametrize("was,written", [("email", [(CHANNEL.key, "telegram")]), ("telegram", [])])
async def test_forgetting_the_box_turns_the_copies_back_to_the_chat(sockdir, was, written):
    async with stand(sockdir, **{CHANNEL.key: was}) as h:
        boxed(h)
        h.modules["notify.mail"].answer("forget", True)
        await h.press(do("forget"))
        await h.press(do("forget!"))
        assert h.written == written
