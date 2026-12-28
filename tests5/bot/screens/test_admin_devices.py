"""Карточка устройства у администратора и всё, что она делает, — эталоны по целевой карте экранов на стенде над
собранной ролью сервера: карточка из списков, ссылкой и прежней кнопкой; имя, предел, перенос со слотом и без,
блокировка с тумблером и снятие причин, удаление; «➕ Устройство» себе и профилю, «➕ Слот и добавить», место,
занятое самим владельцем, пока вводилось имя, и уведомление владельцу о новом устройстве; строка доступа через шлюзы
по включённости, разрешению, РФ-трафику месяца и самопроверке — на стенде двух ролей (шлюз «NASPi»); ссылка
`/start dev-<n>-n` — карточка новым сообщением.

Цена ошибки: администратор не видит причину закрытия или видит не того владельца; перенос или слот уходит дважды;
удаление по кнопке старого сообщения; возврат после удаления — на экран, где устройство ещё числится; РФ-трафик
устройства пропадает с карточки, когда доступ выключили или отозвали.
"""
from __future__ import annotations

import pytest

from awgbot.agent.traffic import api as traffic_api
from awgbot.bot.callbacks import AdminSelfCB, BlockCB, ClientCB, DelDeviceCB, DeviceCB, PresetCB, ReassignCB
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world_devices as WD
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_profiles as WP
from tests5.bot.screens.kit.shots import Shot, elsewhere, press, stand, start, take, text
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.test_profile_card import _paired, _take_paired

G = P.G
MAIN = start("")


def _d(action: str, n: int) -> tuple[str, str]:
    return press(DeviceCB(action=action, device_id=n).pack())


def _bl(action: str, n: int, kind: str = "") -> tuple[str, str]:
    return press(BlockCB(target="dev", action=action, ref=n, kind=kind).pack())


def _dd(n: int, stage: str) -> tuple[str, str]:
    return press(DelDeviceCB(device_id=n, stage=stage).pack())


def _ra(n: int, p: int, stage: str = "go") -> tuple[str, str]:
    return press(ReassignCB(device_id=n, client_id=p, stage=stage).pack())


def _c(action: str, p: int) -> tuple[str, str]:
    return press(ClientCB(action=action, client_id=p).pack())


def _ps(n: int, val: int) -> tuple[str, str]:
    return press(PresetCB(kind="devlimit", ref=n, val=val).pack())


def _limits(profile_gb: int = 0, **devices: int):
    """Типичная установка с пределом профиля Ксюши и своими пределами устройств (`d<номер>=ГБ`)."""
    async def build(w: World) -> None:
        await WP.people(w)
        if profile_gb:
            await w.wire(w.admin, traffic_api.Api, "traffic", "limit_profile_put", WP.KS, profile_gb * G, False)
        for key, gb in devices.items():
            await w.wire(w.admin, traffic_api.Api, "traffic", "limit_device_put", int(key[1:]), gb * G)
    return build


async def _watch(w: World) -> None:
    """У Ксюши третьим — «Часы» без трафика со своим пределом 50 ГБ (4.2.0: `_zero_limited` у устройства)."""
    await WP.people(w)
    watch = await P.device(w, WD.KS_TG, WD.KS, "Часы")
    assert watch.id == 7, f"«Часы» — номер {watch.id}"
    await P.device_limit(w, WD.KS_TG, watch, 50 * G)


# Ксюша сама заводит «Часы» из своего чата, пока администратор вводит имя устройства ей
_KS_ADDS = (elsewhere(WD.KS_TG, start("")), elsewhere(WD.KS_TG, press(DeviceCB(action="add").pack())),
            elsewhere(WD.KS_TG, text("Часы")))


def _adm(sid: str, steps: tuple, world, title: str, *ready: tuple[str, str]) -> Shot:
    return Shot(sid, "admin", steps, world, title, me=ADMIN, ready=(MAIN, *ready))


ADDED = {"adm.self.add.first", "adm.self.add.list", "adm.self.add.bad", "adm.dev.name.bad", "adm.dev.limit.other.bad", "adm.dev.block.own",
         "adm.dev.unblock.one", "adm.dev.unblock.all"}
REMOVED: set[str] = set()
ALONE = (
    _adm("adm.self.add", (press(AdminSelfCB(action="add").pack()),), WP.people, "своё устройство: имя"),
    _adm("adm.self.add.first", (press(AdminSelfCB(action="add").pack()),), WP.quiet,
         "первое своё устройство: блок «Мои устройства» остался без единственной кнопки"),
    _adm("adm.self.add.list", (press(AdminSelfCB(action="add_mine").pack()),), WD.self_roomy,
         "своё устройство из списка, лимит задан", press("m:devices")),
    _adm("adm.self.add.bad", (text("я" * 65),), WP.people, "своё устройство: имя длинное — тот же ввод",
         press(AdminSelfCB(action="add").pack())),
    _adm("adm.self.add.done", (text("iPad"),), WP.people, "своё устройство создано",
         press(AdminSelfCB(action="add").pack())),
    _adm("adm.self.add.full", (press(AdminSelfCB(action="add").pack()),), WD.self_limited,
         "своё устройство при занятом лимите — сколько удалить"),
    _adm("adm.dev.own", (_d("open", 1),), WP.people, "карточка своего устройства"),
    _adm("adm.dev.client", (_d("open", 3),), WP.people, "карточка устройства профиля"),
    _adm("adm.dev.blocked", (_d("open", 3),), WD.dev_blocked, "карточка заблокированного"),
    _adm("adm.dev.alien", (_d("open", 6),), WD.people_devices, "карточка пира без профиля"),
    _adm("adm.dev.friend_pending", (_d("open", 4),), WD.ks_friend_pending,
         "карточка устройства с приглашением другу"),
    _adm("adm.dev.connect_menu", (_d("connect_menu", 3),), WP.people, "старая «Данные для подключения» — карточка"),
    _adm("adm.dev.connect_menu.unmanaged", (_d("connect_menu", 6),), WD.people_devices,
         "старая «Данные для подключения» у пира без ключа"),
    _adm("adm.dev.limit.profile", (_d("open", 4),), _limits(100), "карточка: лимит профиля"),
    _adm("adm.dev.limit.own", (_d("open", 4),), _limits(100, d4=50), "карточка: свой лимит важнее профильного"),
    _adm("adm.dev.rf.off.1", (_d("open", 1),), WP.rf_matrix_off,
         "строка РФ в карточке устройства: функция выключена, РФ разрешён, за месяц 0 ГБ"),
    _adm("adm.link.dev", (start("dev-3"),), WP.people, "карточка устройства по ссылке"),
    _adm("adm.link.dev.new", (start("dev-1-n"),), WP.people, "/start dev-N-n — новым сообщением"),
    _adm("adm.link.dev.missing", (start("dev-99"),), WP.people, "устройства нет — главная"),
    _adm("adm.dev.name", (_d("edit_name", 3),), WP.people, "имя устройства: приглашение"),
    _adm("adm.dev.name.done", (text("Телефон Ксюши"),), WP.people, "имя устройства: итог", _d("edit_name", 3)),
    _adm("adm.dev.limit", (_d("edit_traffic", 3),), WP.people, "лимит устройства: пресеты"),
    _adm("adm.dev.limit.preset", (_ps(3, 50),), WP.people, "лимит пресетом", _d("edit_traffic", 3)),
    _adm("adm.dev.limit.other", (_ps(3, -1),), WP.people, "лимит: «✏️ Другое»", _d("edit_traffic", 3)),
    _adm("adm.dev.limit.other.done", (text("30"),), WP.people, "лимит своим числом", _d("edit_traffic", 3),
         _ps(3, -1)),
    _adm("adm.dev.name.bad", (text("  "),), WP.people, "имя устройства: пустое — тот же ввод", _d("edit_name", 3)),
    _adm("adm.dev.limit.other.bad", (text("много"),), _limits(100), "лимит: не число — тот же ввод", _d("edit_traffic", 3),
         _ps(3, -1)),
    _adm("adm.dev.block.own", (_bl("menu_block", 1),), WP.people, "блок своего: уведомлять некого"),
    _adm("adm.dev.unblock.one", (_bl("unblock", 3, "user"),), WD.dev_blocked_twice, "разблок: снята одна из двух",
         _d("open", 3), _bl("menu_unblock", 3)),
    _adm("adm.dev.unblock.all", (_bl("unblock", 3, "all"),), WD.dev_blocked_twice, "разблок: сняты все",
         _d("open", 3), _bl("menu_unblock", 3)),
    _adm("adm.dev.reassign", (_d("reassign", 6),), WD.people_devices, "перенос: в какой профиль"),
    _adm("adm.dev.reassign.go", (_ra(6, 3),), WD.people_devices, "перенос в профиль со свободным местом",
         _d("reassign", 6)),
    _adm("adm.dev.reassign.slot_ask", (_ra(6, 4),), WD.people_devices, "перенос: лимит исчерпан — добавить слот?",
         _d("reassign", 6)),
    _adm("adm.dev.reassign.slot_yes", (_ra(6, 4, "slot_yes"),), WD.people_devices, "перенос со слотом",
         _d("reassign", 6), _ra(6, 4)),
    _adm("adm.dev.reassign.owned", (_d("reassign", 4),), WP.people, "перенос устройства профиля: чьё оно"),
    _adm("adm.dev.reassign.owned.go", (_ra(4, 5),), WP.people, "перенос между профилями: оба ссылками",
         _d("reassign", 4)),
    _adm("adm.dev.block", (_bl("menu_block", 3),), WP.people, "блок устройства: экран с тумблером уведомления"),
    _adm("adm.dev.block.notify_off", (_bl("menu_block", 3, "silent"),), WP.people,
         "блок устройства: «☑️ Не уведомлять»", _bl("menu_block", 3)),
    _adm("adm.dev.block.do", (_bl("block", 3, "notified"),), WP.people, "блок с уведомлением", _bl("menu_block", 3)),
    _adm("adm.dev.block.silent", (_bl("block", 3, "silent"),), WP.people, "тихий блок устройства",
         _bl("menu_block", 3), _bl("menu_block", 3, "silent")),
    _adm("adm.dev.unblock", (_bl("menu_unblock", 3),), WD.dev_blocked, "разблок одной причины — сразу",
         _d("open", 3)),
    _adm("adm.dev.unblock.reasons", (_bl("menu_unblock", 3),), WD.dev_blocked_twice, "разблок: какую причину",
         _d("open", 3)),
    _adm("adm.dev.del", (_dd(4, "ask"),), WP.people, "удалить устройство?"),
    _adm("adm.dev.del.only", (_dd(5, "ask"),), WP.people, "удалить единственное устройство профиля?"),
    _adm("adm.dev.del.confirm", (_dd(4, "confirm"),), WP.people, "удалено — карточка профиля", _d("open", 4),
         _dd(4, "ask")),
    _adm("adm.cl.add_device", (_c("add_device", 3),), WP.people, "устройство профилю: имя"),
    _adm("adm.cl.add_device.done", (text("Планшет"),), WP.people, "устройство профилю: итог в карточке",
         _c("add_device", 3)),
    _adm("adm.cl.add_device.full", (_c("add_device", 4),), WP.people, "устройство профилю: лимит исчерпан"),
    _adm("adm.dev.limit.zero", (_d("open", 7),), _watch, "карточка устройства: ноль при своём лимите"),
    _adm("adm.cl.add_device.race", (text("Планшет"),), WP.people, "устройство профилю: слот заняли, пока вводилось имя",
         _c("add_device", 3), *_KS_ADDS),
    Shot("cl.note.added", "client", (elsewhere(ADMIN, text("Планшет")),), WP.people,
         "уведомление: админ добавил устройство", me=WD.KS_TG,
         ready=(elsewhere(ADMIN, MAIN), elsewhere(ADMIN, _c("add_device", 3)))),
    _adm("adm.cl.add_device.slot", (_c("add_device_slot", 4),), WP.people, "«➕ Слот и добавить»",
         _c("add_device", 4)),
)
# матрица доступа через шлюзы (`world_profiles`): устройства 1–4 — телефоны Ани, Бори, Веры и Гоши
PAIRED = (
    _paired("adm.dev.rf.on.1", (_d("open", 1),), WP.rf_matrix_on()),
    _paired("adm.dev.rf.on.2", (_d("open", 2),), WP.rf_matrix_on()),
    _paired("adm.dev.rf.selfcheck", (_d("open", 1),), WP.rf_matrix_on(resolver=False)),
    _paired("adm.dev.rf.on.3", (_d("open", 3),), WP.rf_matrix_carried(enabled=True)),
    _paired("adm.dev.rf.off.4", (_d("open", 4),), WP.rf_matrix_carried(enabled=False)),
)
SHOTS = ALONE + tuple(c[0] for c in PAIRED)


@pytest.mark.parametrize("shot", ALONE, ids=[s.id for s in ALONE])
async def test_the_admin_device_card_is_the_one_of_the_target_map(shot, tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


@pytest.mark.parametrize("case", PAIRED, ids=[c[0].id for c in PAIRED])
async def test_the_access_line_of_the_device_card_follows_the_switch_the_grant_and_the_month(case, tmp_path, monkeypatch,
                                                                                             sockdir):
    shot, world = case
    block = await _take_paired(tmp_path, monkeypatch, sockdir, shot, world)
    catalog.check(shot.role, {shot.id: block})
