"""_merge.py — шаг слияния восстанавливаемой копии у записей устройств.

Та же линия (основа — живая, вторая — копия): у совпавшей записи — тот же номер и то же время создания,
и она не в слоте — имя из копии; ключи, адрес, владелец — живые (их видят пир и конфиг). Совпавшие — в
журнал перенумерации стороной копии.

Другая линия (основа — копия, вторая — живая): записи текущих слотов живой (признак слота, с парами
переезда) переносятся — шлюзы работают на этом хосте, и их записи живые. Строк слотов копии к этому
шагу уже нет (их снял шаг модуля слотов фазы `first`), поэтому уход записи копии здесь не читается как снятие
слота. На каждую запись живой:
- место — запись результата с тем же адресом, если это запись копии на месте текущего слота
  (`replaced`): номер её, колонки живой; запись копии с тем же ключом в другом месте снимается до
  записи (ключ один на базу);
- иначе запись результата с тем же адресом и другим ключом не встаёт — в итог `lost` и прочь (без пира:
  в ядре его нет); место — запись с тем же ключом (колонки живой), нет её — запись заводится.
Записи снимаются по одной: у второй записи пары копии ссылка двойника обнуляется, сама запись остаётся.
Владелец — профиль администратора результата (журнал перенумерации, сторона живой: его кладёт модуль
профилей), держатель — он же, если держал администратор.

Ссылки двойников — вторым проходом, когда номера всех перенесённых известны: запись копии, которая
ссылалась на занятое переносом место и сама не занята, от него отцепляется (иначе она стала бы второй
записью пары чужого теперь устройства) и остаётся в `replaced` — её снимает модуль слотов. Прочие записи
`replaced`, не занятые переносом, шаг не трогает.

После коммита слияния уход записей может позвать службу хоста (`gate.touch` блокировок): во входе
восстановления её нет, и это строка журнала, а не отказ.
"""
from __future__ import annotations

from awgbot.agent.devices import _remove
from awgbot.agent.devices._core import Core
from awgbot.agent.devices.store import Row, Store
from awgbot.agent.kernel.merging import Kind, Lost, MergeError, Merging
from awgbot.proto.errors import ApiError


def _same(core: Core, m: Merging) -> None:
    assert m.other is not None
    with core.store.tx():
        for row in Store.other_records(m.other):
            got = core.store.get(int(row["id"]))
            if got is None or got["is_gateway"] or str(got["created_at"]) != str(row["created_at"]):
                continue
            core.store.put(int(row["id"]), {"name": str(row["name"])})
            m.ids.put("device", "copy", int(row["id"]), int(row["id"]))


def _profile_name(core: Core, profile: int) -> str:
    try:
        return str(core.users.get(profile).name)
    except ApiError as e:
        if e.name != "failed":
            raise
        return ""


def _lose(core: Core, m: Merging, row: Row) -> None:
    owner = int(row["client_id"])
    m.lost.append(Lost(device=str(row["name"]), profile=_profile_name(core, owner), profile_id=owner,
                       address=str(row["address"])))
    _remove.forget(core, int(row["id"]))


def _ref(m: Merging, kind: Kind, old: object) -> int | None:
    return None if old is None else m.ids.get(kind, "live", int(str(old)))


def _place(core: Core, m: Merging, live: Row) -> int | None:
    """Номер записи результата, которую займёт запись живой `live`; `None` — завести."""
    same = core.store.by_pubkey(str(live["public_key"]))
    clash = core.store.by_address(str(live["address"]))
    if clash is None or (same is not None and int(clash["id"]) == int(same["id"])):
        return None if same is None else int(same["id"])
    if int(clash["id"]) in m.replaced:
        if same is not None:
            _remove.forget(core, int(same["id"]))
        return int(clash["id"])
    _lose(core, m, clash)
    return None if same is None else int(same["id"])


def _move(core: Core, m: Merging, live: Row) -> None:
    owner = _ref(m, "profile", live["client_id"])
    if owner is None:
        raise MergeError(f"устройство слота {int(live['id'])}: профиля владельца в результате нет")
    holder = _ref(m, "profile", live["holder_client_id"])
    place = _place(core, m, live)
    if place is None:
        place = core.store.insert(profile=owner, name=str(live["name"]), private_key=live["private_key"],
                                  public_key=str(live["public_key"]), preshared_key=str(live["preshared_key"]),
                                  address=str(live["address"]), iface=str(live["iface"]),
                                  at=str(live["created_at"]), holder=holder, gateway=bool(live["is_gateway"]))
        if place is None:
            raise MergeError(f"устройство слота {int(live['id'])} не встало: ключ или адрес занят")
    else:
        core.store.record_put(place, {
            "client_id": owner, "name": live["name"], "private_key": live["private_key"],
            "public_key": live["public_key"], "preshared_key": live["preshared_key"], "address": live["address"],
            "iface": live["iface"], "is_gateway": live["is_gateway"], "twin_of": None,
            "created_at": live["created_at"], "holder_client_id": holder})
    m.ids.put("device", "live", int(live["id"]), place)


def _twins(core: Core, m: Merging, lives: list[Row]) -> None:
    taken = {new for _old, new in m.ids.pairs("device", "live")}
    for place in sorted(taken):
        twin = core.store.twin(place)
        if twin is not None and int(twin["id"]) not in taken:
            core.store.put(int(twin["id"]), {"twin_of": None})
    for live in lives:
        twin_of, moved = _ref(m, "device", live["twin_of"]), _ref(m, "device", live["id"])
        if twin_of is not None and moved is not None:
            core.store.put(moved, {"twin_of": twin_of})


def _other(core: Core, m: Merging) -> None:
    assert m.other is not None
    lives = Store.other_gateways(m.other)
    with core.store.tx():
        for live in lives:
            _move(core, m, live)
        _twins(core, m, lives)


def step(core: Core, m: Merging) -> None:
    if m.other is None:
        return
    if m.same:
        _same(core, m)
    else:
        _other(core, m)


__all__ = ["step"]
