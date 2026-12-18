"""Карточка профиля у администратора — эталоны 4.2.0 на стенде над собранной ролью сервера: истекает, истекла до
такта и после него, ждёт приглашения, профиля нет, предел трафика без трафика и исчерпанный, строка доступа через
шлюзы по разрешению, включённости и самопроверке; на стенде двух ролей (шлюз «NASPi» несёт трафик, учёт через
шлюзы — таблицей учёта): карточка с трафиком через шлюзы, пауза, ручная блокировка, устройства не влезли, ссылка
`/start cl-<n>` — та же карточка на месте живого меню или новым сообщением, профиля нет, профиль администратора и
служебный — главная; ссылка своего вида без экрана — команда и служебное убраны, главная новым меню, прежнее гаснет.

Цена ошибки: администратор видит истекающую подписку бессрочной, истёкшую — действующей, предел трафика —
безлимитом, доступ через шлюзы у того, кому он не выдан, или ссылка из уведомления открывает не тот экран либо
стирает всю историю меню.
"""
from __future__ import annotations

import re

from typing import Awaitable, Callable

import pytest

from awgbot.agent.devices import api as devices_api
from awgbot.bot.store import content
from awgbot.proto.types import WgKey, WgPriv
from awgbot.render import device_label

from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit.world_updates import Releases
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_profiles as WP
from tests5.bot.screens.kit.host import IFACE, SUBNET, _key
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import PEERS, Shot, press, stand, start, take
from tests5.bot.screens.kit.tape import Tape, serialize
from tests5.bot.screens.kit.world import ADMIN

READY = (start(""),)


def _open(n: int) -> tuple:
    return (press(f"c:open:{n}"),)


ALONE = (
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
    Shot("adm.cl.pending", "admin", _open(WP.PT), WP.people, "карточка: приглашение не принято", me=ADMIN,
         ready=READY),
    Shot("adm.cl.expired", "admin", _open(WP.BR), WP.br_lapsed, "карточка: подписка истекла", me=ADMIN,
         ready=READY),
    Shot("adm.cl.expired.status", "admin", _open(WP.BR), WP.br_lapsed_status,
         "карточка: истёкшая, доступ приостановлен", me=ADMIN, ready=READY),
    Shot("adm.cl.rf.selfcheck", "admin", _open(3), WP.rf_matrix(enabled=True, resolver=False),
         "строка РФ в карточке профиля: самопроверка обвязки не прошла — «0 ГБ» остаётся", me=ADMIN, ready=READY),
)

PairWorld = Callable[[Pair], Awaitable[None]]


def _paired(sid: str, steps: tuple, world: PairWorld, ready: tuple = READY) -> tuple[Shot, PairWorld]:
    return Shot(sid, "admin", steps, None, catalog.load("admin")[sid][0], me=ADMIN, ready=ready), world


KS_CARD = (press(f"c:open:{WP.KS}"),)
PAIRED: tuple[tuple[Shot, PairWorld], ...] = (
    _paired("adm.cl", KS_CARD, WP.carried_late),
    _paired("adm.cl.paused", KS_CARD, WP.ks_paused),
    _paired("adm.cl.blocked", KS_CARD, WP.ks_blocked_carried),
    _paired("adm.cl.many", KS_CARD, WP.ks_many),
    _paired("adm.cl.many.paused", KS_CARD, WP.ks_many_paused),
    _paired("adm.cl.traffic_limit", KS_CARD, WP.ks_traffic(100)),
    _paired("adm.cl.traffic_out", KS_CARD, WP.ks_traffic(4, out=True)),
    _paired("adm.cl.traffic_blocked", KS_CARD, WP.ks_traffic(4, out=True, block="admin_notified")),
    _paired("adm.cl.rf.on.5", _open(5), WP.rf_matrix_carried(enabled=True)),
    _paired("adm.cl.rf.off.6", _open(6), WP.rf_matrix_carried(enabled=False)),
    _paired("adm.link.cl", (start(f"cl-{WP.KS}"),), WP.carried_late, ready=()),
    _paired("adm.link.cl.live", (start(""), start(f"cl-{WP.KS}")), WP.carried_late, ready=()),
    _paired("adm.link.cl.new", (start(""), start(f"cl-{WP.KS}-n")), WP.carried_late, ready=()),
    _paired("adm.cl.admin", _open(WP.ADM), WP.main_carried),
    _paired("adm.link.cl.missing", (start("cl-99"),), WP.main_carried, ready=()),
    _paired("adm.link.cl.admin", (start(f"cl-{WP.ADM}"),), WP.main_carried, ready=()),
)
SHOTS = ALONE + tuple(c[0] for c in PAIRED)       # для потолка «эталон без сценария»


@pytest.mark.parametrize("shot", ALONE, ids=[s.id for s in ALONE])
async def test_the_profile_card_is_what_the_admin_saw_in_the_previous_version(shot, tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


async def _take_paired(tmp_path, monkeypatch, sockdir, shot: Shot, world: PairWorld) -> str:
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone,
                    nets={"updates": Releases()}) as p:
        with p.sessions():
            await world(p)
            return await take(shot, p.server)


@pytest.mark.parametrize("case", PAIRED, ids=[c[0].id for c in PAIRED])
async def test_the_card_with_a_gateway_is_what_the_admin_saw_in_the_previous_version(case, tmp_path, monkeypatch,
                                                                                   sockdir):
    shot, world = case
    block = await _take_paired(tmp_path, monkeypatch, sockdir, shot, world)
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


@pytest.mark.parametrize("payload", ["cl-99", f"cl-{WP.ADM}", "cl-1"], ids=["missing", "admin", "service"])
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


@pytest.mark.parametrize("payload", ["cl-99", f"cl-{WP.ADM}", "cl-1"], ids=["missing", "admin", "service"])
async def test_a_link_to_no_card_puts_the_main_in_place_of_the_live_menu(payload, tmp_path, monkeypatch, sockdir):
    """Карточки нет — экраном ссылки служит главная: живое меню правится на месте, история меню цела."""
    main = await _main(tmp_path, monkeypatch, sockdir)
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(Shot("adm.link.x", "admin", (start(payload),), WP.people, me=ADMIN, ready=READY), s)
    want = [f"> /start {payload}", "- delete #1", "= edit #2"]
    assert block.split("\n")[1:4] == want and _after(block, "= edit #2") == main


async def test_a_new_link_to_no_card_puts_the_main_below_and_dims_the_live_menu(tmp_path, monkeypatch, sockdir):
    main = await _main(tmp_path, monkeypatch, sockdir)
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(Shot("adm.link.x", "admin", (start("cl-99-n"),), WP.people, me=ADMIN, ready=READY), s)
    want = ["> /start cl-99-n", "- delete #1", "- markup off #2", "+ send #3"]
    assert block.split("\n")[1:5] == want and _after(block, "+ send #3") == main


@pytest.mark.parametrize("payload", ["online", "online-n"], ids=["live", "new"])
async def test_a_link_of_a_kind_without_a_screen_clears_the_service_and_sends_the_main_anew(payload, tmp_path,
                                                                                           monkeypatch, sockdir):
    """Вид ссылки бот узнаёт, а экрана у него нет: команда и служебное убраны, главная — новым меню, живое гаснет;
    метка «-n» тут ничего не меняет — экран ссылки и так внизу."""
    main = await _main(tmp_path, monkeypatch, sockdir)
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await WP.people(s.world)
        await s.bot.deliver()
        await s.bot.say(ADMIN, "/start")
        await s.bot.deliver()
        served = await s.bot.bot.send_message(ADMIN, "x")
        await s.bot.db.run(content.add, ADMIN, served.message_id)
        tape = Tape(s.bot.tg, ADMIN, PEERS)
        cmd = s.bot.message(ADMIN, f"/start {payload}")
        tape.step(f"> /start {payload}", person=cmd.message_id)
        await s.bot.send(cmd)
        await s.bot.deliver()
        block = serialize("adm.link.x", "", tape.record())
    want = [f"> /start {payload}", "- delete #1", "- delete #2", "- markup off #3", "+ send #4"]
    assert block.split("\n")[1:6] == want and _after(block, "+ send #4") == main


async def _keyless(w) -> None:
    """Пир, которого сервер не заводил, переведён в профиль Ксюши и назван: закрытого ключа у сервера нет."""
    await WP.people(w)
    dev = w.inner("devices").quarantine(WgKey(_key(72)), WgPriv(_key(73)), f"{SUBNET}.72", IFACE)
    await w.wire(w.admin, devices_api.Api, "devices", "move", dev, WP.KS, True)
    await w.wire(w.admin, devices_api.Api, "devices", "rename", dev, "Роутер")


async def test_a_device_without_a_key_on_the_server_is_marked_on_its_button(tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(Shot("adm.cl.x", "admin", _open(WP.KS), _keyless, me=ADMIN, ready=READY), s)
    router = device_label.label("Роутер", "🔴", gateway=False, keyless=True)
    phone = device_label.label("Телефон", "🟢", gateway=False, keyless=False)
    assert f"[{router} | d:open:" in block and f"[{phone} | d:open:3]" in block


LENDER, HOLDER = 5000, 4000                       # держатель стал участником раньше владельца — номер меньше


async def _lent_to_an_earlier_one(w) -> None:
    """Аня — владелец №3; Борис — владелец №4, его «Телефон» держит Аня."""
    await A.base(w)
    assert await P.owner(w, "Аня", HOLDER) == 3
    borya = await P.owner(w, "Борис", LENDER)
    assert borya == 4
    await P.lend(w, LENDER, await P.device(w, LENDER, borya, "Телефон"), HOLDER)
    W.at(w, P.NOW)


async def test_the_name_on_the_card_links_to_the_owner_not_to_an_earlier_holder(tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(Shot("adm.cl.x", "admin", _open(4), _lent_to_an_earlier_one, me=ADMIN, ready=READY), s)
    assert f'<a href="tg://user?id={LENDER}">Борис</a>' in block, block
    assert f"tg://user?id={HOLDER}" not in block, block
