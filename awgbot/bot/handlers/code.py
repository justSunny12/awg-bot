"""code.py — код приглашения в профиль и код передачи устройства: `/start КОД` и `/code КОД`.

Исход судит агент (`identity.claim`): до вызова бот сверяет только форму кода — длину из договора (код не по форме
провод отверг бы до операции). Ссылки на экраны кодом не бывают: их разбирает вход раньше (`home.py`).

Незнакомцу (слово `activation`) — только активация: принятый код приглашения или передачи — приветствие с выбором
устройства (первым делом человеку нужна настройка, а не меню); код другого назначения — главная по новому ответу
агента. Отказ — одни слова «такого кода нет», кроме закрытого администратором устройства: код жив, и «кода нет»
было бы неправдой.

Знакомому — пользователю и гостю (`client`, `invited`) — код ещё одного устройства или код профиля: ответ одним
сообщением, после принятого кода и после «уже есть доступ» следом — главная роли по новому ответу агента (гость,
ставший пользователем, получает главную пользователя); после прочих отказов — ничего: меню у человека уже есть.
Что было переданным до кода (имена и владелец), читается до вызова: перенесённое в свой профиль у прежнего
владельца уже не найти. Администратор кодов не предъявляет — его `/start` с параметром ведёт на главную.

Исход неизвестен (ответа нет в срок, предъявление прервано, соединение закрылось после отправки) — код мог быть
принят: общими словами «исход неизвестен» без призыва повторить (повтор принятого кода сказал бы «такого кода нет»)
и следом главная по новому ответу агента — она сама покажет, пришло ли устройство или профиль; незнакомцу, так и
оставшемуся незнакомцем, — только слова. Новый ответ агента после принятого кода не получен — слова принятого кода
всё равно (без числа переданных, его скажет главная), главной нет: меню у человека прежнее.

Код администратора «заменить» снимает прочие аккаунты Telegram администратора (`Claimed.dropped`): событие им
не адресуется — они уже ничьи, — и бот после ответа предъявившему пишет каждому одно сообщение со «скрыть» и
убирает его меню и выданное ему: кнопки администратора там больше ничего не откроют. Не доставлено (бот заблокирован, чата
нет) — строка журнала без номера аккаунта; ответу новому администратору это не мешает.

Код — одно дело на чат за раз: второе сообщение с кодом, пока первое ждёт агента, молча пропускается — иначе
второй вызов получил бы «такого кода нет» на код, который только что принят.
"""
from __future__ import annotations

import logging
import weakref
from typing import Any, Awaitable, Callable, Final, get_args

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from awgbot.agent.access import api as access_api
from awgbot.agent.access.model import Who
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import ADMIN, BLOCKED, OTHER_DONOR, OWN_DEVICE, WITHHELD, Device, Held, Parties, Seat
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import BOUND_ELSEWHERE, HAS_ACCESS, TOO_MANY, Claimed, Code
from awgbot.bot import errors, reads, show, tidy
from awgbot.bot.agent import Link
from awgbot.bot.keyboards.guide import help as help_kb
from awgbot.bot.middleware import CLIENT, INVITED, Gate, route
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.bot.tg import body
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Max, Min
from awgbot.render import links, person
from awgbot.render import service as service_words
from awgbot.render.panel import holder as holder_words
from awgbot.render.panel import start as words

log = logging.getLogger(__name__)

ShowMain = Callable[..., Awaitable[None]]       # главная роли новым сообщением (`home.show_main`)

TAKERS: Final = (CLIENT, INVITED)               # знакомые, чей код уходит агенту
LABEL_MAX: Final = 128                          # подпись и короткое имя — как у отметки «написал» входа
HANDLE_MAX: Final = 64

# пределы длины кода — из договора: код не по форме агенту не уходит
_CODE_MIN: Final = next(a.n for a in get_args(Code) if isinstance(a, Min))
_CODE_MAX: Final = next(a.n for a in get_args(Code) if isinstance(a, Max))

# код живой, а устройство не отдают: «такого кода нет» было бы неправдой
_TAKE_REFUSED: Final = {BLOCKED: words.TAKE_BLOCKED, WITHHELD: words.TAKE_WITHHELD}
# отказ знакомому: код жив или цель его же — свои слова; прочее — «такого кода нет»
_KNOWN_REFUSED: Final = {**_TAKE_REFUSED, OWN_DEVICE: words.OWN_DEVICE, ADMIN: words.ADMIN}
# свой профиль уже есть (код профиля) или аккаунт уже за другим участником (код администратора) — меню следом
_ALREADY: Final = frozenset({HAS_ACCESS, BOUND_ELSEWHERE})

# чаты, чей код сейчас у агента, — по хранилищу диалогов (у каждого диспетчера своё)
_busy: weakref.WeakKeyDictionary[Any, set[int]] = weakref.WeakKeyDictionary()


def takes(data: dict[str, Any]) -> bool:
    """Параметр `/start`, который никто не разобрал, у этого слова маршрута — код."""
    return str(data.get("role") or "") in TAKERS


def _bot_of(message: Message) -> Bot:
    if message.bot is None:
        raise RuntimeError("message is not bound to a bot")
    return message.bot


def _hold(state: FSMContext) -> bool:
    chats = _busy.setdefault(state.storage, set())
    if state.key.chat_id in chats:
        return False
    chats.add(state.key.chat_id)
    return True


def _free(state: FSMContext) -> None:
    _busy.get(state.storage, set()).discard(state.key.chat_id)


async def start_stranger(message: Message, payload: str, show_main: ShowMain, **data: Any) -> None:
    """`/start` незнакомца: параметр ссылки — код; без него и ссылка на список — приветствие холодного старта."""
    if not payload or links.is_list(payload):
        await message.answer(words.COLD_START)
        return
    await claim(message, payload, show_main, **data)


async def command(message: Message, code: str, show_main: ShowMain, **data: Any) -> None:
    """`/code КОД`: без кода — подсказка команды."""
    if not code:
        await message.answer(words.CODE_NO_ARG)
        return
    await claim(message, code, show_main, **data)


async def claim(message: Message, code: str, show_main: ShowMain, *, state: FSMContext, **data: Any) -> None:
    """Предъявить код от имени человека чата; кто он — по слову маршрута."""
    if not _CODE_MIN <= len(code) <= _CODE_MAX:
        await message.answer(words.CODE_INVALID)
        return
    if not _hold(state):
        return
    try:
        if takes(data):
            got = await _known(message, code, show_main, state=state, **data)
        else:
            got = await _stranger(message, code, show_main, state=state, **data)
        if got is not None and got.dropped:
            await _tell_dropped(message, got, data["db"], data["gate"])
    finally:
        _free(state)


async def _tell_dropped(message: Message, claimed: Claimed, db: Db, gate: Gate) -> None:
    """Каждому аккаунту Telegram, снятому кодом «заменить», — меню и выданное (ключи, коды) прочь, как при
    `/start`, и одно сообщение со «скрыть»; предъявившему — нет: ему ответ операции."""
    bot, user = _bot_of(message), message.from_user
    own = str(user.id) if user is not None else ""
    for b in claimed.dropped:
        if b.provider != "telegram" or b.subject == own or not b.subject.isdigit():
            continue
        # кэш входа держал бы права администратора до своего срока
        gate.forget(f"telegram:{b.subject}")
        place = Place.account(int(b.subject))
        try:
            await tidy.purge_menus(bot, db, place)
            await tidy.cleanup_content(bot, db, place)
        except Exception as e:                             # noqa: BLE001 — меню не повод не сказать о снятии
            log.warning("code: живое меню снятого аккаунта администратора не убрано (%s)", type(e).__name__)
        try:
            await body.send(bot, place, service_words.DROPPED, None, silent=False)     # кнопки снятому аккаунту вход не примет
        except TelegramAPIError as e:
            log.info("code: снятому аккаунту администратора не доставлено (%s)", type(e).__name__)


async def _claimed(message: Message, code: str, link: Link) -> Claimed:
    bot, user = _bot_of(message), message.from_user
    label = ((user.full_name or user.username or "") if user is not None else "").strip()[:LABEL_MAX]
    handle = ((user.username or "") if user is not None else "").strip()[:HANDLE_MAX]
    # адаптер — номер своего бота: Telegram даёт его тем же числом в токене и в `getMe`
    got: Claimed = await link.of(identity_api.Api, "identity").claim(code, label, handle, f"telegram:{bot.id}")
    return got


async def _anew(link: Link, gate: Gate, actor: str) -> Who:
    """Права сменились: прежний ответ входа устарел — новый ответ агента."""
    gate.forget(actor)
    now: Who = await link.of(access_api.Api, "access").whoami()
    return now


async def _unsure(message: Message, show_main: ShowMain, kind: errors.Kind, *, link: Link, **data: Any) -> None:
    """Исход предъявления неизвестен: слова об этом и главная по новому ответу агента; не получен и он — только
    слова (вход назвал бы отказ агента и позвал повторить)."""
    await message.answer(errors.line(kind))
    try:
        now = await _anew(link, data["gate"], data["actor"])
    except RemoteError as e:
        errors.note(e, errors.kind_of(e))
        return
    data.pop("who", None)
    await _main_of(message, show_main, now, link=link, **data)


async def _main_of(message: Message, show_main: ShowMain, now: Who, **data: Any) -> None:
    """Главная роли по ответу `now` новым сообщением; у его слова главной нет — ничего."""
    word = route(now)
    if word is None:
        return
    data.update(who=now, role=word)
    await show_main(_bot_of(message), Place.of(message), **data)


async def _stranger(message: Message, code: str, show_main: ShowMain, *, link: Link, **data: Any) -> Claimed | None:
    try:
        claimed = await _claimed(message, code, link)
    except RemoteError as e:
        kind = errors.unsure(e)
        if kind is not None:
            await _unsure(message, show_main, kind, link=link, **data)
            return None
        if e.name == "denied" and e.data.get("why") == TOO_MANY:
            await message.answer(words.CODE_TOO_MANY)
            return None
        if e.name != "failed":
            raise
        await message.answer(_TAKE_REFUSED.get(errors.why(e) or "", words.CODE_INVALID))
        return None
    bot, db, place = _bot_of(message), data["db"], Place.of(message)
    if claimed.purpose == "profile":
        data["gate"].forget(data["actor"])
        await show.send_menu_to(bot, db, place, words.ACTIVATION_OK_HELP, help_kb.initial_kb(guest=False))
        return claimed
    if claimed.purpose == "holder" and claimed.target is not None:
        data["gate"].forget(data["actor"])
        # цель кода передачи — устройство: его имя приветствие и называет
        name = ""
        try:
            name = (await link.of(devices_api.Api, "devices").get(claimed.target)).name
        except RemoteError as e:
            # код принят: отказ чтения словами входа позвал бы предъявить его ещё раз
            log.warning("code: accepted %s, device not read: %r", claimed.purpose, e)
        await show.send_menu_to(bot, db, place, holder_words.greeting(name), help_kb.initial_kb(guest=True))
        return claimed
    try:
        now = await _anew(link, data["gate"], data["actor"])
    except RemoteError as e:
        log.warning("code: accepted %s, whoami refused: %r", claimed.purpose, e)
        await message.answer(words.TAKEN)
        return claimed
    await _main_of(message, show_main, now, link=link, **data)
    return claimed


async def _known(message: Message, code: str, show_main: ShowMain, *, link: Link, who: Who,
                 **data: Any) -> Claimed | None:
    devices = link.of(devices_api.Api, "devices")
    # переданное до кода — гостю: код профиля перенесёт его в свой профиль, и прежнего владельца потом не найти
    before: list[Held] = []
    if data.get("role") == INVITED and who.holder is not None:
        before = await devices.held(who.holder)
    try:
        claimed = await _claimed(message, code, link)
    except RemoteError as e:
        kind = errors.unsure(e)
        if kind is not None:
            await _unsure(message, show_main, kind, link=link, **data)
            return None
        if e.name == "denied" and e.data.get("why") == TOO_MANY:
            await message.answer(words.CODE_TOO_MANY)
            return None
        if e.name != "failed":
            raise
        why = errors.why(e) or ""
        if why in _ALREADY:
            await message.answer(words.ALREADY)
            await show_main(_bot_of(message), Place.of(message), link=link, who=who, **data)
        elif why == OTHER_DONOR:
            await message.answer(await _other_donor(devices, who, before))
        else:
            await message.answer(_KNOWN_REFUSED.get(why, words.CODE_INVALID))
        return None
    now: Who | None = None
    try:
        now = await _anew(link, data["gate"], data["actor"])
    except RemoteError as e:
        # код принят, а нового ответа нет: удача всё равно сказана, главной нет — меню у человека прежнее
        log.warning("code: accepted %s, whoami refused: %r", claimed.purpose, e)
    text = ""
    try:
        text = await _accepted(link, claimed, before, now)
    except RemoteError as e:
        # код принят, а слова исхода не собрались: главная следом скажет, что теперь есть
        log.warning("code: accepted %s, reply not built: %r", claimed.purpose, e)
    if text:
        await message.answer(text)
    if now is not None:
        await _main_of(message, show_main, now, link=link, **data)
    return claimed


async def _accepted(link: Link, claimed: Claimed, before: list[Held], now: Who | None) -> str:
    """Слова принятого кода знакомому: устройство от владельца (гостю — и сколько теперь переданных; нового ответа
    агента нет — без числа) или переезд переданного в свой профиль; код администратора — без слов, главная скажет
    сама."""
    devices = link.of(devices_api.Api, "devices")
    if claimed.purpose == "holder" and claimed.target is not None:
        got = reads.batch_ok(await link.batch(devices.get.call(claimed.target), devices.parties.call(claimed.target)),
                             "")
        device: Device = got[0]
        parties: Parties = got[1]
        held = len(now.held) if now is not None and route(now) == INVITED else None
        return words.added(device.name, person.link(reads.person(parties.owner)), held)
    if claimed.purpose == "profile" and claimed.target is not None:
        if not before:
            return words.OPENED
        seat: Seat = await devices.seats(claimed.target)
        return words.moved(person.link(reads.person(before[0].owner)), [h.device.name for h in before], seat.limit)
    return ""


async def _other_donor(devices: Any, who: Who, before: list[Held]) -> str:
    """Отказ «от другого владельца» называет то, что уже есть; держатель не назван или переданное снято между
    отказом и чтением — просто «не удалось принять»."""
    held = before or (await devices.held(who.holder) if who.holder is not None else [])
    if not held:
        return words.TAKE_WITHHELD
    return words.other_donor([h.device.name for h in held], person.link(reads.person(held[0].owner)))


__all__ = ["TAKERS", "ShowMain", "claim", "command", "start_stranger", "takes"]
