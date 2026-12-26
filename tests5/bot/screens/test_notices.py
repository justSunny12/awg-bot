"""Уведомления без своего экрана — эталоны на стенде над собранной ролью сервера: бот вернулся после перезапуска;
отчёт восстановления (удача, шлюзы плана и не вставшее устройство, отказ) и шлюзы после него (на связи, не вышел —
связь та же и сервер новый); сроки подписки (истекла, истекает — с отсрочкой у годовой); устройство от
администратора владельцу; новое поколение ядра (интерфейс не поднят, нужен переезд); предложение своего резолвера;
«Скрыть» у гостя и у пользователя; такт после полуночи: снимок отчёта восстановления истёк — ссылка становится
текстом, «Скрыть» уходит той же правкой; сутки спустя у уведомления администратора уходит одна «Скрыть», а
уведомление пользователя удаляется.

Событие, у которого вид — только слова (шлюзы после восстановления, ядро, резолвер), выпускает очередь стенда прямо:
его источник проверяют тесты агента. Сроки, устройство и отчёт восстановления идут настоящим путём — тактом, операцией
и шагом старта по маркеру.

Цена ошибки: уведомление ведёт по мёртвой кнопке или пути, которого нет; срок вышел, а человек и администратор не
узнали; «Скрыть» не убирает сообщение; такт после полуночи ведёт по ссылке на истёкший список или снимает кнопки
действия вместе со «Скрыть».
"""
from __future__ import annotations

import re
from datetime import timedelta
from typing import Any, Callable

import pytest

from awgbot.agent.people import api as people_api
from awgbot.bot import main as process, restart
from awgbot.bot.callbacks import HideCB
from awgbot.bot.lists import msgs
from awgbot.proto import events as ev
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_copies as C
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_profiles as WP
from tests5.bot.screens.kit.shots import Shot, Stand, Step, WorldFn, call, press_on, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, PERSON, World
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура
from tests5.bot.screens.test_client_main import vasya
from tests5.bot.screens.test_holder_main import _expired as gst_expired, artyom
from tests5.bot.screens.test_subscription import ME

_S: list[Stand] = []                   # стенд снимка: шаг перезапуска зовёт его бота и хранилище
AT = "2026-09-01T03:00:00+05:00"       # момент копии отчётов восстановления
HIDE = re.compile(r"""['"]%s['"]""" % re.escape(HideCB().pack()))


async def _admin(w: World) -> None:
    await A.base(w)
    await A.finish(w)
    await W.seen(w, w.admin, "Admin")


async def _people(w: World) -> None:
    """Типичная установка, все три чата писали боту: уведомления доходят сразу."""
    await WP.people(w)
    for uid in (WP.KS_TG, WP.BR_TG):
        assert await W.seen(w, uid)
    assert await W.seen(w, w.admin, "Admin")


async def _vasya_seen(w: World, cid: int, devs: list) -> None:
    assert await W.seen(w, PERSON) and await W.seen(w, w.admin, "Admin")



# ── шаги без человека ────────────────────────────────────────────────────────

async def _ending(w: World) -> None:
    """Типичная установка, срок Бори кончается через час (порог «меньше суток» уже сказан до ленты)."""
    await _people(w)
    await P.dates(w, WP.BR, P.NOW - timedelta(days=30), P.NOW + timedelta(hours=1))
    P.expiry_tick(w)
    await P.alive(w)


async def _lapsed(w: World) -> None:
    """Прошло два часа: срок Бори вышел — такт сроков."""
    W.at(w, w.clock.now() + timedelta(hours=2))
    P.expiry_tick(w)


async def _thresholds(w: World) -> None:
    """Годовая Ксюши кончается через 7 дней (отсрочку можно взять), месячная Бори — через 2; такт сроков."""
    await P.dates(w, WP.KS, P.NOW - timedelta(days=358), P.NOW + timedelta(days=7))
    await P.dates(w, WP.BR, P.NOW - timedelta(days=28), P.NOW + timedelta(days=2))
    P.expiry_tick(w)


async def _vasya_soon(w: World) -> None:
    await P.dates(w, ME, P.NOW - timedelta(days=358), P.NOW + timedelta(days=7))
    P.expiry_tick(w)


async def _vasya_ending(w: World, cid: int, devs: list) -> None:
    """Вася писал боту, его годовая кончается через час — такт сроков. Даты от администратора владельцу не
    говорятся, поэтому срок выходит тактом (`_lapsed`), а не правкой дат."""
    await _vasya_seen(w, cid, devs)
    await P.dates(w, ME, P.NOW - timedelta(days=364), P.NOW + timedelta(hours=1))
    P.expiry_tick(w)


async def _bory_due(w: World) -> None:
    """Месячная Бори кончается через два дня — такт сроков: Боре и администратору — уведомления с кнопками
    действия и «Скрыть»."""
    await P.dates(w, WP.BR, P.NOW - timedelta(days=28), P.NOW + timedelta(days=2))
    P.expiry_tick(w)


async def _lost_many(w: World) -> None:
    """Отчёт восстановления: восемь устройств не встали — их адреса уже у устройств шлюза; имена профилей несут
    разметку. Список длиннее показанного — остаток ссылкой на снимок."""
    lost = []
    for i in range(8):
        pid = (await w.wire(w.admin, people_api.Api, "people", "create", f"Профиль <{i}>", 3, None)).id
        lost.append({"device": f"Телефон {i}", "profile": f"Профиль <{i}>", "address": f"10.8.1.{50 + i}/32",
                     "profile_id": pid})
    await C.restored(w, AT, lost)


def _nightly(days: int) -> WorldFn:
    """Такт после полуночи через `days` суток — тем же суточным делом, что ставит процесс бота."""
    async def run(w: World) -> None:
        s = _S[-1]
        W.at(w, w.clock.now() + timedelta(days=days))
        daily = process._ticks(s.bot.bot, s.bot.db, s.bot.link, process._panel(s.bot.dp, s.bot.db, None))[0]
        await daily.job(w.clock.now(), await msgs.zone(s.bot.db))
    return run


async def _laptop(w: World) -> None:
    await P.device(w, w.admin, WP.KS, "Ноутбук")


async def _restarted(w: World) -> None:
    """Обещание на живом меню, как его ставит «🔁 Перезапустить бота», и привет агента после перезапуска."""
    s = _S[-1]
    await restart.promise(s.bot.db, ADMIN, s.bot.live(ADMIN))
    await restart.fulfil(s.bot.bot, s.bot.db, process._panel(s.bot.dp, s.bot.db, None))


async def _done(w: World) -> None:
    await C.restored(w, AT, [])


def _slot(n: int, case: str, name: str, label: str = "") -> dict[str, Any]:
    return {"slot": n, "case": case, "name": name, "label": label, "link_if": f"awg-gw{n}"}


async def _done_gw(w: World) -> None:
    """Шлюзы плана — по случаю на каждый; устройство Ивана не встало: его адрес уже у устройства шлюза."""
    ivan = (await w.wire(w.admin, people_api.Api, "people", "create", "Иван", 3, None)).id
    slots = [_slot(1, "same", "NASPi"), _slot(2, "rekeyed", "Pi4", "дача"), _slot(3, "device", "Pi3"),
             _slot(4, "removed", "Шлюз 4"), _slot(5, "added", "Pi5"), _slot(6, "twin", "Pi6")]
    await C.restored(w, AT, [{"device": "Телефон", "profile": "Иван", "address": "10.8.1.7/32", "profile_id": ivan}],
                     slots=slots)


async def _failed(w: World) -> None:
    await C.failed(w, "open")


def _said(kind: str, variant: str = "", **fields: Any) -> WorldFn:
    """Событие прямо из очереди стенда: его вид — только слова."""
    async def run(w: World) -> None:
        w.agent.rig.queue.emit(kind, variant, fields)
    return run


PI4 = {"slot": {"id": 2, "name": "Pi4"}, "label": "дача", "removed": False}


def _hide_in(chat: int) -> Callable[[Stand], int]:
    """Последнее сообщение бота в чате с «Скрыть»."""
    def under(s: Stand) -> int:
        found = [mid for mid, v in s.bot.tg.chats.get(chat, {}).items() if v["mine"] and HIDE.search(repr(v["kb"]))]
        assert found, f"в чате {chat} нет сообщения со «Скрыть»"
        return found[-1]
    return under


# ── снимки ───────────────────────────────────────────────────────────────────

def _shot(sid: str, steps: tuple[Step, ...], world: WorldFn, *, role: str = "admin", me: int = ADMIN,
          ready: tuple[Step, ...] = (), title: str = "") -> Shot:
    return Shot(sid, role, steps, world, title or catalog.load(role)[sid][0], me=me, ready=ready)


def _ev(sid: str, title: str, run: WorldFn, world: WorldFn = _admin) -> Shot:
    return _shot(sid, (call(title, run),), world)


SHOTS = (
    _shot("adm.ev.restarted", (call("бот вернулся после перезапуска", _restarted),), _admin, ready=(start(""),)),
    _ev("adm.ev.restore_done", "итог восстановления", _done),
    _ev("adm.ev.restore_done.gw", "итог восстановления", _done_gw),
    _ev("adm.ev.restore_failed", "итог восстановления", _failed),
    _ev("adm.ev.restore_back", "шлюз на связи", _said(ev.evt_backup_gateway_back, **PI4)),
    _ev("adm.ev.restore_lost", "срок ожидания шлюза", _said(ev.evt_backup_gateway_not_back, "same_link", **PI4)),
    _ev("adm.ev.restore_lost.empty", "срок ожидания шлюза",
        _said(ev.evt_backup_gateway_not_back, "empty_server", **PI4)),
    _ev("adm.ev.expired", "такт сроков", _lapsed, _ending),
    _ev("adm.ev.grace_offer", "такт сроков", _thresholds, _people),
    _ev("adm.ev.added_by_admin", "устройство от администратора", _laptop, _people),
    _ev("adm.ev.generation_pending", "новое поколение ядра", _said(ev.evt_migration_needed, "interface_pending",
                                                                     generation=2, applied=1, why="subnet")),
    _ev("adm.ev.migration_needed", "новое поколение ядра", _said(ev.evt_migration_needed, "ready",
                                                                   generation=2, applied=1)),
    _ev("adm.ev.private_dns_offer", "старт роли", _said(ev.evt_dns_private_offered, address="10.8.1.1")),
    _shot("cl.note.expiring", (call("такт сроков", _vasya_soon),), vasya(["Телефон"], after=_vasya_seen),
          role="client", me=PERSON),
    # уведомления подготовки выпускаются после первой доставки, как у живого бота: выпущенные миром до неё
    # сошлись бы в сводку после простоя
    _shot("cl.hide", (press_on(HideCB().pack(), _hide_in(PERSON)),), vasya(["Телефон"], after=_vasya_ending),
          role="client", me=PERSON, ready=(call("такт сроков", _lapsed),)),
    _shot("adm.snap.nightly", (call("такт через 31 день", _nightly(31)),), _admin,
          ready=(call("итог восстановления", _lost_many),),
          title="такт через 31 день — снимок отчёта восстановления истёк: ссылка текстом, «Скрыть» снята одной "
                "правкой"),
    _shot("adm.snap.nightly.hide", (call("такт через сутки", _nightly(1)),), _people,
          ready=(call("такт сроков", _bory_due),),
          title="такт через сутки — у администратора «Скрыть» снята, кнопки действия остались; у пользователя "
                "уведомление удалено"),
    _shot("gst.hide", (press_on(HideCB().pack(), _hide_in(P.GUEST)),), artyom(after=gst_expired),
          role="guest", me=P.GUEST),
)
# восстановление выпуск не меняет: копию с выпуска новее осмотр отказывает до запуска («сначала обнови»), перехода
# на выпуск копии и его отказа нет
REMOVED = {"adm.ev.restore_done.release", "adm.ev.restore_failed.release"}


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_a_notification_without_a_screen_is_what_its_reader_sees(shot, named_host, tmp_path, monkeypatch,  # noqa: F811
                                                                       sockdir):
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        _S.append(s)
        try:
            block = await take(shot, s)
        finally:
            _S.pop()
    catalog.check(shot.role, {shot.id: block})
