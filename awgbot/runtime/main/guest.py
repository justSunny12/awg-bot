"""guest.py — часть пакета main (см. __init__): запуск гостя
(гостевой режим, run_guest).

Тот же основной бот с данными основы из хранилища гостя в памяти (env, conf,
база — их кладёт процесс открытия) в сетевом пространстве зоны: клон
интерфейса основы, dnsmasq зоны, veth к хосту. Что пропускается против
обычного старта: сторож обновления (`alive.watch` — он у резерва свой),
сопряжения шлюзов, имя бота в документ шлюзов, уведомления о переезде
профилей и своём резолвере, слушатель канала шлюзов, набор обновлений,
бэкапы, вотчдог конфига и файла интерфейса. Сверка пиров и блокировок — как
есть, по клону. Вместо поллинга — слушатель вебхука (`runtime/webhook`):
Telegram отдаёт обновления сюда после `setWebhook`, который ставится по
факту записи DNS (отметка `tg_take` от процесса открытия или передача бота журналом) и
только по слову бота резерва `tg{go}` (пользователи у него, основа Telegram не забирала):
отметка на диске переживает рестарт гостя, а Telegram мог уйти к основе. Отметка «вебхук
не здесь» (надзор увидел чужой адрес) лежит в хранилище гостя и тоже переживает рестарт:
при ней обычного слова мало — нужно явное (`tg{go, foreign}`). Остановка — по команде `stop` того же канала
(возврат) или сигналу: финальный снимок, реплика боту резерва, выход.

С журналом (база открыта процессом с отметкой `capture`): такт журнала раз в
секунду — свои записи основе, догон основы до передачи бота (эпоха взята —
ставить вебхук); снимков `rep.bin` нет — журнал данных гостя на диске; на
возврат вместо реплики — последние записи, ожидание подтверждений основы
(не дольше JRN_DRAIN_S), следование и `released{epoch, last}`.
"""
from __future__ import annotations

import asyncio
import contextlib

from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from awgbot.common import config
from awgbot.common.log import url_origin
from awgbot.runtime import main as pkg          # подменяемое тестами — через пакет

from .common import log, shutdown_steps

MOVE_NOTIFY_DELAY_S = 60          # TTL записи: переподключение раньше попало бы на прежний адрес из кэша
JRN_DRAIN_S = 20                  # возврат: подтверждения основы на последние записи до released
JRN_AFTER_S = 600                 # после released — досылать неподтверждённое, пока основа не возьмёт всё


def _open_replica():
    """База гостя — реплика основы. Шагов схемы гость не исполняет: реплику
    собрал второй сервер, и её схема — его выпуска; старше кода — отказ старта
    со словами причины (нужен тот же выпуск на обоих серверах)."""
    from awgbot.agent.kernel import state as kstate
    from awgbot.agent.kernel.errors import SchemaBehindError
    db = pkg.Database(config.DB_PATH)
    try:
        db.init_schema()
    except SchemaBehindError as e:
        log.critical("гость: %s (%s)", kstate.PEER_FORMER, e)
        db.close()
        raise
    return db


async def run_guest() -> None:
    from awgbot.infra import rsvzone
    from awgbot.runtime import webhook
    from awgbot.runtime.pairlink.guestctl import GuestCtlClient
    from awgbot.runtime.scheduler import setup_guest_scheduler
    db = _open_replica()
    services = pkg.Services(db)
    # Тяжёлое на старте — в потоке, как всё тяжёлое в корутинах runtime: слияние
    # снимка и записи базы зоны не держат цикл событий
    if await asyncio.to_thread(services.guest_adopt_snapshot):
        # база подменена под открытым соединением — открыть заново
        db.close()
        db = _open_replica()
        services = pkg.Services(db)
    missing = services.guest_install_refusals()
    if missing:
        log.warning("гость: отказы не поставлены на %s", ", ".join(missing))
    await asyncio.to_thread(services.guest_hook_foreign_load)   # «вебхук не здесь» с прошлого запуска — до кворума и вебхука
    await asyncio.to_thread(services.guest_snapshot_hook_install)
    await asyncio.to_thread(services.ensure_admin_client)
    await asyncio.to_thread(services.gwlink_sessions_reset)
    try:
        await asyncio.to_thread(services.reserve_quorum_guest_start)   # без права записи, пока бот резерва не прислал состав
    except Exception as e:                               # noqa: BLE001
        log.warning("гость: кворум на старте: %s", e)
    from awgbot.runtime import tgsession
    bot = pkg.Bot(config.BOT_TOKEN, session=tgsession.make(),
                  default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True))
    from awgbot.bot.lists import msgs
    msgs.attach(bot, services)                       # записи сообщений — в базе зоны
    try:
        me = await bot.get_me()
        services.bot_username = me.username or ""
        services.bot_name = me.first_name or me.username or ""
    except TelegramUnauthorizedError as e:
        from awgbot.runtime import preflight
        raise preflight.PreflightError(f"Bot API отверг токен основы (getMe: {e})") from e
    except Exception as e:                               # noqa: BLE001
        log.warning("гость: getMe на старте не прошёл: %s — продолжаю", e)
    # клиент агента для бота — сборкой гостевого экземпляра; роль диспетчера — по её возможностям
    agent = await asyncio.to_thread(pkg.bot_agent, services, guest=True)
    dp = pkg.make_dispatcher(agent.caps, agent, services)
    # очередь событий гостевого экземпляра (в базе зоны): подписчик — этот интерфейс, почтальон — почта из
    # настроек, приехавших пакетом
    from awgbot.bot import bgtask as _bgtask
    from awgbot.bot.events import href as _events_href
    from awgbot.bot.events.adapter import Adapter as _EventsAdapter
    from awgbot.runtime import eventmail as _eventmail
    services.agent.events.mail_by(_eventmail.mailer(services, lambda: config.TZ))
    events_adapter = _EventsAdapter(bot, services, tz=lambda: config.TZ, href=_events_href.of(services))
    services.agent.events.on_emitted(events_adapter.wake)
    _bgtask.spawn(events_adapter.run(), name="events-telegram")
    await pkg._menu_command(bot)
    # сверка пиров клона и блокировок в зоне — как у основы на старте
    await asyncio.to_thread(services.detect_and_handle_restart)
    try:
        n = await asyncio.to_thread(services.db.normalize_default_iface, config.AWG_INTERFACE)
        if n:
            log.info("гость: нормализовано устройств: %d (iface → дефолт)", n)
    except Exception as e:                               # noqa: BLE001
        log.warning("гость: normalize_default_iface: %s", e)
    await pkg.do_reconcile(services, bot)
    ctl = GuestCtlClient(services)
    ctl.start()
    from awgbot.runtime.pairlink import guestctl as _guestctl
    _guestctl.set_client(ctl)
    wh_conf = webhook.load_conf()
    wh = webhook.WebhookServer(wh_conf, webhook.load_pool()) if wh_conf is not None else None
    if wh is None:
        log.error("гость: настройки вебхука не прочитались — право отвечать в Telegram не возьму")
    tg_set = asyncio.Event()
    watch_due = 0.0
    notify_at = {"t": 0.0}
    told: dict = {}

    async def ctl_tick() -> None:
        """Такт локального канала: число устройств на связи, отметка «ставить вебхук»."""
        nonlocal watch_due
        if ctl.connected():
            await ctl.send_online()
            addrs = await asyncio.to_thread(services.guest_blocks_to_send)
            if addrs is not None and await ctl.send("blocks", {"addrs": addrs}):
                await asyncio.to_thread(services.guest_blocks_sent, addrs)
        if wh is not None:
            try:
                wh.refresh_pool()                         # хост выучил сеть Telegram — в фильтр без перезапуска
            except Exception as e:                        # noqa: BLE001
                log.info("гость: пул вебхука не перечитан: %s", e)
        again = _retake_begin(ctl, tg_set)                # основа отдала Telegram (пульт): вебхук снова
        if not tg_set.is_set() and wh is not None and (ctl.take_tg.is_set() or rsvzone.TG_TAKE_FILE.exists()) \
                and await asyncio.to_thread(services.guest_tg_may_take, ctl.tg_go, ctl.tg_foreign_ack or again) \
                and not (not again and await _hook_taken_away(wh, bot, services, ctl)):
            # слово бота резерва (не при пульте у основы); с журналом — только держателем
            first_take = not await asyncio.to_thread(services.guest_hook_was_set)   # первый вебхук этого переезда
            if await wh.set_webhook(bot, dp):
                tg_set.set()
                await asyncio.to_thread(services.guest_hook_set_mark)
                if first_take:
                    await _tell_admin_moved(bot, services)
                watch_due = asyncio.get_running_loop().time() + await _watch_delay(services)
                if again:
                    await _retake_done(ctl, services)
                else:
                    # поставлен по явному слову при отметке «вебхук не здесь»: отметка и ограждение — прочь,
                    # боту резерва — «снова мой»
                    if await asyncio.to_thread(services.guest_webhook_ours):
                        await ctl.send("webhook", {"ours": True})
                    await ctl.send("tg_taken")
                    ttl = int(rsvzone.read_json(rsvzone.RUN_DIR / "pkg.json").get("ttl") or 0)
                    notify_at["t"] = asyncio.get_running_loop().time() + max(MOVE_NOTIFY_DELAY_S, ttl)   # не раньше TTL записи
        if tg_set.is_set() and not ctl.tg_acked.is_set() and ctl.connected():
            await ctl.send("tg_taken")                    # канал мог быть не подключён в момент вебхука — повтор до ack
        if tg_set.is_set() and notify_at["t"] and asyncio.get_running_loop().time() >= notify_at["t"]:
            notify_at["t"] = 0.0
            try:
                from awgbot.bot.notifier import send_notifications
                rf = str(services.guest_state().get("reason") or "") == "rf"
                await send_notifications(bot, await asyncio.to_thread(services.guest_move_notify, rf))
            except Exception as e:                       # noqa: BLE001
                log.warning("гость: «переподключи VPN» не разослано: %s", e)
        await _primary_back_notice(bot, services, told)
        if tg_set.is_set() and wh is not None and asyncio.get_running_loop().time() >= watch_due:
            watch_due = asyncio.get_running_loop().time() + await _watch_delay(services)
            await _watch(wh, bot, services, ctl)

    async def jrn_loop() -> None:
        """Такт журнала гостя: записи основе, эпоха после передачи бота — вебхук; уведомление
        администратору о переносе своего хвоста при возврате права записи."""
        while True:
            await asyncio.sleep(1)
            try:
                for kind, body in await asyncio.to_thread(services.guest_jrn_tick):
                    await ctl.send(kind, body)
                if await asyncio.to_thread(services.guest_jrn_take_tg):
                    ctl.take_tg.set()
                notes = await asyncio.to_thread(services.guest_jrn_notes)
                if notes:
                    from awgbot.bot.notifier import send_notifications
                    await send_notifications(bot, notes)
            except asyncio.CancelledError:
                raise
            except Exception as e:                       # noqa: BLE001
                log.warning("гость: такт журнала: %s", e)

    jrn_task = (asyncio.get_running_loop().create_task(jrn_loop())
                if await asyncio.to_thread(services.guest_jrn_on) else None)
    scheduler = setup_guest_scheduler(services, bot, db, on_ctl_tick=ctl_tick)
    if wh is not None:
        try:
            await wh.start(dp, bot)
        except Exception as e:                           # noqa: BLE001
            log.error("гость: слушатель вебхука не поднялся: %s", e)
            wh = None
    scheduler.start()
    log.info("гость: гость запущен (клон %s, данные в памяти)", config.AWG_INTERFACE)
    try:
        if not await _wait_stop(ctl):
            # сигнал юнита (systemctl stop, перезапуск): без обработчика asyncio.run завершал
            # процесс без finally — финальный снимок rep.bin не писался; снимок — ниже
            log.warning("гость: остановка сигналом юнита — финальный снимок, реплика боту резерва не идёт")
            if wh is not None:
                with contextlib.suppress(Exception):
                    await wh.stop()                      # правки после снимка в rep.bin не попали бы
                wh = None
            return
        journal = await asyncio.to_thread(services.guest_jrn_on)
        log.info("гость: команда возврата — %s", "последние записи журнала основе" if journal
                 else "финальный снимок и реплика боту резерва")
        try:
            if wh is not None:
                await wh.stop()                          # слушатель закрыт: Telegram копит обновления у себя
                wh = None
            try:
                await asyncio.to_thread(services.poll_traffic)   # свежие счётчики и рукопожатия в реплику
            except Exception as e:                       # noqa: BLE001
                log.info("гость: опрос перед репликой: %s", e)
            if journal:
                await _jrn_release(services, ctl, jrn_task)
                return
            blob = await asyncio.to_thread(services.guest_snapshot_bytes)
            await asyncio.to_thread(services.guest_snapshot_tick, True)
            await ctl.send_replica(blob)
            await ctl.send("bye")
        except Exception as e:                           # noqa: BLE001
            log.warning("гость: финальная реплика не ушла: %s", e)
    finally:
        log.info("гость: останавливаюсь…")
        if jrn_task is not None:
            jrn_task.cancel()
        if not ctl.stop_req.is_set() and not await asyncio.to_thread(services.guest_jrn_on):
            # остановка не по команде (сигнал юнита, перезапуск): последние правки — в rep.bin
            try:
                await asyncio.to_thread(services.guest_snapshot_tick, True)
            except Exception as e:                       # noqa: BLE001
                log.info("гость: финальный снимок при остановке: %s", e)
        scheduler.shutdown(wait=False)
        from awgbot.runtime import quorum
        # обратно подъёму: вебхук, ответчик кворума на клоне (такт), локальный канал к боту
        # резерва; каждый шаг с пределом — зависший не оставляет остальные без close
        await shutdown_steps([
            *([("слушатель вебхука", wh.stop)] if wh is not None else []),
            ("ответчик кворума", quorum.shutdown),
            ("локальный канал", ctl.stop),
        ])
        with contextlib.suppress(Exception):
            await bot.session.close()
        db.close()


def _retake_begin(ctl, tg_set: asyncio.Event) -> bool:
    """Слово `tg_retake` бота резерва (основа отдала Telegram — пульт у неё снят): вебхук, который
    она сняла, поставить снова — отметка «поставлен» прочь. True — идёт повторная постановка
    (держится, пока вебхук не встал: такт пробует снова)."""
    retake = getattr(ctl, "retake", None)
    if retake is None or not retake.is_set():
        return False
    if tg_set.is_set():
        tg_set.clear()
        log.info("гость: основа отдала Telegram — ставлю вебхук снова")
    return True


async def _tell_admin_moved(bot, services) -> None:
    """Бот основы только что стал отвечать отсюда: её администратору — почему и с какого момента
    пользователи и бот на резерве и как их вернуть. Один раз на переезд (первая постановка
    вебхука: отметка о ней живёт в хранилище гостя и переживает его перезапуск); переезд кнопкой
    молчит — администратор нажал её сам. Не ушло — строка в журнал: переезд от этого не зависит."""
    try:
        from awgbot.bot.notifier import notify_one
        from awgbot.bot.texts.reserve import guest as gt
        text = gt.moved_here(await asyncio.to_thread(services.guest_state))
        if text:
            await notify_one(bot, config.ADMIN_ID, text)
    except Exception as e:                                # noqa: BLE001
        log.warning("гость: администратору основы о переезде не сказано: %s", e)


async def _watch_delay(services) -> float:
    """Срок до следующего надзора вебхука: частый, пока гость пишет по решению о переезде без
    первого большинства «да» — тогда о возврате бота основой скажет только Telegram."""
    from awgbot.runtime import webhook
    return webhook.watch_delay(fast=await asyncio.to_thread(services.guest_hook_watch_fast))


async def _hook_taken_away(wh, bot, services, ctl) -> bool:
    """Перед постановкой вебхука после перезапуска гостя: прошлый запуск вебхук уже ставил — где он
    сейчас? Не здесь (пуст или чужой) — основа забрала бота, пока гость лежал: ставить нельзя,
    дальше как у надзора (`guest_webhook_foreign`, слово боту резерва), вебхук — только по явному
    слову бота резерва. Узнать не удалось — тоже не ставлю, следующий такт спросит снова. True —
    не ставить. Явное слово бота резерва (`tg{foreign}`) проверку снимает: он знает, что вебхук
    был не здесь, и отдаёт бота сюда."""
    if ctl.tg_foreign_ack or not await asyncio.to_thread(services.guest_hook_was_set):
        return False
    url = await wh.url_now(bot)
    if url is None:
        return True
    if url == wh.conf.url:
        return False
    log.warning("гость: вебхук прошлого запуска теперь не здесь (%s) — право отвечать не у меня, не ставлю",
                url_origin(url) if url else "снят")
    await asyncio.to_thread(services.guest_webhook_foreign)
    await ctl.send("webhook", {"foreign": True, "url": url[:200]})
    return True


async def _retake_done(ctl, services) -> None:
    """Вебхук снова мой после пульта основы: слово снято, решения снова здесь (отметка «вебхук
    не здесь» надзора — прошлая). Рассылки «переподключи VPN» второй раз нет: пользователи не
    переезжали."""
    ctl.retake.clear()
    await asyncio.to_thread(services.guest_webhook_ours)
    await ctl.send("webhook", {"ours": True})            # бот резерва: повторная постановка после пульта подтверждена
    log.warning("гость: вебхук снова поставлен — Telegram бота снова здесь")


async def _wait_stop(ctl) -> bool:
    """Ждать команду `stop` локального канала или сигнал юнита (SIGTERM/SIGINT).
    True — по команде (возврат: реплика боту резерва), False — по сигналу (`finally`
    пишет снимок rep.bin: остановка не по команде). Обработчики снимаются на выходе."""
    import signal
    loop = asyncio.get_running_loop()
    term = asyncio.Event()
    installed = []
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError, RuntimeError):
            loop.add_signal_handler(sig, term.set)
            installed.append(sig)
    waits = [asyncio.ensure_future(ctl.stop_req.wait()), asyncio.ensure_future(term.wait())]
    try:
        await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        return ctl.stop_req.is_set()
    finally:
        for w in waits:
            w.cancel()
        for sig in installed:
            with contextlib.suppress(Exception):
                loop.remove_signal_handler(sig)


async def _jrn_release(services, ctl, jrn_task) -> None:
    """Возврат с журналом: последние записи, ожидание подтверждений основы, следование
    и `released{epoch, last}` боту резерва; не дождались — свои события остаются в базе
    (`jrn_pass(keep_own=True)`, не хвост): основа просит их `jneed`, досылка — до JRN_AFTER_S."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + JRN_DRAIN_S
    while loop.time() < deadline:
        for kind, body in await asyncio.to_thread(services.guest_jrn_tick):
            await ctl.send(kind, body)
        if await asyncio.to_thread(services.guest_jrn_drained):
            break
        await asyncio.sleep(0.5)
    else:
        log.warning("гость: основа не подтвердила последние записи за %d с", JRN_DRAIN_S)
    if jrn_task is not None:
        jrn_task.cancel()
    body = await asyncio.to_thread(services.guest_jrn_release)
    await ctl.send("released", body)
    log.info("гость: передал право записи по %s (эпоха %s)", body.get("last"), body.get("epoch"))
    # основа не берёт эпоху без догона: неподтверждённое — досылать (её jneed приходит через бот
    # резерва), пока не подтвердит всё; бот резерва снимет зону после её `back`
    deadline = loop.time() + JRN_AFTER_S
    while loop.time() < deadline and not await asyncio.to_thread(services.guest_jrn_drained):
        for kind, b in await asyncio.to_thread(services.guest_jrn_tick):
            await ctl.send(kind, b)
        await asyncio.sleep(1)
    await ctl.send("bye")


async def _primary_back_notice(bot, services, told: dict) -> None:
    """Т-РУ6: основа снова в строю и кнопка возврата у неё есть (`can_return`) — «верни
    кнопкой»; один раз. Рычаг «сразу» без кнопки — молча: по `st` видно только «здорова
    сейчас», а не «здорова положенный срок и интервал между переключениями вышел» — когда
    возврат начнётся, отсюда не узнать; о начале скажет сам возврат. Пока возврат держит
    интервал, основа ставит `can_return` и в режиме «сразу» — тогда тоже «верни кнопкой»."""
    st = services.guest_state()
    pr = st.get("primary") or {}
    # «Снова в строю» — только о сервере, который из строя выходил. При переезде кнопкой основа жива
    # всё время: сообщение на первом же такте гостя было бы неправдой, а «возвращаю» — ещё и обещанием
    # возврата, которого в эту минуту не будет. Основа упала уже при госте — её возврат в строй
    # сообщается, как при аварийном переезде.
    if str(pr.get("status") or "") == "dead":
        told["down"] = True
    if str(st.get("reason") or "") == "button" and not told.get("down"):
        return
    if not pr.get("can_return") or told.get("button"):
        return
    told["button"] = True
    from awgbot.bot.notifier import send_notifications
    from awgbot.domain.notices import reserve as rn
    from awgbot.domain.services import Notification
    from awgbot.proto import events as ev
    await send_notifications(bot, [Notification(config.ADMIN_ID, rn.primary_back(auto=False),
                                                kind=ev.evt_reserveSwitch_primary_back, variant="manual")])


async def _watch(wh, bot, services, ctl) -> None:
    """Надзор вебхука: застой доставки → Т-РУ19 админу основы и строка в журнал. Чужой
    вебхук (основа забрала Telegram: «вернуть без резерва», снятый зависший вебхук) — решений
    здесь больше не пишу (`guest_webhook_foreign`), боту резерва — слово для его админа
    (повтор на каждом надзоре — канал мог быть не подключён); адрес снова мой — снято."""
    res = await wh.watch(bot)
    if getattr(wh, "url_ours", None) and await asyncio.to_thread(services.guest_webhook_ours):
        await ctl.send("webhook", {"ours": True})        # бот резерва снимет свою отметку «не здесь»
    if not res:
        return
    if res.get("foreign"):
        log.warning("гость: вебхук указывает не сюда (%s) — право отвечать не у меня", url_origin(res.get("url")))
        await asyncio.to_thread(services.guest_webhook_foreign)
        await ctl.send("webhook", {"foreign": True, "url": str(res.get("url") or "")[:200]})
        return
    from awgbot.bot.notifier import notify_one
    from awgbot.bot.texts.reserve import guest as gt
    name = str(services.guest_state().get("name") or "резерв")
    if res.get("stalled"):
        log.warning("гость: Telegram не доставляет обновления: %s", res.get("error"))
        await notify_one(bot, config.ADMIN_ID, gt.webhook_stalled(name, res.get("since") or "", res.get("error") or ""))
        await ctl.send("webhook", {"stalled": True, "since": str(res.get("since") or ""), "error": str(res.get("error") or "")[:200]})
    elif res.get("restored"):
        await notify_one(bot, config.ADMIN_ID, gt.webhook_restored(name))
        await ctl.send("webhook", {"stalled": False})
