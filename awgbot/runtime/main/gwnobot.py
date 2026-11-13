"""gwnobot.py — часть пакета main (см. __init__): шлюз без бота (run_gateway_nobot).

Та же роль gateway, что у `run_gateway`, минус Telegram: токена бота у шлюза
нет — администратор подключил его «Без бота» или убрал бота с сервера AWG.
Настройки ведёт сервер AWG каналом конфигурации, вопросы документа ждут
`awg-bot ask` на шлюзе (сокет агента), события очереди — письмом и в
`awg-bot events --pending` (`runtime/eventmail`), уведомления, ещё не ставшие
событиями, — письмом и в журнал (`runtime/gwmail`). Отметку жизни для сторожа
обновления ставит подписанное слово сервера в канале.

Вся цепочка импортов этого входа без aiogram и без пакета бота: шлюзу без бота
они не нужны, и процесс без них собирается целиком.
"""
from __future__ import annotations

import asyncio
import contextlib
import os

from awgbot.common import config
from awgbot.runtime import main as pkg          # подменяемое тестами — через пакет

from .common import log, shutdown_steps


async def run_gateway_nobot() -> None:
    """Сборка и запуск шлюза без бота — в порядке `run_gateway`, без шагов Telegram."""
    from awgbot.domain.gateway import GatewayServices
    from awgbot.runtime.scheduler import setup_gateway_scheduler
    from awgbot.runtime import gwmail, linkclient, preflight

    # первый запуск после установки: базы ещё нет, либо установщик оставил метку
    marker = os.path.join(os.path.dirname(config.DB_PATH), pkg.FRESH_INSTALL_MARKER)
    fresh = not os.path.exists(config.DB_PATH) or os.path.exists(marker)
    db = pkg.Database(config.DB_PATH)
    db.migrate_schema()                     # шаги схемы — только здесь, до первого чтения данных
    db.init_schema()
    services = GatewayServices(db)
    # администратор шлюза — участник с ролью в идентичности агента (сопряжение, раздел документа)
    from awgbot.domain import adminid
    adminid.start_gateway(services)
    services.first_start_note(fresh)        # «установлен» серверу — только в первый час
    services.adopt_installed_digest()       # digest выпуска от установщика, `awg-bot update` или самообновления — в базу
    with contextlib.suppress(OSError):
        os.remove(marker)

    # конец сопряжения (шлюз подключён командой без бота): отметка первого старта —
    # отсюда; join_done серверу уйдёт первой сессией канала
    try:
        services.join_finish_start("")
    except Exception as e:                               # noqa: BLE001
        log.warning("gateway: конец сопряжения не отмечен: %s", e)

    conf_watcher = pkg.ConfWatcher(config.CONF_DIR)
    conf_watcher.start()

    # очередь событий: своего интерфейса у шлюза без бота нет — письмо основным каналом, ждущее
    # читает `awg-bot events --pending`; уведомления, ещё не ставшие событиями, — прежним приёмником
    from awgbot.runtime import eventmail
    eventmail.wire_nobot(services, lambda: config.TZ, asyncio.get_running_loop())
    mail = gwmail.Mailbox(services)
    # замечания при запуске — событием очереди: письма по ним нет, как и прежде; ждут
    # `awg-bot events --pending`
    from awgbot.proto import events as ev
    try:
        warns = await asyncio.to_thread(preflight.collect_warnings_gateway, services)
        if warns:
            await asyncio.to_thread(services.agent.events.emit, ev.evt_health_startup_remarks, "",
                                    {"remarks": preflight.remark_lines(warns)})
    except Exception as e:                               # noqa: BLE001
        log.warning("gateway preflight warnings: %s", e)
    # итог самообновления — приёмнику: чата с окнами обновления у шлюза без бота нет
    try:
        note = await asyncio.to_thread(services.confirm_applied_update)
        if note is not None:
            await mail.deliver([note])
    except Exception as e:                               # noqa: BLE001
        log.warning("gateway confirm_applied_update: %s", e)
    # очередь общего пула потоков в первые минуты — строкой в журнал
    from awgbot.runtime import poolprobe
    asyncio.create_task(poolprobe.run("gateway: "))

    # планировщик — после итога обновления, как у входа с ботом
    scheduler = setup_gateway_scheduler(services, None, send=mail.deliver, resend=mail.resend)

    # висящие вопросы — событиями очереди (ждут `awg-bot events --pending` и счётчика снимка), о каждом,
    # о котором в очереди ещё нет ждущего события: ответ на них — `awg-bot ask`
    try:
        await asyncio.to_thread(services.cfg_announce_questions, True)
    except Exception as e:                               # noqa: BLE001
        log.warning("gateway: висящие вопросы не выпущены событиями: %s", e)

    # канал до сервера AWG: уведомления — приёмнику; правки сообщений нет вовсе (крючок не
    # ставится: клиент канала без него говорит отдельным уведомлением и не строит текстов
    # бота для сообщения, которого у шлюза без бота быть не может); вопрос документа — событием
    # очереди и строкой журнала (клиент канала), ответ на него — `awg-bot ask`
    try:
        linkclient.set_notify(mail.say)
        linkclient.ensure(services)
    except Exception as e:                               # noqa: BLE001
        log.warning("канал линка: клиент не поднят: %s", e)
    # сокет агента — командам терминала шлюза; ответ с терминала уходит серверу через
    # клиента канала этого цикла. Не поднялся — строка в журнале, шлюз работает
    from awgbot.runtime import agentsock, gwrelay
    gwrelay.bind(asyncio.get_running_loop())
    await agentsock.ensure(services)

    log.info("Шлюз запущен без бота (роль gateway)")
    try:
        await asyncio.Event().wait()
    finally:
        log.info("Останавливаюсь…")
        scheduler.shutdown(wait=False)
        conf_watcher.stop()
        from awgbot.runtime import guestlink, quorum
        # в порядке, обратном подъёму — как у входа с ботом
        await shutdown_steps([
            ("сокет агента", agentsock.shutdown),
            ("зонды кворума", quorum.shutdown),
            ("гостевой канал", guestlink.shutdown),
            ("канал конфигурации", linkclient.shutdown),
        ])
        gwrelay.unbind()
        adminid.stop()                          # номер администратора — снова из окружения
        with contextlib.suppress(Exception):
            db.close()
