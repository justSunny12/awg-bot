"""gateway.py — часть пакета scheduler (см. __init__): планировщик роли gateway (setup_gateway_scheduler)."""

from __future__ import annotations

import asyncio
import random

from apscheduler.triggers.interval import IntervalTrigger

from awgbot.common import config
from awgbot.common import settings
from awgbot.util import timeutil

from .common import JobScheduler, log


def setup_gateway_scheduler(services, bot, *, send=None, resend=None):
    """Планировщик роли gateway: тик монитора и задачи канала линка — сетевые с
    джиттером. Проверки обновлений у агента нет: он обновляется только по
    команде сервера AWG (набор обновлений). Своих копий у шлюза нет: его настройки —
    в бэкапе сервера AWG (копия настроек по каналу, linkclient/keep).

    `send(notes)` — корутина доставки уведомлений всех заданий (шлюз без бота —
    письмом и в журнал); не названа — прежняя доставка ботом `bot`. `resend()` —
    корутина такта монитора после доставки (повтор неушедших писем шлюза без
    бота). Снимки списков сообщений — только с ботом: без чата им нечего чинить.

    Нарочно не переиспользует setup_scheduler: задачи основной роли шлюзу не
    нужны, а «фабрика с ветками по роли» хуже двух честных функций.
    """
    if send is None:
        from awgbot.bot.notifier import send_notifications

        async def deliver(notes) -> None:
            await send_notifications(bot, notes)
    else:
        deliver = send

    scheduler = JobScheduler(timezone=config.TZ)        # задания — под quiet_cancel (common)

    async def job_gw_monitor():
        try:
            # тревоги серий и разовые слова тика — события очереди (их доставляет интерфейс
            # сборки); прежним путём — только то, что такт ещё отдаёт уведомлением
            notes = await asyncio.to_thread(services.monitor_tick)
            await deliver(notes)
        except Exception as e:                           # noqa: BLE001
            log.warning("gw_monitor: %s", e)
        if resend is not None:
            try:
                await resend()
            except Exception as e:                       # noqa: BLE001
                log.warning("gw_monitor: повтор уведомлений: %s", e)
        try:
            # Дельта снимка в канал — здесь, а не своим расписанием: у канала
            # его нет по замыслу. Ничего не изменилось — не уходит ничего.
            from awgbot.runtime import linkclient
            await linkclient.on_tick(services)
        except Exception as e:                           # noqa: BLE001
            log.warning("канал линка: дельта не ушла: %s", e)

    def _trig_gw_monitor():
        # тик ходит в сеть (проба наружу) — джиттер, чтобы не быть маячком
        mins = settings.get_int("app.gateway.monitor_minutes", 3)
        return IntervalTrigger(minutes=mins, jitter=max(1, int(mins * 60 * 0.4)),
                               timezone=config.TZ)

    scheduler.add_job(
        job_gw_monitor, _trig_gw_monitor(),
        id="gw_monitor", max_instances=1, coalesce=True,
        next_run_time=timeutil.now(),
        misfire_grace_time=config.MISFIRE_GRACE_INTERVAL_SECONDS)

    def _gw_monitor_hook(_key=None, _val=None):
        try:
            scheduler.reschedule_job("gw_monitor", trigger=_trig_gw_monitor())
        except Exception as e:                            # noqa: BLE001
            log.warning("gw_monitor reschedule: %s", e)
    settings.on_change("app.gateway.monitor_minutes", _gw_monitor_hook)

    # Списки локальной сети без VPN: фиды через
    # аплинк, раз в 6 ч с джиттером (строго периодический запрос — маячок),
    # первый раз через 3 мин после старта. Без LAN_MODE в юните — холостая.
    # Замечание о двух провалах подряд — событием очереди: доставлять заданию нечего.
    async def job_gw_lan_lists():
        try:
            await asyncio.to_thread(services.lan_lists_update)
        except Exception as e:                           # noqa: BLE001
            log.warning("gw_lan_lists: %s", e)

    scheduler.add_job(
        job_gw_lan_lists, IntervalTrigger(hours=6, jitter=int(6 * 3600 * 0.4), timezone=config.TZ),
        id="gw_lan_lists", max_instances=1, coalesce=True,
        next_run_time=timeutil.shift(timeutil.now(), random.randint(120, 300)),
        misfire_grace_time=config.MISFIRE_GRACE_INTERVAL_SECONDS)

    # Сервисы соседних сетей: обзор mDNS
    # своей сети раз в 15 мин с джиттером (запрос не покидает сегмент, но пусть
    # не совпадает с тиком монитора), первый — через 2–5 мин; изменился список —
    # уходит серверу каналом. Без доступа между подсетями в юните — холостая.
    async def job_gw_lan_services():
        try:
            from awgbot.runtime import linkclient
            await linkclient.services_changed(services)
        except Exception as e:                           # noqa: BLE001
            log.warning("gw_lan_services: %s", e)

    scheduler.add_job(
        job_gw_lan_services,
        IntervalTrigger(minutes=15, jitter=int(15 * 60 * 0.4), timezone=config.TZ),
        id="gw_lan_services", max_instances=1, coalesce=True,
        next_run_time=timeutil.shift(timeutil.now(), random.randint(120, 300)),
        misfire_grace_time=config.MISFIRE_GRACE_INTERVAL_SECONDS)

    # Резерв: клиент гостевого канала, связь с резервом, пересылка с линка к
    # резерву — такт 5 с (локальные счётчики; наружу — только проба по подозрению).
    async def job_gw_reserve_tick():
        try:
            from awgbot.runtime import guestlink
            if send is None:
                await guestlink.tick(services, bot)
            else:
                await guestlink.tick(services, send=send)
        except Exception as e:                           # noqa: BLE001
            log.warning("gw_reserve_tick: %s", e)

    scheduler.add_job(
        job_gw_reserve_tick, IntervalTrigger(seconds=5, timezone=config.TZ),
        id="gw_reserve_tick", max_instances=1, coalesce=True,
        misfire_grace_time=config.MISFIRE_GRACE_INTERVAL_SECONDS)

    # Кворум: пробы голосующего к серверу AWG (и к клону) — своим заданием: в такте
    # резерва медленные шаги (подъём линка, DNS, уведомления, обход Telegram) задержали
    # бы пробу дольше no_s — ложное «не вижу» кандидату. Интервал проб с джиттером
    # ставит правило голосующего; такт — опрос с небольшим сдвигом.
    async def job_gw_quorum_tick():
        try:
            from awgbot.runtime import guestlink
            if send is None:
                await guestlink.quorum_tick(services, bot)
            else:
                await guestlink.quorum_tick(services, send=send)
        except Exception as e:                           # noqa: BLE001
            log.warning("gw_quorum_tick: %s", e)

    scheduler.add_job(
        job_gw_quorum_tick, IntervalTrigger(seconds=5, jitter=1, timezone=config.TZ),
        id="gw_quorum_tick", max_instances=1, coalesce=True,
        misfire_grace_time=config.MISFIRE_GRACE_INTERVAL_SECONDS)

    # Перерезолв аплинка: адрес для пользователей переехал (резерв) — аплинк идёт
    # на новый адрес сам. Раз в минуту с джиттером, в сеть ходит только при
    # старом рукопожатии (разрешение имени, потолок 3 с), первый — через 1–2 мин.

    async def job_gw_uplink_reresolve():
        try:
            from awgbot.domain.gateway.reserve import uplink
            await asyncio.to_thread(uplink.reresolve)
        except Exception as e:                           # noqa: BLE001
            log.warning("gw_uplink_reresolve: %s", e)

    scheduler.add_job(
        job_gw_uplink_reresolve,
        IntervalTrigger(minutes=1, jitter=24, timezone=config.TZ),
        id="gw_uplink_reresolve", max_instances=1, coalesce=True,
        next_run_time=timeutil.shift(timeutil.now(), random.randint(60, 120)),
        misfire_grace_time=config.MISFIRE_GRACE_INTERVAL_SECONDS)

    scheduler.start()
    if send is None:
        from awgbot.runtime.scheduler.listsnap import add_listsnap_nightly
        add_listsnap_nightly(scheduler, services, bot)      # снимки списков и «Скрыть»: такт после полуночи
    from awgbot.runtime.scheduler.prevdata import add_prev_sweep
    if send is None:
        add_prev_sweep(scheduler, bot)                      # снимок данных прежней версии: уборка по сроку раз в сутки
    else:
        add_prev_sweep(scheduler, None, send=send)
    from awgbot.runtime.scheduler.actpurge import add_actions_purge
    add_actions_purge(scheduler, services)                  # журнал и исходы действий сокета агента: уборка раз в сутки
    from awgbot.runtime.scheduler.eventsmail import add_events_escalate
    add_events_escalate(scheduler, services)                # письмо по срочному событию без подтверждения
    return scheduler
