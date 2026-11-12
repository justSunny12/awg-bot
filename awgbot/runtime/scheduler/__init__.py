"""
scheduler/ — фоновые задачи (APScheduler 3.x, AsyncIOScheduler).

Задачи из ТЗ 11:
  • опрос трафика            — каждые TRAFFIC_POLL_MINUTES
  • проверка сроков          — каждые EXPIRY_CHECK_MINUTES + рассылка порогов
  • сброс месячного трафика  — 1-го числа 00:00 по поясу бота (день и час — из
                               настроек; с защитой от двойного)
  • автобэкап                — 1-го числа 12:00 по поясу бота и до получаса позже
                               (почтой или админу файлами)
  • мониторинг               — каждые MONITOR_MINUTES: детект рестарта →
                               реконсиляция блокировок, ребайнд вотчдога,
                               уведомление админа о смене статуса

Сброс и копия — обязательные задания (MANDATORY: misfire_grace_time=None,
coalesce): опоздавший запуск не выбрасывается. Догон на старте (`*_catchup`)
идёт только после назначенного момента месяца (planned_moment_passed);
собранная, но не доставленная копия повторяется через час (`backup_retry`),
пока не уйдёт. Копии — только у сервера AWG; планировщик агента шлюза —
setup_gateway_scheduler, своих копий у шлюза нет.

services синхронны → зовём через asyncio.to_thread, чтобы не морозить loop.

Части: common — общее обеих ролей (проверка обновлений, уведомление о версии,
имена Telegram-аккаунтов, назначенный момент месяца, MANDATORY); backup —
копия сервера AWG по расписанию и по событию (add_server_backup); client — планировщик основной роли
(setup_scheduler); gateway — планировщик роли gateway (setup_gateway_scheduler);
listsnap — такт снимков списков и кнопки «Скрыть» после полуночи, у всех трёх ботов;
prevdata — суточный такт уборки снимка данных прежней версии по сроку (сервер AWG и шлюз);
skiplog — пропуск запуска задания (прошлый ещё идёт) строкой раз в минуту на задание.
"""

from __future__ import annotations

from .common import (log, notify_update_available, firewall_trial_done, TG_NAME_MAX_AGE_DAYS, refresh_tg_names, MANDATORY,
                     FOLLOWER_OFF, following,
                     planned_moment_passed, _UPDATE_JITTER,
                     update_check_trigger, update_check_hook, add_update_check)
from .backup import monthly_backup, event_backup, BACKUP_JITTER, backup_trigger, add_server_backup
from .listsnap import add_listsnap_nightly, LISTSNAP_JITTER
from .prevdata import add_prev_sweep, PREV_SWEEP_JITTER
from .jobs import core_jobs
from .client import setup_scheduler
from .gateway import setup_gateway_scheduler
from .guest import setup_guest_scheduler

__all__ = ["setup_scheduler", "add_listsnap_nightly", "LISTSNAP_JITTER", "setup_gateway_scheduler", "send_notifications", "log",
           "notify_update_available", "firewall_trial_done", "TG_NAME_MAX_AGE_DAYS", "refresh_tg_names", "MANDATORY",
           "planned_moment_passed", "monthly_backup", "_UPDATE_JITTER", "BACKUP_JITTER",
           "update_check_trigger", "update_check_hook", "add_update_check", "backup_trigger",
           "add_server_backup", "event_backup", "core_jobs", "setup_guest_scheduler", "FOLLOWER_OFF", "following",
           "add_prev_sweep", "PREV_SWEEP_JITTER"]


def __getattr__(name: str):
    """Доставка ботом (`send_notifications`) — части зовут её через пакет, тесты её
    подменяют здесь же. Берётся при обращении, а не при импорте пакета: планировщику
    шлюза без бота aiogram в процессе не нужен вовсе. В пакете не запоминается: каждый
    раз — нынешняя функция модуля доставки (запомненная первой попалась бы подменённой
    и осталась бы в пакете навсегда)."""
    if name == "send_notifications":
        from awgbot.bot import notifier
        return notifier.send_notifications
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
