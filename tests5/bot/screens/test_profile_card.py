"""Карточка профиля у администратора — эталоны 4.2.0 на стенде над собранной ролью сервера: истекает, профиля нет,
предел трафика без трафика, строка доступа через шлюзы по разрешению и включённости; ссылка `/start cl-<n>` — та же карточка на месте живого меню или новым
сообщением, профиля нет и профиль администратора — главная.

Цена ошибки: администратор видит истекающую подписку бессрочной, предел трафика — безлимитом, доступ через
шлюзы у того, кому он не выдан, или ссылка из уведомления открывает не тот экран.
"""
from __future__ import annotations

import re

import pytest

from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world_profiles as WP
from tests5.bot.screens.kit.shots import Shot, press, stand, start, take
from tests5.bot.screens.kit.world import ADMIN

READY = (start(""),)


def _open(n: int) -> tuple:
    return (press(f"c:open:{n}"),)


SHOTS = (
    Shot("adm.cl.expiring", "admin", _open(WP.BR), WP.people, "карточка: истекает, лимит исчерпан", me=ADMIN,
         ready=READY),
    Shot("adm.cl.missing", "admin", _open(99), WP.people, "профиля нет", me=ADMIN, ready=READY),
    Shot("adm.cl.zero_limited", "admin", _open(WP.FOREVER), WP.zero_limited, "карточка: ноль трафика при лимите",
         me=ADMIN, ready=READY),
    Shot("adm.cl.rf.on.3", "admin", _open(3), WP.rf_matrix(enabled=True),
         "строка РФ в карточке профиля: функция включена, РФ разрешён, за месяц 0 ГБ", me=ADMIN, ready=READY),
    Shot("adm.cl.rf.on.4", "admin", _open(4), WP.rf_matrix(enabled=True),
         "строка РФ в карточке профиля: функция включена, РФ не разрешён, за месяц 0 ГБ", me=ADMIN, ready=READY),
    Shot("adm.cl.rf.off.3", "admin", _open(3), WP.rf_matrix(enabled=False),
         "строка РФ в карточке профиля: функция выключена, РФ разрешён, за месяц 0 ГБ", me=ADMIN, ready=READY),
)


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_the_profile_card_is_what_the_admin_saw_in_the_previous_version(shot, tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


def _card() -> tuple[str, str]:
    """(заголовок, текст с кнопками) карточки Бори из эталона нажатия — ссылка показывает ту же карточку."""
    block = catalog.load("admin")["adm.cl.expiring"][1]
    title, _step, _edit, rest = block.split("\n", 3)
    return title, rest.replace("~ (пустой ответ)\n", "")


LINKS = (
    (Shot("adm.cl.expiring", "admin", (start(f"cl-{WP.BR}"),), WP.people, me=ADMIN),
     f"> /start cl-{WP.BR}\n- delete #1\n+ send #2\n"),
    (Shot("adm.cl.expiring", "admin", (start(f"cl-{WP.BR}"),), WP.people, me=ADMIN, ready=READY),
     f"> /start cl-{WP.BR}\n- delete #1\n= edit #2\n"),
    (Shot("adm.cl.expiring", "admin", (start(f"cl-{WP.BR}-n"),), WP.people, me=ADMIN, ready=READY),
     f"> /start cl-{WP.BR}-n\n- delete #1\n- markup off #2\n+ send #3\n"),
)


@pytest.mark.parametrize("shot,steps", LINKS, ids=["fresh", "live", "new"])
async def test_a_link_to_the_card_shows_the_card_in_place_of_the_menu_or_below_it(shot, steps, tmp_path, monkeypatch,
                                                                                  sockdir):
    title, card = _card()
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(shot, s)
    lines = block.split("\n")
    want = steps.rstrip("\n").split("\n")
    assert lines[1:1 + len(want)] == want and _after(block, want[-1]) == card.rstrip("\n")


_CALL = re.compile(r"(?:\+ send|= edit|- |~ )")


def _after(block: str, head: str) -> str:
    """Текст с кнопками вызова `head` ленты — до следующего вызова."""
    lines = block.split("\n")
    i = lines.index(head) + 1
    out = []
    while i < len(lines) and not _CALL.match(lines[i]):
        out.append(lines[i])
        i += 1
    return "\n".join(out).rstrip("\n")


async def _main(tmp_path, monkeypatch, sockdir) -> str:
    """Главная той же установки — текст с кнопками первой отправки."""
    async with stand(tmp_path / "main", monkeypatch, sockdir) as s:
        block = await take(Shot("adm.main", "admin", (start(""),), WP.people, me=ADMIN), s)
    return _after(block, "+ send #2")


@pytest.mark.parametrize("payload", ["cl-99", f"cl-{WP.ADM}"], ids=["missing", "admin"])
async def test_a_link_to_no_card_shows_the_main_and_the_command_is_gone(payload, tmp_path, monkeypatch, sockdir):
    main = await _main(tmp_path, monkeypatch, sockdir)
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(Shot("adm.link.x", "admin", (start(payload),), WP.people, me=ADMIN), s)
    assert block.split("\n")[2:4] == ["- delete #1", "+ send #2"] and _after(block, "+ send #2") == main


async def test_pressing_the_admin_profile_shows_the_main_in_place(tmp_path, monkeypatch, sockdir):
    main = await _main(tmp_path, monkeypatch, sockdir)
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(Shot("adm.cl.x", "admin", _open(WP.ADM), WP.people, me=ADMIN, ready=READY), s)
    assert block.split("\n")[2] == "= edit #1" and _after(block, "= edit #1") == main
