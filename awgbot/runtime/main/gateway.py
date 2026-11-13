"""gateway.py — часть пакета main (см. __init__): сборка и запуск роли gateway (run_gateway)."""

from __future__ import annotations

import asyncio
import contextlib
import os

from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from awgbot.common import config
from awgbot.common import settings
from awgbot.runtime import main as pkg          # подменяемое тестами — через пакет

from . import alive
from .common import log, shutdown_steps


def _say_token_switched(events) -> None:
    """Событие «бот на новом токене». Ждёт с прошлого старта (Telegram тогда не ответил) — второе не
    выпускается: прежде на каждом старте уходило одно сообщение, а ждущее дойдёт и так."""
    from awgbot.proto import events as ev
    if not any(e.kind == ev.evt_gateway_bot_token_switched for e in events.pending()):
        events.emit(ev.evt_gateway_bot_token_switched)


async def run_gateway() -> None:
    """Сборка и запуск роли gateway: панель + монитор, больше ничего.

    Диспетчер и роутеры роли — из bot/routers.py, общего со сборкой основного бота;
    остальной старт (БД, сервисы, планировщик) у ролей свой: общий
    «конструктор с ветками» связал бы роли ровно там, где им положено не знать
    друг о друге.
    """
    from awgbot.domain.gateway import GatewayServices
    from awgbot.bot.handlers import gateway as gateway_handlers
    from awgbot.runtime.scheduler import setup_gateway_scheduler
    from awgbot.runtime import preflight

    # первый запуск после установки: базы ещё нет, либо установщик оставил
    # метку (переустановка поверх сохранённых данных базу не трогает)
    marker = os.path.join(os.path.dirname(config.DB_PATH), pkg.FRESH_INSTALL_MARKER)
    fresh = not os.path.exists(config.DB_PATH) or os.path.exists(marker)
    db = pkg.Database(config.DB_PATH)
    db.migrate_schema()                     # шаги схемы — только здесь, до первого чтения данных
    db.init_schema()
    services = GatewayServices(db)
    # Администратор шлюза — участник с ролью и привязкой терминала в идентичности агента: его
    # называет сопряжение и раздел документа, принятый на шлюзе. Окружение установки называет его,
    # только пока участника нет (шаг схемы его не заводил); дальше окружение — зеркало
    from awgbot.domain import adminid
    adminid.start_gateway(services)
    services.first_start_note(fresh)        # «установлен» серверу — только в первый час
    services.adopt_installed_digest()       # digest выпуска от установщика, `awg-bot update` или самообновления — в базу
    with contextlib.suppress(OSError):
        os.remove(marker)
    # Шлюз стоит в юрисдикции, где Telegram заблокирован, и ходит к нему через
    # туннель до ВПС — по метке, как всё помеченное на этой машине. Туннель
    # только IPv4, а резолвер отдаёт api.telegram.org сначала AAAA-адресом:
    # aiohttp полез бы по v6 в никуда и утонул в таймауте ещё до v4-попытки.
    # Прибиваем сессию к IPv4 (tgsession: там же короткий connect и повтор).
    from awgbot.runtime import tgsession
    session = tgsession.make(ipv4_only=settings.get_bool("app.gateway.ipv4_only", True))
    bot = pkg.Bot(config.BOT_TOKEN, session=session,
              default=DefaultBotProperties(parse_mode=ParseMode.HTML,
                                           link_preview_is_disabled=True))
    # отметка жизни для сторожа обновления: первый ответ на getUpdates или
    # первое подписанное слово сервера AWG в канале (linkclient) — что раньше
    alive.watch(bot)
    from awgbot.bot.lists import msgs
    msgs.attach(bot, services)                   # записи сообщений: снимки, «Скрыть», итоги
    token_dead = False
    try:
        me = await bot.get_me()
        # кто этот бот — в снимок канала: сервер ведёт в его чат ссылкой, и
        # токен агента ему для этого не нужен
        services.bot_username = me.username or ""
        services.bot_name = me.first_name or me.username or ""
    except TelegramUnauthorizedError:
        # Токен отозван (утёк — отозвали в BotFather). Падать нельзя: новый
        # токен довезёт только канал до сервера AWG («🔧 Сервис → 🤖 Токен
        # бота»), а он поднимается ниже. Работаем без Telegram: канал, монитор,
        # обвязка; токен приедет — агент перезапустится сам.
        token_dead = True
        log.error("Bot API отверг токен бота шлюза — работаю без Telegram и жду новый токен по "
                  "каналу конфигурации от сервера AWG (или BOT_TOKEN в /etc/awg-bot/env руками и перезапуск)")
    except Exception as e:                               # noqa: BLE001
        log.warning("getMe на старте не прошёл (сеть ещё не готова?): %s — "
                    "продолжаю, polling дождётся сети", e)

    # конец сопряжения (шлюз подключён командой): отметка первого старта —
    # отсюда, а не от первого запуска процесса; терминалу — имя бота
    try:
        services.join_finish_start(getattr(services, "bot_username", "") or "")
    except Exception as e:                               # noqa: BLE001
        log.warning("gateway: конец сопряжения не отмечен: %s", e)

    # пользователей в БД нет: AccessMiddleware пускает админа, остальных молча
    # роняет — ровно то, что шлюзу и нужно; роутеры — bot/routers.py, роль — по
    # возможностям сборки агента шлюза
    agent = await asyncio.to_thread(pkg.bot_agent, services)
    dp = pkg.make_dispatcher(agent.caps, agent, services)
    await pkg._menu_command(bot)

    conf_watcher = pkg.ConfWatcher(config.CONF_DIR)
    conf_watcher.start()

    from awgbot.bot import notifier as _notifier

    async def _mail_fallback(text: str) -> bool:
        # Telegram шлюза ходит через туннель; лёг линк — Telegram нет, а
        # интернет есть, и письмо уйдёт. Нет и прямого выхода — письмо не
        # уйдёт тем более: не пробуем, чтобы не засорять журнал отказами SMTP.
        # True — письмо ушло; False — notifier откладывает повтор, а не считает доставленным
        if not await asyncio.to_thread(services.email_alert_fallback_enabled):
            return False
        if await asyncio.to_thread(services.egress_probe) is None:
            log.warning("Telegram недоступен, и прямого выхода в интернет нет — письмо не уйдёт, не пробую")
            return False
        await asyncio.to_thread(services.email_send_alert, text)
        return True
    _notifier.set_email_fallback(_mail_fallback)

    # очередь событий шлюза: почтальон — та же почта при живом прямом выходе, подписчик — этот интерфейс.
    # Свой канал у шлюза — только когда администратор активирован в этом боте (отметка: /start, первая
    # панель, доставка ему): до того интерфейс событий не берёт, а очередь ведёт себя как у шлюза без
    # бота — письмо по событию с письмом в каталоге без срока эскалации, действия серий при выпуске.
    # Прежняя отметка первой панели — в отметку активации для этого бота (до первой панели ниже)
    from awgbot.bot import bgtask as _bgtask
    from awgbot.bot.events import href as _events_href
    from awgbot.bot.events.adapter import Adapter as _EventsAdapter
    from awgbot.runtime import eventmail as _eventmail
    attn = services.agent.attn
    try:
        await asyncio.to_thread(attn.adopt)
    except Exception as e:                               # noqa: BLE001
        log.warning("gateway: отметка первой панели не перенесена: %s", e)
    services.agent.events.own_channel_by(attn.own_channel, eager=_eventmail.NOBOT_EAGER)
    services.agent.events.mail_by(_eventmail.mailer(services, lambda: config.TZ,
                                                    ready=lambda: services.egress_probe() is not None))
    from awgbot.proto import events as ev

    async def _question(e) -> bool:
        # вопрос сервера (почта, аплинк, администратор, ключи линка, настройки шлюза) — живым меню:
        # первый вопрос очереди новым сообщением в чате администратора
        return await gateway_handlers.show_question_event(bot, services, config.ADMIN_ID,
                                                          str(e.fields.get("section") or ""))
    # слово бота на новом токене — и до активации: в новом боте администратор ещё не отмечен, а
    # доставка ему и есть доказательство диалога (отметку ставит колбэк доставки); Telegram отказал
    # (диалога нет) — событие снято, метка «сказать» ждёт следующего старта; сеть молчит — событие ждёт
    events_adapter = _EventsAdapter(bot, services, tz=lambda: config.TZ, href=_events_href.of(services),
                                    gate=attn.own_channel, ungated=(ev.evt_gateway_bot_token_switched,),
                                    on_delivered=attn.mark, live={ev.evt_gateway_question_pending: _question})
    services.agent.events.on_emitted(events_adapter.wake)
    _bgtask.spawn(events_adapter.run(), name="events-telegram")

    # замечания при запуске — событием очереди (слова — шаблон интерфейса), как у шлюза без бота
    try:
        warns = await asyncio.to_thread(preflight.collect_warnings_gateway, services)
        if warns:
            await asyncio.to_thread(services.agent.events.emit, ev.evt_health_startup_remarks, "",
                                    {"remarks": preflight.remark_lines(warns)})
    except Exception as e:                               # noqa: BLE001
        log.warning("gateway preflight warnings: %s", e)

    # Итог self-update — общий финишер обеих ролей: отчитаться,
    # единственная живая кнопка «В меню».
    try:
        await pkg.report_update_result(bot, services)
    except Exception as e:                               # noqa: BLE001
        log.warning("gateway confirm_applied_update: %s", e)
    # очередь общего пула потоков в первые минуты — строкой в журнал
    from awgbot.runtime import poolprobe
    asyncio.create_task(poolprobe.run("gateway: "))

    # Обещание «вернётся через несколько секунд» после «Перезапустить бота» —
    # исполняет новый процесс, как у основной роли.
    try:
        await gateway_handlers.restore_panel_after_restart(bot, services)
    except Exception as e:                               # noqa: BLE001
        log.warning("gateway restore_panel_after_restart: %s", e)

    # Обещание установщика «бот напишет сам» после опознания кодом.
    try:
        await gateway_handlers.send_first_panel(bot, services)
    except Exception as e:                               # noqa: BLE001
        log.warning("gateway send_first_panel: %s", e)

    # перезагрузка хоста — событием очереди; у шлюза без бота её не говорят (там вход её не зовёт)
    await pkg._announce_reboot(bot, services.db, "агента", gateway_events=services.agent.events)
    # Висящие вопросы — событиями очереди, о которых она ещё не говорит. На обычном старте показанное
    # (доставленное) меню заново не открывается; после смены токена — вопросы показывает новый бот, когда
    # скажет о себе: прежний, отозванный, их показать уже не может
    # Бот на новом токене говорит о себе событием очереди. Метку «сказать» снимает доставка (действие
    # после доставки), а не выпуск: не дошло — скажем при следующем старте; там же, по доставке, —
    # вопросы из того же документа, уже этому боту
    note_pending = False
    try:
        note_pending = not token_dead and await asyncio.to_thread(services.cfg_token_note_pending)
        if note_pending:
            await asyncio.to_thread(_say_token_switched, services.agent.events)
    except Exception as e:                               # noqa: BLE001
        log.warning("итог смены токена не ушёл: %s", e)
    if not token_dead and not note_pending:
        try:
            await asyncio.to_thread(services.cfg_announce_questions, False)
        except Exception as e:                           # noqa: BLE001
            log.warning("gateway: висящие вопросы не выпущены событиями: %s", e)

    # Планировщик — СТРОГО после финишера, как у роли основного бота. Его стартовая
    # проверка обновлений укладывается в секунду, и, запущенная раньше, она
    # ставила «доступна следующая» ВЫШЕ «обновлён до…»: последним в чате висел
    # отчёт, а уведомление о следующей ступени терялось над ним.
    scheduler = setup_gateway_scheduler(services, bot)

    # Канал до ВПС внутри линка: включается тем, что
    # привёз бандл. Своего расписания у него нет — сессия висит открытой, а
    # сообщения идут по событию; в простое по каналу не уходит ни байта.
    try:
        from awgbot.runtime import linkclient
        from awgbot.bot.notifier import notify_one as _notify_one

        async def _chan_notify(text: str, *, silent: bool = False) -> None:
            await _notify_one(bot, config.ADMIN_ID, text, silent=silent)
        linkclient.set_notify(_chan_notify)

        async def _chan_edit(chat_id: int, message_id: int, text: str, *, hide: bool = False) -> bool:
            # итог смены ключей и отзыв — правкой самого приглашения; hide — с кнопкой «Скрыть»
            from awgbot.bot import keyboards as _kb
            try:
                await bot.edit_message_text(text, chat_id=chat_id, message_id=message_id,
                                            reply_markup=_kb.hide_only() if hide else None)
                return True
            except Exception:                            # noqa: BLE001 — сообщение удалено или старое
                return False
        linkclient.set_edit(_chan_edit)

        linkclient.ensure(services)
    except Exception as e:                               # noqa: BLE001
        log.warning("канал линка: клиент не поднят: %s", e)
    # сокет агента — командам терминала шлюза (вопросы канала, восстановление, здоровье): те же
    # модули, что у бота шлюза; ответ с терминала уходит серверу через клиента канала этого цикла.
    # Не поднялся — строка в журнале, шлюз работает
    from awgbot.runtime import agentsock, gwrelay
    gwrelay.bind(asyncio.get_running_loop())
    await agentsock.ensure(services)

    log.info("Агент шлюза запущен (роль gateway)")
    try:
        if token_dead:
            # без Telegram: поллинг упал бы на первом же getMe; живут канал и планировщик
            await asyncio.Event().wait()
        await dp.start_polling(bot, polling_timeout=50,
                               allowed_updates=dp.resolve_used_update_types())
    finally:
        log.info("Останавливаюсь…")
        scheduler.shutdown(wait=False)
        conf_watcher.stop()
        from awgbot.runtime import agentsock, guestlink, gwrelay, linkclient, quorum
        # в порядке, обратном подъёму: сокет агента — последним на старте, зонды кворума и
        # гостевой канал к резерву поднимает такт, канал конфигурации — старт; каждый шаг с пределом
        await shutdown_steps([
            ("сокет агента", agentsock.shutdown),
            ("зонды кворума", quorum.shutdown),
            ("гостевой канал", guestlink.shutdown),
            ("канал конфигурации", linkclient.shutdown),
        ])
        gwrelay.unbind()
        with contextlib.suppress(Exception):
            await bot.session.close()
        adminid.stop()                          # номер администратора — снова из окружения
        with contextlib.suppress(Exception):
            db.close()
