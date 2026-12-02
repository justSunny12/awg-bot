"""Снимок экрана: мир, шаги человека, лента последнего шага, проверки и блок эталона.

    SHOT = Shot("cl.start.cold", "client", (start(""),), title="незнакомец: /start без кода")
    block = await take(SHOT, stand)      # блок эталона «### id — заголовок» с лентой последнего шага

Шаги: `start(payload)` — `/start` с параметром ссылки или без (параметр, который выписывает мир, — функцией без
аргументов: её зовут перед шагом), `press(data)` — нажатие на живое меню (данные кнопки строкой; кнопка прежней
версии — тоже строкой), `text(…)` — сообщение человека. Печатается последний шаг. `signs` снимка — подписи
аккаунтов людей по номеру чата (имя, короткое имя), как у мира: с ними человек пишет и нажимает.
Проверки стенда сверх пределов Telegram: ни одно нажатие не ушло в «кнопка устарела», на последний шаг бот ответил.
"""
from __future__ import annotations

import contextlib
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator, Awaitable, Callable

import pytest

from awgbot.bot.store import Db, msgs
from awgbot.render import chat as chat_words
from tests5.kit import FakeClock

from . import checks
from .agent import Agent, down, up
from .bot import StandBot, connect
from .host import ServerHost
from .tape import Record, Tape, serialize
from .world import ADMIN, PERSON, World

Arg = str | Callable[[], str]
Step = tuple[str, Arg]
WorldFn = Callable[[World], Awaitable[None]]
PEERS = {ADMIN: "админ"}               # подписи чужих чатов в ленте
ZONE_LABELS = {"UTC+5"}               # пояс показа эталонов: Asia/Yekaterinburg


def start(payload: Arg = "") -> Step:
    return ("start", payload)


def press(data: str) -> Step:
    return ("press", data)


def text(said: str) -> Step:
    return ("text", said)


@dataclass(frozen=True)
class Shot:
    id: str
    role: str                                   # файл эталонов: admin, client, guest, gateway
    steps: tuple[Step, ...]
    world: WorldFn | None = None
    title: str = ""
    me: int = PERSON                            # чат снимка
    signs: tuple[tuple[int, str, str], ...] = ()  # (чат, имя, короткое имя) аккаунтов людей


@dataclass
class Stand:
    agent: Agent
    bot: StandBot
    world: World


@contextlib.asynccontextmanager
async def stand(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sockdir: str, *,
                model: ServerHost | None = None) -> AsyncIterator[Stand]:
    """Роль сервера, слушатель, бот на нём и мир над тем же соединением."""
    clock = FakeClock()
    agent = await up(tmp_path, monkeypatch, sockdir, clock=clock, model=model)
    try:
        bot = await connect(agent.path, tmp_path, clock)
        try:
            yield Stand(agent, bot, World(agent, bot.link, clock))
        finally:
            await bot.close()
    finally:
        await down(agent)


async def _step(s: Stand, tape: Tape, chat: int, kind: str, given: Arg) -> None:
    arg = given() if callable(given) else given
    if kind == "press":
        mid = s.bot.live(chat)
        tape.step(f"> press {arg}", pressed=mid)
        await s.bot.press(chat, arg, mid)
        return
    said = ("/start" + (f" {arg}" if arg else "")) if kind == "start" else arg
    assert kind in ("start", "text"), kind
    msg = s.bot.message(chat, said)
    tape.step(f"> {said}" if kind == "start" else f"> text «{arg}»", person=msg.message_id)
    await s.bot.send(msg)


def problems(shot: Shot, rec: Record) -> list[str]:
    out = checks.problems(shot.id, rec, checks.LABEL_EXCEPTIONS)
    out += checks.time_problems(shot.id, rec, checks.TIME_LABEL_EXCEPTIONS, ZONE_LABELS)[0]
    out += checks.listmsg_problems(shot.id, rec)
    stale = [c.head for c in rec.everything if c.toast == chat_words.STALE_MENU]
    if stale:
        out.append(f"{shot.id}: нажатие ушло в «кнопка устарела» — {stale}")
    if not rec.calls:
        out.append(f"{shot.id}: на последний шаг бот не ответил")
    return out


def notes_of(tape: Tape, db: Db, chat: int) -> dict[int, str]:
    """Итоги записей сообщений чата снимка в конце — номерами ленты: по ним сторож видит меню с итогом,
    погашенное целиком."""
    return {tape.number(chat, r.mid): r.note for r in msgs.all(db, chat) if r.note}


async def run(shot: Shot, s: Stand) -> Record:
    """Мир, шаги, запись последнего шага; нарушения проверок — провал."""
    for chat, name, handle in shot.signs:
        s.bot.sign(chat, name, handle)
    if shot.world is not None:
        await shot.world(s.world)
    tape = Tape(s.bot.tg, shot.me, PEERS)
    for kind, arg in shot.steps:
        await _step(s, tape, shot.me, kind, arg)
    rec = tape.record()
    rec.notes = notes_of(tape, s.bot.db, shot.me)
    found = problems(shot, rec)
    assert not found, "\n".join(found)
    return rec


async def take(shot: Shot, s: Stand) -> str:
    """Блок эталона снимка."""
    return serialize(shot.id, shot.title, await run(shot, s))


__all__ = ["Arg", "PEERS", "Shot", "Stand", "Step", "WorldFn", "ZONE_LABELS", "notes_of", "press", "problems", "run",
           "stand", "start", "take", "text"]
