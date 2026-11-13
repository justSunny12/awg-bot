"""E2E: условная маршрутизация в интерфейсе — раздел пользователя, тумблеры,
личный список адресов, админское разрешение.

Инфраструктура подменена (fake_routing), поэтому проверяем, что реально
меняется в БД, наборах и диалоге. Экраны раздела, «Шлюзов», главных и
карточек — в эталонах tests/screens/*.txt (cl.rf.*, adm.rf.*, adm.rt.*,
gst.rf.*); здесь — только ветки, которых в эталонах нет.
"""
import pytest

from awgbot.bot import keyboards as kb
from awgbot.bot.handlers import rfaccess as rf
from awgbot.bot.handlers import routing as routing_h
from awgbot.bot.callbacks import RoutingCB
from awgbot.common import config
from awgbot.infra import routing as _rt
from awgbot.proto import events as ev
from tests import eventkit
from tests.botagent import Thin
from tests.conftest import FakeCallback, FakeMessage, FakeState
from tests.integration._services_routing_common import _routing_all

pytestmark = pytest.mark.e2e


def _cb(bot, uid, data=""):
    nav = FakeMessage(chat_id=uid, user_id=uid, bot=bot)
    return FakeCallback(data=data, message=nav, user_id=uid, bot=bot), nav


def _thin(services, event, client):
    """Обработчик раздела над агентом — как его позвал бы диспетчер: актор — тот, кто нажал или
    написал. Администратор (client=None) — с ролью в идентичности, как после старта службы."""
    if client is None:
        services.ensure_admin_client()
    return Thin(services, event.from_user.id, client)


async def _all_apply(bot, uid, ref, client, services):
    """«Все устройства» и «✅ Применить» — два нажатия с одним FSM: тумблер
    только отмечает, применяет вторая кнопка."""
    st = FakeState()
    cb, _ = _cb(bot, uid)
    await _thin(services, cb, client)(rf.routing_all_toggle, cb, RoutingCB(action="all", ref=ref), state=st)
    cb, nav = _cb(bot, uid)
    await _thin(services, cb, client)(rf.routing_apply, cb, RoutingCB(action="apply", ref=ref), state=st)
    return cb, nav


async def _dev_apply(bot, uid, dev_id, ref, client, services):
    """Отметить устройство и применить."""
    st = FakeState()
    cb, _ = _cb(bot, uid)
    await _thin(services, cb, client)(rf.routing_device_toggle, cb, RoutingCB(action="dev", ref=dev_id), state=st)
    cb, nav = _cb(bot, uid)
    await _thin(services, cb, client)(rf.routing_apply, cb, RoutingCB(action="apply", ref=ref), state=st)
    return cb, nav


async def _allow_apply(bot, sh, client_id, services):
    """«Кому доступен»: отметить профиль и применить."""
    from awgbot.bot.callbacks import SetCB
    from awgbot.common import config
    st = FakeState()
    cb, _ = _cb(bot, config.ADMIN_ID)
    await sh.routing_action(cb, SetCB(sec="rt", act="do", key="allow", val=str(client_id)), services, st)
    cb, _ = _cb(bot, config.ADMIN_ID)
    await sh.routing_action(cb, SetCB(sec="rt", act="do", key="allow_apply"), services, st)
    return cb


def _allowed_client(services, make_active_client, tg_id):
    """Пользователь с выданным разрешением админа (верхний слой флага)."""
    c = make_active_client(tg_id=tg_id)
    services.set_routing_allowed(c.id, True)
    return services.db.get_client(c.id)


# ── отзыв разрешения: старые кнопки не работают ──────────────────────────────

async def test_revoked_permission_blocks_stale_button(
        services, make_active_client, fake_bot):
    """У человека открыт экран со старыми кнопками, а разрешение уже отозвали —
    действие должно отбиться, а не сработать (отказ того же обработчика —
    снимок adm.rf.all.denied)."""
    c = _allowed_client(services, make_active_client, 72)
    services.set_routing_allowed(c.id, False)
    c = services.db.get_client(c.id)
    cb, _ = _cb(fake_bot, 72)
    await _thin(services, cb, c)(rf.routing_all_toggle, cb, RoutingCB(action="all", ref=c.id), state=FakeState())
    assert services.routing_profile_on(c.id) is False, "старая кнопка сработала после отзыва"


# ── тумблеры ─────────────────────────────────────────────────────────────────

async def test_bulk_toggle_flips_and_persists(services, make_active_client, fake_bot):
    """Массовое действие с экрана устройств. Направление выводится из состояния:
    выключено — включаем всё, включено хоть что-то — выключаем всё."""
    c = _allowed_client(services, make_active_client, 73)
    services.add_device(c.id, "Телефон")                  # включено с рождения
    # сам тумблер ничего не применяет
    cb, _ = _cb(fake_bot, 73)
    await _thin(services, cb, c)(rf.routing_all_toggle, cb, RoutingCB(action="all", ref=c.id), state=FakeState())
    assert services.routing_profile_on(c.id) is True, "тумблер применил без «Применить»"
    cb, _ = await _all_apply(fake_bot, 73, c.id, c, services)
    assert services.routing_profile_on(c.id) is False
    assert cb.answers[-1][0] == "Устройство «Телефон»: РФ-доступ выключен", cb.answers

    c = services.db.get_client(c.id)
    await _all_apply(fake_bot, 73, c.id, c, services)
    assert services.routing_profile_on(c.id) is True


# ── личный список ────────────────────────────────────────────────────────────

async def test_add_domains_reports_each_line(services, make_active_client, fake_bot):
    """Пачка списком: ссылки сводятся к домену, мусорная строка не мешает
    остальным — в список попадает ровно то, что годится. Взять половину или
    сохранить ссылку целиком — сайт так и откроется с зарубежного адреса."""
    c = _allowed_client(services, make_active_client, 77)
    st = FakeState()
    cb, nav = _cb(fake_bot, 77)
    await _thin(services, cb, c)(rf.routing_add_start, cb, RoutingCB(action="add", ref=c.id), state=st)
    msg = FakeMessage(text="https://www.bank.com/x\nсбер.мусор_\nnetflix.com",
                      chat_id=77, user_id=77, bot=fake_bot)
    await _thin(services, msg, c)(rf.routing_add_apply, msg, state=st)
    assert set(services.routing_domains(c.id)) == {"bank.com", "netflix.com"}


async def test_delete_by_stale_index_does_not_remove_wrong_domain(
        services, make_active_client, fake_bot):
    """Индекс из старого экрана не должен удалить не тот адрес: список
    перечитывается, границы проверяются (отказ — снимок adm.rf.del.stale_idx)."""
    c = _allowed_client(services, make_active_client, 78)
    services.routing_add_domains(c.id, "a.com b.com")
    cb, _ = _cb(fake_bot, 78)
    await _thin(services, cb, c)(rf.routing_delete, cb, RoutingCB(action="del", ref=c.id, idx=9))
    assert services.routing_domains(c.id) == ["a.com", "b.com"], "удалён не тот адрес"


async def test_delete_removes_selected_domain(services, make_active_client, fake_bot):
    c = _allowed_client(services, make_active_client, 79)
    services.routing_add_domains(c.id, "a.com b.com")
    cb, _ = _cb(fake_bot, 79)
    await _thin(services, cb, c)(rf.routing_delete, cb, RoutingCB(action="del", ref=c.id, idx=0,
                                                 tag=kb.entry_tag("a.com")))
    assert services.routing_domains(c.id) == ["b.com"]


async def test_clear_confirm_then_apply(services, make_active_client, fake_bot):
    c = _allowed_client(services, make_active_client, 80)
    services.routing_add_domains(c.id, "a.com b.com")
    cb, nav = _cb(fake_bot, 80)
    await _thin(services, cb, c)(rf.routing_clear_ask, cb, RoutingCB(action="clear", ref=c.id))
    assert services.routing_domains(c.id) == ["a.com", "b.com"]   # ещё не тронуто

    cb2, _ = _cb(fake_bot, 80)
    await _thin(services, cb2, c)(rf.routing_clear_apply, cb2, RoutingCB(action="clear_yes", ref=c.id))
    assert services.routing_domains(c.id) == []


# ── разрешение и профиль админа ──────────────────────────────────────────────

async def test_grant_from_settings_screen(services, make_active_client, fake_bot):
    """Выдача разрешения из настроек — тот же верхний слой флага."""
    from awgbot.bot.handlers import settings as settings_h
    from awgbot.bot.callbacks import SetCB
    from awgbot.common import config

    c = make_active_client(tg_id=91)
    st = FakeState()
    cb, _ = _cb(fake_bot, config.ADMIN_ID)
    await settings_h.routing_action(
        cb, SetCB(sec="rt", act="do", key="allow", val=str(c.id)), services, st)
    assert services.db.get_client(c.id).routing_allowed == 0, "отметка применилась без «Применить»"
    cb, _ = _cb(fake_bot, config.ADMIN_ID)
    await settings_h.routing_action(cb, SetCB(sec="rt", act="do", key="allow_apply"), services, st)
    assert services.db.get_client(c.id).routing_allowed == 1

    st = FakeState()
    cb2, _ = _cb(fake_bot, config.ADMIN_ID)
    await settings_h.routing_action(
        cb2, SetCB(sec="rt", act="do", key="allow", val=str(c.id)), services, st)
    cb2, _ = _cb(fake_bot, config.ADMIN_ID)
    await settings_h.routing_action(cb2, SetCB(sec="rt", act="do", key="allow_apply"), services, st)
    assert services.db.get_client(c.id).routing_allowed == 0


def test_admin_has_access_without_grant(services, make_active_client):
    """Админу разрешение не требуется — он его сам и выдаёт. Иначе пришлось бы
    отмечать галочку себе, а в списке профилей появилась бы бессмысленная строка."""
    from awgbot.common import config
    admin = make_active_client(tg_id=config.ADMIN_ID)
    assert admin.routing_allowed == 0
    assert services.routing_allowed_for(admin) is True
    assert admin.id not in [c.id for c in services.routing_grantable_clients()]

    dc = services.add_device(admin.id, "Телефон")
    _routing_all(services, admin.id, True)
    assert services.db.routing_active_addresses(config.ADMIN_ID) == {admin.id: [dc.address]}


async def test_admin_can_enable_feature_for_himself(services, make_active_client,
                                                    fake_bot, monkeypatch):
    """Middleware отдаёт админу role=admin и client=None, поэтому роутер
    пользователя должен уметь достать его собственный профиль сам — иначе админ мог бы
    раздавать доступ другим, но не включить функцию себе."""
    from awgbot.common import config
    monkeypatch.setattr(config, "ROUTING_ENABLED", True)
    c = make_active_client(tg_id=config.ADMIN_ID)
    dc = services.add_device(c.id, "Телефон")

    # client=None — ровно то, что придёт из middleware для админа
    await _all_apply(fake_bot, config.ADMIN_ID, 0, None, services)

    assert services.routing_profile_on(c.id) is True
    assert services.db.routing_active_addresses(config.ADMIN_ID) == {c.id: [dc.address]}


def test_status_line_appears_for_everyone_granted(services, make_active_client):
    """Строка о РФ-шлюзе — в общем статусном блоке, рядом со статусом сервера.

    Показывается всем, кому админ функцию разрешил, — в том числе когда режим у
    человека выключен: она отвечает на вопрос «а работает ли оно вообще»,
    который иначе задаётся заходом в раздел, и полезнее всего как раз перед
    включением. Не разрешил — строки нет вовсе: рассказывать про механизм тому,
    кому он недоступен, значит шуметь. Сами строки главной — эталоны
    cl.main.one, cl.main.rf, cl.main.rf_off, cl.main.rf_down.
    """
    c = make_active_client(tg_id=95)
    assert services.routing_health_for_client(c) is None

    services.set_routing_allowed(c.id, True)
    c = services.db.get_client(c.id)
    ok = services.routing_health_for_client(c)
    assert ok is not None, "разрешено — строка обязана быть, даже при выключенном режиме"


async def test_admin_toggles_client_master(services, make_active_client, fake_bot):
    """Админ переключает РФ-доступ ЧУЖОГО профиля: без этого разбор проблемы
    упирался бы в «включи у себя и перезайди»."""
    c = _allowed_client(services, make_active_client, 96)
    services.add_device(c.id, "Телефон")                  # включено с рождения
    await _all_apply(fake_bot, 1, c.id, None, services)
    assert services.routing_profile_on(c.id) is False

    await _all_apply(fake_bot, 1, c.id, None, services)
    assert services.routing_profile_on(c.id) is True


async def test_admin_master_refused_without_grant(services, make_active_client, fake_bot):
    """Профилю без разрешения админ режим не включает (отказ — снимок
    adm.rf.all.denied)."""
    c = make_active_client(tg_id=97)                      # разрешения нет
    cb, _ = _cb(fake_bot, 1)
    await _thin(services, cb, None)(rf.routing_all_toggle, cb, RoutingCB(action="all", ref=0), state=FakeState())
    assert services.routing_profile_on(c.id) is False, "режим включён без разрешения"


# ── ввод адресов без контекста и после отзыва ────────────────────────────────

async def test_add_domains_without_dialog_context_lands_on_main_with_the_report(
        services, make_active_client, fake_bot):
    """Ввод пришёл, а экрана-контекста в диалоге нет (диалог старого образца,
    перезапуск бота): адреса всё равно приняты, итог — первой строкой главной,
    а не тупик без кнопок."""
    c = _allowed_client(services, make_active_client, 99)
    _routing_all(services, c.id, True)
    c = services.db.get_client(c.id)
    msg = FakeMessage(text="bank.com", chat_id=99, user_id=99, bot=fake_bot)
    await _thin(services, msg, c)(rf.routing_add_apply, msg, state=FakeState())

    sent = [s for s in msg.sent if s[0] == "answer"]
    assert len(sent) == 1 and sent[0][2] is not None, sent
    first, rest = sent[0][1].split("\n\n", 1)
    assert first.startswith("✅ Добавлено: <code>bank.com</code>"), first
    assert rest.startswith("👋 "), "без контекста — главная роли"
    assert services.routing_domains(c.id) == ["bank.com"]


async def test_add_report_says_how_many_were_routed_right_away(
        services, make_active_client, fake_bot, fake_routing, monkeypatch):
    """Итог «➕ Сайт» несёт счёт досева из сервиса: резолвер бота ответил по
    одному адресу из двух — «1 из 2 направлены сразу, остальные — при первом
    запросе»."""
    from awgbot.infra import resolver
    monkeypatch.setattr(resolver, "listen_addrs", lambda path=None: ["10.8.1.1"])
    fake_routing.dns["bank.com"] = ["203.0.113.7"]
    c = _allowed_client(services, make_active_client, 98)
    _routing_all(services, c.id, True)
    c = services.db.get_client(c.id)
    msg = FakeMessage(text="bank.com\nnothing.example", chat_id=98, user_id=98, bot=fake_bot)
    await _thin(services, msg, c)(rf.routing_add_apply, msg, state=FakeState())

    sent = [s for s in msg.sent if s[0] == "answer"]
    first = sent[0][1].split("\n\n", 1)[0]
    assert first.endswith("\nАдреса 1 из 2 направлены сразу, остальные — при первом запросе; "
                          "не сработало — переподключи VPN"), first


async def test_revoked_permission_blocks_the_pending_input(
        services, make_active_client, fake_bot):
    """Между «пришли адреса» и отправкой списка админ мог отозвать разрешение.
    Состояние FSM про это не знает, поэтому проверять надо и здесь — иначе
    список примется у того, кому фича больше не положена."""
    c = _allowed_client(services, make_active_client, 91)
    services.set_routing_allowed(c.id, False)          # отозвали, пока он печатал
    c = services.db.get_client(c.id)

    msg = FakeMessage(text="bank.com", chat_id=91, user_id=91, bot=fake_bot)
    await _thin(services, msg, c)(rf.routing_add_apply, msg, state=FakeState())

    assert services.routing_domains(c.id) == [], "домен принят после отзыва доступа"


# ── пер-девайсные переключатели ──────────────────────────────────────────────

async def test_device_toggle_touches_only_that_device(
        services, make_active_client, fake_bot, fake_routing):
    """Переключатель одного устройства не задевает соседей.

    Ради этого всё и затевалось: в один профиль попадают устройства с разными
    требованиями — например, шлюз, которому маршрутизация противопоказана,
    рядом с телефоном, которому она нужна.
    """
    c = _allowed_client(services, make_active_client, 120)
    phone = services.add_device(c.id, "Телефон")
    gw = services.add_device(c.id, "Шлюз")
    _routing_all(services, c.id, True)

    await _dev_apply(fake_bot, 120, gw.device_id, c.id, c, services)

    assert services.db.get_device(gw.device_id).routing_on == 0
    assert services.db.get_device(phone.device_id).routing_on == 1
    assert fake_routing.sets[_rt.src_all()] == [phone.address], "сосед выключенного устройства вне режима"
    assert services.routing_device_counts(c.id) == (1, 2)


async def test_new_device_of_a_granted_profile_comes_on(
        services, make_active_client, fake_routing):
    """Профилю разрешён РФ-доступ — новое устройство сразу в режиме: обещано
    «включено для всех твоих устройств». Без разрешения — выключено."""
    c = _allowed_client(services, make_active_client, 121)
    old = services.add_device(c.id, "Телефон")
    new = services.add_device(c.id, "Ноутбук")
    assert services.db.get_device(new.device_id).routing_on == 1
    assert services.routing_device_counts(c.id) == (2, 2)
    assert set(fake_routing.sets[_rt.src_all()]) == {old.address, new.address}

    plain = make_active_client(tg_id=122)                 # разрешения нет
    d = services.add_device(plain.id, "Тел")
    assert services.db.get_device(d.device_id).routing_on == 0
async def test_device_toggle_rejects_foreign_device(
        services, make_active_client, fake_bot):
    """Чужой device_id из старого сообщения не должен переключаться."""
    a = _allowed_client(services, make_active_client, 122)
    b = _allowed_client(services, make_active_client, 123)
    victim = services.add_device(b.id, "Чужой")
    _routing_all(services, b.id, True)

    cb, _ = _cb(fake_bot, 122)
    await _thin(services, cb, a)(rf.routing_device_toggle, cb, RoutingCB(action="dev", ref=victim.device_id),
        state=FakeState())

    assert cb.answers[0][1] is True
    assert services.db.get_device(victim.device_id).routing_on == 1


async def test_bulk_completes_partial_selection(services, make_active_client, fake_bot):
    """При частичном включении массовое действие ДОВОДИТ до полного, а не гасит.

    Иначе подпись и действие расходятся: кнопка говорит «включить все», а
    нажатие выключало бы уже включённое.
    """
    c = _allowed_client(services, make_active_client, 130)
    services.add_device(c.id, "Телефон")
    d2 = services.add_device(c.id, "Ноутбук")
    services.set_routing_device(d2.device_id, False)      # одно выключили руками
    assert services.routing_device_counts(c.id) == (1, 2)

    cb, _ = await _all_apply(fake_bot, 130, c.id, c, services)
    assert services.routing_device_counts(c.id) == (2, 2)
    assert cb.answers[-1][0] == "Устройство «Ноутбук»: РФ-доступ включён", cb.answers

    cb2, _ = await _all_apply(fake_bot, 130, c.id, c, services)
    assert services.routing_device_counts(c.id) == (0, 2)
    assert cb2.answers[-1][0] == "РФ-доступ выключен на 2 устройствах", cb2.answers
    assert d2 is not None


# ── раздел маршрутизации в настройках админа: списки, бандл, подразделы ──────

@pytest.mark.parametrize("key", ["bundle", "gone"])
async def test_an_old_bundle_button_is_stale_and_issues_nothing(
        services, make_active_client, fake_bot, monkeypatch, key):
    """Кнопка выпуска файла прежней версии («📤 Выпустить файл», key=bundle) и
    любое другое снятое действие раздела — устаревшая: своей ветки у неё нет,
    фильтр раздела забирает колбэк у общего stale-роутера и отвечает так же —
    файла нет, кнопки сообщения сняты, всплывашка «Кнопка устарела — открыл
    меню»."""
    from awgbot.bot.handlers.stale import STALE_BUTTON
    from awgbot.bot.handlers import settings as sh
    from awgbot.bot.callbacks import SetCB
    from tests.conftest import FakeCallback, FakeMessage
    import awgbot.common.config as cfg
    msg = FakeMessage(chat_id=cfg.ADMIN_ID, user_id=cfg.ADMIN_ID, bot=fake_bot)
    sent_docs = []

    async def answer_document(doc, caption=None, reply_markup=None, **kw):
        sent_docs.append((caption, reply_markup)); return msg
    msg.answer_document = answer_document
    cb = FakeCallback(message=msg, user_id=cfg.ADMIN_ID, bot=fake_bot)
    await sh.routing_action(cb, SetCB(sec="rt", act="do", key=key), services)
    assert not sent_docs, "по кнопке прежней версии выдан файл"
    assert any(r[0] == "edit_reply_markup" for r in fake_bot.records), "кнопки старого сообщения не сняты"
    assert cb.answers and cb.answers[0][0] == STALE_BUTTON, cb.answers


async def test_bundle_menu_button_deletes_the_file_message(services, fake_bot, monkeypatch):
    """«В меню» на бандле до 3.1.0 (`bundle_menu`) удаляет само сообщение с
    файлом (внутри ключ линка), а не снимает клавиатуру, как общая кнопка
    обновлений; дальше — главная (эталон adm.gw.bundle.menu.old)."""
    from awgbot.bot.handlers import settings as sh
    from awgbot.bot.callbacks import SetCB
    from tests.conftest import FakeCallback, FakeMessage
    import awgbot.common.config as cfg
    msg = FakeMessage(chat_id=cfg.ADMIN_ID, user_id=cfg.ADMIN_ID, bot=fake_bot)
    cb = FakeCallback(message=msg, user_id=cfg.ADMIN_ID, bot=fake_bot)
    await sh.routing_action(cb, SetCB(sec="rt", act="do", key="bundle_menu"), services)
    assert msg.deleted, "сообщение с бандлом не удалено"


def test_routing_lists_info_reports_count_age_and_period(services, monkeypatch):
    """Сводка по спискам: записи, возраст обновления, период — то, чего в чате
    не было вовсе, пока списки обновлялись молча (строка в «⚙️ Параметрах» —
    эталон adm.rt.params.lists_age)."""
    import time
    from awgbot.common import settings
    monkeypatch.setattr(services, "_routing_read_cache", lambda name: ["a.ru", "b.ru"])
    monkeypatch.setattr(settings, "get", lambda k, d=None: 12 if k.endswith("lists_refresh_hours") else d)
    services.db.set_state(services._RT_LISTS_KEY, str(int(time.time()) - 7200))
    info = services.routing_lists_info()
    assert info["count"] == 2 and info["every_hours"] == 12
    assert 7000 <= info["age_seconds"] <= 7300


async def test_routing_lists_info_and_controls(services, fake_bot, monkeypatch):
    """Пикер периода пишет горячий ключ; «обновить сейчас» зовёт обновление с force."""
    from awgbot.bot.handlers import settings as sh
    from awgbot.bot.callbacks import SetCB
    from awgbot.common import settings
    from tests.conftest import FakeCallback, FakeMessage
    import awgbot.common.config as cfg
    written = {}
    monkeypatch.setattr(settings, "set_value", lambda k, v: written.__setitem__(k, v) or [])
    forced = []
    monkeypatch.setattr(services.agent.routing, "routing_update_lists", lambda force=False: forced.append(force) or 7)
    async def noop_render(cb, sec, services_): pass
    monkeypatch.setattr(sh, "_render", noop_render)
    monkeypatch.setattr(sh.sections, "_render", noop_render)
    msg = FakeMessage(chat_id=cfg.ADMIN_ID, user_id=cfg.ADMIN_ID, bot=fake_bot)
    cb = FakeCallback(message=msg, user_id=cfg.ADMIN_ID, bot=fake_bot)

    await sh.pick(cb, SetCB(sec="rt", act="pick", key="lists", val="12"), services)
    assert written["app.routing.lists_refresh_hours"] == 12

    cb.answers.clear()
    await sh.routing_action(cb, SetCB(sec="rt", act="do", key="lists_refresh"), services)
    assert forced == [True], "«обновить сейчас» не форсирует обновление"


def test_the_intro_screen_before_the_bundle_has_no_keyboard_anymore():
    """Промежуточного экрана «что произойдёт» перед выпуском конфигурации
    шлюза больше нет: его клавиатура не вернулась (раздел `rt_bundle` из
    старого сообщения — эталон adm.rt.bundle.old, кнопка карточки слота ведёт
    прямо на выпуск — эталон adm.gw.card)."""
    from awgbot.bot import keyboards as kb
    assert not hasattr(kb, "settings_routing_bundle"), "клавиатура упразднённого экрана вернулась"


# ── админ в ЧУЖОМ разделе: правки уходят тому профилю, чья панель открыта ────

def _admin_cb(bot):
    from awgbot.common import config
    return _cb(bot, config.ADMIN_ID)


async def _foreign_setup(services, make_active_client, monkeypatch, tg=140):
    """Админ со своим профилем и чужой профиль с разрешением, режимом и парой
    адресов. Возвращает (admin, other)."""
    from awgbot.common import config
    monkeypatch.setattr(config, "ROUTING_ENABLED", True)
    admin = make_active_client(tg_id=config.ADMIN_ID)
    services.add_device(admin.id, "Мой")
    other = _allowed_client(services, make_active_client, tg)
    services.add_device(other.id, "Чужой")
    _routing_all(services, other.id, True)
    services.routing_add_domains(other.id, "a.ru\nb.ru")
    return admin, other


async def test_admin_edits_foreign_list_not_his_own(services, make_active_client,
                                                    fake_bot, monkeypatch):
    """Из панели чужого профиля «➕ / ➖ / 🗑» правят ЧУЖОЙ список. Раньше все
    четыре действия брали профиль «чей чат» — то есть самого админа: адреса
    пользователя уходили админу, а «удалить a.ru» стирало его собственный."""
    admin, other = await _foreign_setup(services, make_active_client, monkeypatch)

    cb, _ = _admin_cb(fake_bot)
    await _thin(services, cb, None)(rf.routing_delete, cb, RoutingCB(action="del", ref=other.id, idx=0,
                                                 tag=kb.entry_tag("a.ru")))
    assert services.routing_domains(other.id) == ["b.ru"]
    assert services.routing_domains(admin.id) == []

    st = FakeState()
    cb, _ = _admin_cb(fake_bot)
    await _thin(services, cb, None)(rf.routing_add_start, cb, RoutingCB(action="add", ref=other.id), state=st)
    msg = FakeMessage(text="z.ru", chat_id=admin.tg_id, user_id=admin.tg_id, bot=fake_bot)
    await _thin(services, msg, None)(rf.routing_add_apply, msg, state=st)
    assert set(services.routing_domains(other.id)) == {"b.ru", "z.ru"}
    assert services.routing_domains(admin.id) == []
    # после приёма — «Сайты» чужого профиля, «Назад» — в его раздел: снимок
    # adm.rf.sites.add.done

    cb, _ = _admin_cb(fake_bot)
    await _thin(services, cb, None)(rf.routing_clear_apply, cb, RoutingCB(action="clear_yes", ref=other.id))
    assert services.routing_domains(other.id) == []


async def test_admin_own_list_without_ref_and_client_cannot_reach_foreign(
        services, make_active_client, fake_bot, monkeypatch):
    """Без ref админ правит свой список (вход с главной). Пользователь с чужим ref в
    кнопке всё равно правит только свой: чужой id для него не существует."""
    admin, other = await _foreign_setup(services, make_active_client, monkeypatch, tg=141)
    _routing_all(services, admin.id, True)
    st = FakeState()
    cb, _ = _admin_cb(fake_bot)
    await _thin(services, cb, None)(rf.routing_add_start, cb, RoutingCB(action="add", ref=0), state=st)
    msg = FakeMessage(text="mine.ru", chat_id=admin.tg_id, user_id=admin.tg_id, bot=fake_bot)
    await _thin(services, msg, None)(rf.routing_add_apply, msg, state=st)
    assert services.routing_domains(admin.id) == ["mine.ru"]

    other = services.db.get_client(other.id)
    cb, _ = _cb(fake_bot, other.tg_id)
    await _thin(services, cb, other)(rf.routing_delete, cb, RoutingCB(action="del", ref=admin.id, idx=0,
                                                 tag=kb.entry_tag("a.ru")))
    assert services.routing_domains(admin.id) == ["mine.ru"], "пользователь удалил у админа"
    assert services.routing_domains(other.id) == ["b.ru"]


async def test_device_switches_consistent_for_admin_and_client(
        services, make_active_client, fake_bot, monkeypatch):
    """Экран устройств одного профиля одинаков для пользователя и админа, и
    переключения любого из них видны обоим — состояние одно, в БД (экран
    админа с выключенным устройством — снимок adm.rf.devs)."""
    admin, other = await _foreign_setup(services, make_active_client, monkeypatch, tg=142)
    d2 = services.add_device(other.id, "Второй")
    services.set_routing_device(d2.device_id, False)      # выключили руками
    other = services.db.get_client(other.id)

    def labels(nav):
        return [b.text for row in nav.sent[-1][2].inline_keyboard for b in row]

    cb_a, nav_a = _admin_cb(fake_bot)
    await _thin(services, cb_a, None)(rf.routing_panel, cb_a, RoutingCB(action="devs", ref=other.id), state=FakeState())
    cb_c, nav_c = _cb(fake_bot, other.tg_id)
    await _thin(services, cb_c, other)(rf.routing_panel, cb_c, RoutingCB(action="devs", ref=other.id),
        state=FakeState())
    # кнопки одни; различается только выход: админ — в карточку профиля, пользователь — на главную
    assert labels(nav_a)[:-1] == labels(nav_c)[:-1], "админ и пользователь видят разное"
    assert (labels(nav_a)[-1], labels(nav_c)[-1]) == ("⬅️ Назад", "⬅️ В меню")

    # админ включил второе — пользователь видит; пользователь выключил первое — админ видит
    await _dev_apply(fake_bot, config.ADMIN_ID, d2.device_id, other.id, None, services)
    cb_c, nav_c = _cb(fake_bot, other.tg_id)
    await _thin(services, cb_c, other)(rf.routing_panel, cb_c, RoutingCB(action="devs", ref=other.id),
        state=FakeState())
    cb_a, nav_a = _admin_cb(fake_bot)
    await _thin(services, cb_a, None)(rf.routing_panel, cb_a, RoutingCB(action="devs", ref=other.id), state=FakeState())
    assert labels(nav_a)[:-1] == labels(nav_c)[:-1], "после правки админа пользователь видит другое"
    assert services.routing_device_counts(other.id) == (2, 2), "правка админа не дошла до профиля"

    first = [d for d in services.db.list_devices(other.id) if d.name == "Чужой"][0]
    await _dev_apply(fake_bot, other.tg_id, first.id, other.id, other, services)
    cb_a, nav_a = _admin_cb(fake_bot)
    await _thin(services, cb_a, None)(rf.routing_panel, cb_a, RoutingCB(action="devs", ref=other.id), state=FakeState())
    cb_c, nav_c = _cb(fake_bot, other.tg_id)
    await _thin(services, cb_c, other)(rf.routing_panel, cb_c, RoutingCB(action="devs", ref=other.id),
        state=FakeState())
    assert labels(nav_a)[:-1] == labels(nav_c)[:-1], "после правки пользователя админ видит другое"
    assert services.routing_device_counts(other.id) == (1, 2)


async def test_feature_toggle_blocks_both_editors_and_keeps_device_flags(
        services, make_active_client, fake_bot, monkeypatch):
    """Разрешение отозвано — правка закрыта и админу в панели профиля (отказ —
    снимок adm.rf.del.revoked, пользователю — эталон cl.rf.panel.hidden); вернули —
    флаги устройств и список адресов как были."""
    admin, other = await _foreign_setup(services, make_active_client, monkeypatch, tg=143)
    before = services.routing_device_counts(other.id)
    services.set_routing_allowed(other.id, False)
    other = services.db.get_client(other.id)

    cb, nav = _admin_cb(fake_bot)
    await _thin(services, cb, None)(rf.routing_delete, cb, RoutingCB(action="del", ref=other.id, idx=0,
                                                 tag=kb.entry_tag("a.ru")))
    assert services.routing_domains(other.id) == ["a.ru", "b.ru"], "правка прошла после отзыва"

    services.set_routing_allowed(other.id, True)
    assert services.routing_device_counts(other.id) == before
    assert services.routing_domains(other.id) == ["a.ru", "b.ru"], "список адресов не пережил отзыв"


# ── выдача разрешения: включает все устройства и уведомляет владельца ────────

async def test_grant_enables_all_devices_and_notifies_owner(services, make_active_client,
                                                            fake_bot, monkeypatch):
    """Админ выдал доступ — режим сразу на всех устройствах профиля (обещано в
    уведомлении), владельцу приходит уведомление. Отзыв — уведомление, флаги
    устройств не трогаются; повторное нажатие того же — без уведомления."""
    from awgbot.bot.handlers import settings as sh
    from awgbot.bot import texts
    from awgbot.common import config
    monkeypatch.setattr(config, "ROUTING_ENABLED", True)
    c = make_active_client(tg_id=150)
    services.add_device(c.id, "Тел"); services.add_device(c.id, "Ноут")
    assert services.routing_device_counts(c.id) == (0, 0), "без разрешения устройств в режиме нет"

    fake_bot.records.clear()
    await _allow_apply(fake_bot, sh, c.id, services)
    await eventkit.deliver(services, fake_bot)            # уведомление — событием: доставка интерфейсом
    assert services.routing_device_counts(c.id) == (2, 2)
    sent = [r for r in fake_bot.records if r[0] == "send_message" and r[1] == 150]
    assert sent and sent[0][2] == texts.ROUTING_GRANTED_NOTICE

    services.set_routing_device([d for d in services.db.list_devices(c.id)][0].id, False)
    fake_bot.records.clear()
    await _allow_apply(fake_bot, sh, c.id, services)
    await eventkit.deliver(services, fake_bot)
    assert services.db.get_client(c.id).routing_allowed == 0
    assert services.routing_device_counts(c.id) == (0, 0), "без разрешения — ничего не в режиме"
    assert sum(d.routing_on for d in services.db.list_devices(c.id)) == 1, "отзыв стёр флаги устройств"
    sent = [r for r in fake_bot.records if r[0] == "send_message" and r[1] == 150]
    assert sent and sent[0][2] == texts.ROUTING_REVOKED_NOTICE

    assert services.set_routing_allowed(c.id, False) == [] and not eventkit.queued(
        services, ev.evt_regionalRouting_access_revoked), "то же состояние — молча"


# ── общий выключатель фичи: выключение через подтверждение ──────────────────

async def test_global_switch_off_needs_confirmation_and_on_is_immediate(
        services, fake_bot, monkeypatch):
    from awgbot.bot.handlers import settings as sh
    from awgbot.bot.callbacks import SetCB
    from awgbot.common import config, settings
    monkeypatch.setattr(config, "ROUTING_ENABLED", True)
    state = {"app.routing.enabled": True}
    real_bool, real_get = settings.get_bool, settings.get
    monkeypatch.setattr(settings, "get_bool",
                        lambda k, d=False: state.get(k, real_bool(k, d)))
    # тумблер читает модуль настроек агента — значением из файла
    monkeypatch.setattr(settings, "get", lambda k, d=None: state.get(k, real_get(k, d)))
    monkeypatch.setattr(settings, "set_value",
                        lambda k, v: state.__setitem__(k, v) or [k])
    monkeypatch.setattr(services, "reconcile_routing", lambda: None)

    # включено → нажатие показывает вопрос (эталон adm.rt.disable), значение не тронуто
    cb, nav = _cb(fake_bot, config.ADMIN_ID)
    await sh.toggle(cb, SetCB(sec="rt", act="toggle", key="app.routing.enabled"), services)
    assert state["app.routing.enabled"] is True

    # подтверждение — выключено
    cb, nav = _cb(fake_bot, config.ADMIN_ID)
    await sh.routing_action(cb, SetCB(sec="rt", act="do", key="off!"), services)
    assert state["app.routing.enabled"] is False

    # выключено → нажатие включает сразу, без вопроса; шлюз тут же замеряется:
    # пока фича спала, о нём молчали (и на старте тоже), лежит — сказать сейчас
    from types import SimpleNamespace
    from awgbot.infra import routing as rt
    monkeypatch.setattr(services.db, "gateways", lambda: [SimpleNamespace(id=1)])
    monkeypatch.setattr(services, "routing_status", lambda: (True, ""))

    async def _no_render(cb, sec, services_, key=""):  # раздел рисует полную карточку шлюза — не о нём тест
        pass
    monkeypatch.setattr(sh, "_render", _no_render)
    monkeypatch.setattr(sh.sections, "_render", _no_render)
    monkeypatch.setattr(sh.render, "_render_nav", _no_render)

    async def _no_section_render(*a, **k):                # раздел после тумблера — через общий слой
        pass
    from awgbot.bot import sections as shared_sections
    monkeypatch.setattr(shared_sections, "render", _no_section_render)
    monkeypatch.setattr(services, "routing_probe", lambda: rt.PROBE_DOWN)
    cb, nav = _cb(fake_bot, config.ADMIN_ID)
    await sh.toggle(cb, SetCB(sec="rt", act="toggle", key="app.routing.enabled"), services)
    assert state["app.routing.enabled"] is True
    said = [s[1] for s in nav.sent if s[0] == "answer"]
    assert said, "шлюз лежит при включении, а админ не предупреждён (текст — эталон adm.rt.enable.down)"

    # шлюз отвечает — молчим
    await sh.routing_action(_cb(fake_bot, config.ADMIN_ID)[0],
                            SetCB(sec="rt", act="do", key="off!"), services)
    monkeypatch.setattr(services, "routing_probe", lambda: rt.PROBE_OK)
    cb, nav = _cb(fake_bot, config.ADMIN_ID)
    await sh.toggle(cb, SetCB(sec="rt", act="toggle", key="app.routing.enabled"), services)
    assert state["app.routing.enabled"] is True
    assert not [s for s in nav.sent if s[0] == "answer" and "шлюз" in (s[1] or "")]


async def test_device_switch_and_select_all_redraw_the_section_in_place(
        services, make_active_client, fake_bot):
    """«Выбрать все» следует за отметками: включили вручную последнее — ✅
    (снимок adm.rf.dev.last); нажатие на ✅ выключает все. Выключение одного
    и «выключить все» на экране — эталоны cl.rf.dev и cl.rf.all.off."""
    c = _allowed_client(services, make_active_client, 160)
    a = services.add_device(c.id, "iPhone")
    b = services.add_device(c.id, "MacBook")
    c = services.db.get_client(c.id)
    await _dev_apply(fake_bot, 160, b.device_id, c.id, c, services)
    assert services.routing_device_counts(c.id) == (1, 2)

    await _dev_apply(fake_bot, 160, b.device_id, c.id, c, services)
    assert services.routing_device_counts(c.id) == (2, 2)

    await _all_apply(fake_bot, 160, c.id, c, services)
    assert services.routing_device_counts(c.id) == (0, 2) and a is not None


async def test_delete_with_a_stale_tag_does_not_remove_a_neighbour(
        services, make_active_client, fake_bot):
    """Кнопка из старого сообщения: номер тот же, а запись под ним уже другая.
    Метка записи в колбэке отличает «тот самый адрес» от соседа (отказ —
    снимок adm.rf.del.stale_tag)."""
    c = _allowed_client(services, make_active_client, 78)
    services.routing_add_domains(c.id, "a.com b.com")
    for tag in ("", kb.entry_tag("b.com"), "deadbeef"):
        cb, _ = _cb(fake_bot, 78)
        await _thin(services, cb, c)(rf.routing_delete, cb, RoutingCB(action="del", ref=c.id, idx=0, tag=tag))
        assert services.routing_domains(c.id) == ["a.com", "b.com"], tag


def test_delete_buttons_carry_the_entry_tag(services, make_active_client):
    """Кнопка «➖» несёт номер и метку записи, а сама метка влезает в 64 байта
    колбэка вместе с остальными полями."""
    c = _allowed_client(services, make_active_client, 78)
    services.routing_add_domains(c.id, "very-long-subdomain-name.example-company.co.uk")
    m = kb.routing_sites(c.id, services.routing_domains(c.id))
    packed = [b.callback_data for row in m.inline_keyboard for b in row if b.text.startswith("➖")]
    assert packed and all(len(p.encode()) <= 64 for p in packed), packed
    assert packed[0].endswith(":" + kb.entry_tag("very-long-subdomain-name.example-company.co.uk"))


async def test_sites_page_is_remembered_per_viewer_not_per_profile(services, make_active_client, fake_bot, monkeypatch):
    """Админ листает чужой список из своего чата: страницу помнит смотрящий.
    Раньше ключом был tg_id профиля — админ и пользователь листали одну «страницу»."""
    from awgbot.bot import paging
    monkeypatch.setattr(paging, "_pages", {})
    c = _allowed_client(services, make_active_client, 78)
    services.routing_add_domains(c.id, " ".join(f"site{i}.example" for i in range(15)))
    paging.remember(config.ADMIN_ID, "rtsites", c.id, 1)
    _, admin_view = await routing_h.sites_view(services, c, config.ADMIN_ID)
    _, own_view = await routing_h.sites_view(services, c, c.tg_id)
    admin_labels = [b.text for row in admin_view.inline_keyboard for b in row]
    own_labels = [b.text for row in own_view.inline_keyboard for b in row]
    assert admin_labels != own_labels, "страница админа и пользователя одна на двоих"
    assert own_labels[0] == "➖ site0.example" and admin_labels[0] != "➖ site0.example"


async def test_add_site_from_the_panel_returns_to_the_panel(services, fake_bot, make_active_client):
    """«➕ Сайт» есть и в разделе, и в «Сайтах»: «Отмена» и итог ввода
    возвращают туда, откуда пришли — с раздела в раздел (кнопка раздела несёт
    tag="panel"), а не в «Свои сайты»."""
    c = _allowed_client(services, make_active_client, 79)
    st = FakeState()
    cb, nav = _cb(fake_bot, 79)
    await _thin(services, cb, c)(rf.routing_add_start, cb, RoutingCB(action="add", ref=c.id, tag="panel"), state=st)
    data = await st.get_data()
    assert data.get("ctx_kind") == "rf" and data.get("ctx_ref") == c.id, data
    st2 = FakeState()
    cb, nav = _cb(fake_bot, 79)
    await _thin(services, cb, c)(rf.routing_add_start, cb, RoutingCB(action="add", ref=c.id), state=st2)
    assert (await st2.get_data()).get("ctx_kind") == "sites"


async def test_a_command_during_site_input_resets_the_input_for_a_client(services, fake_bot, make_active_client):
    """Роутер маршрутизации стоит раньше роутера пользователя: /start во время ввода
    «➕ Сайт» уходил в список сайтов. Теперь — сброс ввода и главная."""
    from awgbot.bot.states import RoutingDomains
    c = make_active_client(tg_id=9301)
    st = FakeState()
    await st.set_state(RoutingDomains.value)
    await st.update_data(rt_client=c.id)
    msg = FakeMessage(text="/start", chat_id=c.tg_id, user_id=c.tg_id, bot=fake_bot)
    from tests.botagent import Thin
    await Thin(services, c.tg_id, c)(routing_h.routing_input_start, msg, state=st)
    assert await st.get_state() is None, "ввод остался открытым"


async def test_admin_paging_in_a_foreign_profile_section_remembers_the_viewer(services, fake_bot,
                                                                              make_active_client, monkeypatch):
    """Страницу раздела РФ-доступа помнит смотрящий: у админа в чужом профиле
    листание шло без чата смотрящего и не работало («Сайты» правку получили)."""
    from awgbot.bot import paging
    seen = []
    real = paging.page_of
    monkeypatch.setattr(paging, "page_of", lambda chat, screen, ref=0: seen.append((chat, screen, ref)) or
                        real(chat, screen, ref))
    c = _allowed_client(services, make_active_client, 9302)
    cb = FakeCallback(message=FakeMessage(chat_id=config.ADMIN_ID, user_id=config.ADMIN_ID, bot=fake_bot),
                      user_id=config.ADMIN_ID, bot=fake_bot)
    await _thin(services, cb, None)(rf.routing_panel, cb, RoutingCB(action="panel", ref=c.id), state=FakeState())
    assert (config.ADMIN_ID, "rtpanel", c.id) in seen, seen


# ── отметки устройств переживают вложенные экраны ────────────────────────────

def _labels(markup) -> list[str]:
    return [b.text for row in markup.inline_keyboard for b in row]


async def _marked(services, fake_bot, make_active_client, uid):
    """Профиль с устройством, отметка устройства — без «Применить»."""
    c = _allowed_client(services, make_active_client, uid)
    dev_id = services.add_device(c.id, "Телефон").device_id
    was = bool(services.db.get_device(dev_id).routing_on)
    st = FakeState()
    cb, _ = _cb(fake_bot, uid)
    await _thin(services, cb, c)(rf.routing_device_toggle, cb, RoutingCB(action="dev", ref=dev_id), state=st)
    return c, dev_id, was, st


async def test_marks_survive_adding_a_site_from_the_panel(services, fake_bot, make_active_client):
    """Отметил устройство, не применил, ушёл в «➕ Сайт» и прислал домен —
    раздел вернулся с той же отметкой и рядом «✅ Применить»; в БД ничего не
    применено, пока человек не нажал «Применить»."""
    c, dev, was, st = await _marked(services, fake_bot, make_active_client, 181)
    cb, _ = _cb(fake_bot, 181)
    await _thin(services, cb, c)(rf.routing_add_start, cb, RoutingCB(action="add", ref=c.id, tag="panel"), state=st)
    msg = FakeMessage(text="netflix.com", chat_id=181, user_id=181, bot=fake_bot)
    await _thin(services, msg, c)(rf.routing_add_apply, msg, state=st)
    sent = [s for s in msg.sent if len(s) > 2 and s[2] is not None]
    assert sent, msg.sent
    assert any("Применить" in t for t in _labels(sent[-1][2])), "отметки потеряны после «➕ Сайт»"
    assert bool(services.db.get_device(dev).routing_on) == was, "отметка применилась без «Применить»"


async def test_marks_survive_the_sites_screen_and_its_back_button(services, fake_bot, make_active_client):
    """«📋 Свои сайты» и «⬅️ Назад» (tag="back") — тот же раздел с отметкой;
    свежий вход в раздел — снова с сохранённого."""
    c, dev, was, st = await _marked(services, fake_bot, make_active_client, 182)
    cb, _ = _cb(fake_bot, 182)
    await _thin(services, cb, c)(rf.routing_sites, cb, RoutingCB(action="sites", ref=c.id), state=st)
    cb, nav = _cb(fake_bot, 182)
    await _thin(services, cb, c)(rf.routing_panel, cb, RoutingCB(action="panel", ref=c.id, tag="back"), state=st)
    assert any("Применить" in t for t in _labels(nav.sent[-1][2])), "отметки потеряны после «Свои сайты»"
    cb, nav = _cb(fake_bot, 182)
    await _thin(services, cb, c)(rf.routing_panel, cb, RoutingCB(action="panel", ref=c.id), state=st)
    assert not any("Применить" in t for t in _labels(nav.sent[-1][2])), "свежий вход взял старые отметки"


async def test_marks_survive_cancelling_the_site_input(services, fake_bot, make_active_client):
    """«✖️ Отмена» под приглашением «➕ Сайт» — раздел с той же отметкой."""
    from awgbot.bot.callbacks import CancelCB
    from awgbot.bot.handlers.reply_commands import on_cancel_inline
    c, dev, was, st = await _marked(services, fake_bot, make_active_client, 183)
    cb, _ = _cb(fake_bot, 183)
    await _thin(services, cb, c)(rf.routing_add_start, cb, RoutingCB(action="add", ref=c.id, tag="panel"), state=st)
    cb, nav = _cb(fake_bot, 183)
    await on_cancel_inline(cb, CancelCB(kind="rf", ref=c.id), st, services, role="client", client=c)
    shown = [s for s in nav.sent if len(s) > 2 and s[2] is not None]
    assert shown and any("Применить" in t for t in _labels(shown[-1][2])), "отметки потеряны после «Отмены»"
