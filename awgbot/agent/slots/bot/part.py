"""part.py — часть бота шлюза (`_ports.BotPart`): токен по номеру слота, кто бот.

Новый токен (`bot_put`) сверяется: форма; номер в токене и номер, который назвал мессенджер (`me`, его спрашивает
вызывающий; без него бот сверяется по номеру в токене); не бот сервера AWG; не бот другого шлюза — по номеру в его
токене и по имени, и не бот токена, введённого к заявке другого номера, пока тот что-то значит (его держит заявка либо
он ждёт переноса; хвост — нет). Записан — отметка «введён на сервере», документ слота пересчитан и уходит сейчас
(шлюзу чужой линии — когда он придёт с линией сервера). Ввод токена слота при заявке номера, код по которой не принят,
снимает токен заявки и её отметку ввода: последний ввод побеждает.

Токен при подключении командой (`join_bot_put`) — только к заявке до кода (или до команды); проверяется так же и
пишется вторым именем — секретом заявки номера; секрет слота, отметка «введён» и память о боте слота не трогаются: до
верного кода слот остаётся на прежнем боте, и отмена или срок заявки ничего возвращать не должны. Номер держит
отметка части сопряжения (`JoinPart.bot_hold`, в ней же память о боте токена) — не дольше срока заявки от ввода,
иначе секрет заявки — хвост. Верный код ставит отметку «введён» по токену заявки (`after_code`, в транзакции
принятия), после коммита токен заявки переносится в секрет слота (`carry`); обрыв между ними доводит шаг старта и
такт хвостов (`_tails.sweep`), а до переноса раздел `bot` не уходит: `pushed` сверяет отметку с секретом слота.

Записи файла секретов и решения по ним — под замком переходов (`live.lock`): такт хвостов, верный код, ввод токена и
перенос не застают друг друга посреди шага. Проход, сверяющий несколько номеров, читает файл один раз (`token.load`).
"""
from __future__ import annotations

import logging
from functools import partial
from typing import Final

from awgbot.agent.channels.telegram.model import BotIdentity
from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.bot import identity as ident
from awgbot.agent.slots.bot import token as tok
from awgbot.agent.slots.model import JOINED, SLOTS_MAX, Bot as BotView, BotPut, SlotId
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto.errors import ApiError
from awgbot.proto.types import BotToken

log = logging.getLogger("awgbot.agent.slots")

_OPEN: Final = ("waiting", "connected")                  # заявка до кода: её токен ещё не токен слота


def check(ctx: Ctx, slot: int, token: str, me: BotIdentity | None, tokens: tok.Tokens) -> bool:
    """Годится ли токен слоту (`tokens` — файл секретов, прочитанный вызывающим под замком); нет —
    `failed{why: bot}`. Ответ — бот сменился (прежний токен другого бота либо прежнее имя другое)."""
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
        other = tok.of(tokens, row.id)
        who = ident.of_token(ctx, row.id, other)
        if (other and tok.head(other) == bot) or (name and who is not None and who.handle.lower() == name):
            raise tok.bad("taken")
    for n in range(1, SLOTS_MAX + 1):
        other = tok.join_of(tokens, n) if n != int(slot) else ""
        if not other or tok.head(other) != bot:
            continue
        # токен заявки другого номера, который ещё станет токеном слота, — тот же бот: после её кода два агента
        # делили бы один бот. Хвост (не держит заявка, не ждёт переноса) никому не уедет — его снимет такт
        if ctx.parts.join.bot_held(SlotId(n)) or due(ctx, n, other):
            raise tok.bad("taken")
    old = tok.of(tokens, slot)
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
        token = tok.read(c, slot)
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
            tokens = tok.loaded(c)
            new_bot = check(c, slot, text, me, tokens)
            tok.put(c, slot, text)
            with c.store.tx():
                tok.mark(c, slot, text)
                if me is not None:
                    ident.remember(c, slot, text, me)
                superseded = c.parts.join.bot_unhold(slot)
            if superseded and tok.join_of(tokens, slot):
                # отметка ввода уже снята в базе: секрет заявки без неё — хвост, и верный код его не возьмёт
                # (`code_token`), так что неудача здесь только откладывает уборку до такта
                try:
                    tok.join_drop(c, slot)
                except OSError as e:
                    log.warning("slots: токен бота заявки слота %s после ввода токена слота не убран: %s", slot, e)
        log.info("slots: токен бота шлюза слота %s записан%s", slot, " (другой бот)" if new_bot else "")
        self._document(slot)
        return BotPut(new_bot=new_bot, online=c.parts.channel.channel_alive(slot))

    def join_bot_put(self, slot: SlotId, token: BotToken, me: BotIdentity | None) -> None:
        c = self._ctx
        if not tok.in_range(slot):
            raise _slot.no_slot()
        text = str(token).strip()
        with c.live.lock:
            # замок записи базы — до файла: занятая база отказывает раньше, чем секрет заявки сменится
            with c.store.tx(immediate=True):
                head = c.store.state.join_head(int(slot))
                if head is not None and head.state not in _OPEN:
                    # код уже введён: к этой заявке токен не уехал бы, а через срок отметки стал бы хвостом
                    raise ApiError("failed", {"why": JOINED})
                tokens = tok.loaded(c)
                check(c, slot, text, me, tokens)
                tok.put(c, slot, text, join=True)
                # откат отметки (в теле или на коммите) — секрет заявки назад: новый токен без своей отметки при
                # открытой заявке уехал бы шлюзу после кода
                c.store.after_rollback(partial(_restore, c, slot, tok.join_of(tokens, slot)))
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

    def join_ready(self, slot: SlotId, held: bool) -> None:
        tokens = tok.loaded(self._ctx)
        if not (held and tok.join_of(tokens, slot)) and not tok.of(tokens, slot):
            raise tok.bad("absent")

    def code_token(self, slot: SlotId) -> tuple[str, bool]:
        return code_token(self._ctx, slot)

    def after_code(self, slot: SlotId, token: str, me: Json) -> None:
        after_code(self._ctx, slot, token, me)

    def carry_due(self, slot: SlotId, token: str) -> bool:
        return due(self._ctx, slot, token)

    def carry(self, slot: SlotId, token: str = "") -> bool:
        return carry(self._ctx, slot, token)

    def _document(self, slot: SlotId) -> None:
        """Документ с новым токеном — шлюзу сейчас, без ожидания такта."""
        c = self._ctx
        _slot.later("документ после смены бота", lambda: _touch(c, slot))


def _touch(ctx: Ctx, slot: SlotId) -> None:
    ctx.parts.cfg.settle_deliver(slot)


def _restore(ctx: Ctx, slot: int, old: str) -> None:
    if old:
        tok.put(ctx, slot, old, join=True)
    else:
        tok.join_drop(ctx, slot)


def code_token(ctx: Ctx, slot: int) -> tuple[str, bool]:
    """Токен, который поедет шлюзу после верного кода, и токен ли это заявки: введённый к заявке (секрет заявки при её
    отметке ввода — без отметки он хвост), нет — стоящий у слота, нет — пусто. Одно чтение файла;
    не читается — `failed{bot: refused}`: код ещё не принят, ничего не заведено. Пусто — принятие отказывает
    (`failed{bot: absent}`, шлюз без бота не подключается)."""
    tokens = tok.loaded(ctx)
    view = ctx.parts.join.join(SlotId(int(slot)))
    join = tok.join_of(tokens, slot) if view is not None and view.bot_token else ""
    return (join, True) if join else (tok.of(tokens, slot), False)


def after_code(ctx: Ctx, slot: int, token: str, me: Json) -> None:
    """Верный код (в транзакции принятия, `token` — из `code_token`): токен есть — отметка «введён» по нему, память
    о боте токена заявки (`me` записи) — памятью слота; нет — ничего."""
    if token:
        tok.mark(ctx, slot, token)
        ident.keep(ctx, slot, token, me)


def due(ctx: Ctx, slot: int, token: str) -> bool:
    """Токен заявки `token` (прочитан вызывающим) ждёт переноса в секрет слота: отметка «введён» — его отпечаток,
    заявки до кода нет."""
    if not token or not tok.pushed(ctx, slot, token):
        return False
    head = ctx.store.state.join_head(int(slot))
    return head is None or head.state not in _OPEN


def carry(ctx: Ctx, slot: int, token: str = "") -> bool:
    """Перенос, если он положен (`due`): секрет слота := `token` — ровно тот токен заявки, что сверил вызывающий под
    этим же замком (пусто — прочесть и сверить здесь), затем секрет заявки прочь — повтор безопасен. Ответ —
    перенесено. Отказ файла секретов — строка журнала: повторят шаг старта и такт хвостов."""
    with ctx.live.lock:
        try:
            token = token or tok.join_get(ctx, slot)
            if not due(ctx, slot, token):
                return False
            tok.put(ctx, slot, token)
            tok.join_drop(ctx, slot)
        except (OSError, ValueError, ApiError) as e:
            if ctx.live.tell_once(f"{slot}:bot_carry:{type(e).__name__}"):
                log.warning("slots: токен бота заявки слота %s не перенесён в секрет слота: %s", slot,
                            e.data.get("bot") if isinstance(e, ApiError) else type(e).__name__)
            return False
    log.info("slots: токен бота заявки слота %s стал токеном слота", slot)
    return True


__all__ = ["Bot", "after_code", "carry", "check", "code_token", "due"]
