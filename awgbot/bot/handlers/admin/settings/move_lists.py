"""move_lists.py — списки переезда под «🔧 Сервис»: «Ещё не переехали» (кто из замороженного состава не переехал),
«Успели переехать» (двойники, пережившие отмену) и «Потеряют связь» (кого отключит завершение, вызванное сейчас).

Состав, двойники и план — у `migration`; имена устройств и чьи они — той же пачкой: все записи `devices.all` (обе записи
пары: двойник, переживший отмену, людям скрыт, и среди видимых записей его нет) и профили `users.list` страницами, пока
не нашлись все, — а не чтение на строку. Устройство, пропавшее между чтениями, — без строки; профиля среди людей нет
(служебный: пир, которого сервер не заводил) — «без владельца». Устройство шлюза — со значком: в составе его помечает
сам состав, в прочих списках — запись устройства.
План завершения агент считает дольше простого чтения — в пачку его не взять, и зовут его, только пока переезд идёт, —
после внеочередного опроса: кто переехал, план судит по его отметкам.

У двойника, пережившего отмену, двери нет: людям он скрыт, а карточка устройства говорит о записи, которую видит
человек. У прочих строк устройство — дверь в карточку.

Переезд кончился, пока список висел: нажатие — окно «экран устарел»; ссылка на «Потеряют связь» (`list-migdrop` — так
её строит подтверждение завершения) — тот же экран словами «переезд не идёт». Страница списка помнится.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration.model import Member
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.bot import errors, paging, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers.admin.settings import common
from awgbot.bot.keyboards.settings import move_lists as kb
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import device_label
from awgbot.render import profile as profile_words
from awgbot.render.settings import move_lists as words

# отказы опроса перед планом, после которых план читается по прежним отметкам
_SILENT: frozenset[errors.Kind] = frozenset({"host", "host_busy", "timeout"})
# список → (шаг пути, пояснение под строками, слова пустого списка)
_WORDS: Final = {sections.PENDING: (words.PENDING, words.PENDING_NOTE, words.ALL_MOVED),
                 sections.ORPHANS: (words.ORPHANS, words.ORPHANS_NOTE, words.NO_ORPHANS),
                 kb.DROPPING: (words.DROPPING, words.DROPPING_NOTE, words.ALL_MOVED)}


@dataclass(frozen=True)
class Row:
    device: Device
    gateway: bool


@dataclass(frozen=True)
class Seen:
    rows: list[Row]
    owners: dict[int, Profile]


def _silent(e: RemoteError) -> None:
    """Опрос перед планом не удался: служба хоста молчит — план по прежним отметкам, списку есть что показать; иной
    отказ — наружу."""
    kind = errors.kind_of(e)
    if kind not in _SILENT:
        raise e
    errors.note(e, kind)


async def _seen(link: Link, key: str) -> Seen | None:
    """Строки списка `key`; `None` — переезд не идёт, а список есть только у идущего (двойники, пережившие отмену, — после
    него)."""
    mig = link.of(migration_api.Api, "migration")
    users = link.of(users_api.Api, "users")
    own = {sections.PENDING: (mig.members.call(),), sections.ORPHANS: (mig.orphans.call(),)}.get(key, ())
    got = reads.batch_ok(await link.batch(mig.state.call(), link.of(devices_api.Api, "devices").all.call(),
                                          users.list.call("name", 0, reads.PAGE), *own), "")
    if key != sections.ORPHANS and got[0].stage != "running":
        return None
    wanted: Sequence[tuple[int, bool | None]]
    if key == sections.PENDING:
        members: list[Member] = got[3]
        wanted = [(int(m.device), m.gateway) for m in members if not m.moved]
    elif key == sections.ORPHANS:
        wanted = [(int(n), None) for n in got[3]]
    else:
        try:                            # план судит, кто переехал, по отметкам последнего опроса, а сам их не освежает
            await link.of(traffic_api.Api, "traffic").poll_now()
        except RemoteError as e:
            _silent(e)
        wanted = [(int(n), None) for n in (await mig.finish_plan()).dropped]
    devices: dict[int, Device] = {int(d.id): d for d in got[1]}
    rows = [Row(d, d.gateway if gw is None else gw) for n, gw in wanted if (d := devices.get(n)) is not None]
    return Seen(rows, await reads.profiles(link, {int(r.device.profile) for r in rows}, got[2]))


def _cells(key: str, s: Seen, r: Row) -> tuple[str, str]:
    d = r.device
    label = words.device(device_label.title(d.name, keyed=d.keyed, address=str(d.address)), gateway=r.gateway)
    p = s.owners.get(int(d.profile))
    return (words.plain(label) if key == sections.ORPHANS else kb.door(label, int(d.id)),
            words.owner(None if p is None else profile_words.title(p.name, admin=p.admin)))


def _parts(key: str, s: Seen | None, place: Place | None, gateways: bool) -> screens.Parts:
    if s is None:
        return words.idle(kb.path()), common.under(gateways)
    here, note, empty = _WORDS[key]
    chunk, cur, total = paging.cut(s.rows, paging.page_of(place, kb.screen(key)))
    rows = [_cells(key, s, r) for r in chunk]
    return (words.page(kb.path(), here, rows, kb.turns(key, cur, total), note if rows else empty, count=len(s.rows),
                       at=(cur, total)), common.under(gateways))


async def _dropping(_ref: int, *, link: Link, place: Place | None = None, gateways: bool = False, **_: Any) -> screens.Parts:
    """Вид реестра «Потеряют связь» — для ссылки на список: переезд не идёт — так и сказано, а не главная."""
    return _parts(kb.DROPPING, await _seen(link, kb.DROPPING), place, gateways)


screens.register(kb.screen(kb.DROPPING), _dropping, role=ADMIN)


async def on_open(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, gateways: bool = False,
                  **_: Any) -> None:
    """Вход из «Сервиса» и листание: список на месте сообщения; переезд кончился — окно, экран как был."""
    key = callback_data.key
    seen = await _seen(link, key)
    if seen is None:
        await errors.tell(cb, words.STALE)
        return
    shown = _parts(key, seen, show.origin(cb)[1], gateways)
    await state.clear()                 # после чтений: отказ не закрывает открытый ввод, экран же не открылся
    await show.edit_nav(cb, db, *shown)
    await cb.answer()


def make_router() -> Router:
    router = Router(name="admin.settings.move_lists")
    router.callback_query(SetCB.filter((F.sec == kb.SEC) & (F.act == "do") & F.key.in_(kb.KEYS)))(on_open)
    return router


__all__ = ["make_router"]
