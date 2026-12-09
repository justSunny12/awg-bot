"""Главная держателя переданного устройства — эталоны 4.2.0 на стенде над собранной ролью сервера: подписка
и причины владельца, расход по устройствам против предела устройства или профиля владельца, пустая главная;
приветствие после принятого кода передачи и выход с него на главную.

Цена ошибки: держатель не видит, почему VPN на переданном не работает (владелец на паузе, исчерпан его предел),
и пишет владельцу «сломалось»; видит срок чужой подписки; после активации остаётся без меню.
"""
from __future__ import annotations

from datetime import datetime
from typing import Awaitable, Callable

import pytest

from awgbot.agent.devices.model import Device
from awgbot.agent.settings import api as settings_api
from awgbot.bot.callbacks import FriendCB, HelpCB
from awgbot.render.panel import holder as holder_words
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.shots import Shot, press, stand, start, take
from tests5.bot.screens.kit.world import World

G = P.G
OWNER = 1000                                   # владелец «Вася» (`CLIENT_TG` 4.2.0)
GENA = 5000                                    # «Гена» — держатель, принявший код в эталоне активации
After = Callable[[World, int, Device], Awaitable[None]]


def artyom(*, holder: int = P.GUEST, label: str = "Артём", traffic: int = 0, device_limit: int = 0,
           usage: tuple[int, int] = (0, 0), bonus: bool = True, gone: bool = False, after: After | None = None,
           offered: dict[str, str] | None = None) -> Callable[[World], Awaitable[None]]:
    """Владелец «Вася» (профиль 3) передал «Телефон Артёма» держателю (профиль 4) — как `_guest` 4.2.0: предел
    профиля владельца, предел устройства, расход месяца (байт от устройства, к устройству), снятое владельцем.
    `offered` — код передачи только выписан и кладётся сюда (`code`): предъявит его сам держатель."""
    async def build(w: World) -> None:
        W.at(w, P.NOW - P.LEAD)
        await W.admin(w)
        cid = await P.owner(w, "Вася", OWNER, traffic=traffic)
        dev = await P.device(w, OWNER, cid, "Телефон Артёма")
        if offered is not None:
            offered["code"] = await P.invite(w, OWNER, dev)
        else:
            await P.lend(w, OWNER, dev, holder, label=label)
        if device_limit:
            await P.device_limit(w, OWNER, dev, device_limit)
        if gone:
            await P.remove(w, OWNER, dev)
        if not bonus:
            await _bonus_off(w)
        if any(usage):
            P.poll(w)
            peer = w.agent.model.peer_of(dev.address)
            peer.rx, peer.tx = peer.rx + usage[0], peer.tx + usage[1]
            W.at(w, P.NOW - P.LEAD / 2)
            P.poll(w)
        W.at(w, P.NOW)
        await P.alive(w)
        if after is not None:
            await after(w, cid, dev)
    return build


async def _expired(w: World, cid: int, dev: Device) -> None:
    await P.dates(w, cid, datetime(2025, 9, 10, 12, 0, tzinfo=P.YEKT), datetime(2026, 9, 10, 12, 0, tzinfo=P.YEKT))
    P.expiry_tick(w)


async def _paused(w: World, cid: int, dev: Device) -> None:
    await P.pause(w, OWNER, cid, 10)


async def _admin_paused(w: World, cid: int, dev: Device) -> None:
    await P.block(w, cid, "admin_notified", 0)


async def _admin_silent(w: World, cid: int, dev: Device) -> None:
    await P.block(w, cid, "admin_silent", 0)


async def _blocked(w: World, cid: int, dev: Device) -> None:
    await P.block(w, cid, "admin_notified", None)


async def _bonus_off(w: World) -> None:
    # добавка к пределу по умолчанию подняла бы его выше расхода; эталон 4.2.0 ставил блок мимо неё — мир
    # выключает её тем, кто вправе, до опроса: такт опроса судит пределы тем же ходом, что пишет расход
    await w.wire(w.admin, settings_api.Api, "settings", "set", "limits.traffic_bonus_gb", "0")


def _shot(sid: str, title: str, world: Callable[[World], Awaitable[None]]) -> Shot:
    return Shot(sid, "guest", (start(""),), world, title, me=P.GUEST)


def _settled() -> Shot:
    """Держатель «Гена» сам предъявляет выписанный код и жмёт «✅ Настрою сам» на приветствии."""
    offered: dict[str, str] = {}
    return Shot("gst.start.activate.skip", "guest", (start(lambda: offered["code"]), press("fr:refresh:0")),
                artyom(holder=GENA, offered=offered), "после активации: «✅ Настрою сам» — главная гостя", me=GENA,
                signs=((GENA, "Гена", ""),))


USED = (int(20.1 * G), 4 * G)                  # 24,1 ГБ за месяц
# `gst.start.activate` — вне перечня: эталон сравнивает и уведомление владельцу, а его включает
# часть, которая приносит в стенд доставку событий; приветствие проверяет тест ниже.
SHOTS = (
    _settled(),
    _shot("gst.main.one", "главная гостя: одно устройство", artyom()),
    _shot("gst.main.none", "главная гостя: устройств нет", artyom(gone=True)),
    _shot("gst.main.owner_expired", "главная гостя: у владельца подписка истекла", artyom(after=_expired)),
    _shot("gst.main.owner_paused", "главная гостя: владелец на паузе", artyom(after=_paused)),
    _shot("gst.main.owner_admin_paused", "главная гостя: владельца поставил на паузу администратор",
          artyom(after=_admin_paused)),
    _shot("gst.main.owner_traffic_blocked", "главная гостя: у владельца исчерпан лимит трафика",
          artyom(traffic=10 * G, usage=(8 * G, 2 * G), bonus=False)),
    _shot("gst.main.owner_blocked", "главная гостя: владелец заблокирован администратором", artyom(after=_blocked)),
    _shot("gst.main.usage", "главная гостя: потребление", artyom(usage=(3 * G, G))),
    _shot("gst.main.owner_limit", "главная гостя: лимит профиля владельца, срок владельца не виден",
          artyom(traffic=50 * G, usage=USED)),
    _shot("gst.main.device_limit", "главная гостя: свой лимит устройства", artyom(device_limit=30 * G, usage=USED)),
    _shot("gst.main.owner_admin_silent", "главная гостя: тихая пауза администратора у владельца не видна",
          artyom(after=_admin_silent)),
)


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_the_holder_main_is_what_he_saw_in_the_previous_version(shot, tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


async def test_the_holder_main_reads_all_held_devices_in_one_batch(tmp_path, monkeypatch, sockdir):
    """Главная держателя — одна пачка с чтениями всего переданного его номером, без чтений по устройству."""
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await artyom(usage=(3 * G, G))(s.world)
        sent: list[list[str]] = []
        batch = s.bot.link.batch

        async def spy(*calls):
            sent.append([c.op for c in calls])
            return await batch(*calls)

        monkeypatch.setattr(s.bot.link, "batch", spy)
        await s.bot.say(P.GUEST, "/start")
    reads = [ops for ops in sent if "devices.held" in ops]
    assert len(reads) == 1 and "traffic.of_held" in reads[0], sent
    each = {"devices.get", "traffic.of_device", "devices.parties"}
    assert not [ops for ops in sent if each & set(ops)], "главная держателя читает переданное по устройству"


async def _invited(w: World) -> str:
    """Код передачи «Телефона Артёма» выписан и не предъявлен; ответ — код."""
    W.at(w, P.NOW)
    await W.admin(w)
    cid = await P.owner(w, "Вася", OWNER)
    return await P.invite(w, OWNER, await P.device(w, OWNER, cid, "Телефон Артёма"))


@pytest.mark.parametrize("said", ["/start", "/code"])
async def test_an_accepted_handover_greets_with_the_choice_of_a_device(said, tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        code = await _invited(s.world)
        await s.bot.say(GENA, f"{said} {code}")
        mine = [v for v in s.bot.tg.chats[GENA].values() if v["mine"]]
    assert [v["text"] for v in mine] == [holder_words.greeting("Телефон Артёма")]
    pressed = [b.callback_data for row in mine[0]["kb"].inline_keyboard for b in row]
    want = [HelpCB(platform=p).pack() for p in ("apple", "android", "windows", "mac")]
    assert pressed == want + [FriendCB(action="refresh").pack()], "«Настрою сам» держателя — не на его главную"


async def test_settle_myself_after_the_handover_turns_the_greeting_into_the_main(tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        code = await _invited(s.world)
        await s.bot.say(GENA, f"/start {code}")
        greeting = s.bot.live(GENA)
        await s.bot.press(GENA, FriendCB(action="refresh").pack(), greeting)
        mine = [v for v in s.bot.tg.chats[GENA].values() if v["mine"]]
    assert len(mine) == 1 and s.bot.live(GENA) == greeting, "главная — не на месте приветствия"
    assert mine[0]["text"] != holder_words.greeting("Телефон Артёма")
    pressed = [b.callback_data for row in mine[0]["kb"].inline_keyboard for b in row]
    assert FriendCB(action="list").pack() in pressed
