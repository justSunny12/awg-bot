"""joincode.py — код с экрана шлюза агенту и исход словами: чем станет сообщение подключения.

Не тот код, не та форма, отказ после кода, «шлюз ещё без кода» — причина над приглашением: код можно прислать снова; верный
код, конец попыток и срок — итог (его же скажет строка хода). Исход неизвестен — «не вышло» не говорится.
"""
from __future__ import annotations

from typing import Any

from awgbot.agent.slots.model import Join, JoinVerdict
from awgbot.bot import errors
from awgbot.bot.agent import Link
from awgbot.bot.gateways import joining, present
from awgbot.bot.keyboards.gateways import joining as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.gateways import joining as words
from awgbot.render.textfmt import rich


async def send(link: Link, db: Db, clock: Clock, data: dict[str, Any], join: Join, code: str) -> str:
    """Код — агенту; ответ — сообщение подключения с исходом."""
    try:
        verdict = await joining.slots(link).join_code(int(join.slot), join.id, code)
    except RemoteError as e:
        unsure = errors.unsure(e)
        if unsure is not None:
            errors.note(e, unsure)
            return await _unknown(link, join, clock, errors.line(unsure))
        said = _refusal(e)
        if said is None:
            raise
        return _again(join, clock, said)
    if verdict.result == "ok":
        await present.changed(link, db, data)
    return _outcome(verdict, verdict.join or join, clock)


def _again(join: Join, clock: Clock, said: str) -> str:
    """Причина над приглашением: код можно прислать снова."""
    return joining.asked(join, joining.step(join, clock.tz, clock.now), words.warned(said))


def _refusal(e: RemoteError) -> str | None:
    """Отказ после кода словами: код можно прислать снова; кода в таблице нет — `None`."""
    why = errors.why(e)
    if why == "device":
        return words.DEVICE.get(str(e.data.get("device") or ""), words.DEVICE["busy"])
    if why == "address_busy":
        return words.ADDRESS_BUSY
    if e.name == "busy" and e.data.get("why") == "restart":
        return words.RESTART
    kind = errors.kind_of(e)
    return errors.said(kind) if kind in ("host", "host_busy", "agent") else None


async def _unknown(link: Link, join: Join, clock: Clock, said: str) -> str:
    """Исход кода неизвестен: заявка перечитана, и приглашение с отменой остаётся на сообщении — отменить больше негде. Не
    перечиталась — одна отмена; заявки уже нет или код принят — одна строка: итог скажет ход."""
    try:
        now = await joining.mine(link, int(join.slot), join.id)
        text = None if now is None else await joining.view(link, now, joining.step(now, clock.tz, clock.now))
        return rich.para(said) if text is None else rich.para(said) + text
    except RemoteError as e:
        errors.note(e, errors.kind_of(e))
        return joining.brief(join, said) + kb.main(int(join.slot), join.id, joining.replacing(join))


def _outcome(verdict: JoinVerdict, join: Join, clock: Clock) -> str:
    """Исход словами: верный — «подключаю»; попытки кончились, срок — по виду заявки; прочее — причиной над приглашением."""
    name, slot = join.name, int(join.slot)
    if verdict.result == "ok":
        return words.accepted(name, slot)
    if verdict.result in ("refused", "expired"):
        close = "code" if verdict.result == "refused" else "expired"
        return joining.ended(close, name, slot if joining.replacing(join) else 0)
    if verdict.result == "gone":
        return words.warned(words.GONE)
    said = {"format": words.FORMAT, "wrong": words.wrong(verdict.left), "wait": words.EARLY}[verdict.result]
    return _again(join, clock, said)


__all__ = ["send"]
