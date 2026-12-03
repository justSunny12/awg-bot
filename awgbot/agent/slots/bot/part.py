"""part.py — часть бота шлюза (`_ports.BotPart`): токен по номеру слота, кто бот.

Новый токен (`bot_put`) сверяется: форма; номер в токене и номер, который назвал мессенджер (`me`, его спрашивает
вызывающий; без него бот сверяется по номеру в токене); не бот сервера AWG; не бот другого шлюза — по номеру в его
токене и по имени. Записан — отметка «введён на сервере», документ слота пересчитан и уходит
сейчас (шлюзу чужой линии — когда он придёт с линией сервера). Токен при подключении командой (`join_bot_put`)
пишется номеру ещё до строки слота и проверяется так же; шлюзу его повезёт документ после верного кода
(сопряжение ставит отметку «введён»), поэтому ни этой отметки, ни доставки здесь нет; номер держит отметка части
сопряжения (`JoinPart.bot_hold`) — до выдачи команды, не дольше срока заявки, иначе токен без строки — хвост.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.channels.telegram.model import BotIdentity
from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.bot import identity as ident
from awgbot.agent.slots.bot import token as tok
from awgbot.agent.slots.model import Bot as BotView, BotPut, BotToken, SlotId

log = logging.getLogger("awgbot.agent.slots")


def check(ctx: Ctx, slot: int, token: str, me: BotIdentity | None) -> bool:
    """Годится ли токен слоту; нет — `failed{why: bot}`. Ответ — бот сменился (прежний токен другого бота либо
    прежнее имя другое)."""
    if not tok.form_ok(token):
        raise tok.bad("form")
    bot = tok.head(token)
    if me is not None and str(int(me.id)) != bot:
        raise tok.bad("refused")                          # мессенджер назвал другого бота, чем в токене
    if bot == tok.server_bot(ctx):
        raise tok.bad("server")
    name = str(me.username if me is not None else "").lower()
    for row in ctx.store.rows.all():
        if row.id == int(slot):
            continue
        other = tok.get(ctx, row.id)
        who = ident.of_token(ctx, row.id, other)
        if (other and tok.head(other) == bot) or (name and who is not None and who.handle.lower() == name):
            raise tok.bad("taken")
    old = tok.get(ctx, slot)
    if old:
        return tok.head(old) != bot
    was = ident.of_token(ctx, slot, old)
    return was is not None and bool(name) and was.handle.lower() != name


class Bot:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    def bot(self, slot: SlotId) -> BotView:
        c = self._ctx
        if not tok.in_range(slot):
            raise _slot.no_slot()
        # секрет — один раз: чтение карточки зовут на каждый слот такты копий и каналов
        token = tok.get(c, slot)
        return BotView(slot=slot, token=bool(token), identity=ident.of_token(c, slot, token),
                       token_print=tok.push_print(token) if token else "")

    def token_slots(self) -> list[SlotId]:
        c = self._ctx
        return [SlotId(r.id) for r in c.store.rows.all() if r.device and _slot.usable(c, r.id)]

    def bot_put(self, slot: SlotId, token: BotToken, me: BotIdentity | None) -> BotPut:
        c = self._ctx
        text = str(token).strip()
        with c.live.lock:
            _slot.row_of(c, slot)
            new_bot = check(c, slot, text, me)
            tok.put(c, slot, text)
            with c.store.tx():
                tok.mark(c, slot, text)
                if me is not None:
                    ident.remember(c, slot, text, me)
        log.info("slots: токен бота шлюза слота %s записан%s", slot, " (другой бот)" if new_bot else "")
        self._document(slot)
        return BotPut(new_bot=new_bot, online=c.parts.channel.channel_alive(slot))

    def join_bot_put(self, slot: SlotId, token: BotToken, me: BotIdentity | None) -> None:
        c = self._ctx
        if not tok.in_range(slot):
            raise _slot.no_slot()
        text = str(token).strip()
        with c.live.lock:
            check(c, slot, text, me)
            tok.put(c, slot, text)
            if me is not None:
                ident.remember(c, slot, text, me)
        # строки слота и заявки ещё может не быть: без отметки сопряжения токен номера — хвост, и номер ушёл бы
        # мимо выдаваемой команды
        c.parts.join.bot_hold(slot)

    def pushed(self, slot: SlotId) -> str | None:
        c = self._ctx
        try:
            token = tok.get(c, slot)
        except (OSError, KeyError, ValueError) as e:
            # единственное чтение секрета на сборку документа: его отказ не должен стать немым. Файл не в UTF-8
            # (`UnicodeDecodeError` — это `ValueError`) — тоже отказ чтения: без раздела `bot` документ едет, а
            # иначе он не ушёл бы ни одному шлюзу. Прочие исключения — ошибка кода, их не глотаем
            if c.live.tell_once(f"{slot}:bot_pushed:{e}"):
                log.warning("slots: токен бота шлюза слота %s не прочитан: %s", slot, e)
            return None
        return token if tok.pushed(c, slot, token) else None

    def after_code(self, slot: SlotId) -> None:
        after_code(self._ctx, slot)

    def _document(self, slot: SlotId) -> None:
        """Документ с новым токеном — шлюзу сейчас, без ожидания такта."""
        c = self._ctx
        _slot.later("документ после смены бота", lambda: _touch(c, slot))


def _touch(ctx: Ctx, slot: SlotId) -> None:
    ctx.parts.cfg.settle(slot)
    ctx.parts.cfg.deliver(slot)


def after_code(ctx: Ctx, slot: int) -> None:
    """Токен слота при верном коде сопряжения (в транзакции вызывающего): есть (введён при подключении или стоял) —
    отметка «введён», шлюзу его повезёт документ; нет — ничего: шлюз ждёт токен."""
    token = tok.get(ctx, slot)
    if token:
        tok.mark(ctx, slot, token)


__all__ = ["Bot", "after_code", "check"]
