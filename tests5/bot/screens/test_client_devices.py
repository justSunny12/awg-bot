"""«📱 Устройства» пользователя и гостя — эталоны по целевой карте экранов на стенде над собранной ролью сервера:
выдача с главной и одному устройству, выход под выданным, списки, три карточки и ссылки на них, блокировка своей
кнопкой и её снятие, удаление.

Цена ошибки: ключ уходит не тому или остаётся в чате без выхода; карточка выдаёт скрытую от человека причину
закрытия; владелец блокирует устройство, которым управляет друг; удаление по кнопке старого сообщения.
"""
from __future__ import annotations

import pytest

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.bot.callbacks import BlockCB, CancelCB, DelDeviceCB, DeviceCB, FriendCB, Menu, PageCB, PresetCB
from awgbot.bot.keyboards.devices import listing
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.host import SUBNET
from tests5.bot.screens.kit.shots import Shot, press, stand, start, take, text
from tests5.bot.screens.kit.world import PERSON, World
from tests5.bot.screens.test_client_main import _admin_silent, vasya
from tests5.bot.screens.test_holder_main import OWNER, artyom

G = P.G
MAIN = start("")
PHONE = ["Телефон"]
MANY = [f"Устройство {i}" for i in range(1, 14)]
MIXED = ["Телефон", "Ноутбук", "Планшет", "Часы"]       # 3 — передано Артёму, 4 — приглашение не принято; 5 — Пети


def _open(n: int) -> tuple[str, str]:
    return press(DeviceCB(action="open", device_id=n).pack())


def _gen(action: str, n: int) -> tuple[str, str]:
    return press(DeviceCB(action=action, device_id=n).pack())


def _block(action: str, n: int) -> tuple[str, str]:
    return press(BlockCB(target="dev", action=action, ref=n, kind="user" if action == "block" else "").pack())


def _delete(stage: str, n: int) -> tuple[str, str]:
    return press(DelDeviceCB(device_id=n, stage=stage).pack())


def _d(action: str, n: int = 0) -> tuple[str, str]:
    return press(DeviceCB(action=action, device_id=n).pack())


def _ps(n: int, val: int) -> tuple[str, str]:
    return press(PresetCB(kind="devlimit", ref=n, val=val).pack())


def _x(kind: str, ref: int = 0) -> tuple[str, str]:
    return press(CancelCB(kind=kind, ref=ref).pack())


def _fr(action: str, n: int = 0) -> tuple[str, str]:
    return press(FriendCB(action=action, device_id=n).pack())


async def _own_blocked(w: World, cid: int, devs: list) -> None:
    await w.wire(PERSON, blocks_api.Api, "blocks", "device_block", devs[0].id, "user")


def _admin_closed(reason: str):
    async def after(w: World, cid: int, devs: list) -> None:
        await w.wire(w.admin, blocks_api.Api, "blocks", "device_block", devs[0].id, reason)
    return after


async def _petya_own(w: World, cid: int, devs: list) -> None:
    """У второго владельца своё устройство, ничьё больше: номер 2."""
    pid = await P.owner(w, "Петя", P.OTHER)
    await P.device(w, P.OTHER, pid, "Телефон Пети")


async def _held_blocked(w: World, cid: int, devs: list) -> None:
    await w.wire(PERSON, blocks_api.Api, "blocks", "device_block", 1, "user")


def _to_artyom(i: int, *, blocked: bool = False):
    """Устройство `i` (с 1) передано Артёму с подписью его аккаунта; `blocked` — он его заблокировал."""
    async def after(w: World, cid: int, devs: list) -> None:
        await P.lend(w, PERSON, devs[i - 1], P.GUEST, label="Артём")
        if blocked:
            await w.wire(P.GUEST, blocks_api.Api, "blocks", "device_block", devs[i - 1].id, "user")
    return after


async def _unmanaged(w: World, cid: int, devs: list) -> None:
    """Пир, заведённый мимо бота: ключа у сервера нет. Сверка пиров кладёт его в карантин, администратор переводит
    его в профиль Васи и называет «Пир» — номер 2."""
    got = A.quarantined(w, 72, f"{SUBNET}.71")
    assert got == 2, f"пир мимо бота — номер {got}, а не 2"
    await w.wire(w.admin, devices_api.Api, "devices", "move", got, cid)
    await w.wire(w.admin, devices_api.Api, "devices", "rename", got, "Пир")


async def _hidden(w: World, cid: int, devs: list) -> None:
    """Тихая блокировка устройства и скрытая пауза администратора — пользователю их нет."""
    await w.wire(w.admin, blocks_api.Api, "blocks", "device_block", devs[0].id, "admin_silent")
    await _admin_silent(w, cid, devs)


async def _links(w: World, cid: int, devs: list) -> None:
    """Первое на связи, второе было два часа назад, третье — ни разу."""
    for dev, ago in zip(devs, (0, 7200)):
        w.agent.model.peer_of(dev.address).handshake = int(P.NOW.timestamp()) - ago
    P.poll(w)


async def _gst_foreign(w: World, cid: int, dev) -> None:
    await P.device(w, OWNER, cid, "Ноутбук")


async def _gst_second(w: World, cid: int, dev) -> None:
    await P.lend(w, OWNER, await P.device(w, OWNER, cid, "Ноутбук Артёма"), P.GUEST, label="Артём")


async def _gst_blocked(w: World, cid: int, dev) -> None:
    await w.wire(P.GUEST, blocks_api.Api, "blocks", "device_block", dev.id, "user")


ONE = vasya(PHONE)
TWO = vasya(["Телефон", "Ноутбук"])
PEER = vasya(PHONE, after=_unmanaged)
CAPPED = vasya(PHONE, traffic=50 * G)
LIST = press(Menu(action="devices").pack())
ADD, FRIEND, MOM = _d("add"), _d("add_friend"), text("Телефон мамы")
TWO_OF_5 = vasya(["Телефон", "Ноутбук"], limit=5)
MIX = vasya(MIXED, limit=5, pending=[4], holds=True, after=_to_artyom(3))
HOLDS = vasya([], holds=True)
GST = artyom()
GST_TWO = artyom(after=_gst_second)
_PAGE2 = PageCB(screen=listing.SCREEN, ref=0, page=1, back=Menu(action="devices").pack()).pack()


# подписи аккаунтов: уведомление второй стороне называет действующего по ним
SIGNS = ((PERSON, "Вася", ""), (P.GUEST, "Артём", ""), (P.OTHER, "Петя", ""), (OWNER, "Вася", ""))


def _cl(sid: str, steps: tuple, world, title: str, *ready: tuple[str, str]) -> Shot:
    return Shot(sid, "client", steps, world, title, ready=(MAIN, *ready), signs=SIGNS)


def _gst(sid: str, steps: tuple, world, title: str, *ready: tuple[str, str]) -> Shot:
    return Shot(sid, "guest", steps, world, title, me=P.GUEST, ready=(MAIN, *ready), signs=SIGNS)


# экраны, которых в 4.2.0 не было
ADDED = {"cl.dev.own.blocked.pending", "cl.dev.own.hidden", "cl.dev.transfer.blocked", "cl.dev.transfer.closed",
         "cl.dev.transfer.closed.silent", "cl.dev.unblock.hidden",
         "cl.dev.own.rf_off", "cl.dev.own.rf_switch", "cl.dev.own.online",
         "cl.devices.hidden", "cl.devices.links", "cl.devices.empty", "gst.devices.empty"}
# отказ выдачи — всплывашкой, меню на месте: отдельного сообщения «не удалось получить настройки» и главной следом
# больше нет
REMOVED = {"cl.gen.fail", "gst.gen.fail"}
SHOTS = (
    Shot("cl.link.dev", "client", (start("dev-1"),), ONE, "ссылка на устройство"),
    Shot("cl.link.dev_foreign", "client", (start("dev-99"),), ONE, "ссылка на чужое устройство"),
    Shot("cl.link.dev.held", "client", (start("dev-1"),), HOLDS, "ссылка на чужое в держании"),
    Shot("cl.link.dev.foreign_existing", "client", (start("dev-2"),), vasya(PHONE, after=_petya_own),
         "ссылка на существующее чужое устройство — главная"),
    _cl("cl.link.dev.new", (start("dev-1-n"),), ONE,
        "ссылка на устройство из уведомления — новым сообщением, прежнее меню убрано"),
    _cl("cl.note.added.link", (_gen("gen_link", 1),), ONE, "🔗 одного устройства (уведомление о добавленном)"),
    _cl("cl.devices.one", (press(Menu(action="devices").pack()),), ONE, "📱 Устройства: одно"),
    _cl("cl.devices.full", (press(Menu(action="devices").pack()),), vasya(["Телефон", "Ноутбук"], limit=2),
        "📱 Устройства: лимит исчерпан"),
    _cl("cl.devices.mixed", (press(Menu(action="devices").pack()),), MIX,
        "📱 Устройства: переданное, приглашение, чужое"),
    _cl("cl.devices.many", (press(Menu(action="devices").pack()),), vasya(MANY, limit=15),
        "📱 Устройства: первая страница"),
    _cl("cl.devices.page2", (press(_PAGE2),), vasya(MANY, limit=15),
        "📱 Устройства: вторая страница", press(Menu(action="devices").pack())),
    _cl("cl.devices.hidden", (press(Menu(action="devices").pack()),), vasya(PHONE, after=_hidden),
        "📱 Устройства: тихая блокировка и скрытая пауза администратора не видны"),
    _cl("cl.devices.links", (press(Menu(action="devices").pack()),), vasya(["Телефон", "Ноутбук", "Часы"], after=_links),
        "📱 Устройства: на связи, было, не подключалось"),
    _cl("cl.devices.empty", (press(Menu(action="devices").pack()),), vasya([]), "📱 Устройства: ни одного"),
    _cl("cl.dev.own", (_open(1),), ONE, "карточка своего"),
    _cl("cl.dev.own.usage", (_open(1),), vasya(PHONE, traffic=100 * G, usage=[(1, 2 * G, int(1.2 * G))]),
        "карточка своего: потребление и лимит профиля"),
    _cl("cl.dev.own.blocked", (_open(1),), vasya(PHONE, after=_own_blocked), "карточка своего: заблокировано мной"),
    _cl("cl.dev.own.rf_bytes", (_open(1),), vasya(PHONE, rf=True), "карточка своего: доступ через шлюзы включён"),
    _cl("cl.dev.own.rf_off", (_open(1),), vasya(PHONE, rf=True, rf_on=False), "карточка своего: доступ через шлюзы выключен"),
    _cl("cl.dev.own.rf_switch", (_d("rf_off", 1),), vasya(PHONE, rf=True), "доступ через шлюзы — «выключить»", _open(1)),
    _cl("cl.dev.own.online", (_open(1),), vasya(PHONE, after=_links), "карточка своего: в сети"),
    _cl("cl.dev.own.hidden", (_open(1),), vasya(PHONE, after=_hidden),
        "карточка своего: тихая блокировка и скрытая пауза администратора не видны"),
    _cl("cl.dev.unmanaged", (_open(2),), PEER, "карточка пира без ключа"),
    _cl("cl.dev.connect_menu.unmanaged", (_gen("connect_menu", 2),), PEER, "«Данные для подключения» у пира без ключа"),
    _cl("cl.gen.unmanaged", (_gen("gen_link", 2),), PEER, "выдача пира без ключа — «удали»", _open(2)),
    _cl("cl.gen.unmanaged.qr", (_gen("gen_qr", 2),), PEER, "QR пиру без ключа — «удали», QR не уходит", _open(2)),
    _cl("cl.gen.unmanaged.delete", (_delete("ask", 2),), PEER, "пир без ключа — 🗑 Удалить", _open(2),
        _gen("gen_link", 2)),
    _cl("cl.dev.pending", (_open(4),), MIX, "карточка своего: приглашение не принято"),
    _cl("cl.dev.lent", (_open(3),), MIX, "карточка переданного"),
    _cl("cl.dev.lent.capped", (_open(1),), vasya(["Ноут"], traffic=50 * G, after=_to_artyom(1)),
        "карточка переданного: лимит профиля"),
    _cl("cl.dev.held", (_open(5),), MIX, "карточка чужого в держании"),
    _cl("cl.dev.held.blocked", (_open(1),), vasya([], holds=True, after=_held_blocked),
        "карточка чужого в держании: заблокировано мной — «тобой»"),
    _cl("cl.dev.lent.blocked", (_open(1),), vasya(["Ноут"], after=_to_artyom(1, blocked=True)),
        "карточка переданного: заблокировал держатель"),
    _cl("cl.dev.held.rf_bytes", (_open(1),), HOLDS, "карточка чужого в держании: РФ-байты владельца не видны"),
    _cl("cl.dev.connect_menu", (_gen("connect_menu", 1),), ONE, "«Данные для подключения» прежнего образца — карточка"),
    _cl("cl.dev.foreign", (_open(99),), ONE, "чужое устройство — отказ"),
    _cl("cl.dev.foreign.existing", (_open(2),), vasya(PHONE, after=_petya_own), "существующее чужое устройство — отказ"),
    _cl("cl.dev.link", (_gen("gen_link", 1),), ONE, "выдача: ссылка", _open(1)),
    _cl("cl.dev.qr", (_gen("gen_qr", 1),), ONE, "выдача: QR", _open(1)),
    _cl("cl.dev.file", (_gen("gen_file", 1),), ONE, "выдача: файл", _open(1)),
    _cl("cl.dev.link.held", (_gen("gen_link", 5),), MIX, "выдача: чужое в держании", _open(5)),
    _cl("cl.finisher.menu", (press(Menu(action="main").pack()),), ONE, "«⬅️ В меню» под выдачей — главная",
        _gen("gen_link", 1)),
    _cl("cl.gen.one", (press(Menu(action="gen_link").pack()),), ONE, "🔗 с главной: одно устройство — сразу"),
    _cl("cl.gen.one.qr", (press(Menu(action="gen_qr").pack()),), ONE, "🔳 с главной: одно устройство — сразу"),
    _cl("cl.gen.one.file", (press(Menu(action="gen_file").pack()),), ONE, "📄 с главной: одно устройство — сразу"),
    _cl("cl.gen.pick", (press(Menu(action="gen_link").pack()),), TWO, "🔗 с главной: выбор устройства"),
    _cl("cl.gen.pick.qr", (press(Menu(action="gen_qr").pack()),), TWO, "🔳 с главной: выбор"),
    _cl("cl.gen.pick.file", (press(Menu(action="gen_file").pack()),), TWO, "📄 с главной: выбор"),
    _cl("cl.gen.pick.done", (_gen("gen_file", 2),), TWO, "📄 выбор → файл", press(Menu(action="gen_file").pack())),
    _cl("cl.gen.none", (press(Menu(action="gen_link").pack()),), vasya([]), "выдача без устройств — отказ"),
    _cl("cl.dev.block.ask", (_block("menu_block", 1),), ONE, "🔒 Заблокировать — подтверждение", _open(1)),
    _cl("cl.dev.block.do", (_block("block", 1),), ONE, "🔒 Заблокировать — итог на карточке", _open(1),
        _block("menu_block", 1)),
    _cl("cl.dev.unblock", (_block("menu_unblock", 1),), vasya(PHONE, after=_own_blocked), "разблокировать своё",
        _open(1)),
    _cl("cl.dev.unblock.not_blocked", (_block("menu_unblock", 1),), ONE,
        "разблокировать не заблокированное мной — отказ", _open(1)),
    _cl("cl.dev.unblock.hidden", (_block("menu_unblock", 1),), vasya(PHONE, after=_hidden),
        "разблокировать при тихой блокировке администратора — тот же отказ", _open(1)),
    _cl("cl.dev.block.held", (_block("menu_block", 5),), MIX, "🔒 чужое в держании — подтверждение", _open(5)),
    _cl("cl.dev.block.held.do", (_block("block", 5),), MIX, "🔒 чужое в держании — итог, владельцу уведомление",
        _open(5), _block("menu_block", 5)),
    _cl("cl.dev.block.lent", (_block("menu_block", 3),), MIX, "🔒 переданное — не моё управление, отказ"),
    _cl("cl.dev.delete.ask", (_delete("ask", 1),), TWO_OF_5, "🗑 Удалить — своё", _open(1)),
    _cl("cl.dev.delete.ask.only", (_delete("ask", 1),), ONE, "🗑 Удалить — единственное", _open(1)),
    _cl("cl.dev.delete.ask.lent", (_delete("ask", 3),), MIX, "🗑 Удалить — переданное", _open(3)),
    _cl("cl.dev.delete.ask.held", (_delete("ask", 5),), MIX, "🗑 Удалить — чужое в держании", _open(5)),
    _cl("cl.dev.delete.yes", (_delete("confirm", 1),), TWO_OF_5, "🗑 удалено — итог на списке", _open(1),
        _delete("ask", 1)),
    _cl("cl.dev.delete.yes.last", (_delete("confirm", 1),), ONE, "🗑 удалено последнее — итог на главной", _open(1),
        _delete("ask", 1)),
    _cl("cl.dev.delete.yes.lent", (_delete("confirm", 3),), MIX, "🗑 удалено переданное — держателю уведомление",
        _open(3), _delete("ask", 3)),
    _cl("cl.dev.delete.yes.held", (_delete("confirm", 5),), MIX, "🗑 удалено чужое — владельцу уведомление",
        _open(5), _delete("ask", 5)),
    _cl("cl.dev.rename", (_d("edit_name", 1),), ONE, "✏️ Имя — приглашение", _open(1)),
    _cl("cl.dev.rename.empty", (text("   "),), ONE, "✏️ Имя — пустое", _open(1), _d("edit_name", 1)),
    _cl("cl.dev.rename.done", (text("Айфон"),), ONE, "✏️ Имя — итог на карточке", _open(1), _d("edit_name", 1)),
    _cl("cl.dev.rename.cancel", (_x("dev", 1),), ONE, "✏️ Имя — «✖️ Отмена»", _open(1), _d("edit_name", 1)),
    _cl("cl.dev.limit", (_d("edit_traffic", 1),), ONE, "✏️ Лимит — пресеты, профиль без лимита", _open(1)),
    _cl("cl.dev.limit.capped", (_d("edit_traffic", 1),), CAPPED, "✏️ Лимит — пресеты не выше лимита профиля",
        _open(1)),
    _cl("cl.dev.limit.preset", (_ps(1, 10),), ONE, "✏️ Лимит — пресет, итог на карточке", _open(1),
        _d("edit_traffic", 1)),
    _cl("cl.dev.limit.preset_over", (_ps(1, 100),), CAPPED,
        "✏️ Лимит — пресет выше лимита профиля (кнопка старого экрана)", _open(1), _d("edit_traffic", 1)),
    _cl("cl.dev.limit.other", (_ps(1, -1),), CAPPED, "✏️ Лимит — своё число: приглашение", _open(1),
        _d("edit_traffic", 1)),
    _cl("cl.dev.limit.other.bad", (text("много"),), CAPPED, "✏️ Лимит — не число", _open(1), _d("edit_traffic", 1),
        _ps(1, -1)),
    _cl("cl.dev.limit.other.over", (text("100"),), CAPPED, "✏️ Лимит — выше лимита профиля", _open(1),
        _d("edit_traffic", 1), _ps(1, -1)),
    _cl("cl.dev.limit.other.done", (text("15"),), CAPPED, "✏️ Лимит — своё число, итог на карточке", _open(1),
        _d("edit_traffic", 1), _ps(1, -1)),
    _cl("cl.dev.transfer", (_d("transfer", 1),), ONE, "🔀 Передать — вопрос", _open(1)),
    _cl("cl.dev.transfer.blocked", (_d("transfer", 1),), vasya(PHONE, after=_own_blocked),
        "🔀 Передать заблокированное мной — подтверждение: разблокируется, когда примет", _open(1)),
    _cl("cl.dev.transfer.closed", (_d("transfer", 1),), vasya(PHONE, after=_admin_closed("admin_notified")),
        "🔀 Передать закрытое администратором — отказ с причиной", _open(1)),
    _cl("cl.dev.transfer.closed.silent", (_d("transfer_yes", 1),), vasya(PHONE, after=_admin_closed("admin_silent")),
        "🔀 Передать закрытое администратором тихо — отказ без причины", _open(1), _d("transfer", 1)),
    _cl("cl.dev.own.blocked.pending", (_open(1),), vasya(PHONE, after=_own_blocked),
        "карточка своего: заблокировано мной, приглашение ждёт активации", _d("transfer", 1), _d("transfer_yes", 1)),
    _cl("cl.dev.transfer.yes", (_d("transfer_yes", 1),), ONE, "🔀 Передать — приглашение и завершитель", _open(1),
        _d("transfer", 1)),
    _cl("cl.dev.reinvite", (_d("reinvite", 4),), MIX, "⏳ Приглашение — новый код", _open(4)),
    _cl("cl.add", (ADD,), ONE, "➕ Устройство — имя, себе"),
    _cl("cl.add.first", (ADD,), vasya([]), "➕ Устройство — первое"),
    _cl("cl.add.unlimited", (ADD,), vasya(PHONE, limit=0), "➕ Устройство — без лимита"),
    _cl("cl.add.from_devices", (_d("add", 1),), ONE, "➕ Устройство из списка", LIST),
    _cl("cl.add.friend", (FRIEND,), ONE, "➕ переключатель «для друга»", ADD),
    _cl("cl.add.self", (_d("add_self"),), ONE, "➕ переключатель обратно «для меня»", ADD, FRIEND),
    _cl("cl.add.toggle_stale", (FRIEND,), ONE, "переключатель без диалога — приглашение заново"),
    _cl("cl.add.full", (ADD,), vasya(["Телефон", "Ноутбук"], limit=2), "➕ при исчерпанном лимите — отказ"),
    _cl("cl.add.cancel", (_x("main"),), ONE, "➕ «✖️ Отмена» — главная", ADD),
    _cl("cl.add.cancel.devices", (_x("devices"),), ONE, "➕ из списка, «✖️ Отмена» — список", LIST, _d("add", 1)),
    _cl("cl.add.name.empty", (text("   "),), ONE, "➕ имя пустое", ADD),
    _cl("cl.add.name.done", (text("Ноутбук"),), ONE, "➕ себе — создано, ряд выдачи", ADD),
    _cl("cl.add.name.done.capped", (text("Ноутбук"),), CAPPED,
        "➕ себе — создано, трафик в пределах лимита профиля", ADD),
    _cl("cl.add.friend.name", (MOM,), ONE, "➕ другу — лимит пресетами", ADD, FRIEND),
    _cl("cl.add.friend.name.capped", (MOM,), CAPPED, "➕ другу — пресеты не выше лимита профиля", ADD, FRIEND),
    _cl("cl.add.friend.preset", (_ps(0, 10),), ONE, "➕ другу — пресет: приглашение и завершитель", ADD, FRIEND, MOM),
    _cl("cl.add.friend.other", (_ps(0, -1),), CAPPED, "➕ другу — своё число: приглашение", ADD, FRIEND, MOM),
    _cl("cl.add.friend.other.over", (text("100"),), CAPPED, "➕ другу — своё число выше лимита профиля", ADD, FRIEND,
        MOM, _ps(0, -1)),
    _cl("cl.add.friend.other.done", (text("20"),), CAPPED, "➕ другу — своё число: приглашение и завершитель", ADD,
        FRIEND, MOM, _ps(0, -1)),
    Shot("gst.link.dev", "guest", (start("dev-1"),), GST, "ссылка на устройство", me=P.GUEST),
    Shot("gst.link.dev.foreign", "guest", (start("dev-2"),), artyom(after=_gst_foreign),
         "ссылка на устройство владельца, не переданное гостю — главная", me=P.GUEST),
    _gst("gst.link.dev.new", (start("dev-1-n"),), GST, "ссылка на устройство из уведомления — новым сообщением"),
    _gst("gst.devices", (_fr("list"),), GST, "📱 Устройства гостя"),
    _gst("gst.devices.many", (_fr("list"),), GST_TWO, "📱 Устройства гостя: несколько"),
    _gst("gst.devices.empty", (_fr("list"),), artyom(gone=True), "📱 Устройства гостя: ни одного"),
    _gst("gst.dev", (_fr("open", 1),), GST, "карточка гостя"),
    _gst("gst.dev.owner_limit", (_fr("open", 1),), artyom(traffic=50 * G), "карточка гостя: лимит профиля владельца"),
    _gst("gst.dev.rf_bytes", (_fr("open", 1),), GST, "карточка гостя: РФ-байты владельца не видны"),
    _gst("gst.dev.blocked", (_fr("open", 1),), artyom(after=_gst_blocked), "карточка гостя: заблокировано"),
    _gst("gst.dev.foreign", (_fr("open", 2),), artyom(after=_gst_foreign),
         "чужое устройство (существующее, не переданное гостю) — отказ"),
    _gst("gst.dev.missing", (_fr("open", 99),), GST, "устройства нет — отказ"),
    _gst("gst.dev.connect_menu", (_fr("connect_menu", 1),), GST, "кнопка прежнего образца — карточка"),
    _gst("gst.gen.one", (_fr("gen_link"),), GST, "🔗 с главной: сразу"),
    _gst("gst.gen.pick", (_fr("gen_link"),), GST_TWO, "🔗 с главной: выбор"),
    _gst("gst.gen.pick.qr", (_fr("gen_qr"),), GST_TWO, "🔳 с главной: выбор"),
    _gst("gst.gen.pick.done", (_fr("gen_qr", 2),), GST_TWO, "🔳 выбор → QR", _fr("gen_qr")),
    _gst("gst.gen.none", (_fr("gen_link"),), artyom(gone=True), "выдача без устройств — отказ"),
    _gst("gst.dev.link", (_fr("gen_link", 1),), GST, "выдача: ссылка", _fr("open", 1)),
    _gst("gst.dev.file", (_fr("gen_file", 1),), GST, "выдача: файл", _fr("open", 1)),
    _gst("gst.finisher.menu", (_fr("refresh"),), GST, "«⬅️ В меню» под выдачей — главная", _fr("gen_link", 1)),
    _gst("gst.block.ask", (_block("menu_block", 1),), GST, "🔒 Заблокировать — подтверждение", _fr("open", 1)),
    _gst("gst.block.do", (_block("block", 1),), GST, "🔒 Заблокировать — итог", _fr("open", 1),
         _block("menu_block", 1)),
    _gst("gst.block.cancel", (_fr("open", 1),), GST, "🔒 «⬅️ Отмена» — карточка", _fr("open", 1),
         _block("menu_block", 1)),
    _gst("gst.unblock", (_block("menu_unblock", 1),), artyom(after=_gst_blocked), "разблокировать", _fr("open", 1)),
    _gst("gst.delete.ask", (_delete("ask", 1),), GST, "🗑 Удалить — единственное: предупреждение", _fr("open", 1)),
    _gst("gst.delete.ask.many", (_delete("ask", 2),), GST_TWO, "🗑 Удалить — одно из двух", _fr("open", 2)),
    _gst("gst.delete.yes", (_delete("confirm", 1),), GST, "🗑 удалено последнее — главная без устройств",
         _fr("open", 1), _delete("ask", 1)),
    _gst("gst.delete.yes.many", (_delete("confirm", 2),), GST_TWO, "🗑 удалено одно из двух", _fr("open", 2),
         _delete("ask", 2)),
)


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_the_devices_section_is_the_one_of_the_target_map(shot, tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


def _body(found: tuple[str, str]) -> str:
    """Эталон без шапки «### id — название» (каталог отдаёт пару: заголовок и блок с шапкой)."""
    return found[1].split("\n", 1)[1]


@pytest.mark.parametrize("plain, hidden", [("cl.dev.own", "cl.dev.own.hidden"), ("cl.devices.one", "cl.devices.hidden"),
                                           ("cl.dev.unblock.not_blocked", "cl.dev.unblock.hidden")])
def test_hidden_reasons_give_the_same_screens_and_refusals(plain, hidden):
    """Тихая блокировка устройства и скрытая пауза администратора: те же экраны и тот же отказ, что без них."""
    got = catalog.load("client")
    assert _body(got[plain]) == _body(got[hidden]), f"{hidden} выдаёт скрытое: отличается от {plain}"
