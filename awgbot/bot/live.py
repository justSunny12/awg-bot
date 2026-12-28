"""live.py — живые сообщения долгих действий и окна итогов обновления.

Строка очереди с ключом `live` (ход набора `fleet:<ход>`, подключение шлюза `join:<слот>:<номер>`) — одно
сообщение на ключ в чате: первая строка ключа шлёт его новым (звук — как решила
очередь), следующие правят его, строка с `live_end` правит и снимает запись. Запись — в базе бота
(`store.live`): новый процесс правит то же сообщение. Правка «без изменений» — успех; сообщения больше нет —
строка журнала, строка доставлена, запись остаётся до закрытия ключа (перерисовывать новым сообщением посреди
хода — второе живое сообщение того же хода). Telegram не разобрал разметку — та же правка запасной строкой.
Строк у шага больше, чем видимых перемен (шлюз принял команду, назвал ступень установки), а показ рисует прочитанное
сейчас: правка, которая ничего не меняет, не уходит — что в сообщении стоит, помнит его запись (`store.msgs`). Итог
уходит всегда: удалённое сообщение иначе не узнать.

Текст по виду ключа строит построитель раздела (`register`); его чтения идут **от имени человека этого чата**
(`telegram:<чат>`): содержимое показа читается от того, кому показ. Отказ `denied` — этому чату строка не
показывается. Построителя нет — сообщение, собранное из шаблона строки, как есть.

Гонка «строка раньше ответа действия»: действие, которое заводит ключ (начать ход, подключить шлюз), отвечает
номером уже после того, как событие начала выпущено. Обработчик перед действием говорит `expect` — сообщение
под нажатой кнопкой ждёт строку этого вида ключа в чате; строка без записи ложится в него, а не новым
сообщением. Ответ действия — `bind`, отказ — `cancel`. Ожидание живёт только в памяти процесса: после
перезапуска ждать некому — обработчик, который его поставил, тоже ушёл. Запись ключа читается из базы на каждой
строке: после перезапуска, вытеснения потолком и приёма части копии поведение одно.

Окна итогов (`reports`) — в пределах чата: новое окно с «⬅️ В меню» снимает кнопку у прежних окон своего чата,
запоздалое — у себя.
"""
from __future__ import annotations

import logging
import time
import weakref
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Final

from aiogram import Bot
from aiogram.exceptions import ClientDecodeError, TelegramAPIError

from awgbot.agent.notify.eventq.model import Event
from awgbot.bot.agent import Link, acting
from awgbot.bot.events import compose
from awgbot.bot.events.compose import Note
from awgbot.bot.events.reads import Denied
from awgbot.bot.lists.msgs import scan
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.bot.store import live as records
from awgbot.bot.store import msgs
from awgbot.bot.store import report as windows
from awgbot.bot.tg import send as tg
from awgbot.bot.tg.pace import Pace
from awgbot.bot.tg.send import Sent
from awgbot.proto.errors import RemoteError

log = logging.getLogger("awgbot.bot.live")

# построитель вида ключа: что показать в чате по строке (чтения — от имени человека чата)
Builder = Callable[[Link, int, Event, Note], Awaitable[Note]]

_builders: dict[str, Builder] = {}
_leads: dict[str, frozenset[str]] = {}

# ключи, закрытые в этом процессе, помнятся, чтобы поздний `bind` обработчика не завёл запись закрытого хода;
# столько же помнится ключей, названных ответом действия
_ENDED_CAP: Final = 200
# ожидание после неизвестного исхода никто не снимает: дольше этого действие уже не идёт, и чужой ход в старое сообщение
# глубоко в чате ложиться не должен
WAIT_S: Final = 600.0
clock: Callable[[], float] = time.monotonic


@dataclass
class _Mem:
    # (чат, вид) → ждущее сообщение и до какого момента процесса оно ждёт
    waits: dict[tuple[int, str], tuple[int, float]] = field(default_factory=dict)
    # ключ → чат, чьё действие назвало его ответом: ожидание другого чата этому ключу не отдаётся
    claimed: OrderedDict[str, int] = field(default_factory=OrderedDict)
    ended: OrderedDict[tuple[str, int], None] = field(default_factory=OrderedDict)


# память процесса — при своей базе: у двух баз (тесты, два процесса) ожидания разные
_mem: weakref.WeakKeyDictionary[Db, _Mem] = weakref.WeakKeyDictionary()


def _of(db: Db) -> _Mem:
    mem = _mem.get(db)
    if mem is None:
        mem = _mem[db] = _Mem()
    return mem


def kind_of(key: str) -> str:
    """Вид ключа — его первое слово (`fleet`, `join`, `q`)."""
    return key.partition(":")[0]


def register(prefix: str, builder: Builder, lead: frozenset[str] = frozenset()) -> None:
    """Построитель сообщения ключей вида `prefix`; повторная регистрация заменяет прежнего. `lead` — варианты строк, после
    которых запись ключа — самая свежая своего вида в чате: ответ человека без адреса относится к ней."""
    _builders[prefix] = builder
    _leads[prefix] = lead


def expect(db: Db, chat: int, message: int, prefix: str) -> None:
    """Сообщение `message` ждёт первую строку ключа вида `prefix` в чате (до ответа действия).

    Два хода одного вида агент допускает одновременно: ход набора — нет (`updates.fleet_start` отказывает
    `running`), подключение шлюза — да (`slots.join_issue` на разные слоты от разных администраторов). Поэтому
    ключ, уже названный ответом действия в другом чате, ожидание этого чата не берёт; строка ключа, показанная
    в другом чате раньше (событие идёт всем администраторам), — берёт.

    У вида без номера хода (развёртывание: ключ и есть вид) новое действие — тот же ключ: память о закрытии прежнего хода
    снимается, иначе ответ нового её увидел бы и записи не завёл, а исход ушёл бы новым сообщением."""
    mem = _of(db)
    mem.ended.pop((prefix, chat), None)
    mem.waits[(chat, prefix)] = (message, clock() + WAIT_S)


def _taken(mem: _Mem, chat: int, prefix: str) -> int | None:
    """Сообщение, которое ждало; срок вышел или ждать некому — `None`."""
    got = mem.waits.pop((chat, prefix), None)
    return None if got is None or got[1] < clock() else got[0]


def cancel(db: Db, chat: int, prefix: str) -> bool:
    """Действие отказало — ожидание снято. `False` — сообщение уже занято: пока действие шло, в него легла строка того же
    вида, начатая другим человеком; отказ говорится отдельно, а не поверх чужого хода."""
    return _taken(_of(db), chat, prefix) is not None


def moment(data: Mapping[str, Any]) -> str:
    """Момент действия для `bind`: часы показа из данных обновления, нет их — часы процесса."""
    shown = data.get("clock")
    return (datetime.now(timezone.utc) if shown is None else shown.now).isoformat()


async def bind(db: Db, key: str, chat: int, message: int, *, at: str) -> None:
    """Ответ действия назвал ключ: его сообщение — `message`, ожидание вида снято. Ключ, уже закрытый строкой
    раньше ответа, записи не заводит. Новая строка ключа после его закрытия заводит запись заново и забывает
    закрытие — поздний ответ к ней ложится."""
    mem = _of(db)
    mem.waits.pop((chat, kind_of(key)), None)
    if (key, chat) in mem.ended:
        return
    mem.claimed[key] = chat
    mem.claimed.move_to_end(key)
    while len(mem.claimed) > _ENDED_CAP:
        mem.claimed.popitem(last=False)
    await db.run(records.bind, key, chat, message, at)
    if (key, chat) in mem.ended:
        # строка закрытия легла, пока шла запись: её снятие могло пройти раньше записи
        await db.run(records.unbind, key, chat)


def _ended(mem: _Mem, key: str, chat: int) -> None:
    if mem.claimed.get(key) == chat:
        del mem.claimed[key]
    mem.ended[(key, chat)] = None
    mem.ended.move_to_end((key, chat))
    while len(mem.ended) > _ENDED_CAP:
        mem.ended.popitem(last=False)


async def _put(bot: Bot, place: Place, message: int | None, note: Note, silent: bool, pace: Pace) -> Sent:
    if message is None:
        return await tg.send(bot, place, note.text, note.markup, silent=silent, pace=pace)
    return await tg.edit(bot, place.chat, message, note.text, note.markup, pace=pace)


async def _stands(db: Db, chat: int, message: int, note: Note) -> bool:
    """В сообщении уже стоит ровно это. Записи нет или текста в ней нет (нажимать в нём нечего) — не узнать: правка
    уходит."""
    rec = await db.run(msgs.get, chat, message)
    return rec is not None and not rec.cap and rec.html == note.text and rec.kb == scan.kb_json(note.markup)


async def deliver(link: Link, bot: Bot, db: Db, place: Place, event: Event, note: Note, *,
                  pace: Pace) -> Sent | Denied:
    """Строка с ключом `live` одному чату: новое сообщение на место `place` или правка сообщения по записи (запись и
    ожидание — по чату: сообщение ключа в чате одно, в какой бы вкладке ни лежало). `Denied` —
    построитель получил отказ `denied` от имени человека чата: чату строка не показывается. Звук первого
    сообщения — `note.silent` (признак очереди), построитель его не меняет."""
    chat = place.chat
    key = event.live
    prefix = kind_of(key)
    build = _builders.get(prefix)
    shown = note
    if build is not None:
        try:
            with acting(f"telegram:{chat}"):
                shown = await build(link, chat, event, note)
        except RemoteError as e:
            if e.name == "denied":
                return Denied(f"live:{prefix}")
            # прочий отказ чтения — показ из шаблона строки, как у отказа `failed` в чтениях уведомлений
            log.warning("live: построитель %s отказал (%s) — сообщение из шаблона строки", prefix, e.name)
    mem = _of(db)
    held = await db.run(records.of, key, chat)
    stored = held is not None
    waited = False
    if held is None and mem.claimed.get(key, chat) == chat:
        held = _taken(mem, chat, prefix)
        waited = held is not None
    if held is not None and not event.live_end and await _stands(db, chat, held, shown):
        sent = Sent("same")
    else:
        sent = await _put(bot, place, held, shown, note.silent, pace)
    if sent.outcome == "markup":
        log.warning("live: %s — Telegram не разобрал разметку, запасная строка", prefix)
        sent = await _put(bot, place, held, compose.fallback(event), note.silent, pace)
    if sent.outcome == "gone" and held is not None and event.live_end:
        # сообщение хода скрыли или удалили, а это итог: правкой он не пришёл бы никому, хотя строка считалась бы
        # доставленной
        sent = await _put(bot, place, None, shown, note.silent, pace)
        held = None
    if sent.outcome == "gone" and held is not None:
        log.info("live: сообщение %s в чате %d не правится — строка доставлена, запись остаётся", prefix, chat)
        sent = Sent("ok", message=held)
    if sent.outcome == "same" and held is not None:
        sent = Sent("same", message=held)                  # итогу живого ключа нужен номер сообщения
    if not sent.done:
        # ожидание возвращается, только если ответ действия не пришёл, пока шла правка: иначе оно уже снято
        if waited and held is not None and (key, chat) not in mem.ended \
                and await db.run(records.of, key, chat) is None:
            mem.waits.setdefault((chat, prefix), (held, clock() + WAIT_S))
        return sent
    message = held if held is not None else sent.message
    if event.live_end:
        _ended(mem, key, chat)
        # безусловно: ответ действия мог завести запись, пока шла правка
        await db.run(records.unbind, key, chat)
    elif not stored and message is not None:
        mem.ended.pop((key, chat), None)
        await db.run(records.bind, key, chat, message, str(event.at))
    elif str(event.variant) in _leads.get(prefix, ()):
        await db.run(records.lead, key, chat)
    return sent


# отказы правки, после которых второй попытки нет; общие с исполнением обещания перезапуска
UNEDITED: Final = (TelegramAPIError, ClientDecodeError, OSError)


async def _strip(bot: Bot, chat: int, message: int, pace: Pace) -> None:
    await pace.turn(chat)
    try:
        await bot.edit_message_reply_markup(chat_id=chat, message_id=message, reply_markup=None)
    except UNEDITED as e:
        # не снялась (сообщение удалено, сеть) — окно уже забыто: следующего шанса нет, как и прежде
        log.info("live: кнопка окна итогов в чате %d не снята: %s", chat, type(e).__name__)


async def reports(bot: Bot, db: Db, chat: int, message: int | None, *, at: str, pace: Pace,
                  remember: bool = True) -> None:
    """Окно итогов `message` доставлено в чат `chat`, `at` — момент его события: снять «⬅️ В меню» у прежних окон
    этого чата (тексты остаются) и запомнить это; окно старше уже показанного в чате — снять кнопку у него самого.
    `message=None` — объявлено новое окно без своей «В меню»: прежние окна чата гаснут. `remember=False` —
    нажата «В меню» на окне `message`: кнопка снимается у всех прочих окон чата, нажатое не запоминается (его
    кнопку правит обработчик), отметка чата — не меньше `at`."""
    for stale in await db.run(windows.turn, chat, message, at, remember):
        await _strip(bot, chat, stale, pace)


__all__ = ["Builder", "UNEDITED", "WAIT_S", "bind", "cancel", "deliver", "expect", "kind_of", "moment", "register", "reports"]
