"""«📢 Объявление» администратора — эталоны по целевой карте экранов на стенде двух ролей (сервер и шлюз: главная
после рассылки несёт строку доступа через шлюзы): адресаты с отметками и тумблером продления, дни пресетами и своим
числом, проверка с разметкой и без, возвраты к ответам черновика, рассылка с отчётом — одному, всем, с держателями, с недоставленными, с
продлением; хвосты отчёта снимками и текстом, когда снимок не записался.

Недоставленный в мире стенда — адресат, чья привязка писала прежнему боту: этому боту адреса не узнать, отправки ему
нет, отчёт называет его недоставленным. Отказ Telegram посреди рассылки — тесты раздела (`tests5/bot/broadcast`).

Цена ошибки: объявление уходит не тем или не всем, отчёт врёт «доставлено», подарок дней не совпадает с шапкой.
"""
from __future__ import annotations

import itertools
from datetime import timedelta
import sqlite3
from typing import Any, Awaitable, Callable

import pytest
from aiogram.types import Message, MessageEntity

from awgbot.bot.callbacks import BroadcastCB, PresetCB
from awgbot.bot.handlers.admin.broadcast import send
from awgbot.bot.store import meta, snaps
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_profiles as WP
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, Step, press, start, take, text
from tests5.bot.screens.kit.world import ADMIN
from tests5.bot.screens.kit.world_updates import Releases

KS, BR, PT, FOREVER = WP.KS, WP.BR, WP.PT, WP.FOREVER
HOLDER = 2050                                     # держатель «Ноутбука» Ксюши
SUBSCRIBERS = 30                                  # «Подписчик NN» мира хвостов отчёта: этому боту не писал ни один
OLD_BOT = 1                                       # прежний бот: привязке, писавшей ему, этот бот не напишет
MAIN = start("")
PICK, ALL, EXT, NEXT = (press(BroadcastCB(action=a).pack()) for a in ("pick", "all", "ext", "next"))
SEND, CANCEL = press(BroadcastCB(action="send").pack()), press(BroadcastCB(action="targets").pack())
CHANGE_DAYS, CHANGE_TEXT = press(BroadcastCB(action="days").pack()), press(BroadcastCB(action="text").pack())
DAYS7, OTHER = press(PresetCB(kind="bc_days", val=7).pack()), press(PresetCB(kind="bc_days", val=-1).pack())
TAGGED = "В субботу с 02:00 до 03:00 — <b>работы на сервере</b>"     # теги текстом: разметки у сообщения нет
MARKED = "В субботу — работы на сервере"                             # разметка — сущностью сообщения
BOLD = MessageEntity(type="bold", offset=12, length=17)
WORKS = "В субботу с 02:00 до 03:00 — работы на сервере"
GIFT = "Неделя в подарок — спасибо, что с нами"
THANKS = "Спасибо за терпение"
PLANNED = "Плановые работы на сервере"
BLANK = "   "
LONG = "ж" * 4100
# время в тексте администратора — его слова, а не показ бота: метки пояса у него нет
AT_NIGHT = frozenset({"В субботу с 02:00 до 03:00"})
PairWorld = Callable[[Pair], Awaitable[None]]


def tgl(n: int) -> Step:
    return press(BroadcastCB(action="tgl", ref=n).pack())


async def READY(p: Pair) -> None:
    """Типичная установка с шлюзом: Ксюша, Боря (истекает), Петя без принятого приглашения; замер в `NOW`."""
    await WP.main_carried(p)


async def QUIET(p: Pair) -> None:
    """Только администратор."""
    await WP.quiet(p.server.world)


async def MARKS(p: Pair) -> None:
    """Бессрочный «Вечный» и Боря, чья подписка истекла и отмечена тактом сроков."""
    await READY(p)
    w = p.server.world
    assert await P.owner(w, "Вечный", 2030, kind="never", limit=0) == FOREVER
    await P.dates(w, BR, P.NOW - timedelta(days=31), P.NOW - timedelta(days=1))
    P.expiry_tick(w)


async def HOLDERS(p: Pair) -> None:
    """Ксюша делится «Ноутбуком» с держателем: объявление уходит и ему."""
    await READY(p)
    w = p.server.world
    await P.lend(w, WP.KS_TG, (await A.own(w, KS))["Ноутбук"], HOLDER)


async def UNDELIVERED(p: Pair) -> None:
    """Как `HOLDERS`, но Боря писал только прежнему боту: адреса нет — недоставлен."""
    await HOLDERS(p)
    await W.seen(p.server.world, WP.BR_TG, bot=OLD_BOT)


async def THIRTY(p: Pair) -> None:
    """Тридцать «Подписчик NN» сверх установки; ни один не писал этому боту — все недоставлены."""
    await READY(p)
    w = p.server.world
    for i in range(SUBSCRIBERS):
        await P.owner(w, f"Подписчик {i:02d}", 30_000 + i, limit=1)
        await W.seen(w, 30_000 + i, bot=OLD_BOT)


def _shot(sid: str, steps: tuple[Step, ...], world: PairWorld, title: str, *,
          times: frozenset[str] = frozenset()) -> tuple[Shot, PairWorld]:
    return Shot(sid, "admin", steps, None, title, me=ADMIN, ready=(MAIN,), times=times), world


CASES = (
    _shot("adm.bc", (PICK,), READY, "объявление: кому"),
    _shot("adm.bc.empty", (PICK,), QUIET, "объявление: профилей нет"),
    _shot("adm.bc.all", (PICK, ALL,), READY, "отмечены все"),
    _shot("adm.bc.ext", (PICK, EXT,), READY, "с продлением подписки"),
    _shot("adm.bc.next", (PICK, ALL, NEXT,), READY, "текст объявления: приглашение"),
    _shot("adm.bc.next.ext", (PICK, EXT, ALL, NEXT,), READY, "с продлением: дни"),
    _shot("adm.bc.days", (PICK, EXT, ALL, NEXT, DAYS7,), READY, "с продлением: текст"),
    _shot("adm.bc.days.other", (PICK, EXT, ALL, NEXT, OTHER,), READY, "с продлением: свои дни"),
    _shot("adm.bc.preview", (PICK, ALL, NEXT, text(TAGGED),), READY, "проверка"),
    _shot("adm.bc.preview.ext", (PICK, EXT, ALL, NEXT, DAYS7, text(GIFT),), READY, "проверка с продлением"),
    _shot("adm.bc.cancel", (PICK, ALL, NEXT, CANCEL,), READY, "отмена черновика — отметки целы"),
    _shot("adm.bc.change.days", (PICK, EXT, ALL, NEXT, DAYS7, text(GIFT), CHANGE_DAYS,), READY, "«изменить» у дней: ответы целы"),
    _shot("adm.bc.change.text", (PICK, EXT, ALL, NEXT, DAYS7, text(GIFT), CHANGE_TEXT,), READY, "«изменить» у объявления"),
    _shot("adm.bc.long", (PICK, ALL, NEXT, text(LONG),), READY, "длиннее предела — тот же шаг с причиной"),
    _shot("adm.bc.preview.markup", (PICK, ALL, NEXT, text(MARKED),), READY, "проверка с разметкой Telegram"),
    _shot("adm.bc.send", (PICK, ALL, NEXT, text(WORKS), SEND,), READY, "разослано: главная и отчёт под ней", times=AT_NIGHT),
    _shot("adm.bc.send.ext", (PICK, EXT, ALL, NEXT, DAYS7, text(GIFT), SEND,), READY, "разослано с продлением"),
    _shot("adm.bc.ext.marks", (PICK, EXT,), MARKS, "с продлением: сроки у профилей"),
    _shot("adm.bc.partial", (PICK, tgl(KS),), READY, "отмечены не все — «Все» остаётся ☑️"),
    _shot("adm.bc.by_hand", (PICK, tgl(BR), tgl(KS), tgl(PT),), READY, "все отмечены по одному — «✅ Все»"),
    _shot("adm.bc.next.none", (PICK, NEXT,), READY, "«Продолжить» без адресатов — всплывашка"),
    _shot("adm.bc.blank", (PICK, ALL, NEXT, text(BLANK),), READY, "пустое сообщение вместо объявления — переспрос с кнопкой"),
    _shot("adm.bc.preview.one", (PICK, tgl(KS), NEXT, text(WORKS),), READY, "проверка: одному профилю"),
    _shot("adm.bc.send.one", (PICK, tgl(KS), NEXT, text(WORKS), SEND,), READY, "разослано одному профилю — отчёт", times=AT_NIGHT),
    _shot("adm.bc.send.holders", (PICK, tgl(KS), NEXT, text(WORKS), SEND,), HOLDERS, "разослано профилю и тем, с кем он делится устройствами", times=AT_NIGHT),
    _shot("adm.bc.send.undelivered", (PICK, ALL, NEXT, text(WORKS), SEND,), UNDELIVERED, "разослано всем, держателям тоже; одному не доставлено", times=AT_NIGHT),
    _shot("adm.bc.next.unlimited", (PICK, EXT, tgl(FOREVER), NEXT,), MARKS, "с продлением отмечены одни бессрочные — продлевать некого"),
    _shot("adm.bc.next.ext.mixed", (PICK, EXT, tgl(KS), tgl(FOREVER), NEXT,), MARKS, "с продлением: дни, бессрочный — «без продления»"),
    _shot("adm.bc.days.one", (PICK, EXT, tgl(KS), NEXT, DAYS7,), READY, "с продлением одному профилю: приглашение к тексту"),
    _shot("adm.bc.days.bad", (PICK, EXT, tgl(KS), NEXT, OTHER, text("400"),), READY, "свои дни продления вне границ — переспрос"),
    _shot("adm.bc.days.typed", (PICK, EXT, tgl(KS), NEXT, OTHER, text("10"),), READY, "свои дни продления — приглашение к тексту с кнопкой"),
    _shot("adm.bc.preview.ext.one", (PICK, EXT, tgl(KS), NEXT, OTHER, text("10"), text(THANKS),), READY, "проверка с продлением одному профилю на свои дни"),
    _shot("adm.bc.send.ext.marks", (PICK, EXT, ALL, NEXT, DAYS7, text(THANKS), SEND,), MARKS, "разослано с продлением: истёкшему — с текущей даты, бессрочному — без"),
    _shot("adm.snap.bc.report", (PICK, ALL, NEXT, text(PLANNED), SEND,), THIRTY, "32 профиля, 30 не доставлено — оба хвоста дверями в снимки"),
    _shot("adm.snap.bc.undelivered", (PICK, ALL, NEXT, text(PLANNED), SEND, press("go:list-snap-snapkey002"),), THIRTY, "снимок недоставленных"),
    _shot("adm.snap.bc.audience", (PICK, ALL, NEXT, text(PLANNED), SEND, press("go:list-snap-snapkey001"),), THIRTY, "снимок адресатов рассылки"),
    _shot("adm.snap.bc.failed", (PICK, ALL, NEXT, text(PLANNED), SEND,), THIRTY, "снимки не записаны — хвосты — счётом"),
)
ADDED = {"adm.bc.change.days", "adm.bc.change.text", "adm.bc.long"}
SHOTS = tuple(c[0] for c in CASES)
BROKEN = {"adm.snap.bc.failed"}                   # запись снимка падает: хвосты — текстом
WITH_MARKUP = {"adm.bc.preview.markup"}


def _keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ключи снимков по счёту, как в эталоне (`snapkey001`, …): случайный ключ эталон не сверит."""
    n = itertools.count(1)
    monkeypatch.setattr(snaps, "new_key", lambda: f"snapkey{next(n):03d}")


def _broken(monkeypatch: pytest.MonkeyPatch) -> None:
    def locked(*_a: Any, **_k: Any) -> str:
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(snaps, "_keep", locked)


def _bold(monkeypatch: pytest.MonkeyPatch, tg: Any) -> None:
    """Сообщение человека с жирным куском — сущностью, как шлёт клиент Telegram."""
    says = tg.says

    def marked(chat: int, said: str = "t") -> Message:
        got: Message = says(chat, said)
        return got.model_copy(update={"entities": [BOLD]}) if said == MARKED else got
    monkeypatch.setattr(tg, "says", marked)


@pytest.mark.parametrize("case", CASES, ids=[c[0].id for c in CASES])
async def test_the_announcement_is_the_one_of_the_target_map(case, tmp_path, monkeypatch, sockdir):
    shot, world = case
    _keys(monkeypatch)
    # замок «та же выборка только что» живёт в процессе: снимки одного воркера идут подряд в те же часы
    monkeypatch.setattr(send, "_last", {})
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone,
                    nets={"updates": Releases()}) as p:
        with p.sessions():
            await world(p)
            await p.server.bot.db.run(meta.set_gateways, world is not QUIET)     # как после привета агента
            p.server.bot.gate.forget(None)
            if shot.id in BROKEN:
                _broken(monkeypatch)
            if shot.id in WITH_MARKUP:
                _bold(monkeypatch, p.server.bot.tg)
            block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})
