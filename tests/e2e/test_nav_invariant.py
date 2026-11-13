"""E2E: инвариант «одно живое меню» на переходах, где он ломался.

После текстового ввода и после итогов операций живым обязано остаться ровно
одно сообщение с кнопками — последнее; служебное (вопросы, ввод человека)
убирается при возврате в меню. Каждый тест — регресс-сторож конкретного
сценария из ревью v2.19.1.
"""
import pytest

from awgbot.common import config
from awgbot.bot.handlers import admin as ah
from awgbot.bot.handlers import client as ch
from awgbot.bot.handlers import settings as sh
from awgbot.bot.callbacks import BlockCB, ClientCB, DeviceCB, PauseCB, SetCB
from tests.botagent import Thin
from tests.conftest import FakeCallback, FakeMessage, FakeState
from awgbot.proto import events as ev
from tests import eventkit, eventto

pytestmark = pytest.mark.e2e
ADMIN = config.ADMIN_ID


def _admin(services) -> Thin:
    """Обработчик над агентом от администратора — агент знает его, как после старта службы."""
    services.ensure_admin_client()
    return Thin(services, config.ADMIN_ID, role="admin")


def _cb(bot, uid):
    nav = FakeMessage(chat_id=uid, user_id=uid, bot=bot)
    return FakeCallback(message=nav, user_id=uid, bot=bot), nav


def _msg(bot, uid, text):
    return FakeMessage(text=text, chat_id=uid, user_id=uid, bot=bot)


def _deleted(bot):
    return {r[2] for r in bot.records if r[0] == "delete_message"}


# ── настройки: ввод значения ─────────────────────────────────────────────────

async def test_settings_input_moves_nav_and_cleans_prompt(services, fake_bot, monkeypatch):
    """Раздел после ввода — живое меню; приглашение и ввод человека убраны.
    Раньше раздел уходил голым answer: нав-указатель стоял на приглашении с
    живой «Отмена», а «5» и вопрос оставались в чате навсегда."""
    from awgbot.common import settings
    monkeypatch.setattr(settings, "set_value", lambda k, v: [k])
    st = FakeState()
    cb, prompt = _cb(fake_bot, ADMIN)
    services.db.nav_touch(ADMIN, prompt.message_id)
    await sh.edit_value(cb, SetCB(sec="mon", act="edit", key="app.scheduler.monitor_minutes"),
                        st, services)
    typed = _msg(fake_bot, ADMIN, "5")
    await sh.receive_value(typed, st, services)
    assert services.db.get_nav_message_id(ADMIN) != prompt.message_id
    assert typed.message_id in _deleted(fake_bot), "ввод человека остался в чате"
    assert prompt.message_id in _deleted(fake_bot), "вопрос остался в чате"
    answers = [s for s in typed.sent if s[0] == "answer"]
    assert len(answers) == 1, "итог ввода — первой строкой раздела, не отдельным сообщением"
    assert answers[0][1].startswith("✅ Частота опроса: 3 → 5 мин\n\n🩺 <b>Мониторинг</b>"), answers[0][1]
    assert answers[0][2] is not None, "раздел с кнопками — живое меню"


async def test_settings_text_value_finisher_shows_old_and_new(services, fake_bot, monkeypatch):
    from awgbot.common import settings
    real = settings.get
    monkeypatch.setattr(settings, "get", lambda k, d=None: {"app.client_config.dns1": "1.1.1.1",
                                                            "app.client_config.dns2": "1.0.0.1"}.get(k, real(k, d)))
    monkeypatch.setattr(settings, "set_value", lambda k, v: [k])
    st = FakeState(); await st.update_data(key="app.client_config.dns1", sec="srv")
    typed = _msg(fake_bot, ADMIN, "10.9.1.1")
    await sh.receive_value(typed, st, services)
    answers = [s for s in typed.sent if s[0] == "answer"]
    assert len(answers) == 1, answers
    assert answers[0][1].startswith("✅ DNS пользователей: <code>1.1.1.1</code>, <code>1.0.0.1</code> → <code>10.9.1.1</code>\n\n"
                                    "🖥 <b>"), answers[0][1]


async def test_settings_bad_input_is_tracked_reask(services, fake_bot):
    st = FakeState()
    await st.update_data(key="app.scheduler.monitor_minutes", sec="mon")
    typed = _msg(fake_bot, ADMIN, "abc")
    await sh.receive_value(typed, st, services)
    ids = set(services.db.pop_content_msg_ids(ADMIN))
    assert typed.message_id in ids and len(ids) >= 2, "переспрос и ввод не трекаются"


# ── понижение лимита: итог на месте экрана, живое меню одно ─────────────────

async def test_lower_limit_preset_result_in_place(services, fake_bot, make_active_client):
    """Пресет лимита ниже числа устройств — без диалога: «✏️ Изменить» с итогом
    первой строкой встаёт на место экрана пресетов, живое меню то же."""
    from awgbot.bot.callbacks import PresetCB
    client = make_active_client(tg_id=6401, device_limit=5, name="Вася")
    services.add_device(client.id, "a"); services.add_device(client.id, "b")
    cb, screen = _cb(fake_bot, ADMIN)
    services.db.nav_touch(ADMIN, screen.message_id)
    fake_bot.records.clear()
    await _admin(services)(ah.edit_limit_preset, cb, PresetCB(kind="cli_devs", ref=client.id, val=1),
                           state=FakeState())
    assert [s[0] for s in screen.sent] == ["edit_text"], "итог ушёл новым сообщением"
    assert screen.sent[-1][1].startswith("✅ Лимит устройств: 5 → 1 · ⚠️ занято 2"), screen.sent[-1][1]
    assert screen.sent[-1][2] is not None, "после итога нет меню"
    assert services.db.get_nav_message_id(ADMIN) == screen.message_id
    assert not [r for r in fake_bot.records if r[0] == "send_message" and r[1] == ADMIN]


# ── блокировка с приостановкой: шаги на месте экрана, без ввода ─────────────

async def test_block_pause_dialog_keeps_one_live_menu(services, fake_bot, make_active_client):
    """Тумблер «⏸️ Пауза» перерисовывает экран блокировки на месте; ввода
    дней нет — ни состояния FSM, ни служебных сообщений."""
    client = make_active_client(tg_id=6402, device_limit=5)
    cb, screen = _cb(fake_bot, ADMIN)
    services.db.nav_touch(ADMIN, screen.message_id)
    services.ensure_admin_client()                   # агент знает администратора, как после старта службы
    await Thin(services, ADMIN, role="admin")(ah.admin_block_menu, cb, BlockCB(
        target="cli", action="menu_block", ref=client.id, kind="notified", days=-1))
    assert [s[0] for s in screen.sent] == ["edit_text"], "шаг ушёл новым сообщением"
    assert services.db.get_nav_message_id(ADMIN) == screen.message_id
    assert services.db.pop_content_msg_ids(ADMIN) == [], "появились служебные сообщения ввода"


async def test_client_pause_other_keeps_one_live_menu(services, fake_bot, make_active_client):
    """«✏️ Другое» на паузе: приглашение — на месте экрана (второго живого
    меню нет), после ввода — экран подписки новым живым меню, приглашение и
    ввод убраны."""
    cl = make_active_client(tg_id=6403, period_kind="year")
    st = FakeState()
    cb, screen = _cb(fake_bot, cl.tg_id)
    services.db.nav_touch(cl.tg_id, screen.message_id)
    thin = Thin(services, cl.tg_id, cl)
    await thin(ch.pause_other, cb, PauseCB(action="other", ref=cl.id), state=st)
    assert [s[0] for s in screen.sent] == ["edit_text"], "приглашение не на месте экрана"
    assert [b.text for r in screen.sent[-1][2].inline_keyboard for b in r] == ["✖️ Отмена"]
    typed = _msg(fake_bot, cl.tg_id, "3")
    await thin(ch.pause_other_apply, typed, state=st)
    assert services.db.get_nav_message_id(cl.tg_id) != screen.message_id
    assert {screen.message_id, typed.message_id} <= _deleted(fake_bot), "приглашение или ввод остались"
    answers = [s for s in typed.sent if s[0] == "answer"]
    # итог — первой строкой экрана подписки, экран — новым живым меню
    assert answers[-1][1].startswith("✅ Подписка на паузе до ") and answers[-1][2] is not None
    assert "\n\n⏸️ Подписка на паузе — доступ приостановлен\n💳 <b>Подписка:</b> годовая · ⏸️ на паузе до " in answers[-1][1]


async def test_add_device_for_friend_shows_slots_in_place(services, fake_bot, make_active_client):
    """Приглашение «для друга» — на месте экрана, со счётчиком слотов: второе
    живое меню рядом не появляется."""
    cl = make_active_client(tg_id=6404, device_limit=3)
    services.add_device(cl.id, "Своё")
    st = FakeState()
    cb, screen = _cb(fake_bot, cl.tg_id)
    thin = Thin(services, cl.tg_id, cl)
    await thin(ch.device_add_start, cb, DeviceCB(action="add"), state=st)
    await thin(ch.device_add_for_whom, cb, DeviceCB(action="add_friend"), state=st)
    assert {s[0] for s in screen.sent} == {"edit_text"}, "экран не заменён приглашением"
    prompt = screen.sent[-1][1]
    assert "1 из 3" in prompt and "для друга" in prompt


# ── переименование своего устройства пользователем: итог и меню следом ───────

async def test_client_rename_returns_to_menu(services, fake_bot, make_active_client):
    """После ввода — карточка с итогом первой строкой, одним сообщением, и
    она — живое меню."""
    cl = make_active_client(tg_id=6405)
    dc = services.add_device(cl.id, "Старое")
    st = FakeState(); await st.update_data(device_id=dc.device_id, ctx_kind="dev", ctx_ref=dc.device_id)
    typed = _msg(fake_bot, cl.tg_id, "Новое")
    await Thin(services, cl.tg_id, cl)(ch.client_device_edit_name_apply, typed, state=st)
    answers = [s for s in typed.sent if s[0] == "answer"]
    assert len(answers) == 1, "итог отдельным сообщением"
    assert answers[0][1].startswith("✅ Имя устройства: Старое → Новое\n\n🔴 <b>Новое</b>\n")
    assert answers[0][2] is not None, "после итога нет меню"
    assert services.db.get_nav_message_id(cl.tg_id) != typed.message_id
    assert services.db.get_device(dc.device_id).name == "Новое"


# ── выход из паузы: итог на месте, экран следом ──────────────────────────────

async def test_admin_resume_pause_result_then_card(services, fake_bot, make_active_client):
    cl = make_active_client(tg_id=6406, period_kind="year")
    ok, *_ = services.enter_pause(cl.id, 5)
    assert ok
    cb, card = _cb(fake_bot, ADMIN)
    services.db.nav_touch(ADMIN, card.message_id)
    await _admin(services)(ah.admin_resume_pause_yes, cb, ClientCB(action="resume_pause_yes", client_id=cl.id),
                           state=FakeState())
    edits = [s for s in card.sent if s[0] == "edit_text"]
    # имя бота для ссылки — у самого бота (bot.me()): имя профиля в итоге — ссылкой на карточку
    assert edits and edits[-1][1].startswith("▶️ ") and f"{cl.name}</a>: пауза снята" in edits[-1][1]
    assert edits[-1][2] is None
    answers = [s for s in card.sent if s[0] == "answer"]
    assert answers and answers[-1][2] is not None, "карточка не пришла следом"
    assert services.db.get_nav_message_id(ADMIN) != card.message_id


async def test_client_resume_pause_result_then_info(services, fake_bot, make_active_client):
    """Снятие паузы — итог первой строкой экрана «💳 Подписка» на месте, без
    второго сообщения: в чате остаётся одно живое меню."""
    cl = make_active_client(tg_id=6407, period_kind="year")
    ok, *_ = services.enter_pause(cl.id, 5)
    assert ok
    cl = services.db.get_client(cl.id)
    cb, screen = _cb(fake_bot, cl.tg_id)
    await Thin(services, cl.tg_id, cl)(ch.pause_resume, cb, PauseCB(action="resume", ref=cl.id))
    edits = [s for s in screen.sent if s[0] == "edit_text"]
    assert edits and edits[-1][1].startswith("✅ Пауза снята · прошло ") and edits[-1][2] is not None
    assert "\n\n💳 <b>Подписка:</b> годовая · 🟢 активна" in edits[-1][1]
    assert not any(s[0] == "answer" for s in screen.sent), "итог ушёл отдельным сообщением"


# ── токен агента: сообщение удаляется и при отказе ───────────────────────────

async def test_gateway_token_message_deleted_even_when_rejected(services, fake_bot):
    st = FakeState()
    typed = _msg(fake_bot, ADMIN, "not-a-token")
    deleted = {"n": 0}

    async def delete():
        deleted["n"] += 1
    typed.delete = delete
    await _admin(services)(sh.gateway_token_received, typed, st)
    assert deleted["n"] == 1
    assert any("не похоже на токен" in s[1] for s in typed.sent if s[0] == "answer")


# ── удаление устройства пользователем: финишер, потом меню ───────────────────

async def test_client_delete_last_device_goes_to_main(services, fake_bot, make_active_client):
    from awgbot.bot.callbacks import DelDeviceCB
    cl = make_active_client(tg_id=6410, device_limit=2)
    dc = services.add_device(cl.id, "Телефон")
    cb, screen = _cb(fake_bot, cl.tg_id)
    await Thin(services, cl.tg_id, cl)(ch.device_delete_confirm, cb, DelDeviceCB(device_id=dc.device_id, stage="confirm"))
    edits = [s for s in screen.sent if s[0] == "edit_text"]
    assert edits[-1][1].startswith("🗑 Устройство «Телефон» удалено · можно добавить ещё 2\n\n👋 "), \
        "после последнего — итог первой строкой главной, а не пустой список"
    assert edits[-1][2] is not None
    assert not any(s[0] == "answer" for s in screen.sent), "итог удаления остался в чате отдельным сообщением"


async def test_client_delete_one_of_two_returns_to_device_list(services, fake_bot,
                                                                make_active_client):
    from awgbot.bot.callbacks import DelDeviceCB
    cl = make_active_client(tg_id=6411, device_limit=3)
    a = services.add_device(cl.id, "A"); services.add_device(cl.id, "B")
    cb, screen = _cb(fake_bot, cl.tg_id)
    await Thin(services, cl.tg_id, cl)(ch.device_delete_confirm, cb, DelDeviceCB(device_id=a.device_id, stage="confirm"))
    edits = [s for s in screen.sent if s[0] == "edit_text"]
    assert edits[-1][1] == "🗑 Устройство «A» удалено · можно добавить ещё 2\n\n📱 <b>Устройства</b> · 1 из 3"
    labels = [b.text for row in edits[-1][2].inline_keyboard for b in row]
    assert labels[0] == "🔴 B", labels


async def test_screen_after_creation_says_menu(services, fake_bot, make_active_client):
    """Экран «✅ … создано» — выход «⬅️ В меню», не «⬅️ Назад»: возвращаться
    некуда, приглашение уже убрано."""
    cl = make_active_client(tg_id=6412, device_limit=2)
    st = FakeState(); await st.update_data(for_friend=False)
    typed = _msg(fake_bot, cl.tg_id, "Тел")
    await Thin(services, cl.tg_id, cl)(ch.device_add_name, typed, state=st)
    answers = [s for s in typed.sent if s[0] == "answer" and s[2] is not None]
    labels = [b.text for row in answers[-1][2].inline_keyboard for b in row]
    assert "⬅️ В меню" in labels and "⬅️ Назад" not in labels


def test_limit_changed_notice_uses_arrow():
    from awgbot.bot import texts
    assert texts.limit_changed_notice(1, 2) == "Лимит устройств изменён: 1 → 2"
    assert texts.limit_changed_notice(2, 0) == "Лимит устройств изменён: 2 → ∞", "«∞», не «без ограничения»"


# ── РФ-доступ: строки добавились, кнопки — нет ──

async def test_rf_lines_do_not_change_buttons_on_admin_screens(services, fake_bot, make_active_client):
    """Строка РФ — только текст: карточки профиля и устройства и разбивка
    потребления с ней несут те же кнопки, что без неё. Лишняя кнопка сдвинула
    бы раскладку, к которой админ привык, и сломала бы пагинацию."""
    from aiogram.filters import CommandObject
    # РФ-доступ профилю не разрешён: до байтов строк РФ нет, после — есть
    c = make_active_client("Ксюша", tg_id=6400)
    dc = services.add_device(c.id, "Телефон")
    # без трафика профиля нет в дереве — и сравнивать было бы нечего
    services.db.add_traffic_bulk([(dc.device_id, 1024 ** 3, 1024 ** 3)])

    async def buttons():
        out = []
        cb, nav = _cb(fake_bot, ADMIN)
        from awgbot.bot.handlers.admin.clients import profile_open
        await _admin(services)(profile_open, cb, ClientCB(action="open", client_id=c.id), state=FakeState())
        out.append([s for s in nav.sent if s[0] == "edit_text"][-1])
        cb, nav = _cb(fake_bot, ADMIN)
        services.ensure_admin_client()
        await Thin(services, ADMIN, role="admin")(ah.admin_device_open, cb, DeviceCB(action="open", device_id=dc.device_id),
                                                  state=FakeState())
        out.append([s for s in nav.sent if s[0] == "edit_text"][-1])
        for payload in ("traffic", f"traffic-{c.id}"):
            services.db.set_nav_message_id(ADMIN, None)
            m = _msg(fake_bot, ADMIN, f"/start {payload}")
            await ah.admin_start(m, services, FakeState(),
                                 command=CommandObject(prefix="/", command="start", args=payload))
            out.append([s for s in m.sent if s[0] == "answer"][-1])
        texts_ = [t for _, t, _ in out]
        kbs = [[(b.text, b.callback_data) for row in mk.inline_keyboard for b in row] for _, _, mk in out]
        return texts_, kbs

    texts0, before = await buttons()
    services.db.rf_add_bulk([(dc.device_id, 1024 ** 3, 1024 ** 3)])
    texts1, after = await buttons()
    assert not any("🇷🇺" in t for t in texts0), texts0
    assert all("🇷🇺" in t for t in texts1), "строка РФ не появилась — сравнение ничего не проверяет"
    assert after == before, "строка РФ поменяла кнопки на экранах админа"


# ── удалённое живое меню забывается ──────────────────────────────────────────

async def test_settings_input_does_not_touch_the_deleted_prompt(services, fake_bot, monkeypatch):
    """Приглашение к вводу — живое меню; уборка после ввода его удаляет, и
    следующий показ не должен снимать кнопки с того, чего в чате нет: раньше
    на каждый ввод уходил лишний запрос к Bot API с ошибкой."""
    from awgbot.common import settings
    monkeypatch.setattr(settings, "set_value", lambda k, v: [k])
    st = FakeState()
    cb, prompt = _cb(fake_bot, ADMIN)
    services.db.nav_touch(ADMIN, prompt.message_id)
    await sh.edit_value(cb, SetCB(sec="mon", act="edit", key="app.scheduler.monitor_minutes"),
                        st, services)
    await sh.receive_value(_msg(fake_bot, ADMIN, "5"), st, services)
    assert prompt.message_id in _deleted(fake_bot)
    edited = [r[2] for r in fake_bot.records if r[0] == "edit_markup"]
    assert prompt.message_id not in edited, "снятие кнопок с удалённого приглашения"


async def test_menu_under_the_issued_link_becomes_the_main_screen(services, fake_bot, make_active_client):
    """«⬅️ В меню» под выданной ссылкой: завершитель не удаляется, а правится в
    главную — иначе правка удалённого падала, и человек оставался без меню."""
    c = make_active_client("Вася", tg_id=4100)
    dev = services.add_device(c.id, "Телефон")
    cb, card = _cb(fake_bot, 4100)
    await Thin(services, 4100, c)(ch.device_gen, cb, DeviceCB(action="gen_link", device_id=dev.device_id))
    finisher_id = services.db.get_nav_message_id(4100)
    assert finisher_id is not None and finisher_id != card.message_id
    cb2 = FakeCallback(message=FakeMessage(chat_id=4100, user_id=4100, bot=fake_bot, message_id=finisher_id),
                       user_id=4100, bot=fake_bot)
    await Thin(services, 4100, c)(ch.menu_main, cb2, state=FakeState())
    assert finisher_id not in _deleted(fake_bot), "завершитель удалён, а потом правился"
    assert services.db.get_nav_message_id(4100) == finisher_id
    assert [s for s in cb2.message.sent if s[0] == "edit_text"], "главная на месте завершителя"


async def test_own_block_does_not_notify_the_one_who_pressed(services, fake_bot, make_active_client):
    """Пользователь блокирует своё устройство: итог он видит на экране, уведомление
    самому себе — шум. Держатель узнаёт честную причину — «владельцем», а не
    «закончилась подписка»."""
    from awgbot.agent.blocks import DeviceBlock
    c = make_active_client("Вася", tg_id=4200)
    dev = services.add_device(c.id, "Телефон")
    code = services.make_device_friendly(dev.device_id)
    services.activate_friend(code, tg_id=4201)
    notes = eventto.sent(services, lambda: services.block_device_manual(dev.device_id, DeviceBlock.USER, True,
                                                                        actor_tg=4200))
    assert [n.tg_id for n in notes] == [4201], notes
    assert eventkit.names(notes) == ["evt_profile_blocked.device_by_owner"], notes[0].text
    notes = eventto.sent(services, lambda: services.unblock_device_manual(dev.device_id, DeviceBlock.USER, True,
                                                                          actor_tg=4201))
    assert [n.tg_id for n in notes] == [4200], "держатель снял свой блок — владельцу сообщаем, ему нет"
    notes = eventto.sent(services, lambda: services.block_device_manual(dev.device_id, DeviceBlock.ADMIN_NOTIFIED,
                                                                        True, actor_tg=ADMIN))
    assert sorted(n.tg_id for n in notes) == [4200, 4201]
    assert eventkit.to(notes, ev.evt_profile_blocked, "device_by_admin").count(4201) == 1, [n.text for n in notes]
