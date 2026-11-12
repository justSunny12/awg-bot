"""common.py — часть пакета scheduler (см. __init__): общее ролей — уведомление о версии (основной бот),
имена Telegram-аккаунтов, проверка обновлений, назначенный момент месяца и MANDATORY."""

from __future__ import annotations

import asyncio
import datetime
import functools
import logging

from apscheduler.events import EVENT_JOB_SUBMITTED
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from awgbot.common import config
from awgbot.common import settings
from awgbot.util import timeutil
from awgbot.runtime import scheduler as pkg          # подменяемое тестами — через пакет
from awgbot.runtime.scheduler.skiplog import SkipLog
from awgbot.proto import events as ev

log = logging.getLogger("awgbot.scheduler")


def quiet_cancel(func):
    """Задание-корутина, отменённое остановкой бота, — одна строка в журнал, а не
    ошибка: планировщик при остановке снимает идущие задания, и исполнитель
    apscheduler печатал бы на каждое трассировку CancelledError («Job … raised an
    exception») — без Telegram это каждые несколько секунд, на каждом перезапуске.
    Прочие исключения идут как прежде. Не корутина — без обёртки."""
    if not asyncio.iscoroutinefunction(func):
        return func

    @functools.wraps(func)
    async def job(*args, **kwargs):
        try:
            return await func(*args, **kwargs)
        except asyncio.CancelledError:
            log.info("задание %s прервано остановкой бота", getattr(func, "__name__", "?"))
            return None
    return job


class JobScheduler(AsyncIOScheduler):
    """Планировщик ролей: каждое задание — под quiet_cancel, общим правилом, а не
    заданием за заданием (в том числе добавленное потом: повтор копии, перевешивание);
    пропуск запуска, пока прошлый идёт, — сводкой раз в минуту на задание (skiplog)."""

    def __init__(self, *args, **kwargs):
        self.skips = SkipLog(logging.getLogger("apscheduler.scheduler"))
        kwargs.setdefault("logger", self.skips)
        super().__init__(*args, **kwargs)
        self.add_listener(self.skips.submitted, EVENT_JOB_SUBMITTED)

    def add_job(self, func, *args, **kwargs):
        return super().add_job(quiet_cancel(func), *args, **kwargs)


async def firewall_trial_done(bot, done: dict) -> None:
    """Итог проверки входа — новым сообщением со звуком (правка сообщения в
    Telegram беззвучна) и с единственной кнопкой «Скрыть»; сообщение о начале
    проверки убирается: под ним не остаётся кнопки отката. Удалить не вышло —
    с него хотя бы снимаются кнопки. `on_sent` итога — отметка «сообщён»: её
    ставит доставка, не дошёл — такт отдаст итог снова."""
    from awgbot.domain.services import Notification
    await pkg.send_notifications(bot, [Notification(config.ADMIN_ID, str(done["text"]), force_sound=True,
                                                    kind=ev.evt_firewall_rolled_back,
                                                    variant=str(done.get("variant") or ""),
                                                    on_sent=done.get("on_sent"))])
    msg = int(done.get("msg") or 0)
    if not msg:
        return
    try:
        await bot.delete_message(chat_id=config.ADMIN_ID, message_id=msg)
    except Exception as e:                               # noqa: BLE001 — уже удалено, слишком старое, Telegram недоступен
        log.info("файервол: сообщение проверки входа не удалено (%s) — снимаю кнопки", e)
        try:
            await bot.edit_message_reply_markup(chat_id=config.ADMIN_ID, message_id=msg, reply_markup=None)
        except Exception as e2:                          # noqa: BLE001
            log.info("файервол: кнопки сообщения проверки входа не сняты: %s", e2)


async def notify_update_available(bot, services, nxt) -> None:
    """Уведомление «доступна следующая версия» — основной бот, цель набора.

    Перед отправкой снимаем «В меню» у всех прошлых окон обновления: после
    ступени в чате висит финишер «обновлён до…» с живой кнопкой, а следующее
    сообщение — это уведомление; две живые кнопки в двух соседних окнах ведут
    в одно место. Тексты финишеров не трогаем. Только основной бот: цель —
    выпуск набора (сервер AWG и шлюзы одной кнопкой)."""
    from awgbot.bot import texts
    from awgbot.bot import keyboards as kb
    from awgbot.bot.notifier import send_notifications
    from awgbot.bot.handlers.common import dismiss_update_reports
    from awgbot.domain.services import Notification
    await dismiss_update_reports(bot, services)
    installed = (await asyncio.to_thread(services.fleet_release) or None
                 if hasattr(services, "fleet_release") else None)
    await send_notifications(bot, [Notification(
        config.ADMIN_ID, texts.update_available(nxt.tag, nxt.body, installed=installed),
        reply_markup=kb.update_notify(nxt.tag), kind=ev.evt_softwareUpdate_available)])


# Задания решений над данными пользователей: у основы в следовании (её пользователи и
# бот у резерва) выходят сразу — решения пишет гость, а база здесь
# их и не примет. Опрос трафика идёт (счётчики своего интерфейса), но без лимитов и
# без уведомлений. Сторож сверяет список с планировщиком.
FOLLOWER_OFF: tuple[str, ...] = ("expiry", "monthly", "monthly_catchup", "email_resume", "tg_names",
                                 "tg_names_startup", "migration_watch")


def following(services) -> bool:
    """Основа в следовании (журнал данных резерва, reserve/journal)."""
    f = getattr(services, "reserve_following", None)
    try:
        return bool(f()) if f is not None else False
    except Exception:                                 # noqa: BLE001 — без базы эпохи следования нет
        return False


TG_NAME_MAX_AGE_DAYS = 7      # имя аккаунта старше — переспросить у Telegram


async def refresh_tg_names(bot, db, max_age_days: int = TG_NAME_MAX_AGE_DAYS) -> int:
    """Имена Telegram-аккаунтов на профилях — для ссылок на людей в текстах.

    Кто пишет боту, у того имя обновляет middleware по каждому сообщению без
    единого запроса к API. Здесь — молчуны: у кого имени нет (после
    обновления — у всех) или оно старше max_age_days, спрашиваем get_chat —
    по одному, раз в сутки, десятки профилей. Экраны API не трогают никогда.
    Отказ API (заблокировал бота, удалил аккаунт) — молча, остаётся прежнее.
    Возвращает, скольким обновили."""
    cutoff = timeutil.to_iso(timeutil.now() - datetime.timedelta(days=max_age_days))
    rows = await asyncio.to_thread(db.clients_needing_tg_name, cutoff)
    done = 0
    for c in rows:
        try:
            chat = await bot.get_chat(c.tg_id)
        except Exception as e:                        # noqa: BLE001
            log.info("tg_name %s: %s", c.tg_id, e)
            continue
        name = (getattr(chat, "full_name", None) or " ".join(
            x for x in (getattr(chat, "first_name", "") or "", getattr(chat, "last_name", "") or "") if x)
            or getattr(chat, "username", "") or "").strip()[:128]
        if not name:
            continue
        uname = (getattr(chat, "username", "") or "").strip()[:64]
        await asyncio.to_thread(db.set_tg_identity, c.id, name, uname)
        done += 1
    return done


# Обязательные задания: без допуска по опозданию — APScheduler выполнит их,
# сколько бы они ни ждали (misfire_grace_time=None), а не выбросит как
# просроченные; накопившиеся запуски схлопываются в один.
MANDATORY = {"misfire_grace_time": None, "coalesce": True}


def planned_moment_passed(day: int, hour: int, ref=None) -> bool:
    """Назначенный момент этого месяца (день, час; день короче месяца —
    последний день) уже прошёл? Догон на старте работает только тогда: копия
    15-го не должна уходить 3-го после рестарта, а крон 15-го — пропускаться."""
    import calendar
    now = (ref or timeutil.now()).astimezone(config.TZ)
    last = calendar.monthrange(now.year, now.month)[1]
    planned = now.replace(day=max(1, min(int(day), last)), hour=max(0, min(int(hour), 23)),
                          minute=0, second=0, microsecond=0)
    return now >= planned


_UPDATE_JITTER = 1800          # до получаса позже к проверке обновлений (джиттер APScheduler — только вперёд): не ровно в 10:00


def update_check_trigger():
    """Триггер проверки обновлений по updates.poll_schedule (day|week|month).
    Время — poll_hour:minute, неизвестное расписание — как day; прежнее never
    планировщик читает как month (нормализует старт и раздел — домен,
    normalize_update_schedule): проверка идёт всегда ради «⬆️ Доступна vX».
    Одна фабрика на обе роли: у основного бота была своя копия без джиттера, и
    он ходил на GitHub ровно в назначенную секунду — маячок по расписанию."""
    sch = str(settings.get("updates.poll_schedule", "day")).lower()
    h = settings.get_int("updates.poll_hour", 10)
    m = settings.get_int("updates.poll_minute", 0)
    if sch == "never":
        sch = "month"
    if sch == "week":
        return CronTrigger(day_of_week=0, hour=h, minute=m, jitter=_UPDATE_JITTER, timezone=config.TZ)
    if sch == "month":
        return CronTrigger(day=1, hour=h, minute=m, jitter=_UPDATE_JITTER, timezone=config.TZ)
    return CronTrigger(hour=h, minute=m, jitter=_UPDATE_JITTER, timezone=config.TZ)


def update_check_hook(scheduler):
    """Хук settings.on_change для задачи update_check: перевесить на новый
    триггер (три ключа ведут сюда; расписания «никогда» нет). Модульная
    функция, а не замыкание, чтобы её можно было проверить фейковым
    планировщиком."""
    def _hook(key, value):
        try:
            scheduler.reschedule_job("update_check", trigger=pkg.update_check_trigger())
            log.info("расписание проверки обновлений обновлено (%s=%s)", key, value)
        except Exception as e:                            # noqa: BLE001
            log.warning("reschedule update_check (%s): %s", key, e)
    return _hook


def add_update_check(scheduler, services, bot, *, run_date, tag: str) -> None:
    """Проверка обновлений основного бота (цель набора): по расписанию (update_check_trigger,
    с джиттером) и разово на старте (сразу после апдейта увидим следующую
    ступень, не дожидаясь утра); смена расписания из чата или руками в conf —
    перевешивание без рестарта. update_to_notify сам учитывает mute и «ровно
    один раз на версию». tag — префикс записи журнала.

    Стартовая проверка в сеть не идёт, пока с прошлой проверки этой же версии не
    прошёл обычный интервал расписания (services.update_check_recent): бот без
    Telegram перезапускается каждые ~10 с, и запрос к GitHub на каждом старте
    был бы строго периодическим. Отмена задания остановкой бота — не ошибка:
    без трассировки в журнале."""
    async def check() -> None:
        await asyncio.to_thread(services.update_check_note)
        found = await asyncio.to_thread(services.update_scan)   # шапка: «⬆️ Доступна vX»
        nxt = await asyncio.to_thread(services.update_to_notify, found)
        if nxt is not None:
            await pkg.notify_update_available(bot, services, nxt)

    async def job_update_check():
        try:
            await check()
        except asyncio.CancelledError:
            log.info("%s: прервана остановкой бота", tag)
        except Exception as e:                        # noqa: BLE001
            log.warning("%s: %s", tag, e)

    async def job_update_check_startup():
        try:
            if await asyncio.to_thread(services.update_check_recent):
                log.info("%s: на старте без запроса — прошлая проверка была недавно, следующая — по расписанию", tag)
                return
            await check()
        except asyncio.CancelledError:
            log.info("%s: прервана остановкой бота", tag)
        except Exception as e:                        # noqa: BLE001
            log.warning("%s: %s", tag, e)

    scheduler.add_job(job_update_check, pkg.update_check_trigger(),
                      id="update_check", max_instances=1, coalesce=True,
                      misfire_grace_time=config.MISFIRE_GRACE_CRON_SECONDS)
    scheduler.add_job(job_update_check_startup, "date", run_date=run_date, id="update_check_startup",
                      max_instances=1, misfire_grace_time=config.MISFIRE_GRACE_CRON_SECONDS)
    hook = pkg.update_check_hook(scheduler)
    for key in ("updates.poll_schedule", "updates.poll_hour", "updates.poll_minute"):
        settings.on_change(key, hook)
