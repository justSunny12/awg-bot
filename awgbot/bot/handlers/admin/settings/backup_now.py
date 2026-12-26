"""backup_now.py — «💾 Сделать сейчас»: копия по кнопке раздела «Бэкапы».

Копия снимается дольше, чем живёт ответ на нажатие: ход — сообщением под меню (`ongoing`), меню сразу снова «Бэкапы».
Канал «чат»: файл уходит документом с той же подписью и по тем же правилам, что у копии по событию (`bot/copies.py`);
дошёл — доставка отмечена, сообщение хода убрано; чат отверг файл насовсем — отмечено «отвергнута», ход говорит это.
Telegram недоступен — отметки нет: копия лежит в каталоге копий, а то, что закрыла бы её доставка, закроет следующая.
Канал «почта»: письмо ушло — ход называет ящик; не ушло — причина словами и файл в чат тем же путём.

Нет фразы, идёт подключение шлюза или смена ключей линка — это узнаёт сама копия, слова — в сообщении хода; имя шлюза
читается только при занятости. Служба хоста не отдала файлы — путь файла остаётся в журнале.

Второе нажатие, пока идёт первое, второй копии не снимает: нажатое сообщение взято (`dialog.pressing`) на всё действие.
Диалога у раздела нет — открытый ради одной кнопки погасил бы кнопки соседнего слоя, а данные диалога стирает «⬅️ В
меню», тогда как нажатие в очереди обновлений его переживает.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timezone, tzinfo
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.backups import api as backups_api
from awgbot.agent.backups.model import HOST, NO_PHRASE, Made
from awgbot.agent.slots import api as slots_api
from awgbot.bot import copies, dialog, errors, links, ongoing, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import SetCB
from awgbot.bot.events import compose, reads
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.bot.store import Db
from awgbot.bot.tg import pace as tg_pace
from awgbot.proto import events as ev
from awgbot.proto.errors import RemoteError
from awgbot.render import backup as caption_words
from awgbot.render import events as templates
from awgbot.render import remarks
from awgbot.render.settings import backup_now as words

HELD: Final = frozenset({"join", "rekey"})          # `busy{why}` копии кнопкой: подключение шлюза, смена ключей линка


@dataclass(frozen=True)
class Held:
    """Копия не снята: идёт подключение шлюза или смена ключей линка слота `slot`; `name` — пусто, когда не узнать."""
    kind: str
    slot: int
    name: str


def _backups(link: Link) -> Any:
    return link.of(backups_api.Api, "backups")


async def _make(link: Link) -> Made | Held:
    try:
        made: Made = await _backups(link).make()
        return made
    except RemoteError as e:
        kind = str(e.data.get("why") or "")
        if e.name != "busy" or kind not in HELD:
            raise
        slot = int(str(e.data.get("slot") or 0))
    try:
        listed = await link.of(slots_api.Api, "slots").list()
    except RemoteError as e:
        errors.note(e, errors.kind_of(e))            # занятость сказать и без имени
        return Held(kind, slot, "")
    return Held(kind, slot, next((str(s.name) for s in listed if int(s.id) == slot), ""))


def _refused(e: RemoteError) -> str:
    why, kind = errors.why(e), errors.kind_of(e)
    if why == NO_PHRASE:
        return words.NO_KEY
    unsure = errors.unsure(e)
    if unsure is not None or kind == "repeat":
        return errors.line(unsure or kind)           # исход неизвестен: не «не сделана», а «проверь»
    if kind == "internal":
        errors.note(e, kind)                         # отказ со своими словами `ongoing` в журнал не пишет; путь — здесь
    return words.not_made(words.HOST if why == HOST else errors.said(kind))


def _caption(made: Made, tz: tzinfo, username: str) -> str:
    c = made.caption
    marked = caption_words.copy_caption(
        str(made.made_at), [(int(g.slot), str(g.name), str(g.label)) for g in c.gateways],
        [(int(o.gateway.slot), str(o.gateway.name), str(o.seen), str(o.keep_at)) for o in c.offline],
        [(w.kind, int(w.gateway.slot), str(w.gateway.name), str(w.gateway.label)) if w.gateway is not None
         else (w.kind, 0, "", "") for w in c.why], tz=tz, partial=made.partial)
    return compose.resolve(marked, compose.screen_href(username), reads.Extras())


async def _to_chat(cb: CallbackQuery, link: Link, made: Made, data: Mapping[str, Any]) -> str | None:
    """Файл копии в чат; ответ — почему не ушёл (`None` — ушёл)."""
    bot, place, _ = show.origin(cb)
    fds = await copies.opened(link, made.names)
    if fds is None:
        return words.FILE_GONE
    clock, port = data.get("clock"), data.get("port")
    name = ev.evt_backup_partial if made.partial else ev.evt_backup_done
    try:
        text = _caption(made, clock.tz if clock is not None else timezone.utc, links.bot_name(port) if port else "")
        sent = await copies.send(bot, place, list(zip(fds, made.names)), text, templates.fallback(name), name=name,
                                 silent=False, pace=tg_pace.of(bot))
    finally:
        copies.close(fds)
    if sent.outcome in ("network", "later"):
        return words.UNREACHED
    try:
        await _backups(link).delivered(made.made_at, refused=not sent.done)
    except RemoteError as e:
        errors.note(e, errors.kind_of(e))            # исход файла уже в чате; не закрытое закроет следующая копия
    return None if sent.done else words.REFUSED


async def on_now(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    async def said(got: Made | Held) -> str | None:
        if isinstance(got, Held):
            return words.held(got.kind, got.name, got.slot)
        if got.mailed_to is not None:
            return words.mailed(str(got.mailed_to))
        try:
            why = await _to_chat(cb, link, got, data)
        except RemoteError as e:                     # копия снята, а файл не открылся: сказать, почему не в чате
            errors.note(e, errors.kind_of(e))
            why = errors.said(errors.kind_of(e))
        if got.mail_failed:
            return words.mail_failed(remarks.mail_failed("", str(got.mail_check)), why)
        return None if why is None else words.not_sent(why)
    try:
        async with dialog.pressing(state, show.origin(cb)[2]):
            await state.clear()
            await ongoing.run(cb, db, (sections.kind(sections.BACKUPS), 0), data, going=words.GOING, act=lambda: _make(link), said=said,
                              refused=_refused, state=state, link=link)
    except dialog.Taken:
        await cb.answer()                            # копия уже снимается: её ход — сообщением под меню


def make_router() -> Router:
    router = Router(name="admin.settings.backup_now")
    router.callback_query(SetCB.filter((F.sec == sections.BACKUPS) & (F.act == "do") & (F.key == sections.BACKUP_NOW)))(on_now)
    return router


__all__ = ["make_router"]
