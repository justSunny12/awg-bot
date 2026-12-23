"""Главная пользователя — эталоны по целевой карте экранов на стенде над собранной ролью сервера (слова 4.2.0
заменены намеренно): устройства и места, переданное и чужое в держании, доступ через шлюзы, сроки, паузы,
пределы трафика, живость сервера.

Цена ошибки: пользователь видит «Подписка до …» при истёкшей, не видит, почему VPN не работает, или кнопку
добавления при исчерпанном пределе — и пишет администратору вместо того, чтобы продлить или удалить лишнее.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Awaitable, Callable, Sequence

import pytest

from awgbot.agent.identity.model import BindingRef
from awgbot.agent.settings import api as settings_api
from awgbot.bot.callbacks import HelpCB
from awgbot.render import links
from awgbot.render.panel import client as client_words
from awgbot.render.panel import start as start_words
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.shots import Shot, stand, start, take, text
from tests5.bot.screens.kit.world import PERSON, World

G = P.G
Usage = Sequence[tuple[int, int, int]]                   # (номер устройства с 1, байт от устройства, к устройству)
After = Callable[[World, int, list], Awaitable[None]]


def vasya(devices: Sequence[str] = (), *, limit: int = 3, kind: str = "year", traffic: int = 0, rf: bool = False,
          rf_on: bool = True, lend: Sequence[int] = (), pending: Sequence[int] = (), holds: bool = False,
          usage: Usage = (), bonus: bool = True, down: bool = False,
          after: After | None = None) -> Callable[[World], Awaitable[None]]:
    """Владелец «Вася» (профиль 3, чат `PERSON`) — как `vasya` 4.2.0: устройства по порядку, переданные
    держателю «Артём», выписанные приглашения, «Телефон Пети» в держании, трафик месяца, доступ через шлюзы."""
    async def build(w: World) -> None:
        W.at(w, P.NOW - P.LEAD)
        await W.admin(w)
        cid = await P.owner(w, "Вася", PERSON, limit=limit, kind=kind, traffic=traffic)
        devs = [await P.device(w, PERSON, cid, n) for n in devices]
        if rf:
            await P.rf(w, PERSON, cid, on=rf_on)
        for i in lend:
            await P.lend(w, PERSON, devs[i - 1], P.GUEST)
        for i in pending:
            await P.invite(w, PERSON, devs[i - 1])
        if holds:
            await P.hold(w, PERSON)
        if not bonus:
            await _bonus_off(w)
        if usage:
            P.poll(w)
            for i, rx, tx in usage:
                peer = w.agent.model.peer_of(devs[i - 1].address)
                peer.rx, peer.tx = peer.rx + rx, peer.tx + tx
            W.at(w, P.NOW - P.LEAD / 2)
            P.poll(w)
        w.agent.model.up = not down
        W.at(w, P.NOW)
        await P.alive(w)
        if after is not None:
            await after(w, cid, devs)
    return build


async def _expiring(w: World, cid: int, devs: list) -> None:
    # период в год: такт засчитывает порог предупреждения, только если он короче периода, — у года это 30, 14 и 7
    # дней, и «предупреждали» на главной честное
    await P.dates(w, cid, datetime(2025, 9, 18, 12, 0, tzinfo=P.YEKT), datetime(2026, 9, 18, 12, 0, tzinfo=P.YEKT))
    P.expiry_tick(w)


async def _expired(w: World, cid: int, devs: list) -> None:
    await P.dates(w, cid, datetime(2025, 9, 10, 12, 0, tzinfo=P.YEKT), datetime(2026, 9, 10, 12, 0, tzinfo=P.YEKT))
    P.expiry_tick(w)


async def _paused(w: World, cid: int, devs: list) -> None:
    await P.pause(w, PERSON, cid, 10)


async def _warned_paused(w: World, cid: int, devs: list) -> None:
    await _expiring(w, cid, devs)
    await _paused(w, cid, devs)


async def _admin_paused(w: World, cid: int, devs: list) -> None:
    await P.block(w, cid, "admin_notified", 0)


async def _admin_silent(w: World, cid: int, devs: list) -> None:
    await P.block(w, cid, "admin_silent", 0)


async def _bonus_off(w: World) -> None:
    # добавка к пределу по умолчанию подняла бы его выше расхода; эталон 4.2.0 ставил блок мимо неё — мир
    # выключает её тем, кто вправе, до опроса: такт опроса судит пределы тем же ходом, что пишет расход
    await w.wire(w.admin, settings_api.Api, "settings", "set", "limits.traffic_bonus_gb", "0")


async def stranger(w: World) -> None:
    """Приглашение «Гене» (профиль 3) выписано и не принято; код — первый выпущенный стендом (как в эталоне)."""
    W.at(w, P.NOW)
    # профиль администратора заводится вместе с ролью и занимает №2, «Гена» — №3, как у эталона
    w.inner("identity").admin_put([BindingRef(provider="telegram", subject=str(w.admin), label="Admin", handle="")])
    made = await W.profile(w, "Гена")
    assert made.invite.code == "CTEST0000001", made.invite
    assert await W.seen(w, w.admin, "Admin")


ONE = vasya(["Телефон"])
# экраны, которых в 4.2.0 не было
ADDED = {"cl.list.held", "cl.main.rf_expired", "cl.main.warned_paused"}
# причина стоит под строкой подписки, у которой метка пояса есть: второй раз экран её не ставит
_SPENT, _HALTED = frozenset({"Обновится 01.10 в 00:00"}), frozenset({"На паузе до 25.09 12:00"})
SHOTS = (
    Shot("cl.start.activate", "client", (start("CTEST0000001"),), stranger, "незнакомец: активация приглашения",
         signs=((PERSON, "Гена", ""),)),
    Shot("cl.code.activate", "client", (text("/code CTEST0000001"),), stranger,
         "незнакомец: активация командой /code", signs=((PERSON, "Гена", ""),)),
    Shot("cl.main", "client", (start(""),), vasya(), "главная по /start"),
    Shot("cl.main.one", "client", (start(""),), ONE, "главная: одно устройство"),
    Shot("cl.main.many", "client", (start(""),), vasya(["Телефон", "Ноутбук"], limit=5),
         "главная: несколько устройств, есть место"),
    Shot("cl.main.full", "client", (start(""),), vasya(["Телефон", "Ноутбук"], limit=2),
         "главная: лимит устройств исчерпан"),
    Shot("cl.main.unlimited", "client", (start(""),), vasya(["Телефон"], limit=0), "главная: устройств без лимита"),
    Shot("cl.main.traffic", "client", (start(""),),
         vasya(["Телефон", "Ноутбук"], traffic=50 * G, usage=((1, 30 * G, 5 * G), (2, 4 * G, G))),
         "главная: лимит трафика и потребление"),
    Shot("cl.main.rf_off", "client", (start(""),), vasya(["Телефон"], rf=True, rf_on=False),
         "главная: РФ-доступ выдан, выключен"),
    Shot("cl.main.rf_down", "client", (start(""),), vasya(["Телефон"], rf=True), "главная: РФ-доступ не работает"),
    Shot("cl.main.expiring", "client", (start(""),), vasya(["Телефон"], after=_expiring), "главная: подписка истекает"),
    Shot("cl.main.traffic_blocked", "client", (start(""),),
         vasya(["Телефон"], traffic=10 * G, usage=((1, 8 * G, 2 * G),), bonus=False),
         "главная: доступ приостановлен лимитом трафика", times=_SPENT),
    Shot("cl.main.lent_held", "client", (start(""),),
         vasya(["Телефон", "Ноутбук", "Планшет", "Часы"], limit=5, lend=(3,), pending=(4,), holds=True),
         "главная: переданное, приглашение и чужое в держании"),
    Shot("cl.main.expired", "client", (start(""),), vasya(["Телефон"], after=_expired), "главная: подписка истекла"),
    Shot("cl.main.paused", "client", (start(""),), vasya(["Телефон"], after=_paused), "главная: своя пауза",
         times=_HALTED),
    Shot("cl.main.admin_paused", "client", (start(""),), vasya(["Телефон"], after=_admin_paused),
         "главная: приостановлена администратором"),
    Shot("cl.main.never", "client", (start(""),), vasya(["Телефон"], kind="never"), "главная: бессрочная подписка"),
    Shot("cl.main.vpn_down", "client", (start(""),), vasya(["Телефон"], down=True), "главная: VPN не отвечает"),
    Shot("cl.main.held_only", "client", (start(""),), vasya(holds=True),
         "главная: своих нет, чужое в держании — ряд выдачи"),
    Shot("cl.list.held", "client", (start(links.build(links.HELD)),), vasya(holds=True),
         "переданные устройства и их владельцы"),
    Shot("cl.main.rf_expired", "client", (start(""),), vasya(["Телефон"], rf=True, after=_expired),
         "главная: подписка истекла, РФ-доступ выдан — кнопки доступа нет"),
    Shot("cl.main.warned_paused", "client", (start(""),), vasya(["Телефон"], after=_warned_paused),
         "главная: пауза после предупреждения о сроке — «истекает» не пишется", times=_HALTED),
    Shot("cl.main.admin_silent", "client", (start(""),), vasya(["Телефон"], after=_admin_silent),
         "главная: тихая пауза администратора не видна"),
)


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_the_user_main_is_the_one_of_the_target_map(shot, tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


@pytest.mark.parametrize("several", [False, True])
async def test_the_held_tail_counts_owners_by_profile_in_one_read(several, tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await vasya(holds=True)(s.world)
        batch = s.bot.link.batch
        held_reads = 0

        async def with_two_devices(*calls):
            nonlocal held_reads
            got = list(await batch(*calls))
            for index, call in enumerate(calls):
                if call.op == "devices.held":
                    held_reads += 1
                    first, = got[index]
                    owner = replace(first.owner, profile=999) if several else first.owner
                    got[index] = [first, replace(first, owner=owner)]
            return got

        monkeypatch.setattr(s.bot.link, "batch", with_two_devices)
        await s.bot.say(PERSON, "/start")
        (menu,) = [v for v in s.bot.tg.chats[PERSON].values() if v["mine"]]
    tail = client_words.held_tail(2, None if several else "Петя", "test_bot")
    other_tail = client_words.held_tail(2, "Петя" if several else None, "test_bot")
    assert client_words.devices_short(0, 3, tail) in menu["text"]
    assert other_tail not in menu["text"]
    assert 'href="https://t.me/test_bot?start=list-held"' in menu["text"]
    assert held_reads == 1


async def test_a_held_list_uses_the_recipient_of_the_current_chat(tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await vasya(holds=True)(s.world)
        other = 4050
        await P.owner(s.world, "Другой", other)
        await s.bot.say(other, "/start list-held")
        (menu,) = [v for v in s.bot.tg.chats[other].values() if v["mine"]]
    assert client_words.HELD_EMPTY in menu["text"]
    assert "Телефон Пети" not in menu["text"]


@pytest.mark.parametrize("said", ["/start CTEST0000001", "/code CTEST0000001"])
async def test_an_accepted_invitation_greets_with_the_choice_of_a_device(said, tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await stranger(s.world)
        await s.bot.say(PERSON, said)
        mine = [v for v in s.bot.tg.chats[PERSON].values() if v["mine"]]
    assert [v["text"] for v in mine] == [start_words.ACTIVATION_OK_HELP]
    pressed = [b.callback_data for row in mine[0]["kb"].inline_keyboard for b in row]
    assert pressed == [HelpCB(platform=p).pack() for p in ("apple", "android", "windows", "mac", "skip")]
