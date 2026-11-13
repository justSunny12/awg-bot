"""Шлюз без бота на стороне бота сервера: «Без бота» при подключении шлюза и
«🚫 Убрать бота шлюза» в «⚙️ Настройки → 🔧 Сервис → 🤖 Токен шлюза».

Подключение: приглашение к токену бота шлюза несёт кнопку «Без бота» — она
закрывает ввод токена и выдаёт ту же команду подключения, что после токена;
решение «без бота» едет с заявкой и пишется слоту только верным кодом.
Путь с токеном зовёт выпуск команды прежними словами.

Убрать бота: кнопка — в приглашении к вводу нового токена, только у шлюза новой
формы канала (шлюз прежнего выпуска раздела «без бота» не поймёт) и только пока
бот не убран; подтверждение с «Отменой» первой; после — токен прочь из env
сервера, решение — шлюзу документом сейчас (на связи) или при подключении,
«🔧 Сервис» с итогом первой строкой. Устаревшая кнопка — всплывашка, ничего не
меняется. Сами экраны — в эталоне tests/screens/admin.txt (adm.join.nobot*,
adm.gtk.ask.id1*, adm.gtk.off*).

Цена ошибки: кнопка «убрать» у шлюза прежнего выпуска — токен ушёл с сервера,
а шлюз своего бота не теряет и аварийно сменить токен уже нечем; решение
«без бота», записанное слоту до верного кода, — чужая заявка выключила бы бота
настоящему шлюзу; двойное нажатие «Без бота» — две команды и два слота;
отмена диалога, всё же убравшая бота, — администратор остался без чата шлюза.
"""
from __future__ import annotations

import pytest

from awgbot.bot import keyboards as kb
from awgbot.bot.callbacks import CancelCB, GwMarkCB, SetCB
from awgbot.bot.handlers import settings as sh
from awgbot.bot.texts.routing import dialogs as td
from awgbot.common import config
from awgbot.common.gwchan import id1
from tests.conftest import FakeCallback, FakeMessage, FakeState
from tests.e2e import test_gateway_rekey_ui as _rekey
from tests.e2e import test_gateway_slots_ui as _slots_ui
from tests.e2e import test_gateway_token_ui as _token
from tests.e2e.test_gateway_slots_ui import _code_ok, _join_msgs, _slot1

pytestmark = pytest.mark.e2e
ADMIN = config.ADMIN_ID

slots = _slots_ui.slots
listener = _rekey.listener
_thin = _rekey._thin
env = _token.env
OLD = _token.OLD
PRIOR = ("cfg1", "confirm1", "token1", "keep1")
NEW = PRIOR + (id1.CAP,)


def _acb(bot):
    nav = FakeMessage(chat_id=ADMIN, user_id=ADMIN, bot=bot)
    return FakeCallback(message=nav, user_id=ADMIN, bot=bot), nav


def _edits(nav):
    return [(t, m) for k, t, m in nav.sent if k == "edit_text"]


def _data(markup) -> list[list[str]]:
    return [[b.callback_data for b in r] for r in markup.inline_keyboard]


# ── «🛰 Подключить шлюз»: токен необязателен ────────────────────────────────

async def _prompt(fake_bot, services, pi2) -> tuple[FakeCallback, FakeMessage, FakeState]:
    """«Из моих устройств» → Pi2 → «🛰 Подключить»: токена слота 2 нет — приглашение."""
    cb, nav = _acb(fake_bot)
    state = FakeState()
    await _thin(services)(sh.gateway_mark_yes, cb, GwMarkCB(action="mark_yes", device_id=pi2.id, slot=0), state=state)
    assert await state.get_state() == "GatewayToken:value"
    return cb, nav, state


async def test_the_token_prompt_offers_no_bot_with_the_device_and_slot_of_the_join(services, slots, fake_bot):
    """Приглашение к токену — «Без бота» (устройство и слот — в кнопке) и
    прежняя «✖️ Отмена» в «🛰 Шлюзы»; новое устройство — без устройства в кнопке."""
    _, pi, pi2 = slots
    _slot1(services, pi)
    _, nav, _ = await _prompt(fake_bot, services, pi2)
    _, markup = _edits(nav)[-1]
    assert _data(markup) == [[GwMarkCB(action="no_bot", device_id=pi2.id, slot=0).pack()],
                             [CancelCB(kind="set_rt_gw", ref=0).pack()]], _data(markup)
    cb, nav = _acb(fake_bot)
    await _thin(services)(sh.gateway_new_yes, cb, GwMarkCB(action="new_yes", slot=0), state=FakeState())
    _, markup = _edits(nav)[-1]
    assert _data(markup)[0] == [GwMarkCB(action="no_bot", device_id=0, slot=0).pack()]


async def test_no_bot_issues_the_command_and_the_right_code_makes_the_slot_botless(services, slots, fake_bot):
    """«Без бота»: ввод токена закрыт, команда подключения пришла сразу;
    до кода слот решения не знает, верный код его записывает. Токен слоту не
    записан — спрашивать его больше не у кого."""
    _, pi, pi2 = slots
    _slot1(services, pi)
    cb, nav, state = await _prompt(fake_bot, services, pi2)
    await _thin(services)(sh.gateway_no_bot, cb, GwMarkCB(action="no_bot", device_id=pi2.id, slot=0), state=state)
    assert await state.get_state() is None, "ввод токена остался открытым"
    assert len(_join_msgs(nav)) == 1, nav.sent
    st = services.gwjoin(2)
    assert st["device"] == pi2.id and st.get("bot") == "off", st
    assert not services.gateway_bot_is_off(2), "решение записано слоту до кода"
    assert services.token.get(2, "") == ""
    _code_ok(services, 2)
    assert services.gateway_bot_is_off(2), "верный код не записал решение «без бота»"


async def test_a_double_press_of_no_bot_gives_one_command(services, slots, fake_bot):
    """Второе нажатие, пришедшее раньше, чем экран сменился, — всплывашка, а не вторая команда."""
    _, pi, pi2 = slots
    _slot1(services, pi)
    cb, nav, state = await _prompt(fake_bot, services, pi2)
    press = GwMarkCB(action="no_bot", device_id=pi2.id, slot=0)
    await _thin(services)(sh.gateway_no_bot, cb, press, state=state)
    await _thin(services)(sh.gateway_no_bot, cb, press, state=state)
    assert len(_join_msgs(nav)) == 1, nav.sent
    assert cb.answers[-1][1] is True, cb.answers
    assert len(services.gwjoin_all()) == 1


async def test_the_token_path_asks_for_the_command_in_the_prior_words(services, slots, fake_bot, monkeypatch):
    """С токеном выпуск команды зовётся ровно прежними словами — без «без бота»."""
    _, pi, pi2 = slots
    _slot1(services, pi)
    seen: list[dict] = []
    orig = services.agent.join.issue

    def issue(**kw):
        seen.append(dict(kw))
        return orig(**kw)
    monkeypatch.setattr(services.agent.join, "issue", issue)
    _, _, state = await _prompt(fake_bot, services, pi2)
    msg = FakeMessage(text="222222222:BB-second-token-value-long-enough", chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)
    from awgbot.runtime import gwbotme

    async def _no_refresh(*a, **k):
        return None
    monkeypatch.setattr(gwbotme, "refresh", _no_refresh)
    await _thin(services)(sh.gateway_token_received, msg, state)
    assert seen == [{"device_id": pi2.id, "slot_id": None, "same": False, "no_bot": False}], seen
    assert services.gwjoin(2).get("bot") is None


# ── «🚫 Убрать бота шлюза» ─────────────────────────────────────────────────

async def _gtk(fake_bot, services, state, key: str, slot: int = 1):
    cb, nav = _acb(fake_bot)
    await _token._rekey._thin(services)(sh.gwtoken_action, cb, SetCB(sec="gtk", act="do", key=key, val=str(slot)),
                                        state=state)
    return cb, nav


async def test_the_remove_button_is_only_for_a_gateway_of_the_new_form_with_a_bot(services, slots, env, fake_bot):
    """Шлюз прежней формы — приглашение прежнее, байт в байт; новой — «🚫 Убрать»
    перед «✖️ Отмена»; бот уже убран — снова одна «✖️ Отмена»."""
    _, pi, _ = slots
    _slot1(services, pi)
    _token._caps(services, 1, PRIOR)
    _, nav = await _gtk(fake_bot, services, FakeState(), "ask")
    assert _edits(nav)[-1][1] == kb.cancel_input("set_svc", 0)
    _token._caps(services, 1, NEW)
    _, nav = await _gtk(fake_bot, services, FakeState(), "ask")
    assert _data(_edits(nav)[-1][1]) == [[SetCB(sec="gtk", act="do", key="off_ask", val="1").pack()],
                                         [CancelCB(kind="set_svc", ref=0).pack()]]
    services.gateway_bot_off(1)
    _, nav = await _gtk(fake_bot, services, FakeState(), "ask")
    assert _edits(nav)[-1][1] == kb.cancel_input("set_svc", 0)


async def test_the_dialog_closes_the_input_and_its_cancel_keeps_the_bot(services, slots, env, fake_bot):
    """«🚫 Убрать бота шлюза» — диалог на месте приглашения, ввод токена закрыт;
    «Отмена» первой ведёт в «🔧 Сервис», бот и токен на месте."""
    _, pi, _ = slots
    _slot1(services, pi)
    _token._caps(services, 1, NEW)
    state = FakeState()
    await _gtk(fake_bot, services, state, "ask")
    _, nav = await _gtk(fake_bot, services, state, "off_ask")
    text, markup = _edits(nav)[-1]
    assert text == td.gateway_bot_off_ask("NASPi")
    assert _data(markup) == [[SetCB(sec="svc").pack(), SetCB(sec="gtk", act="do", key="off", val="1").pack()]]
    assert await state.get_state() is None, "ввод токена остался открытым"
    cb, nav = _acb(fake_bot)
    await sh.open_section(cb, SetCB(sec="svc"), services, FakeState())
    assert not services.gateway_bot_is_off(1) and f"GW_BOT_TOKEN={OLD}" in env.read_text(encoding="utf-8")


async def test_removing_takes_the_token_off_and_sends_the_document_at_once(services, slots, env, listener, fake_bot):
    """Шлюз на связи: токен ушёл из env сервера (бот сервера цел), решение
    записано, «🔧 Сервис» с итогом «убран» первой строкой, документ с разделом
    «без бота» ушёл без ожидания такта."""
    _, pi, _ = slots
    _slot1(services, pi)
    _token._caps(services, 1, NEW)
    have = services.gwcfg_doc(services.db.gateway(1))["prints"]     # всё доехало: расходиться будет только bot
    services.gwlink_snapshot_in(1, {"agent_version": "5.0.0", "rev": 1, "cfg": {"gen": 1, **have}}, 1, True)
    listener.open(1, caps=NEW)
    cb, nav = await _gtk(fake_bot, services, FakeState(), "off")
    lines = env.read_text(encoding="utf-8").splitlines()
    assert "BOT_TOKEN=12345:main-bot" in lines and not any(x.startswith("GW_BOT_TOKEN=") for x in lines), lines
    assert services.gateway_bot_is_off(1)
    text, _ = _edits(nav)[-1]
    assert text.startswith(td.gateway_bot_off_done("NASPi", True) + "\n\n"), text.splitlines()[:2]
    task = listener.__dict__.get("_deliver_task")
    assert task is not None, "доставку не позвали"
    await task
    cfgs = [m for m in listener.sent(1) if m["t"] == "cfg"]
    assert cfgs and cfgs[-1]["bot"] == {"p": ""}, cfgs


async def test_an_offline_gateway_gets_the_waiting_note(services, slots, env, fake_bot):
    _, pi, _ = slots
    _slot1(services, pi)
    _token._caps(services, 1, NEW)
    services.gwlink_session_closed(1)
    _, nav = await _gtk(fake_bot, services, FakeState(), "off")
    assert services.gateway_bot_is_off(1)
    assert _edits(nav)[-1][0].startswith(td.gateway_bot_off_done("NASPi", False))


@pytest.mark.parametrize("key", ["off_ask", "off"])
async def test_a_stale_button_changes_nothing(services, slots, env, fake_bot, key):
    """Шлюз прежней формы (откатили) и бот уже убран — кнопка устарела:
    всплывашка, экран не тронут, токен на месте (у прежней формы)."""
    _, pi, _ = slots
    _slot1(services, pi)
    _token._caps(services, 1, PRIOR)
    cb, nav = await _gtk(fake_bot, services, FakeState(), key)
    assert cb.answers[-1][1] is True and not _edits(nav), cb.answers
    assert not services.gateway_bot_is_off(1) and f"GW_BOT_TOKEN={OLD}" in env.read_text(encoding="utf-8")
    _token._caps(services, 1, NEW)
    services.gateway_bot_off(1)
    cb, nav = await _gtk(fake_bot, services, FakeState(), key)
    assert cb.answers[-1][1] is True and not _edits(nav), cb.answers


async def test_a_missing_slot_is_stale(services, slots, env, fake_bot):
    _, pi, _ = slots
    _slot1(services, pi)
    _token._caps(services, 1, NEW)
    cb, nav = await _gtk(fake_bot, services, FakeState(), "off", slot=7)
    assert cb.answers[-1][1] is True and not _edits(nav)
    assert not services.gateway_bot_is_off(1)


# ── приглашение отслужило, а сообщение с кнопкой осталось в чате ───────────

async def test_no_bot_on_a_prompt_whose_token_was_already_accepted_issues_nothing(services, slots, fake_bot,
                                                                                  monkeypatch):
    """Токен принят, команда выдана, а приглашение осталось (старое сообщение Telegram не
    удаляет): «Без бота» на нём — всплывашка. Иначе ушла бы вторая команда (на второй слот
    или вместо первой), а верный код по ней снял бы с сервера только что введённый токен."""
    _, pi, pi2 = slots
    _slot1(services, pi)
    cb, nav, state = await _prompt(fake_bot, services, pi2)
    from awgbot.runtime import gwbotme

    async def _no_refresh(*a, **k):
        return None
    monkeypatch.setattr(gwbotme, "refresh", _no_refresh)
    msg = FakeMessage(text="222222222:BB-second-token-value-long-enough", chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)
    await _thin(services)(sh.gateway_token_received, msg, state)
    issued = len(services.gwjoin_all())
    assert issued == 1, services.gwjoin_all()
    await _thin(services)(sh.gateway_no_bot, cb, GwMarkCB(action="no_bot", device_id=pi2.id, slot=0), state=state)
    assert cb.answers[-1][1] is True, cb.answers
    assert len(services.gwjoin_all()) == issued, "устаревшая кнопка выпустила ещё одну команду"
    assert all(st.get("bot") != "off" for st in services.gwjoin_all()), services.gwjoin_all()


async def test_no_bot_does_not_close_another_input(services, slots, fake_bot):
    """Ввод токена уже не открыт (ушли в другой раздел, открыт другой ввод): устаревшая
    кнопка чужой ввод не закрывает и команды не выпускает."""
    _, pi, pi2 = slots
    _slot1(services, pi)
    cb, nav, state = await _prompt(fake_bot, services, pi2)
    await state.set_state("DUMMY:other")
    await _thin(services)(sh.gateway_no_bot, cb, GwMarkCB(action="no_bot", device_id=pi2.id, slot=0), state=state)
    assert await state.get_state() == "DUMMY:other", "устаревшая кнопка закрыла чужой ввод"
    assert cb.answers[-1][1] is True and not services.gwjoin_all()


async def test_the_remove_button_on_a_prompt_that_served_is_stale(services, slots, env, fake_bot):
    """«🚫 Убрать бота шлюза» — часть приглашения к токену своего слота: ввод закрыт (новый
    токен принят, ушли в другой раздел) — всплывашка, диалог не открывается, чужой ввод цел."""
    _, pi, _ = slots
    _slot1(services, pi)
    _token._caps(services, 1, NEW)
    state = FakeState()
    await _gtk(fake_bot, services, state, "ask")
    await state.clear()                                       # приглашение отслужило
    cb, nav = await _gtk(fake_bot, services, state, "off_ask")
    assert cb.answers[-1][1] is True and not _edits(nav), cb.answers
    await state.set_state("DUMMY:other")
    cb, nav = await _gtk(fake_bot, services, state, "off_ask")
    assert await state.get_state() == "DUMMY:other" and not _edits(nav)


async def test_a_gateway_whose_snapshot_names_no_bot_is_not_offered_to_remove_it(services, slots, env, fake_bot):
    """Шлюз новой формы прислал снимок без бота, решения «без бота» на сервере нет: карточка
    называет бота отсутствующим — и «Сервис» убрать его не предлагает."""
    from awgbot.bot import gwbot
    _, pi, _ = slots
    _slot1(services, pi)
    _token._caps(services, 1, NEW)
    assert await gwbot.removable(services, 1)
    services.gwlink_snapshot_in(1, {"agent_version": "5.0.0", "rev": 1, "adapters": []}, 1, True)
    if await gwbot.no_bot(services, 1):
        assert not await gwbot.removable(services, 1)
