"""backup.py — часть пакета scheduler (см. __init__): копия сервера AWG по
расписанию — месячная, догон на старте, повтор недоставленной, — и по событию;
задания ставит add_server_backup. У шлюза копий нет.

Решает «пора» и снимает копию модуль копий агента (`monthly`, `event_tick`):
отметка или месяц, кто держит копию (идёт смена ключей линка — копия ждёт её
конца, повтор через 5 минут ±40 %: на диске .next/.prev, шлюз может быть уже на
новых ключах), снятие, почта. Здесь — доставка в чат прежними словами,
уведомления (нет фразы — раз в месяц, отказ Telegram — один раз) и повторы;
доставку и сказанное «фразы нет» модуль закрывает операциями `copy_delivered` и
`missed_told`."""

from __future__ import annotations

import asyncio

from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from awgbot.common import config
from awgbot.common import settings
from awgbot.util import backoff, timeutil
from awgbot.runtime import scheduler as pkg          # подменяемое тестами — через пакет

from .common import MANDATORY, log
from awgbot.proto import events as ev

BACKUP_JITTER = 1800           # до получаса позже к месячной копии (джиттер APScheduler — только вперёд)
EVENT_MINUTES = 5              # такт копии по событию; джиттер 40 %
REKEY_WAIT_S = 300             # смена ключей в работе — повтор месячной через столько ±40 %


SENT, RETRY, REFUSED = "sent", "retry", "refused"


def _paths(copy) -> list[str]:
    """Файлы копии из факта модуля: имена — в каталоге копий, там их пишет снятие."""
    return [str(config.BACKUP_DIR / name) for name in copy.names]


def _due(fact) -> dict:
    """Отметка события копии — в том виде, в каком её читает подпись прежнего слоя
    (`backup_caption`): причины по порядку, у шлюза — имя, подпись и номер слота."""
    why = []
    for w in fact.copy.caption.why:
        if w.gateway is None:
            why.append({"kind": w.kind})
        else:
            why.append({"kind": w.kind, "name": w.gateway.name, "label": w.gateway.label, "slot": w.gateway.slot})
    return {"at": fact.event_at, "why": why}


async def deliver(bot, paths, log_tag: str, caption: str = "") -> tuple[str, str]:
    """Файлами админу в чат (почту, если выбрана, модуль копий уже попробовал:
    сюда копия приходит, когда почтой она не ушла). (итог, причина): SENT —
    ушло; RETRY — не ушло (сеть, Telegram недоступен): повтор имеет смысл;
    REFUSED — Telegram отверг сам запрос (подпись, размер): повтор того же
    впустую, причина — его словами."""
    from aiogram.exceptions import TelegramBadRequest, TelegramEntityTooLarge
    # при вызове, а не при импорте: пакет планировщика собирает и шлюз без бота
    from aiogram.types import FSInputFile
    delivered, refused = False, ""
    for p in paths:
        try:
            if caption:
                from awgbot.bot import links               # подпись — уведомление: ссылки на экраны с «-n»
                await bot.send_document(config.ADMIN_ID, FSInputFile(p), caption=links.mark_new(caption))
            else:
                await bot.send_document(config.ADMIN_ID, FSInputFile(p))
            delivered = True
        except (TelegramBadRequest, TelegramEntityTooLarge) as e:
            refused = str(getattr(e, "message", "") or e)
            log.error("%s: Telegram отверг файл %s: %s — повтор того же не поможет", log_tag, p, e)
        except Exception as e:               # noqa: BLE001
            log.warning("%s: отправка %s: %s", log_tag, p, e)
    if delivered:
        return SENT, ""
    return (REFUSED, refused) if refused else (RETRY, "")


async def _refused_notice(bot, reason: str) -> None:
    """Telegram отверг файл копии — сказать админу (один раз: месяц закрыт,
    событие снято). Канал — тот же Telegram: он работает, отверг он запрос,
    а почтой копия не ушла раньше — дубля нет."""
    from awgbot.bot.notifier import send_notifications
    from awgbot.domain.services import Notification
    from awgbot.domain.notices import backup as nb
    try:
        await send_notifications(bot, [Notification(config.ADMIN_ID, nb.backup_refused_notice(reason),
                                                    kind=ev.evt_backup_refused)])
    except Exception as e:                   # noqa: BLE001
        log.warning("уведомление об отвергнутом бэкапе не ушло: %s", e)


async def monthly_backup(services, bot, log_tag: str, *, catchup: bool = False,
                         on_undelivered=None, on_busy=None) -> None:
    """Автобэкап сервера AWG раз в месяц. Пора ли, — решает модуль копий
    (`monthly`): guard по «году-месяцу» — защита от двойного запуска и catch-up
    после даунтайма через границу месяца (задача дополнительно прогоняется на
    старте; catchup=True — только после назначенного момента месяца); первый
    запуск только фиксирует месяц; почта, если выбрана и ушло. Иначе — файлами
    админу в чат. Не доставлено — on_undelivered() ставит повтор; идёт смена
    ключей линка — on_busy() ставит повтор через минуты. Вся синхронщина — в
    потоке, event loop не ждёт ни БД, ни SMTP."""
    bk = services.agent.backups
    try:
        facts = await asyncio.to_thread(bk.monthly, catchup)
    except Exception as e:                       # noqa: BLE001
        log.warning("%s: %s", log_tag, e)
        return
    for fact in facts:
        if fact.kind == "busy":
            log.info("%s: идёт смена ключей линка или подключение шлюза — копия после них", log_tag)
            if on_busy is not None:
                on_busy()
            continue
        try:
            if fact.kind == "missed":
                # без фразы копий нет: молчать нельзя — человек ждёт копию по
                # расписанию; уведомление один раз за месяц
                await _backup_key_missing_notice(services, bot, fact, log_tag)
            elif fact.kind == "made":
                await _deliver_monthly(services, bot, fact, log_tag, on_undelivered)
        except Exception as e:                   # noqa: BLE001
            log.warning("%s: %s", log_tag, e)


async def _deliver_monthly(services, bot, fact, log_tag: str, on_undelivered) -> None:
    bk = services.agent.backups
    ym = fact.month
    caption = ""
    if hasattr(services, "backup_caption"):
        caption = await asyncio.to_thread(services.backup_caption)
    res, why = await deliver(bot, _paths(fact.copy), log_tag, caption)
    if res == SENT:
        await asyncio.to_thread(bk.copy_delivered, fact.copy.made_at)
    elif res == REFUSED:
        # Telegram отверг сам файл: повтор каждый час упёрся бы в то же —
        # месяц закрыт, причина в журнале (выше)
        log.error("%s: копия %s не доставлена и повторяться не будет — причина выше", log_tag, ym)
        await asyncio.to_thread(bk.copy_delivered, fact.copy.made_at, None, True)
        await _refused_notice(bot, why)
    else:
        # архив собран, наружу не ушёл (Telegram через лежащий линк):
        # «сделан» не ставим — повтор через час, пока не уйдёт
        log.warning("%s: копия %s собрана, но не доставлена — повторю через час", log_tag, ym)
        if on_undelivered is not None:
            on_undelivered()


async def _backup_key_missing_notice(services, bot, fact, log_tag: str) -> None:
    from awgbot.bot.notifier import send_notifications
    from awgbot.domain.services import Notification
    log.warning("%s: копия %s не сделана — ключевая фраза не задана", log_tag, fact.month)
    if fact.told:
        return
    from awgbot.domain.notices import backup as nb
    text = nb.missed_backup_notice(fact.has_slots)
    await send_notifications(bot, [Notification(config.ADMIN_ID, text, kind=ev.evt_backup_missed)])
    await asyncio.to_thread(services.agent.backups.missed_told, fact.month)


async def event_backup(services, bot) -> bool:
    """Копия по событию: отметка созрела (≥ 10 минут с последнего события,
    смены ключей нет) — модуль копий снимает её (`event_tick`), здесь —
    доставка и снятие отметки по ней. Месячную отметку last_backup не двигает.
    True — копия ушла."""
    bk = services.agent.backups
    for fact in await asyncio.to_thread(bk.event_tick):
        if fact.kind == "mailed":
            return True
        if fact.kind != "made":
            continue
        caption = await asyncio.to_thread(services.backup_caption, _due(fact))
        res, why = await deliver(bot, _paths(fact.copy), "backup event", caption)
        if res == REFUSED:
            log.error("backup event: копия по событию не доставлена и повторяться не будет — причина выше")
            await asyncio.to_thread(bk.copy_delivered, fact.copy.made_at, fact.event_at, True)
            await _refused_notice(bot, why)
            return False
        if res != SENT:
            log.warning("backup event: копия по событию собрана, но не доставлена — повторю тактом")
            return False
        await asyncio.to_thread(bk.copy_delivered, fact.copy.made_at, fact.event_at)
        return True
    return False


def backup_trigger():
    """Месячная копия: день/час из настроек, джиттер — почта и файл
    в чат ровно в 12:00:00 первого числа были бы маячком."""
    return CronTrigger(day=settings.get_int("app.scheduler.backup_day", 1),
                       hour=settings.get_int("app.scheduler.backup_hour", 12),
                       minute=0, jitter=BACKUP_JITTER, timezone=config.TZ)


def add_server_backup(scheduler, services, bot, *, run_date) -> None:
    """Месячная копия сервера: по расписанию (backup_trigger, с джиттером),
    догон на старте (только после назначенного момента месяца), повтор через
    час, если собрана, но не доставлена, и через минуты, если идёт смена
    ключей линка; смена дня или часа из чата или руками в conf — перевешивание
    без рестарта. Задания обязательные (MANDATORY): без допуска по опозданию,
    висят в очереди, пока не выполнятся. И копия по событию — такт 5 минут с
    джиттером."""
    def _retry_backup():
        # копия собрана, но не доставлена: повтор через час, пока не уйдёт
        scheduler.add_job(job_backup, "date", run_date=timeutil.shift(timeutil.now(), 3600),
                          id="backup_retry", replace_existing=True, max_instances=1, **MANDATORY)

    def _busy_backup():
        # смена ключей линка в работе: ждём её конца, а не снимаем полуготовое
        delay = backoff.jitter(REKEY_WAIT_S)
        scheduler.add_job(job_backup, "date", run_date=timeutil.shift(timeutil.now(), delay),
                          id="backup_retry", replace_existing=True, max_instances=1, **MANDATORY)

    async def job_backup():
        await pkg.monthly_backup(services, bot, "backup", on_undelivered=_retry_backup, on_busy=_busy_backup)

    async def job_backup_catchup():
        await pkg.monthly_backup(services, bot, "backup", catchup=True, on_undelivered=_retry_backup,
                                 on_busy=_busy_backup)

    async def job_backup_event():
        try:
            await pkg.event_backup(services, bot)
        except Exception as e:                            # noqa: BLE001
            log.warning("backup event: %s", e)

    scheduler.add_job(job_backup, pkg.backup_trigger(), id="backup", max_instances=1, **MANDATORY)
    scheduler.add_job(job_backup_catchup, "date", run_date=run_date, id="backup_catchup", **MANDATORY)
    scheduler.add_job(job_backup_event,
                      IntervalTrigger(minutes=EVENT_MINUTES, jitter=int(EVENT_MINUTES * 60 * 0.4),
                                      timezone=config.TZ),
                      id="backup_event", max_instances=1, coalesce=True,
                      misfire_grace_time=config.MISFIRE_GRACE_INTERVAL_SECONDS)

    def _hook(key, value):
        try:
            scheduler.reschedule_job("backup", trigger=pkg.backup_trigger())
            log.info("расписание 'backup' обновлено на лету (%s=%s)", key, value)
        except Exception as e:                            # noqa: BLE001
            log.warning("reschedule 'backup' (%s): %s", key, e)
    for key in ("app.scheduler.backup_day", "app.scheduler.backup_hour"):
        settings.on_change(key, _hook)

    def _host_hook(_key, _value):
        # адрес сервера — в Endpoint шлюзов и в бэкапе: свежая копия
        try:
            services.backup_event_mark("host")
        except Exception as e:                            # noqa: BLE001
            log.warning("бэкап по смене адреса сервера не отмечен: %s", e)
    settings.on_change("app.network.server_host", _host_hook)
    settings.on_change("app.network.self_host", _host_hook)       # собственный адрес — в Endpoint линков шлюзов
