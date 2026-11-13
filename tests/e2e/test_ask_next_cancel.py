"""«✖️ Отмена» — только у последнего сообщения ввода (`common.ask_next`,
`common.reask`): переспрос и следующий шаг несут кнопку, с прежнего
сообщения (в том числе с приглашения на месте раздела) она снимается; id
последнего — в данных ввода (`ask_msg`).

Хендлеры зовутся напрямую (FakeMessage/FakeCallback/FakeState); снятие
кнопки видно в `fake_bot.records` как `("edit_markup", чат, id)`.

Цена ошибки: после пары неудачных вводов в чате несколько одинаковых
«✖️ Отмена», нижняя — у переспроса без кнопки, и человек нажимает верхнюю
под давно ушедшим вверх сообщением; переспрос без кнопки — из ввода не
выйти иначе, как через меню; сбой снятия кнопки (сообщение уже удалено)
ронял бы шаг ввода.
"""
from __future__ import annotations

import pytest

from awgbot.bot import keyboards as kb
from awgbot.bot import texts
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers import common
from awgbot.common import config
from tests.botagent import Thin
from tests.conftest import FakeCallback, FakeMessage, FakeState

pytestmark = pytest.mark.e2e
ADMIN = config.ADMIN_ID


def _admin(services) -> Thin:
    """Обработчик над агентом от администратора — агент знает его, как после старта службы."""
    services.ensure_admin_client()
    return Thin(services, config.ADMIN_ID, role="admin")


def _labels(markup):
    return [b.text for row in markup.inline_keyboard for b in row] if markup else []


def _stripped(fake_bot):
    """id сообщений, с которых снята клавиатура, по порядку."""
    return [r[2] for r in fake_bot.records if r[0] == "edit_markup"]


def _msg(fake_bot, text=""):
    return FakeMessage(text=text, chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)


# ── reask: три ветки ────────────────────────────────────────────────────────

async def test_reask_without_its_own_keyboard_takes_the_cancel_of_the_context(services, fake_bot):
    """Ввод открыт через ask_here (экран-контекст в данных): переспрос несёт
    «✖️ Отмена» этого экрана, с приглашения кнопка снята, `ask_msg` — переспрос."""
    nav = _msg(fake_bot)
    st = FakeState()
    await common.ask_here(FakeCallback(message=nav, user_id=ADMIN, bot=fake_bot), services, st, "Пришли число",
                          "subs", 3)
    assert (await st.get_data())["ask_msg"] == nav.message_id, "ask_here не запомнил приглашение"
    typed = _msg(fake_bot, "abc")
    sent = await common.reask(typed, services, st, "⚠️ Не понял")
    kind, text, markup = typed.sent[-1]
    assert (kind, text) == ("answer", "⚠️ Не понял")
    assert markup.model_dump() == kb.cancel_input("subs", 3).model_dump(), _labels(markup)
    assert _stripped(fake_bot) == [nav.message_id], "с приглашения кнопка не снята"
    assert (await st.get_data())["ask_msg"] == sent.message_id


async def test_reask_with_its_own_keyboard_uses_it(services, fake_bot):
    nav = _msg(fake_bot)
    st = FakeState()
    await common.ask_here(FakeCallback(message=nav, user_id=ADMIN, bot=fake_bot), services, st, "?", "subs")
    own = kb.cancel_input("devices", 0)
    typed = _msg(fake_bot, "x")
    await common.reask(typed, services, st, "⚠️ Ещё раз", own)
    assert typed.sent[-1][2] is own
    assert _stripped(fake_bot) == [nav.message_id]


async def test_reask_without_a_context_has_no_button_and_keeps_the_previous_one(services, fake_bot):
    """Ввод открыт не через ask_here (контекста нет): переспрос — без кнопки, как
    прежде, и прежнюю кнопку не снимает — иначе в чате не осталось бы ни одной."""
    st = FakeState()
    await st.update_data(ask_msg=777)
    typed = _msg(fake_bot, "x")
    await common.reask(typed, services, st, "⚠️ Ещё раз")
    assert typed.sent[-1][2] is None, typed.sent
    assert _stripped(fake_bot) == [], "кнопка снята, а новой нет"


async def test_reasks_in_a_row_leave_the_button_on_the_last_one_only(services, fake_bot):
    nav = _msg(fake_bot)
    st = FakeState()
    await common.ask_here(FakeCallback(message=nav, user_id=ADMIN, bot=fake_bot), services, st, "?", "subs")
    first = await common.reask(_msg(fake_bot, "a"), services, st, "⚠️ 1")
    second = await common.reask(_msg(fake_bot, "b"), services, st, "⚠️ 2")
    assert _stripped(fake_bot) == [nav.message_id, first.message_id], _stripped(fake_bot)
    assert (await st.get_data())["ask_msg"] == second.message_id


async def test_a_failed_strip_does_not_break_the_step(services, fake_bot, monkeypatch):
    """Прежнее сообщение уже удалено (Telegram отказал в правке): переспрос
    уходит, шаг идёт дальше, `ask_msg` обновлён."""
    async def refused(*a, **kw):
        raise RuntimeError("Bad Request: message to edit not found")
    monkeypatch.setattr(fake_bot, "edit_message_reply_markup", refused)
    st = FakeState()
    await st.update_data(ask_msg=777, ctx_kind="subs", ctx_ref=0)
    typed = _msg(fake_bot, "x")
    sent = await common.reask(typed, services, st, "⚠️ Ещё раз")
    assert typed.sent[-1][1] == "⚠️ Ещё раз" and typed.sent[-1][2] is not None
    assert (await st.get_data())["ask_msg"] == sent.message_id


# ── места: имя своего устройства администратора (reask) ─────────────────────

async def test_an_empty_device_name_is_asked_again_with_the_cancel(services, fake_bot):
    """Пустое имя своего устройства администратора — переспрос NAME_EMPTY с
    «✖️ Отмена» экрана «📱 Мои устройства»; у приглашения кнопки больше нет,
    ввод открыт."""
    from awgbot.bot.handlers import admin as ah
    from tests.botagent import Thin
    services.ensure_admin_client()
    thin = Thin(services, ADMIN, role="admin")
    nav = _msg(fake_bot)
    st = FakeState()
    await thin(ah.self_add_start, FakeCallback(message=nav, user_id=ADMIN, bot=fake_bot), state=st)
    typed = _msg(fake_bot, "   ")
    await thin(ah.self_add_name, typed, state=st)
    kind, text, markup = typed.sent[-1]
    assert text == texts.NAME_EMPTY and "✖️ Отмена" in _labels(markup), typed.sent
    assert nav.message_id in _stripped(fake_bot), "у приглашения кнопка отмены осталась"
    assert await st.get_state() is not None, "переспрос закрыл ввод"


# ── мастер почты (ask_next) ─────────────────────────────────────────────────

def _store(monkeypatch):
    from awgbot.common import settings
    store = {}
    monkeypatch.setattr(settings, "set_value", lambda k, v: store.__setitem__(k, v))
    monkeypatch.setattr(settings, "get", lambda k, d=None: store.get(k, d))
    monkeypatch.setattr(settings, "get_int", lambda k, d=0: int(store.get(k, d)))
    monkeypatch.setattr(settings, "get_bool", lambda k, d=True: bool(store.get(k, d)))
    return store


async def _wizard(services, fake_bot, monkeypatch):
    from awgbot.bot.handlers import settings as sh
    _store(monkeypatch)
    nav = _msg(fake_bot)
    st = FakeState()
    await sh.email_action(FakeCallback(message=nav, user_id=ADMIN, bot=fake_bot),
                          SetCB(sec="email", act="do", key="setup"), services, st)
    return sh, nav, st


async def test_every_wizard_reask_carries_the_cancel_and_strips_the_previous(services, fake_bot, monkeypatch):
    """Не адрес, не сервер, не порт — каждый переспрос с «✖️ Отмена»; кнопка
    уходит с предыдущего сообщения мастера, начиная с приглашения на месте
    раздела; `ask_msg` — последний."""
    sh, nav, st = await _wizard(services, fake_bot, monkeypatch)
    steps = [(sh.email_address, "не адрес", texts.EMAIL_BAD_ADDRESS),
             (sh.email_address, "box@corp.example", texts.EMAIL_ASK_IMAP),
             (sh.email_imap_host, "a b", texts.EMAIL_BAD_HOST),
             (sh.email_imap_host, "imap.corp.example", texts.EMAIL_ASK_IMAP_PORT),
             (sh.email_imap_port, "99999", texts.EMAIL_BAD_PORT)]
    prev = nav.message_id
    for handler, typed, want in steps:
        before = len(_stripped(fake_bot))
        m = _msg(fake_bot, typed)
        await handler(m, st, services)
        kind, text, markup = m.sent[-1]
        assert text == want, (typed, text)
        assert "✖️ Отмена" in _labels(markup), f"после «{typed}» переспрос без кнопки отмены"
        assert _stripped(fake_bot)[before:] == [prev], f"после «{typed}» с прежнего сообщения кнопка не снята"
        prev = (await st.get_data())["ask_msg"]
        assert prev != nav.message_id


async def test_a_wizard_step_goes_on_when_the_strip_fails(services, fake_bot, monkeypatch):
    sh, nav, st = await _wizard(services, fake_bot, monkeypatch)

    async def refused(*a, **kw):
        raise RuntimeError("Bad Request: message to edit not found")
    monkeypatch.setattr(fake_bot, "edit_message_reply_markup", refused)
    m = _msg(fake_bot, "не адрес")
    await sh.email_address(m, st, services)
    assert m.sent[-1][1] == texts.EMAIL_BAD_ADDRESS and "✖️ Отмена" in _labels(m.sent[-1][2])
    m2 = _msg(fake_bot, "box@corp.example")
    await sh.email_address(m2, st, services)
    assert m2.sent[-1][1] == texts.EMAIL_ASK_IMAP, "сбой снятия кнопки остановил мастер"


# ── даты периода: переспрос с клавиатурой периода ───────────────────────────

async def _period_prompt(services, fake_bot, make_active_client):
    from awgbot.bot.callbacks import ClientCB
    from awgbot.bot.handlers import admin as ah
    c = make_active_client(tg_id=9401, name="Вася")
    nav = _msg(fake_bot)
    st = FakeState()
    services.ensure_admin_client()                   # агент знает администратора, как после старта службы
    await Thin(services, ADMIN, role="admin")(ah.edit_period_start, FakeCallback(message=nav, user_id=ADMIN, bot=fake_bot),
                                              ClientCB(action="edit_period", client_id=c.id), state=st)
    return ah, c, nav, st


async def test_a_bad_period_date_is_asked_again_with_the_period_keyboard(services, fake_bot, make_active_client):
    """Не дата — переспрос PERIOD_BAD с клавиатурой периода того же шага (у
    окончания — «∞ Бессрочно»), тумблер — по состоянию ввода; с переспроса
    клавиатура снимается, когда приходит следующий шаг."""
    ah, c, nav, st = await _period_prompt(services, fake_bot, make_active_client)
    bad = _msg(fake_bot, "вчера")
    await _admin(services)(ah.edit_period_start_apply, bad, state=st)
    kind, text, markup = bad.sent[-1]
    assert text == texts.PERIOD_BAD
    assert markup.model_dump() == kb.period_input_kb(c.id, end=False, notify=True).model_dump(), _labels(markup)
    reask_id = (await st.get_data())["ask_msg"]

    good = _msg(fake_bot, "01.01.2027")
    await _admin(services)(ah.edit_period_start_apply, good, state=st)
    assert "∞ Бессрочно" in _labels(good.sent[-1][2]), good.sent
    assert reask_id in _stripped(fake_bot), "с переспроса начала клавиатура не снята"
    await st.update_data(notify=False)
    bad_end = _msg(fake_bot, "никогда")
    await _admin(services)(ah.edit_period_end_apply, bad_end, state=st)
    assert bad_end.sent[-1][2].model_dump() == kb.period_input_kb(c.id, end=True, notify=False).model_dump(), \
        _labels(bad_end.sent[-1][2])


async def test_the_first_period_prompt_loses_its_keyboard_on_a_reask(services, fake_bot, make_active_client):
    """Приглашение даты на месте карточки — первое сообщение ввода: переспрос
    снимает с него клавиатуру периода (с «✖️ Отмена»), иначе в чате две."""
    ah, _c, nav, st = await _period_prompt(services, fake_bot, make_active_client)
    await _admin(services)(ah.edit_period_start_apply, _msg(fake_bot, "вчера"), state=st)
    assert _stripped(fake_bot) == [nav.message_id], "у приглашения на месте карточки клавиатура периода осталась"


async def test_the_add_device_prompt_loses_its_keyboard_on_an_empty_name(services, fake_bot, make_active_client):
    """Пользователь: «➕ Устройство» — приглашение имени на месте экрана (с
    «✖️ Отмена» и переключателем «для друга»); пустое имя — переспрос с
    «✖️ Отмена», а с приглашения клавиатура снимается."""
    from awgbot.bot.callbacks import DeviceCB
    from awgbot.bot.handlers import client as ch
    client = make_active_client(tg_id=9411, name="Вася", device_limit=3)
    cl = services.db.get_client(client.id)
    nav = FakeMessage(chat_id=9411, user_id=9411, bot=fake_bot)
    st = FakeState()
    from tests.botagent import Thin
    thin = Thin(services, 9411, cl)
    await thin(ch.device_add_start, FakeCallback(message=nav, user_id=9411, bot=fake_bot), DeviceCB(action="add"),
               state=st)
    typed = FakeMessage(text="  ", chat_id=9411, user_id=9411, bot=fake_bot)
    await thin(ch.device_add_name, typed, state=st)
    assert typed.sent[-1][1] == texts.NAME_EMPTY and "✖️ Отмена" in _labels(typed.sent[-1][2]), typed.sent
    assert _stripped(fake_bot) == [nav.message_id], "у приглашения имени клавиатура осталась — две «✖️ Отмена»"
