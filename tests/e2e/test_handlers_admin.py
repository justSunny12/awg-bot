"""E2E: admin-хендлеры (прямой вызов с фейками) — панель, пользователи, создание,
удаление, обещание после перезапуска, окна и финишеры обновления.

Главная (с РФ-строкой по состояниям), список и карточка профиля, создание,
приглашение и удаление — в эталоне tests/screens/admin.txt; здесь — БД,
память диалога, живое меню, история окон и главные пользователя и гостя."""
import pytest

from awgbot.bot.handlers import admin as admin_h
from awgbot.bot.callbacks import ClientCB, PeriodCB
from awgbot.common import config
from tests.botagent import Thin
from tests.conftest import FakeCallback, FakeMessage, FakeState

pytestmark = pytest.mark.e2e

ADMIN = config.ADMIN_ID


def _admin(services) -> Thin:
    """Обработчик над агентом от администратора — агент знает его, как после старта службы."""
    services.ensure_admin_client()
    return Thin(services, config.ADMIN_ID, role="admin")


def _admin_cb(services, bot, data=""):
    nav = FakeMessage(chat_id=ADMIN, user_id=ADMIN, bot=bot)
    return FakeCallback(data=data, message=nav, user_id=ADMIN, bot=bot), nav


# ── панель ───────────────────────────────────────────────────────────────────
async def test_admin_start_remembers_the_panel_as_the_live_menu(services, fake_bot,
                                                              make_active_client):
    """/start рисует панель и запоминает её как активное меню (панель поверх
    текущего сообщения по «В меню» — снимок adm.main.menu)."""
    services.ensure_admin_client()
    make_active_client(tg_id=6000, name="Клиент")
    msg = FakeMessage(text="/start", chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)
    await admin_h.admin_start(msg, services, FakeState())
    assert services.db.get_nav_message_id(ADMIN) is not None, "панель не стала активным меню"


# ── создание пользователя (FSM: имя → лимит → трафик → период) ────────────────
async def test_create_client_full_fsm(services, fake_bot):
    """Каждый ввод ложится в память диалога, выбор срока создаёт профиль."""
    services.ensure_admin_client()
    state = FakeState()
    m = lambda text: FakeMessage(text=text, chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)

    thin = Thin(services, ADMIN, role="admin")
    await thin(admin_h.add_client_name, m("Новичок"), state=state)
    assert (await state.get_data())["name"] == "Новичок"
    await thin(admin_h.add_client_limit, m("3"), state=state)
    assert (await state.get_data())["limit"] == 3
    await thin(admin_h.add_client_traffic, m("100"), state=state)
    assert (await state.get_data())["traffic_gb"] == 100

    # выбор периода → создание пользователя
    cb, nav = _admin_cb(services, fake_bot)
    await _admin(services)(admin_h.add_client_period, cb, PeriodCB(kind="year", ctx="create"), state=state)
    names = [c.name for c in services.db.list_clients(include_service=False)]
    assert "Новичок" in names


# ── регенерация инвайта / удаление ───────────────────────────────────────────
async def test_regen_invite(services, fake_bot):
    """Новое приглашение меняет код: старая ссылка перестаёт работать."""
    services.ensure_admin_client()                   # агент знает администратора, как после старта службы
    created = services.create_client("Пенд", 1, "year")
    old = created.invite_code
    cb, nav = _admin_cb(services, fake_bot)
    await Thin(services, ADMIN, role="admin")(
        admin_h.regen_invite, cb, ClientCB(action="regen_invite", client_id=created.client_id))
    new_code = services.db.get_client(created.client_id).invite_code
    assert new_code != old


async def test_client_delete_apply(services, make_active_client, fake_bot):
    """«🗑 Удалить» стирает профиль из БД."""
    client = make_active_client(name="НаУдаление", tg_id=7002)
    services.add_device(client.id, "d")
    cb, nav = _admin_cb(services, fake_bot)
    await _admin(services)(admin_h.client_delete_apply,
        cb, ClientCB(action="delete_yes", client_id=client.id))
    assert services.db.get_client(client.id) is None


async def test_client_delete_ask_keeps_profile(services, make_active_client, fake_bot):
    """Вопрос об удалении ничего не удаляет (цена с одним устройством —
    снимок adm.cl.delete.one)."""
    client = make_active_client(name="Остаётся", tg_id=7003)
    services.add_device(client.id, "Тел")
    cb, nav = _admin_cb(services, fake_bot)
    services.ensure_admin_client()                   # агент знает администратора, как после старта службы
    await Thin(services, ADMIN, role="admin")(
        admin_h.client_delete_confirm, cb, ClientCB(action="delete", client_id=client.id))
    assert services.db.get_client(client.id) is not None, "вопрос об удалении удалил профиль"


# ── обещание вернуться после перезапуска ─────────────────────────────────────

async def test_restart_promise_is_kept_by_the_new_process(services, fake_bot):
    """«Вернётся через несколько секунд» обещает уходящий процесс, а исполняет
    новый: обещание подменяется отчётом, следом приходит панель.

    Прежде не исполнял никто — после старта в чат никто не пишет, и админ
    оставался с мёртвым сообщением без кнопок, пока сам не слал /start.
    """
    from awgbot.bot import texts
    services.set_restart_wait(ADMIN, 4242)
    await admin_h.restore_panel_after_restart(fake_bot, services)

    edits = [r for r in fake_bot.records if r[0] == "edit_message_text"]
    assert len(edits) == 1 and edits[0][1] == ADMIN
    assert edits[0][2] == texts.BOT_RESTARTED, "обещание не сменилось отчётом"

    sent = [r for r in fake_bot.records if r[0] == "send_message"]
    assert len(sent) == 1, "панель не пришла отдельным сообщением"
    assert services.db.get_nav_message_id(ADMIN) != 4242, \
        "активным меню осталось отчётное сообщение — два живых меню в чате"


async def test_restart_promise_is_one_shot(services, fake_bot):
    """Флаг одноразовый: иначе каждый следующий старт переписывал бы давно
    отработавшее сообщение — в том числе спустя недели."""
    services.set_restart_wait(ADMIN, 4242)
    await admin_h.restore_panel_after_restart(fake_bot, services)
    fake_bot.records.clear()
    await admin_h.restore_panel_after_restart(fake_bot, services)
    assert fake_bot.records == []


async def test_ordinary_start_says_nothing(services, fake_bot):
    """Перезапуск не из чата (ребут хоста, падение, systemctl руками) — молчим.
    Панель без спроса была бы шумом, которого админ не заказывал."""
    await admin_h.restore_panel_after_restart(fake_bot, services)
    assert fake_bot.records == []


async def test_restart_panel_survives_an_unavailable_message(services, fake_bot, monkeypatch):
    """Сообщение удалили или оно старше суток — отчёт потерян, но панель обязана
    прийти всё равно: остаться без навигации админ не должен."""
    async def boom(*a, **k):
        raise RuntimeError("message to edit not found")
    monkeypatch.setattr(fake_bot, "edit_message_text", boom)

    services.set_restart_wait(ADMIN, 4242)
    await admin_h.restore_panel_after_restart(fake_bot, services)

    sent = [r for r in fake_bot.records if r[0] == "send_message"]
    assert len(sent) == 1 and sent[0][1] == ADMIN
    assert services.db.get_nav_message_id(ADMIN) != 4242, "нав указывает на мёртвое сообщение"

async def test_only_the_last_update_finisher_keeps_its_menu_button(
        services, fake_bot, monkeypatch):
    """Цепочка ступеней self-update — живая кнопка «В меню» только у последнего
    финишера. У прежнего она снимается при отправке следующего; текст его при
    этом не трогается — история «какая ступень чем закончилась» остаётся.
    """
    from awgbot.runtime.main import report_update_result
    from awgbot.domain.services import Notification
    from awgbot.bot import keyboards as kb
    import awgbot.common.config as cfg

    step = {"n": 0}

    def fake_confirm():
        step["n"] += 1
        return Notification(cfg.ADMIN_ID, f"обновлён, ступень {step['n']}",
                            reply_markup=kb.update_done_menu())

    monkeypatch.setattr(services, "confirm_applied_update", fake_confirm)

    await report_update_result(fake_bot, services)       # ступень 1
    await report_update_result(fake_bot, services)       # ступень 2 (рестарт)
    await report_update_result(fake_bot, services)       # ступень 3

    stripped = [mid for kind, chat, mid in fake_bot.records if kind == "edit_markup"]
    sent = [r for r in fake_bot.records if r[0] == "send_message"]
    assert len(sent) == 3, "финишеры не отправлены"
    # у двух прошлых кнопки сняты, у последнего — нет; история знает только его
    assert len(stripped) == 2, "снято не у всех прошлых (или у лишнего)"
    remaining = services.pop_update_reports()
    assert len(remaining) == 1 and remaining[0][1] not in stripped


async def test_a_finisher_delivered_by_a_deferred_retry_still_loses_its_button(
        services, fake_bot, monkeypatch):
    """Финишер ступени, которому Telegram ответил 429 дольше предела: отправка
    вернула None, сообщение дошло отложенным повтором позже. Его id всё равно
    попадает в историю окон обновления — иначе следующая ступень кнопку «В
    меню» у него не снимет и в чате останутся две живые."""
    import asyncio
    import types
    from aiogram.exceptions import TelegramRetryAfter
    from aiogram.methods import SendMessage
    from awgbot.bot import notifier
    from awgbot.runtime.main import report_update_result
    from awgbot.domain.services import Notification
    from awgbot.bot import keyboards as kb
    import awgbot.common.config as cfg

    fake_asyncio = types.ModuleType("asyncio")
    fake_asyncio.__dict__.update(vars(asyncio))
    real_sleep = asyncio.sleep

    async def no_sleep(sec, *a, **k):
        await real_sleep(0)
    fake_asyncio.sleep = no_sleep
    monkeypatch.setattr(notifier, "asyncio", fake_asyncio)     # пауза 429 не ждётся
    flood = [TelegramRetryAfter(method=SendMessage(chat_id=1, text="x"),
                                message="Too Many Requests", retry_after=300)]
    plain_send = fake_bot.send_message

    async def send_message(chat_id, text, **kw):
        if flood:
            raise flood.pop()
        return await plain_send(chat_id, text, **kw)
    monkeypatch.setattr(fake_bot, "send_message", send_message)

    step = {"n": 0}

    def fake_confirm():
        step["n"] += 1
        return Notification(cfg.ADMIN_ID, f"обновлён, ступень {step['n']}",
                            reply_markup=kb.update_done_menu())
    monkeypatch.setattr(services, "confirm_applied_update", fake_confirm)

    await report_update_result(fake_bot, services)       # ступень 1: 429 на 300 с
    assert not [r for r in fake_bot.records if r[0] == "send_message"], "ждали паузу на месте"
    while notifier._deferred:
        await asyncio.gather(*list(notifier._deferred), return_exceptions=True)
    first = services.pop_update_reports()
    assert len(first) == 1, "сообщение отложенного повтора не запомнено как окно обновления"
    services.remember_update_report(*first[0])

    await report_update_result(fake_bot, services)       # ступень 2
    stripped = [mid for kind, chat, mid in fake_bot.records if kind == "edit_markup"]
    assert stripped == [first[0][1]], "кнопка у финишера с отложенной доставкой не снята"


async def test_a_finisher_delivered_after_the_next_stage_was_announced_drops_its_own_button(
        services, fake_bot, monkeypatch):
    """Финишер ступени получил 429 дольше предела, а планировщик тем временем объявил
    «доступна следующая» (у неё своя кнопка). Повтор финишера доходит последним: его
    «В меню» снимается сразу и в историю окон не идёт — последней живой в чате
    остаётся кнопка актуального окна, а не запоздалого отчёта о прошлой ступени."""
    import asyncio
    import types
    from aiogram.exceptions import TelegramRetryAfter
    from aiogram.methods import SendMessage
    from awgbot.bot import notifier
    from awgbot.runtime.main import report_update_result
    from awgbot.runtime.scheduler import notify_update_available
    from awgbot.domain.services import Notification
    from tests import eventkit
    from awgbot.bot import keyboards as kb
    import awgbot.common.config as cfg

    fake_asyncio = types.ModuleType("asyncio")
    fake_asyncio.__dict__.update(vars(asyncio))
    real_sleep = asyncio.sleep
    gate = asyncio.Event()

    async def held_sleep(sec, *a, **k):
        if sec > notifier._RETRY_AFTER_CAP:
            await gate.wait()                                # отложенный повтор — когда скажем
        await real_sleep(0)
    fake_asyncio.sleep = held_sleep
    monkeypatch.setattr(notifier, "asyncio", fake_asyncio)
    flood = [TelegramRetryAfter(method=SendMessage(chat_id=1, text="x"),
                                message="Too Many Requests", retry_after=300)]
    plain_send = fake_bot.send_message
    ids = iter(range(700, 800))

    async def send_message(chat_id, text, **kw):
        if flood:
            raise flood.pop()
        msg = await plain_send(chat_id, text, **kw)
        msg.message_id = next(ids)
        return msg
    monkeypatch.setattr(fake_bot, "send_message", send_message)
    monkeypatch.setattr(services, "confirm_applied_update",
                        lambda: Notification(cfg.ADMIN_ID, "обновлён, ступень 1", reply_markup=kb.update_done_menu()))

    await report_update_result(fake_bot, services)           # 429 на 300 с — повтор фоном
    await notify_update_available(fake_bot, services, types.SimpleNamespace(tag="v9.9.9", body="- следующая"))
    await eventkit.deliver(services, fake_bot)               # «доступна следующая» — событием очереди
    sent = [r for r in fake_bot.records if r[0] == "send_message"]
    assert len(sent) == 1 and "9.9.9" in sent[0][2], sent
    gate.set()
    while notifier._deferred:
        await asyncio.gather(*list(notifier._deferred), return_exceptions=True)
    sent = [r for r in fake_bot.records if r[0] == "send_message"]
    assert len(sent) == 2 and sent[-1][2].startswith("обновлён"), "запоздалый финишер не дошёл"
    stripped = [mid for kind, chat, mid in fake_bot.records if kind == "edit_markup"]
    assert stripped == [701], f"кнопка запоздалого финишера ниже «доступна следующая» осталась живой: {fake_bot.records}"
    assert services.pop_update_reports() == [], "снятое окно попало в историю"


async def test_admin_start_purges_menu_history(services, fake_bot):
    """/start админа удаляет все прошлые меню чата (история ведётся send_menu/edit_nav)."""
    from awgbot.bot.handlers import admin as admin_h
    from tests.conftest import FakeMessage, FakeState
    import awgbot.common.config as cfg
    chat = cfg.ADMIN_ID
    for mid in (101, 102, 103):
        services.db.nav_touch(chat, mid)
    msg = FakeMessage(chat_id=chat, user_id=chat, bot=fake_bot)
    await admin_h.admin_start(msg, services, FakeState())
    deleted = sorted(r[2] for r in fake_bot.records if r[0] == "delete_message")
    assert deleted == [101, 102, 103]
    assert services.db.pop_nav_history(chat) != [101, 102, 103], "история не очищена"

async def test_menu_button_dismisses_every_other_update_window(services, fake_bot):
    """«В меню» на любом окне обновления снимает кнопки и у всех остальных —
    в цепочке ступеней живой должна остаться одна."""
    from awgbot.bot.handlers import admin as admin_h
    from tests.conftest import FakeCallback, FakeMessage, FakeState
    import awgbot.common.config as cfg
    chat = cfg.ADMIN_ID
    for mid in (501, 502, 503):
        services.remember_update_report(chat, mid)
    msg = FakeMessage(chat_id=chat, user_id=chat, bot=fake_bot, message_id=503)
    cb = FakeCallback(message=msg, user_id=chat, bot=fake_bot)
    await admin_h.update_menu(cb, services, FakeState())
    # фильтр ДО распаковки: у записей фейка разная длина
    stripped = sorted(r[2] for r in fake_bot.records if r[0] == "edit_markup")
    assert stripped == [501, 502], "остальные окна — через бота, по одному разу"
    assert ("edit_reply_markup", chat) in fake_bot.records, "текущее — своим методом"
    assert services.pop_update_reports() == [], "история не очищена"


# ── РФ-часть трафика: только у админа ────────────────────────────────────────
# строка на главной админа по состояниям функции и учёта — снимки adm.main.rf_*

GB = 1024 ** 3


def _rf_world(services, fake_routing, monkeypatch, *, enabled, rx=0, tx=0, error=""):
    """Функция развёрнута (линк в конфиге) и включена/выключена; итог месяца и
    ошибка учёта — в состоянии, как их оставил опрос."""
    monkeypatch.setattr(services, "routing_provisioned", lambda: True)
    fake_routing.enabled = enabled
    services.db.set_state("rf_month_rx", str(rx))
    services.db.set_state("rf_month_tx", str(tx))
    services.db.set_state("rf_acct_error", error)


async def test_client_and_guest_home_do_not_change_with_rf_data(services, fake_bot, fake_routing,
                                                               make_active_client, monkeypatch):
    """РФ-потребление — сведения о человеке, только админу: главная пользователя и
    гостя с накопленным РФ та же, что без него."""
    from awgbot.bot.handlers import client as client_h
    from awgbot.bot.handlers import friend as fh
    owner = make_active_client(tg_id=6100, name="Вася")
    dc = services.add_device(owner.id, "Тел")
    lent = services.add_device(owner.id, "Ноут")
    res = services.activate_friend(services.make_device_friendly(lent.device_id), tg_id=96100)
    assert res.ok, res.reason

    async def homes():
        m1 = FakeMessage(text="/start", chat_id=6100, user_id=6100, bot=fake_bot)
        from tests.botagent import Thin
        await Thin(services, 6100, services.db.get_client(owner.id))(client_h.start_client, m1, state=FakeState())
        m2 = FakeMessage(text="/start", chat_id=96100, user_id=96100, bot=fake_bot)
        await Thin(services, 96100, res.holder, "invited")(fh.friend_start, m2, state=FakeState())
        return ([s[1] for s in m1.sent if s[0] == "answer"][-1],
                [s[1] for s in m2.sent if s[0] == "answer"][-1])

    before = await homes()
    _rf_world(services, fake_routing, monkeypatch, enabled=True, rx=5 * GB, tx=7 * GB)
    services.db.rf_add_bulk([(dc.device_id, GB, 2 * GB), (lent.device_id, GB, GB)])
    after = await homes()
    assert after == before, "главная пользователя или гостя изменилась от РФ-данных"
    assert all("учёт" not in t and "🇷🇺 РФ-доступ:" not in t for t in after)
