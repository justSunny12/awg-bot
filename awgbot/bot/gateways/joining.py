"""joining.py — сообщение подключения шлюза командой: выдача команды (`issue`) и вид сообщения на каждом шаге хода.

Сообщение живёт дольше нажатия и не меню: меню над ним становится списком шлюзов, а ход заявки правит само сообщение
(`bot/live.py`, ключ `join:<слот>:<заявка>`). Строка хода, пришедшая раньше ответа выдачи, ложится в то же сообщение:
обработчик ставит ожидание до вызова агента.

Пока шлюза ждут, в сообщении команда; подключился — её место занимает приглашение прислать код с его экрана: команда уже
выполнена, а нажимать, чтобы ввести код, нечего (приём кода — `handlers/admin/gateways/joincode.py`).

Команда — секрет (в ней закрытый ключ шлюзовой стороны линка): её нет ни в журнале, ни в данных диалога, ни в базе бота.
Каждая перерисовка читает её заново (`slots.join_command`) от имени того, кому показ; ответа нет — команды в сообщении
больше нет, и после подключения, отмены и срока сообщение её теряет. Второй администратор видит то же сообщение своим
правом. Нажатие и строка хода рисуют одно и то же: правка следом за нажатием вида не меняет.

Вид заявки (новый шлюз или замена) событие не несёт: пока заявка открыта, он — в ней; закрытая заявка нового слота
строки слота не оставляет, а замены — оставляет, по ней итог и называется. Закрытие без причины при новой заявке того же
слота — «не актуально».

У оконченной замены под итогом — вопрос о прежнем устройстве: оно осталось обычным с действующей конфигурацией. Не
ответили — ничего не происходит.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone, tzinfo
from typing import Any, Final

from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.notify.eventq.model import Event
from awgbot.agent.settings import api as settings_api
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Join, JoinKind
from awgbot.bot import errors, live, ongoing, outcome, reads, show
from awgbot.bot.agent import Link
from awgbot.bot.events import compose
from awgbot.bot.events.compose import Note
from awgbot.bot.keyboards.gateways import joining as kb
from awgbot.bot.store import Db
from awgbot.bot.tg import answers
from awgbot.bot.tg import pace as tg_pace
from awgbot.bot.tg import send as tg
from awgbot.common.clock import show_zone
from awgbot.proto.errors import RemoteError
from awgbot.render.gateway import join as notes
from awgbot.render import moment
from awgbot.render.gateways import joining as words
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import fail

log = logging.getLogger("awgbot.bot.gateways.joining")

PREFIX: Final = "join"
OPEN: Final = frozenset({"waiting", "connected"})          # код ещё не принят: команда действует
COMMAND_S: Final = 5.0                                     # чтение команды ходит к службе хоста: молчит — не держать показ
# строки хода, после которых сообщение ждёт код: из нескольких заявок чата код без адреса — подключившейся последней
_CAME: Final = frozenset({"connected", "reconnected", "two_hosts"})
# строки хода до верного кода
_OPEN_STEPS: Final = _CAME | {"issued", "wrong_code", "refused_release"}


def key(slot: int, jid: str) -> str:
    return f"{PREFIX}:{int(slot)}:{jid}"


def parsed(key: str) -> tuple[int, str]:
    """Слот и заявка ключа `key`."""
    _, slot, jid = key.split(":", 2)
    return int(slot), jid


def replacing(join: Join) -> bool:
    """Замена устройства или настройка заново — у слота уже есть строка; новый шлюз — нет."""
    return join.kind != "new"


def slots(link: Link) -> Any:
    return link.of(slots_api.Api, "slots")


async def mine(link: Link, slot: int, jid: str) -> Join | None:
    """Открытая заявка `jid` слота: код ещё не принят; иначе — `None`."""
    join: Join | None = await slots(link).join(slot)
    return join if join is not None and join.id == jid and join.state in OPEN else None


async def command(link: Link, slot: int, jid: str) -> str | None:
    """Команда заявки `jid`, прочитанная заново; заявки нет или код принят — `None`. Отказ — наружу."""
    got = await reads.tried(slots(link).join_command(slot, jid), limit=COMMAND_S)
    if isinstance(got, RemoteError):
        raise got
    return None if got is None else str(got)


def step(join: Join, tz: tzinfo, ref: datetime | None, variant: str = "", fields: dict[str, Any] | None = None) -> str:
    """Строка хода: по пришедшей строке хода, а без неё (перерисовка по нажатию) — по заявке."""
    hosts = [(str(h.addr), h.host) for h in join.hosts]
    f = fields or {}
    if variant == "refused_release":
        return notes.refused_release(str(f.get("version") or ""), str(f.get("need") or ""))
    if join.state != "waiting" and not hosts:
        return words.CONNECTED
    if join.state == "waiting":
        return words.waiting(moment.fmt_dt_ui(moment.parse_iso(str(join.expires_at), tz), tz, ref, label=False))
    if len(hosts) > 1:
        return notes.two_hosts(hosts[-2], hosts[-1])
    return notes.connected(*hosts[-1], again=variant == "reconnected")


def body(join: Join, said: str, line: str) -> str:
    """Сообщение с командой `said` без кнопок; `line` — строка хода."""
    return words.page(join.name, replacing(join), join.kit, str(join.version), said, line)


def brief(join: Join, line: str) -> str:
    """Сообщение под приглашением или вопросом: без команды и кнопок."""
    return words.brief(join.name, replacing(join), line)


def drawn(join: Join, said: str, line: str) -> str:
    """Сообщение с командой и отменой заявки."""
    return body(join, said, line) + kb.main(int(join.slot), join.id, replacing(join))


def asked(join: Join, line: str, *over: str) -> str:
    """Сообщение с приглашением прислать код; `over` — причина, по которой его просят снова."""
    return rich.layered(brief(join, line), *over, *words.prompt(), kb.main(int(join.slot), join.id, replacing(join)))


async def _commanded(link: Link, join: Join, line: str) -> str | None:
    said = await command(link, int(join.slot), join.id)
    return None if said is None else drawn(join, said, line)


async def view(link: Link, join: Join, line: str) -> str | None:
    """Сообщение открытой заявки: шлюза ждут — с командой (её больше нет — `None`), подключился — с приглашением кода."""
    return asked(join, line) if join.state == "connected" else await _commanded(link, join, line)


def ended(close: str, name: str, slot: int) -> str:
    """Итог закрытой заявки: `slot` — шлюз, который остался (замена), 0 — нового шлюза нет; причины нет — «закрыто»."""
    if close == "cancel":
        return words.cancelled(name, slot)
    if close == "code":
        return words.refused(name, slot)
    if close == "expired":
        return words.expired(name, slot)
    return words.closed(name, slot)


async def put(bot: Any, chat: int, message: int, text: str) -> bool:
    """Правка сообщения подключения; не правится — `False` (строка журнала)."""
    sent = await tg.edit(bot, chat, message, text, None, pace=tg_pace.of(bot))
    if not sent.done:
        log.info("подключение шлюза: сообщение %d в чате %d не правится (%s)", message, chat, sent.outcome)
    return sent.done


def _issue_words(e: RemoteError) -> str | None:
    """Отказ выдачи словами; кода в таблице нет — `None`."""
    why = errors.why(e) or (str(e.data.get("why") or "") if e.name == "busy" else "")
    if why == "device":
        return words.DEVICE.get(str(e.data.get("device") or ""), words.DEVICE["busy"])
    return words.ISSUE_REFUSED.get(why)


async def issue(cb: CallbackQuery, db: Db, link: Link, state: FSMContext, data: dict[str, Any], *, kind: JoinKind,
                slot: int | None, device: int | None, carry_keep: bool | None = None,
                host: tuple[str, int]) -> None:
    """Выдать команду подключения: меню — экран `host` (список шлюзов), под ним сообщение «готовлю», в него — команда или
    отказ словами. `data` — данные обновления как есть (`clock` — часы показа)."""
    bot, place, _ = show.origin(cb)
    await outcome.done_here(cb, db, host, data, state=state)
    sent = await tg.send(bot, place, words.PREPARING, None, silent=False, pace=tg_pace.of(bot))
    mid = sent.message
    if mid is not None:
        live.expect(db, place.chat, mid, PREFIX)
    try:
        got = await slots(link).join_issue(kind, slot, device, carry_keep)
    except RemoteError as e:
        unsure = errors.unsure(e)
        # исход неизвестен — ожидание живёт: заявка могла завестись, и её строка ляжет в это же сообщение
        if unsure is None and not live.cancel(db, place.chat, PREFIX):
            mid = None                                      # в него легла строка заявки другого администратора
        said = None if unsure is not None else _issue_words(e)
        if said is None:
            errors.note(e, unsure or errors.kind_of(e))
        text = errors.line(unsure) if unsure is not None else fail(said) if said else errors.line(errors.kind_of(e))
        if mid is None or not await put(bot, place.chat, mid, text):
            await tg.persist(bot, place, text, None, pace=tg_pace.of(bot))
        return
    clock = data.get("clock")
    tz, now = (clock.tz, clock.now) if clock is not None else (timezone.utc, None)
    join = got.join
    text = drawn(join, got.command, step(join, tz, now))
    if mid is None or not await put(bot, place.chat, mid, text):
        mid = (await tg.persist(bot, place, text, None, pace=tg_pace.of(bot))).message
    if mid is not None:
        await live.bind(db, key(join.slot, join.id), place.chat, mid, at=live.moment(data))
    else:                                                   # сообщения нет вовсе: ожидание не должно достаться чужой заявке
        live.cancel(db, place.chat, PREFIX)
    if answers.latest(cb):                                  # список нарисован до выдачи: заявки в нём ещё нет
        await ongoing.again(cb, db, host, data, {"state": state})


@dataclass(frozen=True)
class _Ref:
    slot: int
    name: str
    jid: str
    fields: dict[str, Any]


def _ref(event: Event) -> _Ref | None:
    fields = compose.fields_of(event)
    if fields is None:
        return None
    raw = fields.get("slot")
    slot = raw.get("id") if isinstance(raw, dict) else raw
    try:
        name = str(raw.get("name") or "") if isinstance(raw, dict) else ""
        return _Ref(int(slot or 0), name, str(fields.get("join") or ""), fields)
    except (TypeError, ValueError):
        return None


async def _closed(link: Link, ref: _Ref, note: Note) -> Note:
    now, row = await link.batch(slots(link).join.call(ref.slot), slots(link).get.call(ref.slot))
    close = str(ref.fields.get("close") or "")
    if not close and isinstance(now, Join) and now.id != ref.jid:
        return Note(words.SUPERSEDED, note.markup, note.silent)
    # строки слота нет — новый шлюз: карточки у него нет, и имя — текстом, а не дверью в никуда
    said = ended(close, ref.name, 0) if isinstance(row, RemoteError) else ended(close, row.name, ref.slot)
    return Note(said, note.markup, note.silent)


async def build(link: Link, chat: int, event: Event, note: Note) -> Note:
    """Строка хода подключения чату `chat` (чтения — от имени его человека): пока код не принят — вид открытой заявки,
    после — словами уведомления; итог замены — своими словами."""
    ref = _ref(event)
    if ref is None:
        return note
    variant = str(event.variant)
    if variant == "closed":
        return await _closed(link, ref, note)
    if variant == "done":
        end, prev = words.done(ref.name, ref.slot, str(ref.fields.get("version") or "")), ref.fields.get("prev")
        if isinstance(prev, dict) and prev.get("id"):
            n = int(prev["id"])
            name = str(prev.get("name") or "")
            end += words.ask_former(name, n) + kb.former(n, ref.slot, name)
        return Note(end, note.markup, note.silent)
    if variant not in _OPEN_STEPS:                          # код принят, линк на постоянных ключах — ещё не итог
        return Note(words.accepted(ref.name, ref.slot), None, note.silent)
    join, zone = reads.batch_ok(await link.batch(slots(link).join.call(ref.slot),
                                                 link.of(settings_api.Api, "settings").zone.call()), "")
    if join is None or join.id != ref.jid:
        return note
    if join.state not in OPEN:                              # шлюз пришёл заново уже после кода: вводить нечего
        return Note(words.accepted(ref.name, ref.slot), None, note.silent)
    tz = show_zone(zone.name, timezone.utc)
    at = moment.parse_iso(str(event.at), tz) if event.at else None
    line = step(join, tz, at, variant, ref.fields)
    text: str | None
    if variant == "wrong_code":
        left = ref.fields.get("left")
        text = asked(join, line, words.warned(words.wrong(left if isinstance(left, int) else int(join.left))))
    elif variant == "refused_release":                      # шлюзу нужен другой агент — и та же команда
        text = await _commanded(link, join, line)
    else:
        text = await view(link, join, line)
    return note if text is None else Note(text, None, note.silent)


live.register(PREFIX, build, lead=_CAME)


__all__ = ["COMMAND_S", "OPEN", "PREFIX", "asked", "body", "brief", "build", "command", "drawn", "ended", "issue", "key",
           "mine", "parsed", "put", "replacing", "slots", "step", "view"]
