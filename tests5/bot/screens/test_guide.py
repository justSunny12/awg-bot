"""«❓ Как подключить» пользователя и гостя — эталоны по целевой карте экранов на стенде над собранной ролью сервера:
выбор платформы, шаги установки со скриншотами и без, «🎛 VPN в шторку», подключение — выбор устройства, заведение
внутри гайда, выдача без выхода и «📶 Подключаемся».

Цена ошибки: человек застревает на шаге со скриншотом без кнопок; ключ остаётся в чате после выхода в меню; гость
видит кнопку заведения, которой у него нет; после заведения шаг теряет вариант iPhone / iPad.
"""
from __future__ import annotations

from typing import Any, Callable

import pytest

from awgbot.bot.callbacks import CancelCB, DeviceCB, FriendCB, GuideCB, HelpCB, Menu
from awgbot.bot.handlers.guide import steps
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.shots import Shot, press, stand, start, take, text
from tests5.bot.screens.kit.world import World
from tests5.bot.screens.test_client_main import stranger, vasya
from tests5.bot.screens.test_holder_main import OWNER, artyom

MAIN = start("")
WorldFn = Callable[[World], Any]


def _user(names: list[str], **kw: Any) -> tuple[WorldFn, dict[int, int]]:
    """Владелец «Вася» с устройствами по порядку; номера устройств — в словарь (с 1) по ходу сборки мира."""
    ids: dict[int, int] = {}

    async def keep(w: World, cid: int, devs: list) -> None:
        ids.update({i: int(d.id) for i, d in enumerate(devs, 1)})
    return vasya(names, after=keep, **kw), ids


def _holder(names: list[str]) -> tuple[WorldFn, dict[int, int]]:
    """«Вася» передал держателю «Артём» устройства по порядку."""
    ids: dict[int, int] = {}

    async def build(w: World) -> None:
        W.at(w, P.NOW - P.LEAD)
        await W.admin(w)
        cid = await P.owner(w, "Вася", OWNER)
        for i, name in enumerate(names, 1):
            dev = await P.device(w, OWNER, cid, name)
            await P.lend(w, OWNER, dev, P.GUEST, label="Артём")
            ids[i] = int(dev.id)
        W.at(w, P.NOW)
        await P.alive(w)
    return build, ids


def _g(guide: str, step: int = 0, **kw: Any) -> tuple[str, Any]:
    return press(GuideCB(guide=guide, step=step, **kw).pack())


def _dev(ids: dict[int, int], n: int, guide: str = "connect", kind: str = "") -> tuple[str, Any]:
    """Шаг подключения устройству `n` мира: номер известен только после сборки мира."""
    return ("press", lambda: GuideCB(guide=guide, step=1, dev=ids[n], kind=kind).pack())


def _pick(ids: dict[int, int], n: int) -> tuple[str, Any]:
    return ("press", lambda: DeviceCB(action="gen_guide", device_id=ids[n]).pack())


ONE, ONE_IDS = _user(["Телефон"])
TWO, _ = _user(["Телефон", "Ноутбук"])
FULL, _ = _user(["Телефон", "Ноутбук"], limit=2)
NONE, _ = _user([])
G1, G1_IDS = _holder(["Телефон Артёма"])
G2, G2_IDS = _holder(["Телефон Артёма", "Ноутбук Артёма"])
HELP = press(HelpCB(platform="root").pack())
KEY = press(Menu(action="gen_link").pack())


def _given(guide: str, step: int = 0, kind: str = "link") -> tuple[str, Any]:
    """Кнопка гайда, открытого из-под выданного кода."""
    return ("press", lambda: GuideCB(guide=guide, step=step, dev=ONE_IDS[1], kind=kind).pack())


BELOW = _given("root")
FR_HELP = press("fr:help:0")
GUEST_MAIN = start("")


def _cl(sid: str, world: WorldFn, title: str, step: tuple[str, Any], *ready: tuple[str, Any]) -> Shot:
    return Shot(sid, "client", (step,), world, title, ready=(MAIN, *ready))


def _gst(sid: str, world: WorldFn, title: str, step: tuple[str, Any], *ready: tuple[str, Any]) -> Shot:
    return Shot(sid, "guest", (step,), world, title, me=P.GUEST, ready=(GUEST_MAIN, *ready))


def _platform(g: str, n: int) -> list[Shot]:
    """Шаг 1 — с выбора платформы, прочие — кнопкой шага; шаг после скриншота нажат на скриншоте."""
    out = [_cl(f"cl.guide.{g}.0", ONE, f"гайд {g}, шаг 1", press(HelpCB(platform=g).pack()), HELP)]
    for s in range(1, n):
        after_shot = (g, s - 1) in steps.IMAGES
        out.append(_cl(f"cl.guide.{g}.{s}", ONE, f"гайд {g}, шаг {s + 1}", _g(g, s),
                       *((_g(g, s - 1),) if after_shot else ())))
    return out


# выход из гайда после выдачи: ключ уходит из чата
ADDED = {"cl.help.below", "cl.help.below.menu", "cl.help.below.end", "cl.help.below.end.apple", "cl.guide.connect.link.menu", "gst.guide.connect.link.menu"}
REMOVED: set[str] = set()
SHOTS = (
    Shot("cl.help.skip", "client", (press(HelpCB(platform="skip").pack()),), stranger,
         "после активации: «✅ Настрою сам»", ready=(start("CTEST0000001"),)),
    _cl("cl.help", ONE, "❓ Как подключить", HELP),
    _cl("cl.help.below", ONE, "❓ Как подключить из-под ключа — ниже него, ключ без кнопок", BELOW, KEY),
    _cl("cl.help.below.menu", ONE, "выход из гайда, открытого из-под ключа, — ключ убран", press(Menu(action="main").pack()),
        KEY, BELOW),
    _cl("cl.help.below.end", ONE, "гайд из-под ключа: установил — сразу «Подключаемся», устройство не спрашивается",
        _given("android", 99), KEY, BELOW, _given("android")),
    _cl("cl.help.below.end.apple", ONE, "гайд из-под ключа, iPhone: «Подключаемся» со шторкой", _given("apple", 99), KEY, BELOW),
    *_platform("apple", 6), *_platform("android", 2), *_platform("windows", 2), *_platform("mac", 2),
    _cl("cl.guide.apple.back", ONE, "гайд apple: «Назад» со скриншота на текст", _g("apple", 0), _g("apple", 1)),
    _cl("cl.guide.connect.0", TWO, "подключение, шаг 1: устройства", _g("connect")),
    _cl("cl.guide.connect.0.none", NONE, "подключение, шаг 1: устройств нет", _g("connect")),
    _cl("cl.guide.connect.0.full", FULL, "подключение, шаг 1: лимит — без ➕", _g("connect")),
    _cl("cl.guide.connect_apple.0", ONE, "подключение Apple, шаг 1", _g("connect_apple")),
    _cl("cl.guide.connect.pick", ONE, "подключение: выбрано устройство — способ", _pick(ONE_IDS, 1), _g("connect")),
    _cl("cl.guide.connect.link", ONE, "подключение: ссылка и шаг «Подключаемся»", _dev(ONE_IDS, 1, kind="link"),
        _g("connect"), _pick(ONE_IDS, 1)),
    _cl("cl.guide.connect.file", ONE, "подключение: файл и шаг «Подключаемся»", _dev(ONE_IDS, 1, kind="file"),
        _g("connect"), _pick(ONE_IDS, 1)),
    _cl("cl.guide.connect_apple.qr", ONE, "подключение Apple: QR и шаг со шторкой",
        _dev(ONE_IDS, 1, guide="connect_apple", kind="qr"), _g("connect_apple"), _pick(ONE_IDS, 1),
        _g("connect_apple", 0)),
    _cl("cl.guide.connect.back", ONE, "подключение: «Назад» к способу", _dev(ONE_IDS, 1),
        _g("connect"), _pick(ONE_IDS, 1), _dev(ONE_IDS, 1, kind="link")),
    _cl("cl.guide.connect.link.menu", ONE, "подключение: «⬅️ В меню» после выдачи — ключ убран",
        press(Menu(action="main").pack()), _g("connect"), _pick(ONE_IDS, 1), _dev(ONE_IDS, 1, kind="link")),
    _cl("cl.guide.add", ONE, "подключение: ➕ имя", _g("connect", -1), _g("connect")),
    _cl("cl.guide.add.full", FULL, "подключение: ➕ при лимите — отказ", _g("connect", -1), _g("connect")),
    _cl("cl.guide.add.done", ONE, "подключение: ➕ создано — способ", text("Айпад"), _g("connect"), _g("connect", -1)),
    _cl("cl.guide.add.empty", ONE, "подключение: ➕ имя пустое", text("   "), _g("connect"), _g("connect", -1)),
    _cl("cl.guide.add.cancel", ONE, "подключение: ➕ «✖️ Отмена» — тот же шаг",
        press(CancelCB(kind="guide", ref=1).pack()), _g("connect_apple"), _g("connect_apple", -1)),
    *[_cl(f"cl.guide.toggle.{s}", ONE, f"шторка, шаг {s + 1}", _g("toggle", s)) for s in range(2)],
    _gst("gst.help", G1, "❓ Как подключить", FR_HELP),
    _gst("gst.guide.android.0", G1, "гайд Android у гостя, шаг 1", press(HelpCB(platform="android").pack()), FR_HELP),
    _gst("gst.guide.android.1", G1, "гайд Android у гостя, последний шаг", _g("android", 1)),
    _gst("gst.guide.apple.0", G1, "гайд Apple у гостя, шаг 1 (скриншот)", press(HelpCB(platform="apple").pack()),
         FR_HELP),
    _gst("gst.guide.connect.0", G2, "подключение у гостя: устройства без ➕", _g("connect")),
    _gst("gst.guide.connect.0.none", artyom(gone=True), "подключение у гостя без устройств", _g("connect")),
    _gst("gst.guide.connect.pick", G2, "подключение у гостя: способ", _pick(G2_IDS, 2), _g("connect")),
    _gst("gst.guide.connect.link", G1, "подключение у гостя: ссылка и «Подключаемся»", _dev(G1_IDS, 1, kind="link"),
         _g("connect"), _pick(G1_IDS, 1)),
    _gst("gst.guide.connect.link.menu", G1, "подключение у гостя: «⬅️ В меню» после выдачи — ключ убран",
         press(FriendCB(action="refresh").pack()), _g("connect"), _pick(G1_IDS, 1), _dev(G1_IDS, 1, kind="link")),
)


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_the_guide_is_the_one_of_the_target_map(shot, tmp_path, monkeypatch, sockdir):
    monkeypatch.setattr(steps, "_files", {})
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})

