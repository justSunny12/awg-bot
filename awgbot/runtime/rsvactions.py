"""
rsvactions.py — исполнитель действий автоматов резерва (домен возвращает
кортежи, слой runtime делает): `("send", вид, тело)` — по каналу пары,
`("send_released", {gen, blob})` — реплика частями (с журналом — `{gen, blob: "",
epoch, last}`: передача права записи по номеру), `("guest", команда,
тело)` — гостю по локальному каналу, `("gw", слот, вид,
тело)` — шлюзу основы по гостевому каналу, `("notify", [...])`,
`("fw",)` — перерисовать файервол хоста, `("relay_flush",)` — сбросить
записи conntrack по портам клонов (скрипт зоны `--relay-flush`; стоит после
`("fw",)` с DNAT хвоста, иначе поток между ними завёл бы запись без NAT),
`("live",)` — перерисовать живое
сообщение хода переезда, `("release",)` — остановить поллинг, подтвердить
пачку, опрос вне очереди, финальная реплика, `("restart",)` — перезапуск
бота после слияния, `("take_tg",)` — `deleteWebhook`, поллинг, `taken`,
`("pult_probe",)` — getWebhookInfo пробы пульта (вебхук не снимается) и ответ
домену, `("pult_take",)` — `deleteWebhook` без сброса очереди, поллинг, отметка
пульта (domain reserve/pult).

Передать, забрать и проверить канал Telegram — операции модуля канала
(agent/channels/telegram): они синхронные и ждут исполнителя у бота (runtime/tgexec),
поэтому идут в нити, а не с цикла, — и в своей (`_in_chan_pool`), а не в общем пуле
`asyncio.to_thread`: корутине исполнителя общий пул нужен самой (распознаватель имён
сессии Bot API), и нить, ждущая исполнителя, не должна занимать в нём место. Эпоху и
порог «сказать человеку» каждой попытки называет домен (`reserve_tg_take_plan`),
уведомление строит он же.

Контекст (бот, сервисы, управление поллингом, исполнитель канала) ставит main на старте.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import contextvars
import functools
import logging
import threading

log = logging.getLogger(__name__)

_ctx: dict = {}

# Нити операций канала Telegram — свои, не общий пул цикла. Исполнитель канала (мост к боту) ждёт
# корутину на цикле, а сессия Bot API разрешает имя api.telegram.org в общем пуле нитей цикла
# (`getaddrinfo` распознавателя aiohttp). Нить общего пула, ждущая мост, занимала бы в нём место,
# нужное этой корутине: при пуле в одну нить (одно ядро) или занятом пуле взятие канала ждало бы
# срок моста впустую. Одновременно операций канала немного (такт переезда, проба пульта, рычаг
# меню) — двух нитей хватает; третья ждёт очереди.
CHAN_THREADS = 2
_pool: concurrent.futures.ThreadPoolExecutor | None = None
_pool_lock = threading.Lock()


def _chan_pool() -> concurrent.futures.ThreadPoolExecutor:
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = concurrent.futures.ThreadPoolExecutor(max_workers=CHAN_THREADS, thread_name_prefix="tgchan")
        return _pool


async def _in_chan_pool(fn, *args):
    """`fn(*args)` в нити операций канала — то же, что `asyncio.to_thread` (с контекстом вызывающего),
    но мимо общего пула цикла."""
    ctx = contextvars.copy_context()
    return await asyncio.get_running_loop().run_in_executor(_chan_pool(), functools.partial(ctx.run, fn, *args))

# Виды действий, которые понимает исполнитель (_one). Действия — строковые
# кортежи из домена: опечатка в виде прежде тихо уходила в log.info, сторож
# tests/unit/test_rsvactions_kinds.py сверяет литералы домена с этим набором.
ACTION_KINDS = frozenset({
    "send", "send_released", "guest", "guestctl", "gw", "gwlink", "notify", "fw", "relay_flush",
    "live", "release", "restart", "take_tg", "wake_poll", "take_home", "pult_probe", "pult_take",
})


def setup(bot, services, pollctl=None, tg=None) -> None:
    """`tg` — исполнитель канала Telegram; не назван — мост над ботом и `pollctl`."""
    _ctx.update(bot=bot, services=services, pollctl=pollctl, chan=None)
    try:
        _ctx["loop"] = asyncio.get_running_loop()
    except RuntimeError:
        _ctx["loop"] = None
    if tg is None and bot is not None:
        from awgbot.runtime import tgexec
        tg = tgexec.Bridge(bot, pollctl, _ctx["loop"])
    _ctx["tg"] = tg


def _chan():
    """Модуль канала над исполнителем контекста — один на процесс: в нём счёт попыток."""
    chan, tg, svc = _ctx.get("chan"), _ctx.get("tg"), _ctx.get("services")
    if chan is None and tg is not None and svc is not None:
        from awgbot.runtime import tgexec
        chan = _ctx["chan"] = tgexec.channel(tg, svc)
    return chan


def _wake() -> None:
    """Поллинг — перепроверить право (getWebhookInfo), не дожидаясь своего срока."""
    tg = _ctx.get("tg")
    if tg is not None:
        tg.wake()


def _take_now(chan, svc, kind: str):
    """В нити: план попытки у домена, затем операция модуля — одна нить на весь путь."""
    plan = svc.reserve_tg_take_plan(kind)
    epoch = int(plan.get("epoch") or 0)
    taken = chan.take(epoch, bool(plan.get("forced")), step=str(plan.get("step") or kind),
                      tell_at=int(plan.get("tell_at") or 0))
    return taken, epoch


async def take(kind: str):
    """Забрать канал Telegram (`take_tg`, `take_home`, `pult_take`): (исход модуля, эпоха
    попытки); исполнителя или сервисов нет — `None`."""
    chan, svc = _chan(), _ctx.get("services")
    if chan is None or svc is None:
        return None
    return await _in_chan_pool(_take_now, chan, svc, kind)


async def check(why: str):
    """Чей канал по словам Telegram (вебхук не снимается); Telegram не ответил или
    исполнителя нет — `None`. `why` — чей вопрос, для журнала."""
    from awgbot.runtime import tgexec
    tg, svc = _ctx.get("tg"), _ctx.get("services")
    if tg is None or svc is None:
        return None
    if isinstance(tg, tgexec.Bridge):
        tg = tg.named(why)
    verdict = await _in_chan_pool(tgexec.channel(tg, svc).check)
    return None if verdict.owner == "unknown" else verdict


async def check_by(bot, why: str):
    """То же ботом обработчика (рычаг из меню): свой мост над ним, без поллинга."""
    from awgbot.runtime import tgexec
    if bot is None:
        return None
    bridge = tgexec.Bridge(bot, None, asyncio.get_running_loop(), why)
    verdict = await _in_chan_pool(tgexec.channel(bridge, _ctx.get("services")).check)
    return None if verdict.owner == "unknown" else verdict


def run_threadsafe(actions) -> None:
    """Действия из синхронного кода (шаг обновления): на цикл событий бота, без ожидания."""
    loop = _ctx.get("loop")
    if loop is None or loop.is_closed():
        return
    asyncio.run_coroutine_threadsafe(run(actions), loop)


def services():
    return _ctx.get("services")


def loop():
    """Цикл событий процесса бота, на котором живут действия; сборка его не поставила — `None`."""
    return _ctx.get("loop")


async def run(actions) -> None:
    for act in actions or []:
        if not act or act[0] not in ACTION_KINDS:
            log.warning("резерв: неизвестное действие %r — пропущено", act[0] if act else act)
            continue
        try:
            await _one(act)
        except Exception as e:                               # noqa: BLE001
            log.warning("резерв: действие %s не выполнено: %s", act[0] if act else act, e)


async def _one(act: tuple) -> None:
    from awgbot.runtime import pairlink
    kind = act[0]
    bot, svc = _ctx.get("bot"), _ctx.get("services")
    if kind == "send":
        if not await pairlink.send(act[1], act[2] if len(act) > 2 else None):
            log.info("резерв: «%s» не ушло — канала нет", act[1])
            if svc is not None and hasattr(svc, "reserve_pair_unsent"):
                await asyncio.to_thread(svc.reserve_pair_unsent, str(act[1]))   # отметка «отправлено» снята — такт повторит
    elif kind == "send_released":
        await pairlink.send_released(act[1])
    elif kind == "guest":
        from awgbot.runtime.pairlink import guestctl
        srv = guestctl.server()
        if srv is None or not await srv.send(act[1], act[2] if len(act) > 2 else None):
            log.info("резерв: гостю «%s» не ушло — канала нет", act[1])
    elif kind == "guestctl":
        # гость → бот резерва по локальному каналу (кворум: qcount)
        from awgbot.runtime.pairlink import guestctl
        c = guestctl.client()
        if c is None or not await c.send(act[1], act[2] if len(act) > 2 else None):
            log.info("резерв: боту резерва «%s» не ушло — канала нет", act[1])
    elif kind == "gw":
        from awgbot.runtime.pairlink import guest
        srv = guest.server()
        if srv is None or not await srv.send(int(act[1]), act[2], act[3] if len(act) > 3 else None):
            log.info("резерв: шлюзу %s «%s» не ушло — сессии нет", act[1], act[2])
    elif kind == "gwlink":
        # своему шлюзу по каналу конфигурации (кворум: qask, qtake, qrel, qneed, qpause, qstate)
        from awgbot.runtime import linkserver
        srv = linkserver._server
        if srv is None or not await srv.send_quorum(int(act[1]), act[2], act[3] if len(act) > 3 else None):
            log.info("резерв: шлюзу %s «%s» по каналу не ушло — сессии нет", act[1], act[2])
    elif kind == "notify":
        from awgbot.bot.notifier import send_notifications
        if bot is not None:
            await send_notifications(bot, act[1])
    elif kind == "fw":
        if svc is not None:
            await asyncio.to_thread(svc.reconcile_ssh_access)
    elif kind == "relay_flush":
        from awgbot.infra import rsvzone
        try:
            await asyncio.to_thread(rsvzone.relay_flush)
        except rsvzone.ZoneError as e:
            log.info("резерв: записи conntrack хвоста не сброшены: %s", e)
        else:
            # вывод скрипта (`relay-flush: ok`) идёт отладкой — факт сброса виден в журнале этой строкой
            log.info("резерв: записи conntrack по портам клонов сброшены")
    elif kind == "live":
        from awgbot.bot.handlers.settings.reserve import movebridge as live_ui
        if bot is not None and svc is not None:
            await live_ui.refresh_live(bot, svc)
    elif kind == "release":
        await _release(svc)
    elif kind == "restart":
        if svc is not None:
            await asyncio.to_thread(svc.restart_bot)
    elif kind == "take_tg":
        await _take(kind, svc)
    elif kind == "wake_poll":
        _wake()
    elif kind == "take_home":
        await _take(kind, svc)
    elif kind == "pult_probe":
        if bot is not None and svc is not None:
            await run(await asyncio.to_thread(svc.reserve_pult_probe_in, await check("проба пульта")))
    elif kind == "pult_take":
        await _take(kind, svc)
    else:
        log.info("резерв: неизвестное действие %s", kind)


_TAKEN = {"take_tg": "reserve_tg_taken_mark", "take_home": "reserve_stuck_home", "pult_take": "reserve_pult_taken"}


async def _take(kind: str, svc) -> None:
    """Забрать канал: снят — что домен делает дальше по виду; попытка, на которой пора
    сказать человеку, — уведомление домена после хвоста удачи (как прежде: в такте оно
    стояло за действием)."""
    got = await take(kind)
    taken, epoch = got if got is not None else (None, 0)
    if taken is not None and taken.state == "taken":
        await run(await asyncio.to_thread(getattr(svc, _TAKEN[kind])))
    elif kind == "pult_take":
        log.warning("резерв: пульт — deleteWebhook не прошёл, повторю следующей пробой")
    if taken is not None and taken.stuck:
        await run(await asyncio.to_thread(svc.reserve_tg_take_stuck, kind, epoch))


JRN_HANDOVER_S = 15               # передача бота: подтверждения резерва на последние записи — до released


async def _jrn_drain(svc) -> bool:
    """Неотправленные события и счётчики — резерву; ждать его подтверждений (не дольше
    JRN_HANDOVER_S). False — не дождались: `_release_jrn` (jrn_hand_over) передачу отложит,
    такт повторит `("release",)`."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + JRN_HANDOVER_S
    while loop.time() < deadline:
        await run(await asyncio.to_thread(svc.reserve_jrn_flush))
        if await asyncio.to_thread(svc.reserve_jrn_all_acked):
            return True
        await asyncio.sleep(0.5)
    return False


def _hand_now(chan, svc):
    return chan.hand(svc.reserve_tg_epoch())


async def _release(svc) -> None:
    """Передача бота резерву: поллинг стоп, пачка подтверждена (операция модуля канала),
    опрос вне очереди (свежие рукопожатия адресатам Т-РК1), финальная реплика → released."""
    chan = _chan()
    if chan is not None and (await _in_chan_pool(_hand_now, chan, svc)).state != "handed":
        log.warning("резерв: пачка обновлений не подтверждена — передачу бота откладываю, поллинг обратно")
        await asyncio.to_thread(svc.rsv_update, "rsv_out", step="release")
        _wake()
        return
    try:
        await _release_after_stop(svc)
    except Exception as e:                                   # noqa: BLE001
        # поллинг уже остановлен: без возврата бот молчал бы до перепроверки права (минуты)
        log.warning("резерв: передача бота сорвалась (%s) — поллинг обратно", e)
        try:
            await asyncio.to_thread(svc.rsv_update, "rsv_out", step="release")
            await asyncio.to_thread(svc.reserve_set_poll, "mine")
        finally:
            _wake()


async def _release_after_stop(svc) -> None:
    from awgbot.runtime import pairlink
    try:
        await asyncio.to_thread(svc.poll_traffic)
    except Exception as e:                                   # noqa: BLE001
        log.info("резерв: опрос вне очереди перед репликой: %s", e)
    if await asyncio.to_thread(svc.reserve_jrn_moved) and not await _jrn_drain(svc):
        log.info("резерв: последние правки не подтверждены резервом за %d с — передача бота по подтверждённому",
                 JRN_HANDOVER_S)                             # журнал: правки и счётчики — до передачи
    built = await asyncio.to_thread(svc.reserve_release_build)
    if not built:
        log.warning("резерв: финальная реплика не собралась — поллинг обратно")
        _wake()
        return
    if not await pairlink.send_released(built):
        log.warning("резерв: реплика не ушла — поллинг обратно")
        await asyncio.to_thread(svc.rsv_update, "rsv_out", step="release")
        await asyncio.to_thread(svc.reserve_set_poll, "mine")
        _wake()
