"""Главные по ссылкам и кнопкам, которые не ведут никуда, кроме главной: «В меню» пользователя и гостя, ссылка на
список администратора у пользователя и гостя (и с меткой «новым сообщением» при живом меню), ссылка на подписку у гостя,
чужая ссылка, список неизвестного вида и вида агента у администратора, упакованная кнопка чужого вида у всех трёх —
эталоны на стенде над собранной ролью сервера.

Цена ошибки: человек по старой ссылке из чата получает «такого кода нет» или чужой экран вместо своей главной,
а нажатие устаревшей кнопки списка меняет экран, который он сейчас видит.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import FriendCB, Menu
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_profiles as WP
from tests5.bot.screens.kit.shots import Shot, press, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, PERSON
from tests5.bot.screens.test_client_main import vasya
from tests5.bot.screens.test_holder_main import artyom

MAIN = start("")
ONE = vasya(["Телефон"])
GST = artyom()
SIGNS = ((PERSON, "Вася", ""), (P.GUEST, "Артём", ""))


def _cl(sid: str, steps: tuple, title: str, *ready: tuple[str, str]) -> Shot:
    return Shot(sid, "client", steps, ONE, title, ready=ready, signs=SIGNS)


def _gst(sid: str, steps: tuple, title: str, *ready: tuple[str, str]) -> Shot:
    return Shot(sid, "guest", steps, GST, title, me=P.GUEST, ready=ready, signs=SIGNS)


def _adm(sid: str, steps: tuple, title: str, *ready: tuple[str, str]) -> Shot:
    return Shot(sid, "admin", steps, WP.people, title, me=ADMIN, ready=ready)


# reply-клавиатуры в 5.0.0 нет: ввод отменяет «✖️ Отмена» под приглашением (`CancelCB`), а текст с теми же словами —
# обычный ввод, а не отмена
REMOVED = {"cl.reply_cancel"}
SHOTS = (
    _cl("cl.main.back", (press(Menu(action="main").pack()),), "«В меню» из устройств — главная на месте",
        MAIN, press(Menu(action="devices").pack())),
    _cl("cl.link.list", (start("list-gwnets-2"),), "ссылка на список админа — своя главная, без «уже есть доступ»"),
    _cl("cl.link.list.press", (press("ls:gwnets:2::0"),),
        "упакованная кнопка списка админа — молча, экран не меняется", MAIN),
    _cl("cl.link.list.live", (start("list-gwnets-2-n"),),
        "ссылка на список админа с меткой при живом меню — главная, команда убрана", MAIN),
    _gst("gst.link.sub", (start("sub"),), "ссылка на подписку — у гостя главная"),
    _gst("gst.refresh", (press(FriendCB(action="refresh").pack()),), "«В меню» из устройств — главная на месте",
         MAIN, press(FriendCB(action="list").pack())),
    _gst("gst.link.list", (start("list-gwnets-2"),), "ссылка на список админа — главная гостя, без «Такого кода нет»"),
    _gst("gst.link.list.press", (press("ls:drift:1::0"),), "упакованная кнопка списка админа — молча", MAIN),
    _adm("adm.list.press.foreign", (press("ls:tunaddr:0::0"),),
         "кнопка вида агента у основного бота — молча, экран не меняется", MAIN),
    _adm("adm.link.unknown", (start("whatever"),), "чужая ссылка — главная"),
    _adm("adm.list.unknown", (start("list-nosuch"),), "вид неизвестен (ссылка новее бота) — главная", MAIN),
    _adm("adm.list.agent_kind", (start("list-sshfrom"),), "вид агента у основного бота — главная", MAIN),
)


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_a_link_or_a_button_leading_nowhere_else_brings_the_main(shot, tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(shot, s)
        claims = [a for a in s.agent.log.acts if a[1] == "identity.claim" and a[0] == f"telegram:{shot.me}"]
    # ссылка на экран кодом не бывает: ни одного предъявления, кроме тех, что сделал мир
    assert all(outcome == "ok" for _, _, outcome in claims), claims
    catalog.check(shot.role, {shot.id: block})

