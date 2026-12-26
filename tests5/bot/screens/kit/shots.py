"""Снимок экрана: мир, шаги человека, лента последнего шага, проверки и блок эталона.

    SHOT = Shot("cl.start.cold", "client", (start(""),), title="незнакомец: /start без кода")
    block = await take(SHOT, stand)      # блок эталона «### id — заголовок» с лентой последнего шага

Шаги: `start(payload)` — `/start` с параметром ссылки или без (параметр, который выписывает мир, — функцией без
аргументов: её зовут перед шагом), `press(data)` — нажатие на живое меню (данные кнопки строкой; кнопка прежней
версии — тоже строкой), `press_on(data, under)` — нажатие под сообщением бота, которое не живое меню (сообщение с
кнопками в теле, которое правит ход действия: `under(stand)` — его номер Tg), `text(…)` — сообщение человека, `file(имя, байты)` — файл от человека (байты, которые
выпишет мир, — функцией без аргументов: её зовут перед шагом), `call(заголовок, мир)` — то, что случается без человека
(итог работы вне бота: маркер на диске и шаг старта роли), `elsewhere(чат, шаг)` — шаг человека другого чата.
Печатается последний шаг. `signs` снимка — подписи
аккаунтов людей по номеру чата (имя, короткое имя), как у мира: с ними человек пишет и нажимает. `ready` —
шаги до начала ленты (меню, которое нажимает снимок, присылает сам бот, а не стенд); последний из них — нажатие:
открытое им живое меню (приглашение к вводу) — #1 ленты, ввод под ним — #2; `zone` — пояс показа
стенда: настройка агента до сборки роли, поэтому снимок с другим поясом поднимает свой стенд.
События агента доставляет цикл процесса (`StandBot.deliver`) после мира и после каждого шага, когда обработчик
вернулся: то, что выпустило действие шага, ложится в ленту этого шага, а сказанное миром — до ленты.
Проверки стенда сверх пределов Telegram: ни одно нажатие не ушло в «кнопка устарела», на последний шаг бот ответил.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Iterator, Mapping, Sequence

import pytest

from awgbot.bot import show
from awgbot.bot.agent import SELF, acting
from awgbot.bot.gateways import present
from awgbot.bot.place import Place
from awgbot.bot.store import Db, nav
from awgbot.render import chat as chat_words
from tests5.kit import FakeClock

from . import checks
from .agent import ZONE, Agent, down, up
from .bot import StandBot, connect
from .host import ServerHost
from .tape import Record, Tape, serialize
from .world import ADMIN, PERSON, World

Arg = str | Callable[[], str]
WorldFn = Callable[[World], Awaitable[None]]


@dataclass(frozen=True)
class Doc:
    """Файл от человека: имя, как его показывает Telegram, и байты."""
    name: str
    body: bytes | Callable[[], bytes]


@dataclass(frozen=True)
class Act:
    """Событие без человека: заголовок шага ленты и действие мира."""
    title: str
    run: WorldFn


@dataclass(frozen=True)
class On:
    """Нажатие под сообщением бота, которое не живое меню: данные кнопки и номер Tg сообщения — по стенду."""
    data: Arg
    under: Callable[["Stand"], int]


Step = tuple[str, Arg | Doc | Act | On]
PEERS = {ADMIN: "админ"}               # подписи чужих чатов в ленте
OTHER = "in:"                        # вид шага другого чата: «in:<чат>:<вид>»
ZONE_LABELS = {ZONE: {"UTC+5"}, "Etc/UTC": {"UTC"}, "Asia/Kolkata": {"UTC+5:30"}}   # пояс показа стенда → метки времени эталонов


def start(payload: Arg = "") -> Step:
    return ("start", payload)


def press(data: Arg) -> Step:
    return ("press", data)


def press_on(data: Arg, under: Callable[["Stand"], int]) -> Step:
    return ("press", On(data, under))


def text(said: Arg) -> Step:
    return ("text", said)


def file(name: str, body: bytes | Callable[[], bytes]) -> Step:
    return ("file", Doc(name, body))


def call(title: str, run: WorldFn) -> Step:
    return ("call", Act(title, run))


def elsewhere(chat: int, step: Step) -> Step:
    """Шаг человека другого чата (`chat`): его ответы в ленту снимка не идут, а то, что его действие выпустило в
    чат снимка (уведомление), — идёт; в подготовке — мир, меняющийся, пока человек снимка вводит."""
    return (f"{OTHER}{int(chat)}:{step[0]}", step[1])


@dataclass(frozen=True)
class Shot:
    id: str
    role: str                                   # файл эталонов: admin, client, guest, gateway
    steps: tuple[Step, ...]
    world: WorldFn | None = None
    title: str = ""
    me: int = PERSON                            # чат снимка
    signs: tuple[tuple[int, str, str], ...] = ()  # (чат, имя, короткое имя) аккаунтов людей
    ready: tuple[Step, ...] = ()                # шаги до начала ленты
    zone: str = ZONE                            # пояс показа стенда
    # законное по макету экрана: длинные подписи в ряду из двух и больше; строки со временем без метки пояса
    labels: frozenset[str] = frozenset()
    times: frozenset[str] = frozenset()


@dataclass
class Stand:
    agent: Agent
    bot: StandBot
    world: World


@contextlib.asynccontextmanager
async def stand(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sockdir: str, *,
                model: ServerHost | None = None, zone: str = ZONE,
                nets: Mapping[str, Any] | None = None) -> AsyncIterator[Stand]:
    """Роль сервера, слушатель, бот на нём и мир над тем же соединением; `nets` — сетевые порты сборок по имени модуля
    (`kit/agent.up`): мир достаёт их из `agent.nets`."""
    clock = FakeClock()
    agent = await up(tmp_path, monkeypatch, sockdir, clock=clock, model=model, zone=zone, nets=nets)
    try:
        bot = await connect(agent.path, tmp_path, clock)
        try:
            yield Stand(agent, bot, World(agent, bot.link, clock))
        finally:
            await bot.close()
    finally:
        await down(agent)


async def _step(s: Stand, tape: Tape | None, chat: int, kind: str, given: Arg | Doc | Act | On) -> None:
    """Шаг человека; без ленты — шаг до её начала (в ленту не пишется)."""
    if isinstance(given, On):
        data, mid = given.data() if callable(given.data) else given.data, given.under(s)
        if tape is not None:
            tape.step(f"> press {data}", pressed=mid)
        await s.bot.press(chat, data, mid)
        await s.bot.deliver()
        return
    if isinstance(given, Act):
        if tape is not None:
            tape.step(f"> call {given.title}")
        await given.run(s.world)
        await s.bot.deliver()
        return
    if isinstance(given, Doc):
        msg = s.bot.tg.sends(chat, given.name, given.body() if callable(given.body) else given.body)
        if tape is not None:
            tape.step(f"> file {given.name}", person=msg.message_id)
        await s.bot.send(msg)
        await s.bot.deliver()
        return
    if kind.startswith(OTHER):
        other, inner = kind[len(OTHER):].split(":", 1)
        if tape is None:
            await _step(s, None, int(other), inner, given)
            return
        said = given() if callable(given) else given
        header = f"> {PEERS.get(int(other), f'tg {other}')}: {inner} {said}"
        if inner != "text":
            tape.step(header)
            await _step(s, None, int(other), inner, given)
            return
        # сообщение человека другого чата берёт номер Tg не отправкой бота — лента должна его знать
        msg = s.bot.message(int(other), said)
        tape.step(header, person=msg.message_id)
        await s.bot.send(msg)
        await s.bot.deliver()
        return
    arg = given() if callable(given) else given
    if kind == "press":
        mid = s.bot.live(chat)
        if tape is not None:
            tape.step(f"> press {arg}", pressed=mid)
        await s.bot.press(chat, arg, mid)
        await s.bot.deliver()
        return
    said = ("/start" + (f" {arg}" if arg else "")) if kind == "start" else arg
    assert kind in ("start", "text"), kind
    msg = s.bot.message(chat, said)
    if tape is not None:
        tape.step(f"> {said}" if kind == "start" else f"> text «{arg}»", person=msg.message_id)
    await s.bot.send(msg)
    await s.bot.deliver()


def problems(shot: Shot, rec: Record) -> list[str]:
    out = checks.problems(shot.id, rec, shot.labels)
    timed, used = checks.time_problems(shot.id, rec, shot.times, ZONE_LABELS[shot.zone])
    paged, used_too = checks.page_problems(shot.id, rec, viewer=shot.role != "admin", times=shot.times)
    out += timed + paged
    idle = sorted((shot.labels - checks.long_labels(rec)) | (shot.times - used - used_too))
    if idle:
        out.append(f"{shot.id}: исключение больше не нужно — {idle}")
    out += checks.listmsg_problems(shot.id, rec)
    stale = [c.head for c in rec.everything if c.toast == chat_words.STALE_MENU]
    if stale:
        out.append(f"{shot.id}: нажатие ушло в «кнопка устарела» — {stale}")
    if not rec.calls:
        out.append(f"{shot.id}: на последний шаг бот не ответил")
    return out


def _content(db: Db, chat: int) -> list[int]:
    """Служебные сообщения диалога, учтённые ботом, — в порядке выдачи (чтение, без снятия)."""
    with db.read() as cur:
        return [int(r[0]) for r in cur.execute(
            "SELECT message_id FROM ui_content WHERE chat_id = ? ORDER BY rowid", (chat,))]


def known_of(content: Sequence[int], live: int | None, seen: int | None) -> tuple[int, ...]:
    """Номера ленты, известные до шага, когда подготовка кончилась вводом под открытым диалогом: первым — меню,
    которое стенд видел живым после последнего нажатия подготовки, остальные служебные (`content` — порядок выдачи
    у бота) — следом; диалога нет — пусто. Живое меню бота (`live`) номера не задаёт: иначе нумерация подстроилась
    бы под бота, назначившего живым не то сообщение, и эталон этого бы не увидел. Расхождение — провал снимка."""
    if not content:
        return ()
    if seen is None:
        return tuple(content)
    assert live == seen, (f"живое меню бота — сообщение {live}, а нажатие подготовки открыло {seen}: бот считает "
                          "живым не то меню, которое видит человек")
    return (seen,) + tuple(m for m in content if m != seen)


async def _prepared_seen(s: Stand) -> None:
    """Мир подготовки — «было давно»: события администратору, выпущенные им и не доставленные ботом до ленты
    (адресат ещё не писал боту — правило «диалог открыт»), администратор видел тогда же. Они закрываются
    подтверждением очереди до ленты, иначе кадр получил бы чужое ему сообщение."""
    q = s.world.inner("notify.eventq")
    # все ждущие строки администратору, без правила «диалог открыт»: так их отдаёт только `forward`
    seqs = [e.seq for e in await asyncio.to_thread(q.forward)]
    if seqs:
        await asyncio.to_thread(q.ack, "cli", seqs)


@contextlib.contextmanager
def _lost() -> Iterator[list[str]]:
    """Итоги, которых показ не сказал никак (`show.LOST`): в ленте их нет, и эталон о потере молчал бы."""
    lines: list[str] = []
    ear = logging.Handler()
    ear.emit = lambda rec: lines.append(rec.getMessage()) if show.LOST in rec.getMessage() else None  # type: ignore[method-assign]
    show.log.addHandler(ear)
    try:
        yield lines
    finally:
        show.log.removeHandler(ear)


async def run(shot: Shot, s: Stand) -> Record:
    """Мир, шаги, запись последнего шага; нарушения проверок — провал."""
    for chat, name, handle in shot.signs:
        s.bot.sign(chat, name, handle)
    if shot.world is not None:
        await shot.world(s.world)
    with acting(SELF):                            # шлюзы мира появились мимо бота: он узнал бы о них на привете агента
        await present.look(s.bot.link, s.bot.db)
    s.bot.gate.forget()
    await s.bot.deliver()
    await _prepared_seen(s)
    seen: int | None = None                       # меню, открытое последним нажатием подготовки, — как видит стенд
    own = [kind for kind, _ in shot.ready if not kind.startswith(OTHER)]
    for kind, arg in shot.ready:
        await _step(s, None, shot.me, kind, arg)
        if kind == "press":
            seen = s.bot.live(shot.me)
    last = own[-1] if own else None              # шаг другого чата меню снимка не открывает
    menu = seen if last == "press" else None
    known: tuple[int, ...] = ()
    if last == "text":
        known = known_of(await s.bot.db.run(_content, shot.me), await s.bot.db.run(nav.live, Place(shot.me)), seen)
    tape = Tape(s.bot.tg, shot.me, PEERS, menu=menu, known=known)
    with _lost() as lost:
        for kind, arg in shot.steps:
            await _step(s, tape, shot.me, kind, arg)
    rec = tape.record()
    found = problems(shot, rec) + [f"{shot.id}: {line}" for line in lost]
    assert not found, "\n".join(found)
    return rec


async def take(shot: Shot, s: Stand) -> str:
    """Блок эталона снимка."""
    return serialize(shot.id, shot.title, await run(shot, s))


__all__ = ["Act", "Arg", "Doc", "OTHER", "On", "PEERS", "Shot", "Stand", "Step", "WorldFn", "ZONE_LABELS", "call", "elsewhere",
           "file", "known_of", "press", "press_on", "problems", "run", "stand", "start", "take", "text"]
