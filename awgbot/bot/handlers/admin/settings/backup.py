"""backup.py — «💾 Бэкапы»: автокопия раз в месяц, её день и час, куда она уходит, ключевая фраза и шлюзы, чьи
настройки в копии не свежие.

Без ключевой фразы копий нет вовсе: экран говорит только это и предлагает одно — задать фразу. Со фразой день, час и
канал видны, пока автокопия включена. «На e-mail» без подключённого ящика владелец ключа не пишет — вместо отказа
вопрос «подключить ящик?».

День и час — одна строка на два ключа. Час пишется после дня; час не записался — день возвращается прежним: расписание
не остаётся наполовину новым. Исход неизвестен — день мог и записаться вместе с часом, его не трогаем.

Строки шлюзов — только с отклонением; имена — перечнем слотов, «был на связи» — каналом, и только у тех, кто не на
связи, одной пачкой. Отклонений нет — слоты не читаются.
"""
from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from awgbot.agent.backups import api as backups_api
from awgbot.agent.backups.model import CHANNEL, DAY, ENABLED, HOUR, BackupsState, SlotRow
from awgbot.agent.notify.mail.model import NO_MAILBOX
from awgbot.agent.settings.model import Setting
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from awgbot.bot import errors, screens
from awgbot.bot.agent import Link
from awgbot.bot.handlers.admin.settings import common
from awgbot.bot.inputs import parse_uint
from awgbot.bot.keyboards.settings import backup as kb
from awgbot.bot.keyboards.settings import mailbox, phrase
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.bot.reads import batch_ok
from awgbot.bot.settings import section, values
from awgbot.bot.settings.values import Values
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.settings import backup as words
from awgbot.render.settings import mailbox as mailbox_words
from awgbot.render.settings import phrase as phrase_words
from awgbot.render.settings import terms

log = logging.getLogger(__name__)
SEC: Final = sections.BACKUPS
CHANNELS: Final = frozenset({"telegram", "email"})


@dataclass(frozen=True)
class Seen:
    """`slots` — строки перечня слотов с отклонением по номеру; `seen_at` — когда был на связи шлюз не на связи
    (`None` — не узнать)."""
    v: Values
    state: BackupsState
    slots: Mapping[int, Slot] = field(default_factory=dict)
    seen_at: Mapping[int, Moment | None] = field(default_factory=dict)


async def _seen(link: Link) -> Seen:
    v, state = batch_ok(await link.batch(values.call(link, ENABLED, DAY, HOUR),
                                         link.of(backups_api.Api, "backups").state.call()), "")
    if not state.encryption or not state.slots:
        return Seen(Values(v), state)
    gone = [int(r.slot) for r in state.slots if r.state == "offline"]
    slots = link.of(slots_api.Api, "slots")
    listed, *channels = batch_ok(await link.batch(slots.list.call(), *(slots.channel.call(n) for n in gone)), "")
    return Seen(Values(v), state, {int(s.id): s for s in listed},
                {n: c.seen_at for n, c in zip(gone, channels)})


def _gateway(s: Seen, row: SlotRow, clock: Clock) -> tuple[str, str] | None:
    """Строка шлюза; слота уже нет в перечне (снят между чтениями) — строки нет."""
    n = int(row.slot)
    slot = s.slots.get(n)
    if slot is None:
        return None
    label = words.gateway(kb.gateway(str(slot.name), n), str(slot.label))
    if row.state == "outdated":
        return label, words.OUTDATED
    if row.state == "waiting":
        return label, words.WAITING
    seen, keep = s.seen_at.get(n), row.keep_at
    return label, words.offline("" if seen is None else clock.dt_bare(seen), "" if keep is None else clock.dt_bare(keep))


def _parts(s: Seen, gateways: bool, clock: Clock) -> screens.Parts:
    if not s.state.encryption:
        return (terms.page(sections.path(), terms.BACKUPS, (), words.NOTE,
                           tail=words.no_phrase(s.state.has_slots) + phrase.set_phrase()), common.under(gateways))
    v, on = s.v, s.v.on(ENABLED)
    rows = [(words.AUTO, sections.switch(SEC, ENABLED, on))]
    if on:
        mail = s.state.channel == "email"
        other = sections.picks(SEC, CHANNEL, *((words.TO_CHAT, "telegram") if mail else (words.TO_MAIL, "email")))
        where = f"{words.TO_MAIL if mail else words.TO_CHAT} · {other}"
        rows += [(words.WHEN, sections.value(SEC, DAY, words.when(v.num(DAY), v.num(HOUR)))), (terms.COPIES_WHERE, where)]
    rows.append((phrase_words.PHRASE, f"{phrase_words.PHRASE_SET} · {phrase.door(terms.CHANGE)}"))
    rows += [one for one in (_gateway(s, r, clock) for r in s.state.slots) if one is not None]
    return (terms.page(sections.path(), terms.BACKUPS, rows, words.NOTE, tail=kb.make_now() + words.RESTORE),
            common.under(gateways))


# ── день и час ───────────────────────────────────────────────────────────────
def _within(word: str, s: Setting[int]) -> int:
    got = parse_uint(word, s.limits.lo or 0, s.limits.hi)
    if got is None:
        raise section.Bad(words.WHEN_BAD)
    return got


def _when(text: str) -> tuple[int, int]:
    """«5 3» — день месяца и час в границах объявления ключей."""
    parts = text.split()
    if len(parts) != 2:
        raise section.Bad(words.WHEN_BAD)
    return _within(parts[0], DAY), _within(parts[1], HOUR)


async def _put_when(link: Link, _ref: int, when: tuple[int, int]) -> None:
    before = (await values.read(link, DAY)).num(DAY)
    await values.put(link, DAY, str(when[0]))
    try:
        await values.put(link, HOUR, str(when[1]))
    except RemoteError as e:
        if errors.unsure(e) is None:                       # исход неизвестен — час мог и записаться
            try:
                await values.put(link, DAY, str(before))
            except RemoteError as back:
                log.warning("день автокопии не возвращён к прежнему: %s %s", back.name, dict(back.data))
        raise


def _no_mailbox() -> section.Blocks:
    return *mailbox_words.ask(mailbox_words.FOR_COPIES), mailbox.answers(SEC)


section.declare(section.Section(
    SEC, sections.kind(SEC), _seen, _parts, dated=True,
    toggles=(section.Toggle(ENABLED, words.AUTO, said=words.AUTO_SAID),),
    fields=(section.Field(DAY, words.WHEN, lambda s, _clock: terms.ask(words.WHEN_ASK, words.when(s.v.num(DAY), s.v.num(HOUR)),
                                                                       words.WHEN_HINT), _when, _put_when),),
    picks=(section.Pick(CHANNEL, terms.COPIES_WHERE, CHANNELS, lambda _was, now: words.channel_said(now),
                        asks={NO_MAILBOX: _no_mailbox}),)))
