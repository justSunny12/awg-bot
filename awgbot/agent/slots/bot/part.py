"""part.py — часть бота шлюза (`_ports.BotPart`): токен по номеру слота, кто бот.

Новый токен (`bot_put`) сверяется: форма; номер в токене и номер, который назвал мессенджер (`me`, его спрашивает
вызывающий; без него бот сверяется по номеру в токене); не бот сервера AWG; не бот другого шлюза — по номеру в его
токене и по имени, и не бот, введённый к заявке другого номера. Записан — отметка «введён на сервере», документ слота
пересчитан и уходит сейчас (шлюзу чужой линии — когда он придёт с линией сервера).

Токен при подключении командой (`join_bot_put`) проверяется так же и пишется вторым именем — секретом заявки номера;
секрет слота, отметка «введён» и память о боте слота не трогаются: до верного кода слот остаётся на прежнем боте, и
отмена или срок заявки ничего возвращать не должны. Номер держит отметка части сопряжения (`JoinPart.bot_hold`,
в ней же память о боте токена) — не дольше срока заявки от ввода, иначе секрет заявки — хвост. Верный код ставит
отметку «введён» по токену заявки (`after_code`, в транзакции принятия), после коммита токен заявки переносится в
секрет слота (`carry`); обрыв между ними доводит шаг старта и такт хвостов (`_tails.sweep`), а до переноса раздел
`bot` не уходит: `pushed` сверяет отметку с секретом слота.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.channels.telegram.model import BotIdentity
from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.bot import identity as ident
from awgbot.agent.slots.bot import token as tok
from awgbot.agent.slots.model import SLOTS_MAX, Bot as BotView, BotPut, BotToken, SlotId
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.slots")

_OPEN: Final = ("waiting", "connected")                  # заявка до кода: её токен ещё не токен слота


def check(ctx: Ctx, slot: int, token: str, me: BotIdentity | None) -> bool:
    """Годится ли токен слоту; нет — `failed{why: bot}` (файл секретов не читается — `bot: refused`). Ответ — бот
    сменился (прежний токен другого бота либо прежнее имя другое)."""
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
        other = tok.read(ctx, row.id)
        who = ident.of_token(ctx, row.id, other)
        if (other and tok.head(other) == bot) or (name and who is not None and who.handle.lower() == name):
            raise tok.bad("taken")
    for n in range(1, SLOTS_MAX + 1):
        # токен заявки другого номера — тот же бот: после её кода два агента делили бы один бот
        other = tok.read(ctx, n, join=True) if n != int(slot) else ""
        if other and tok.head(other) == bot:
            raise tok.bad("taken")
    old = tok.read(ctx, slot)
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
            # секрет — до отметки: такт хвостов под тем же замком не застанет отметку без секрета, а секрет без
            # отметки — только если запись отметки откатилась (тогда он и есть хвост)
            tok.put(c, slot, text, join=True)
            with c.store.tx():
                c.parts.join.bot_hold(slot, ident.memo(text, me) if me is not None else None)
        log.info("slots: токен бота к заявке слота %s записан", slot)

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

    def code_token(self, slot: SlotId) -> str:
        return code_token(self._ctx, slot)

    def after_code(self, slot: SlotId, token: str, me: Json) -> None:
        after_code(self._ctx, slot, token, me)

    def carry_due(self, slot: SlotId) -> bool:
        return carry_due(self._ctx, slot)

    def carry(self, slot: SlotId) -> bool:
        return carry(self._ctx, slot)

    def _document(self, slot: SlotId) -> None:
        """Документ с новым токеном — шлюзу сейчас, без ожидания такта."""
        c = self._ctx
        _slot.later("документ после смены бота", lambda: _touch(c, slot))


def _touch(ctx: Ctx, slot: SlotId) -> None:
    ctx.parts.cfg.settle(slot)
    ctx.parts.cfg.deliver(slot)


def code_token(ctx: Ctx, slot: int) -> str:
    """Токен, который поедет шлюзу после верного кода: введённый к заявке, нет — стоящий у слота, нет — пусто (шлюз
    ждёт токен). Файл секретов не читается — `failed{bot: refused}`: код ещё не принят, ничего не заведено."""
    return tok.read(ctx, slot, join=True) or tok.read(ctx, slot)


def after_code(ctx: Ctx, slot: int, token: str, me: Json) -> None:
    """Верный код (в транзакции принятия, `token` — из `code_token`): токен есть — отметка «введён» по нему, память
    о боте токена заявки (`me` записи) — памятью слота; нет — ничего."""
    if token:
        tok.mark(ctx, slot, token)
        ident.keep(ctx, slot, token, me)


def carry_due(ctx: Ctx, slot: int) -> bool:
    """Токен заявки ждёт переноса в секрет слота: он есть, отметка «введён» — его отпечаток, заявки до кода нет.
    Файл секретов не читается — `False` (строка журнала у вызывающего такта): «не узнать» — не «пора»."""
    try:
        token = tok.join_get(ctx, slot)
    except (OSError, ValueError):
        return False
    if not token or not tok.pushed(ctx, slot, token):
        return False
    view = ctx.parts.join.join(SlotId(int(slot)))
    return view is None or view.state not in _OPEN


def carry(ctx: Ctx, slot: int) -> bool:
    """Перенос, если он положен (`carry_due`): секрет слота := секрет заявки, затем секрет заявки прочь — повтор
    безопасен. Ответ — перенесено. Отказ файла секретов — строка журнала: повторят шаг старта и такт хвостов."""
    if not carry_due(ctx, slot):
        return False
    try:
        tok.put(ctx, slot, tok.join_get(ctx, slot))
        tok.join_drop(ctx, slot)
    except (OSError, ValueError, ApiError) as e:
        if ctx.live.tell_once(f"{slot}:bot_carry:{type(e).__name__}"):
            log.warning("slots: токен бота заявки слота %s не перенесён в секрет слота: %s", slot,
                        e.data.get("bot") if isinstance(e, ApiError) else type(e).__name__)
        return False
    log.info("slots: токен бота заявки слота %s стал токеном слота", slot)
    return True


__all__ = ["Bot", "after_code", "carry", "carry_due", "check", "code_token"]
