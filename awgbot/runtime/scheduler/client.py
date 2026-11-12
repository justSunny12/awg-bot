"""client.py — часть пакета scheduler (см. __init__): планировщик основной роли (setup_scheduler)."""

from __future__ import annotations

import asyncio

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from awgbot.common import config
from awgbot.common import settings
from awgbot.util import timeutil
from awgbot.domain.services import Notification
from awgbot.runtime import scheduler as pkg          # подменяемое тестами — через пакет

from .common import MANDATORY, JobScheduler, log
from awgbot.proto import events as ev

FW_TRIAL_TICK_S = 10                    # такт пробы фильтра входа: 10–15 с с джиттером
FW_TRIAL_JITTER_S = 5
FW_TRIAL_ALARM = "fw_trial_alarm"       # разовое задание такта пробы на её срок
ADMIN_ENV_TICK_S = 30                   # такт сведения файла окружения с идентичностью (местный, без сети)


def setup_scheduler(services, bot, db, watcher=None) -> AsyncIOScheduler:
    """Собирает и возвращает планировщик (не запущенный — start() в main)."""
    scheduler = JobScheduler(timezone=config.TZ)        # задания — под quiet_cancel (common)

    # задания данных пользователей — общие с гостевым режимом (jobs.py): опрос
    # трафика, сроки и паузы, месячный сброс с догоном, очистка истории,
    # опрос почты, имена Telegram-аккаунтов
    _core = pkg.core_jobs(services, bot, db)
    job_poll, job_expiry, job_monthly = _core["poll"], _core["expiry"], _core["monthly"]
    job_monthly_catchup, job_purge_history = _core["monthly_catchup"], _core["purge_history"]
    job_email_resume, job_tg_names = _core["email_resume"], _core["tg_names"]

    # ── мониторинг: рестарт + статус + локальные метрики железа ──────────────
    async def job_monitor():
        try:
            restarted = await asyncio.to_thread(services.detect_and_handle_restart)
            if restarted:
                log.info("Обнаружена перезагрузка хоста — блокировки переналожены")
            else:
                # сверка DROP ↔ БД в обе стороны по одному iptables -S: разовый
                # отказ iptables при (раз)блокировке иначе держался до рестарта
                try:
                    await asyncio.to_thread(services.reconcile_blocks, True)
                except Exception as e:                   # noqa: BLE001
                    log.warning("reconcile_blocks: %s", e)
            # пер-пирный SSH-к-хосту: реассерт каждый тик — дёшево и гарантирует
            # сходимость (удаление админ-устройства, переиспользование его IP,
            # перезагрузка хоста уберут/вернут правила в пределах одного цикла).
            try:
                await asyncio.to_thread(services.reconcile_ssh_access)
            except Exception as e:                       # noqa: BLE001
                log.warning("reconcile_ssh_access: %s", e)
            # порт sshd против conf: правка sshd_config руками при включённом
            # фильтре запирала сервер молча — теперь предупреждение (владелец
            # здесь бот); при чужом владельце — следование, как у агента
            try:
                drift_notes = await asyncio.to_thread(services.ssh_port_drift_notes)
                if drift_notes:
                    await pkg.send_notifications(bot, drift_notes)
            except Exception as e:                       # noqa: BLE001
                log.warning("ssh_port_drift_notes: %s", e)
            # список адресов из одних имён, DNS молчит, прежних адресов нет —
            # фильтр открыл SSH снаружи всем: сказать админу, не молчать
            try:
                open_notes = await asyncio.to_thread(services.firewall_open_notes)
                if open_notes:
                    await pkg.send_notifications(bot, open_notes)
            except Exception as e:                       # noqa: BLE001
                log.warning("firewall_open_notes: %s", e)
            # ребайнд вотчдога — только после перезагрузки или если наблюдатель умер.
            if watcher is not None and (restarted or not watcher.alive()):
                await asyncio.to_thread(watcher.ensure_watching)
            # условная маршрутизация: реассерт наборов/правил + рубильник
            # деградации. Реассерт каждый тик по той же причине, что и у SSH —
            # правила эфемерны, а сходимость должна наступать в пределах цикла
            # (перезагрузка, ручная правка, переиспользование адреса).
            try:
                # списки обновляются здесь же: метод сам решает, пора ли (по
                # расписанию из conf) и не пуст ли кэш — при пустом обновляет
                # немедленно, потому что без списков режим не действует вовсе
                await asyncio.to_thread(services.routing_update_lists)
                # фиды локальной сети для шлюзов — тем же периодом; доставит их
                # канал в ближайший такт живости
                await asyncio.to_thread(services.gwlink_lan_feeds_update)
                await asyncio.to_thread(services.reconcile_routing)
                # источник замолчал — сказать. Кэш переживает недоступность
                # намеренно, и потому источник может умереть навсегда, а списки
                # застыть, без единого признака.
                rt_src_notes = await asyncio.to_thread(services.routing_source_alerts)
                # ...и отдельно — что реконсиляция вообще не применяется. Главный
                # случай тут не «правила не встали», а не поднявшийся dnsmasq:
                # у пользователей при этом нет DNS, а бот считает фичу живой.
                rt_src_notes += await asyncio.to_thread(services.routing_infra_alerts)
                # ...и готовность переезда: один доклад на смену состояния, как
                # и всё остальное в этом блоке.
                if not await asyncio.to_thread(pkg.following, services):   # отметка доклада — решение окна
                    rt_src_notes += await asyncio.to_thread(services.migration_ready_alerts)
                # устройства админа сменились после сборки бандла шлюза → напомнить
                rt_src_notes += await asyncio.to_thread(services.gw_bundle_drift_notes)
                if rt_src_notes:
                    await pkg.send_notifications(bot, rt_src_notes)
                # полная сверка доставки по каналу — на тике монитора, фоном
                from awgbot.runtime import linkserver
                await linkserver.monitor_tick(services)
            except Exception as e:                       # noqa: BLE001
                log.warning("reconcile_routing: %s", e)
            # свой резолвер пользователей: у людей с приватным DNS в конфиге это
            # единственный DNS — упал, значит интернета нет ни у кого
            try:
                dns_notes = await asyncio.to_thread(services.resolver_health_tick)
                if dns_notes:
                    await pkg.send_notifications(bot, dns_notes)
            except Exception as e:                       # noqa: BLE001
                log.warning("resolver_health_tick: %s", e)
            # резолвер админа («SMB в туннеле»): проба и файл записей
            try:
                adm_notes = await asyncio.to_thread(services.admin_dns_health_tick)
                if adm_notes:
                    await pkg.send_notifications(bot, adm_notes)
            except Exception as e:                       # noqa: BLE001
                log.warning("admin_dns_health_tick: %s", e)
            # статус сервиса awg → уведомления админу (единый notifier-путь).
            # Вся работа с БД этого блока — в одном потоке и одной транзакции:
            # раньше часть шла синхронно в event loop и могла встать на
            # busy_timeout, пока рабочий поток держал запись.
            ok = await asyncio.to_thread(services.server_ok)

            def _monitor_state() -> list:
                from awgbot.bot import texts
                from awgbot.infra import hostmetrics
                notes = []
                health = services.agent.health
                with db.transaction():
                    # (1) скачок статуса 🔴/🟢 — обычное уведомление (тихое ночью); отметки монитора и
                    #     показа в шапке ведёт модуль здоровья;
                    # (2) устойчивый простой сервиса ≥ N минут → ГРОМКИЙ алерт (один раз)
                    for note in health.observe(ok):
                        if note.what == "service_stayed_down":
                            notes.append(services.service_stayed_down_alert(note))
                            continue
                        up = note.what == "service_up"
                        kind = ev.evt_interface_service_up if up else ev.evt_interface_service_down
                        notes.append(Notification(
                            config.ADMIN_ID, texts.HB_SERVER_UP if up else texts.HB_SERVER_DOWN, kind=kind))
                    # (3) метрики железа: co-located — читаем локально (/proc, statvfs),
                    #     снимок в state (инфобокс) + гистерезис ресурс-алертов
                    snap = health.measure()
                    notes += services.check_resource_alerts(snap, warmup=hostmetrics.cpu_warmup())
                return notes

            alert_notes = await asyncio.to_thread(_monitor_state)
            # (4) живость шлюза условной маршрутизации живёт в СВОЁМ задании,
            #     job_routing_liveness, с тактом в десятки секунд. Разделение
            #     осталось от обратной модели, где отказ шлюза означал «нет
            #     интернета» и трёх минут не хватало. Сейчас он означает «не тот
            #     адрес», но замер дёшев, а быстрый возврат из деградации полезен
            #     сам по себе — см. routing_liveness_tick.
            await pkg.send_notifications(bot, alert_notes)
        except Exception as e:                       # noqa: BLE001
            log.warning("monitor: %s", e)

    # Интервальные задачи стартуют СРАЗУ (next_run_time=now), а не через первый
    # интервал: иначе бот в крэш-лупе с рестартом чаще часа никогда не проверил
    # бы сроки. Monthly/backup дополнительно прогоняются один раз на старте
    # (catch-up после даунтайма через границу месяца).
    # misfire_grace_time даёт запас: короткая задержка старта (подключение
    # вотчдога и т.п.) не должна съедать первый запуск задачи.
    # timezone=config.TZ и в интервальных триггерах — всё живёт в поясе бота
    # (пояс хоста или ключ timezone в app.yaml), одном с текстами и тихими часами.
    now = timeutil.now()

    # ── Класс 2: расписания/интервалы читаем из settings ФАБРИКАМИ. Одна фабрика
    #    строит триггер и при первичной регистрации, и в on-change хуке ниже
    #    (reschedule_job) — единый источник, смена в conf/*.yaml применяется на
    #    лету без рестарта. Ключи → job_id для перевешивания в _CLASS2.
    _TZ = config.TZ

    def _trig_poll():
        return IntervalTrigger(minutes=settings.get_int("app.scheduler.traffic_poll_minutes", 5), timezone=_TZ)

    def _trig_expiry():
        return IntervalTrigger(minutes=settings.get_int("app.scheduler.expiry_check_minutes", 60), timezone=_TZ)

    def _trig_monitor():
        # внутри тика — обновление списков из сети по расписанию; джиттер, чтобы
        # и оно не ложилось на ровные минуты
        mins = settings.get_int("app.scheduler.monitor_minutes", 3)
        return IntervalTrigger(minutes=mins, jitter=max(1, int(mins * 60 * 0.2)), timezone=_TZ)

    def _trig_liveness():
        # СЕКУНДЫ, а не минуты: у пользователя с включённым режимом шлюз —
        # основной путь, его отказ это «нет интернета». Такт задаёт верхнюю
        # границу такого провала, поэтому он мелкий. Джиттер — чтобы зонд не
        # был строго периодическим маячком.
        secs = settings.get_int("app.routing.probe_seconds", 30)
        return IntervalTrigger(seconds=secs, jitter=max(1, int(secs * 0.3)), timezone=_TZ)

    def _trig_migration_watch():
        # СЕКУНДЫ: такт задаёт верхнюю границу задержки поздравления, а оно
        # ценно ровно тем, что приходит в момент, когда человек смотрит на
        # только что заработавшее подключение.
        secs = settings.get_int("app.scheduler.migration_watch_seconds", 20)
        return IntervalTrigger(seconds=secs, jitter=max(1, int(secs * 0.3)), timezone=_TZ)

    def _trig_monthly():
        return CronTrigger(day=settings.get_int("app.scheduler.monthly_reset_day", 1),
                           hour=settings.get_int("app.scheduler.monthly_reset_hour", 0),
                           minute=0, timezone=_TZ)

    def _trig_purge():
        return CronTrigger(hour=settings.get_int("app.history.purge_hour", 3), minute=0, timezone=_TZ)

    # ключ настройки → (job_id, фабрика триггера) для горячего reschedule
    _CLASS2 = {
        "app.scheduler.traffic_poll_minutes": ("poll", _trig_poll),
        "app.scheduler.expiry_check_minutes": ("expiry", _trig_expiry),
        "app.scheduler.monitor_minutes": ("monitor", _trig_monitor),
        "app.routing.probe_seconds": ("routing_liveness", _trig_liveness),
        "app.scheduler.migration_watch_seconds": ("migration_watch", _trig_migration_watch),
        "app.scheduler.monthly_reset_day": ("monthly", _trig_monthly),
        "app.scheduler.monthly_reset_hour": ("monthly", _trig_monthly),
        "app.history.purge_hour": ("purge_history", _trig_purge),
    }

    scheduler.add_job(job_poll, _trig_poll(),
                      id="poll", max_instances=1, coalesce=True,
                      next_run_time=now, misfire_grace_time=config.MISFIRE_GRACE_INTERVAL_SECONDS)
    scheduler.add_job(job_expiry, _trig_expiry(),
                      id="expiry", max_instances=1, coalesce=True,
                      next_run_time=now, misfire_grace_time=config.MISFIRE_GRACE_EXPIRY_SECONDS)
    # Месячный сброс и копия — обязательные (MANDATORY): без допуска по
    # опозданию, висят в очереди, пока не выполнятся; догон на старте — только
    # после назначенного момента месяца. Задания копии — в части backup.
    scheduler.add_job(job_monthly, _trig_monthly(), id="monthly", max_instances=1, **MANDATORY)
    # догон — на старте и раз в час: сброс, отложенный следованием (возврат без слияния),
    # встаёт здесь вскоре после возврата, а не со следующим перезапуском
    scheduler.add_job(job_monthly_catchup, IntervalTrigger(hours=1, jitter=600, timezone=config.TZ), next_run_time=now,
                      id="monthly_catchup", **MANDATORY)
    pkg.add_server_backup(scheduler, services, bot, run_date=now)
    async def job_routing_liveness():
        """Проверка проходимости шлюза и деградация. Своё задание, потому что
        такт другой: остальной мониторинг тикает раз в минуты, а тут минуты —
        это минуты без интернета у всех, кто включил режим."""
        try:
            notes = await asyncio.to_thread(services.routing_liveness_tick)
            await pkg.send_notifications(bot, notes)
        except Exception as e:                        # noqa: BLE001
            log.warning("routing_liveness: %s", e)
        if hasattr(services, "reserve_rfpeer_tick"):
            try:
                # РФ-доступ через второй сервер — тем же ритмом, после вердиктов слотов: согласие,
                # эпизод второй стороны, слот «шлюзы второго» (reserve/rfpeer)
                await pkg.send_notifications(bot, await asyncio.to_thread(services.reserve_rfpeer_tick))
            except Exception as e:                    # noqa: BLE001
                log.warning("rfpeer: %s", e)
        try:
            # Слушатель канала линка — здесь же: слот могли завести или снять,
            # а привязка к адресу /30 существует, только пока поднят линк.
            # Такт: слушатели, мёртвые сессии, роль; полная доставка — реже и фоном.
            from awgbot.runtime import linkserver
            await linkserver.liveness_tick(services)
        except Exception as e:                        # noqa: BLE001
            log.warning("канал линка: слушатель не перевешен: %s", e)
        try:
            # имя бота шлюза, если на старте Telegram не ответил: один getMe
            # на слот без ответа, при ответе — больше никогда
            from awgbot.runtime import gwbotme
            await gwbotme.ensure_all(services)
        except Exception as e:                        # noqa: BLE001
            log.warning("боты шлюзов: getMe: %s", e)

    async def job_migration_watch():
        """Частый тик окна переезда: поздравить того, кто ТОЛЬКО ЧТО подключился.

        Отдельным заданием по той же причине, что и живость шлюза: другой такт.
        Опрос трафика ходит раз в пять минут, и «всё получилось» приходило бы
        человеку, который уже пять минут как в интернете. Уведомить о событии
        сильно позже события — почти то же, что не уведомить.

        Вне окна переезда задание выходит на первой строке (читает одно
        состояние), а внутри — не делает ни одного exec, когда ждать больше
        некого. Поэтому висит всегда, без флага и без перерегистрации.
        """
        if await asyncio.to_thread(pkg.following, services):
            return                                   # следование: окно переезда стоит до возврата
        try:
            await pkg.send_notifications(bot, await asyncio.to_thread(services.migration_watch))
        except Exception as e:                       # noqa: BLE001
            log.warning("migration_watch: %s", e)

    scheduler.add_job(job_monitor, _trig_monitor(),
                      id="monitor", max_instances=1, coalesce=True,
                      next_run_time=now, misfire_grace_time=config.MISFIRE_GRACE_INTERVAL_SECONDS)
    # живость шлюза — отдельным частым тиком, см. job_routing_liveness
    if config.ROUTING_ENABLED:
        scheduler.add_job(job_routing_liveness, _trig_liveness(),
                          id="routing_liveness", max_instances=1, coalesce=True,
                          next_run_time=now,
                          misfire_grace_time=config.MISFIRE_GRACE_INTERVAL_SECONDS)
    fw_trial_lock = asyncio.Lock()

    async def job_fw_trial():
        """Проба фильтра входа кончилась без человека (срок вышел или её сняла другая
        постановка таблицы, перезапуск службы хоста) — итог приходит новым сообщением,
        сообщение о её начале с кнопками убирается. Такт частый: «✅ Подтвердить» под
        оборванной пробой ничего не подтверждает, и висеть ей до срока (минуты) нельзя.
        Без идущей пробы такт читает только запись в базе — у службы хоста не спрашивает.
        Видит идущую пробу — ставит будильник на её срок (и ещё чуть-чуть): итог по
        сроку приходит к сроку, а не до 15 с позже; пробы нет — будильник снят."""
        async with fw_trial_lock:                    # будильник и частый такт — не разом: итог ушёл бы дважды
            try:
                done = await asyncio.to_thread(services.firewall_trial_tick)
                if done is not None:
                    await pkg.firewall_trial_done(bot, done)
            except Exception as e:                   # noqa: BLE001
                log.warning("firewall_trial_tick: %s", e)
            try:
                _fw_alarm(await asyncio.to_thread(services.firewall_trial_due))
            except Exception as e:                   # noqa: BLE001
                log.warning("firewall_trial_due: %s", e)

    def _fw_alarm(due) -> None:
        """Будильник такта пробы — разовое задание на `due`. Срок уже прошёл (служба
        хоста молчит, и проба не закрылась) — не будильник, а частый такт: иначе
        задание в прошлом звало бы себя без паузы."""
        if due is None or due <= timeutil.now():
            if scheduler.get_job(FW_TRIAL_ALARM) is not None:
                scheduler.remove_job(FW_TRIAL_ALARM)
            return
        scheduler.add_job(job_fw_trial, "date", run_date=due, id=FW_TRIAL_ALARM, replace_existing=True,
                          max_instances=1, misfire_grace_time=config.MISFIRE_GRACE_INTERVAL_SECONDS)

    async def job_admin_env():
        """Основная привязка администратора сменилась на ходу — свести с ней файл окружения (его читают
        команды терминала и установщик). Без расхождения такт ничего не читает с диска и не пишет."""
        from awgbot.domain import adminid
        try:
            if await asyncio.to_thread(adminid.due, services):
                await asyncio.to_thread(adminid.mirror, services)
        except Exception as e:                       # noqa: BLE001
            log.warning("admin_env: %s", e)

    scheduler.add_job(job_admin_env, IntervalTrigger(seconds=ADMIN_ENV_TICK_S, timezone=_TZ),
                      id="admin_env", max_instances=1, coalesce=True,
                      misfire_grace_time=config.MISFIRE_GRACE_INTERVAL_SECONDS)
    scheduler.add_job(job_fw_trial, IntervalTrigger(seconds=FW_TRIAL_TICK_S, jitter=FW_TRIAL_JITTER_S, timezone=_TZ),
                      id="fw_trial", max_instances=1, coalesce=True,
                      misfire_grace_time=config.MISFIRE_GRACE_INTERVAL_SECONDS)
    # набор обновлений — своим тиком, без условия маршрутизации: ход сервера
    # без шлюзов тоже ждёт факта (сторож снят) по такту; без дел — выход сразу
    async def job_fleet():
        try:
            from awgbot.runtime.linkserver import upd as fleet_upd
            await fleet_upd.fleet_job(services)
        except Exception as e:                        # noqa: BLE001
            log.warning("набор: %s", e)

    def _trig_fleet():
        return IntervalTrigger(seconds=30, jitter=10, timezone=_TZ)

    scheduler.add_job(job_fleet, _trig_fleet(), id="fleet", max_instances=1, coalesce=True,
                      misfire_grace_time=config.MISFIRE_GRACE_INTERVAL_SECONDS)

    # сопряжения шлюзов — своим тиком, тоже без условия маршрутизации: срок
    # команды подключения роняет интерфейс под токен сразу
    async def job_gwjoin():
        try:
            from awgbot.runtime import linkserver
            await linkserver.join_job(services)
        except Exception as e:                        # noqa: BLE001
            log.warning("сопряжение: %s", e)

    scheduler.add_job(job_gwjoin, IntervalTrigger(seconds=30, jitter=10, timezone=_TZ), id="gwjoin",
                      max_instances=1, coalesce=True, misfire_grace_time=config.MISFIRE_GRACE_INTERVAL_SECONDS)
    # окно переезда — частым тиком, см. job_migration_watch
    scheduler.add_job(job_migration_watch, _trig_migration_watch(),
                      id="migration_watch", max_instances=1, coalesce=True,
                      next_run_time=now,
                      misfire_grace_time=config.MISFIRE_GRACE_INTERVAL_SECONDS)
    # ежедневная очистка истории (батчами), в тихий ночной час
    scheduler.add_job(job_purge_history, _trig_purge(),
                      id="purge_history", max_instances=1,
                      misfire_grace_time=config.MISFIRE_GRACE_CRON_SECONDS)

    # Опрос почты для email-выхода — задача висит ВСЕГДА, включена ли функция,
    # решает сама на каждом тике (ящик настраивается из чата, горячо). Интервал
    # из conf, минимум 60 сек, с джиттером: строго периодический IMAP-логин —
    # маячок; max_instances=1 — один опрос за раз.
    def _trig_email():
        secs = max(60, settings.get_int("email.poll_interval_sec", 60))
        return IntervalTrigger(seconds=secs, jitter=max(5, int(secs * 0.3)), timezone=config.TZ)

    scheduler.add_job(job_email_resume, _trig_email(),
                      id="email_resume", max_instances=1, coalesce=True,
                      misfire_grace_time=config.MISFIRE_GRACE_INTERVAL_SECONDS)

    def _email_hook(_key=None, _val=None):
        try:
            scheduler.reschedule_job("email_resume", trigger=_trig_email())
        except Exception as e:                            # noqa: BLE001
            log.warning("email_resume reschedule: %s", e)
    settings.on_change("email.poll_interval_sec", _email_hook)

    pkg.add_update_check(scheduler, services, bot, run_date=now, tag="update_check")
    pkg.add_listsnap_nightly(scheduler, services, bot)       # снимки списков и «Скрыть»: такт после полуночи
    pkg.add_prev_sweep(scheduler, bot)                       # снимок данных прежней версии: уборка по сроку раз в сутки

    # имена Telegram-аккаунтов: разово на старте (после обновления они пусты у
    # всех) и раз в сутки для тех, кто давно не писал; в сеть — с джиттером
    scheduler.add_job(job_tg_names, CronTrigger(hour=4, minute=30, jitter=1800, timezone=_TZ),
                      id="tg_names", max_instances=1, coalesce=True,
                      misfire_grace_time=config.MISFIRE_GRACE_CRON_SECONDS)
    scheduler.add_job(job_tg_names, "date", run_date=now, id="tg_names_startup",
                      max_instances=1, misfire_grace_time=config.MISFIRE_GRACE_INTERVAL_SECONDS)

    # ── Класс 2: горячее перевешивание расписаний по изменению настройки ──────
    # settings.reload()/set_value() зовёт эти хуки ТОЛЬКО по изменившимся ключам
    # (diff), поэтому неизменённые job'ы не трогаем. reschedule_job безопасно
    # звать из потока вотчдога — APScheduler разбудит планировщик сам.
    def _make_reschedule(job_id, factory):
        def hook(key, value):
            try:
                scheduler.reschedule_job(job_id, trigger=factory())
                log.info("расписание '%s' обновлено на лету (%s=%s)", job_id, key, value)
            except Exception as e:                            # noqa: BLE001
                log.warning("reschedule '%s' (%s): %s", job_id, key, e)
        return hook

    for _key, (_job_id, _factory) in _CLASS2.items():
        if _job_id == "routing_liveness" and not config.ROUTING_ENABLED:
            continue                        # job не зарегистрирован — перевешивать нечего
        settings.on_change(_key, _make_reschedule(_job_id, _factory))

    def _hook_firewall(key, value):
        # правка firewall.* или network.ssh_port в conf (руками или через
        # awg-bot firewall …) — таблица пересобирается сразу, без рестарта;
        # правку из самого сервиса он уже применил — второй nft -f не нужен
        if not services.firewall_settings_changed_externally():
            return
        try:
            services.reconcile_ssh_access()
        except Exception as e:                            # noqa: BLE001
            log.warning("firewall on_change(%s): %s", key, e)
    settings.on_change("app.firewall", _hook_firewall)
    settings.on_change("app.network.ssh_port", _hook_firewall)

    # резерв серверов: живость линка пары, срок приглашения, подъём канала
    from .reserve import setup_reserve_jobs
    setup_reserve_jobs(scheduler, services, bot)

    from awgbot.runtime.scheduler.eventsmail import add_events_escalate
    add_events_escalate(scheduler, services)                # письмо по срочному событию без подтверждения
    return scheduler
