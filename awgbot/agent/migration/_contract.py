"""_contract.py — итоги тел переезда — типами договора, отказы — кодами.

Тела отвечают прежними объектами (кортежи, словари, строки устройств, итоги
`MigrationStart` и `MigrationProgress`) и отказывают прежними словами; здесь —
слой над ними для операций договора. Условия, у которых в договоре есть код,
проверяются до тела в том же порядке и теми же шагами, что у тела (резерв,
почему переезд не затеять, порт, подсеть, есть ли второй интерфейс); отказ
службы хоста при подъёме интерфейса опознаётся по исключению порта, на котором
тело построило свои слова. Отказ, который тело различает само (замок рычага
занят, резолвер не запустился, имя интерфейса не нашлось, ключи не записались,
конфликт строки двойника), несёт причину договора признаком своего исключения
(`why`, слова — прежние); отказ резерва и пира при рождении двойника тело
называет шагом. Отказ без причины уходит как есть. Действия над хостом гостевой
экземпляр не ведёт: отказ `guest` — первым шагом, до резерва и тела; чтения ему
открыты (у гостя они идут в его зону и базу), двойник устройству, выданному в
окне переезда, — тоже.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from awgbot.agent.enums import FriendStatus
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.migration import _exits as part_exits
from awgbot.agent.migration import _promote as part_promote
from awgbot.agent.migration import _start as part_start
from awgbot.agent.migration import _state as part_state
from awgbot.agent.migration import _watch as part_watch
from awgbot.agent.migration._common import IF_CANDIDATES, MigrationProgress, MigrationStart, ServiceErrorMigration
from awgbot.agent.migration._ports import IfaceFailed, ScriptFailed
from awgbot.agent.migration.model import (AWAY, BLOCKED, DETAIL_MAX, GUEST, HOSTING, NO_DEVICE, NOT_PREPARED,
                                          NOT_RUNNING, PEER, PORT, SCRIPT, SUBNET, Blocked, Change, DeviceName, DeviceRow,
                                          Finished, FinishPreview, MigrationState, Moved, Overview, Prepared,
                                          ProfileProgress, ProfileRow, Progress, Stage, Started, StartPreview,
                                          WatchFacts)
from awgbot.proto.errors import ApiError, clip
from awgbot.proto.types import IfName, Port

if TYPE_CHECKING:
    from awgbot.agent.migration.ops import Migration


def failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


def coded(e: ServiceErrorMigration) -> Optional[ApiError]:
    """Отказ тела с причиной договора — кодом, данные тела — с ним (каждое
    обрезано пределом договора: подробность исполнителя, что идёт у занятого
    рычага); без причины — `None`: отказ уходит как есть."""
    if not e.why:
        return None
    return failed(e.why, **{k: clip(v, DETAIL_MAX) for k, v in e.data.items()})


def _reserve(m: Migration) -> ApiError:
    """Отказ резерва кодом: чей он (мои пользователи у второго сервера пары — или
    его здесь) и имя второго сервера — слова отказа его называют."""
    return failed(AWAY if m.p.reserve.away() else HOSTING, peer=m.p.reserve.peer())


def _generation(m: Migration) -> ApiError:
    """Переезд затеян сменой ядра — кодом с поколением, на которое он идёт:
    слова отказа его называют."""
    return failed(BLOCKED, blocked="generation", generation=m.p.generation.target())


# ── проверки до тела ─────────────────────────────────────────────────────────

def host_only(m: Migration) -> None:
    """Переезд профилей ведёт основа на своём хосте: гостевой экземпляр отказывает
    первым шагом — до резерва и тела (прежний слой закрывает ему те же действия
    отказчиками на экземпляре)."""
    if m.p.setup.guest():
        raise failed(GUEST)


def refuse_host(m: Migration) -> None:
    """Действие над хостом, пока пользователи у второго сервера пары или его
    пользователи здесь, — отказ кодом. Спрашивается тот же порт резерва, что
    тело зовёт первым шагом, — те же условия и тот же порядок."""
    try:
        m.p.reserve.refuse_if_away()
    except ServiceError:
        raise _reserve(m) from None


def blocked(m: Migration) -> Optional[Blocked]:
    """Почему переезд по кнопке сейчас не затеять — кодом: те же условия и тот
    же порядок, что у слов `_state.blocked_reason`."""
    if part_state.generation_driven(m):
        return "generation"
    if m.p.hooks.running():
        return "running"
    if m.p.hooks.available():
        return "prepared"
    return None


def _name_free(m: Migration) -> bool:
    """Есть ли свободное имя второго интерфейса — то же правило, что у подготовки:
    занятые — основной интерфейс и конфиги каталога."""
    names = m.p.host.conf_names(m.p.setup.awg_dir())
    busy = ({m.p.setup.awg_interface()} | names) if names is not None else {m.p.setup.awg_interface()}
    return any(n not in busy for n in IF_CANDIDATES)


# ── ответы ───────────────────────────────────────────────────────────────────

def state(m: Migration) -> MigrationState:
    driven = part_state.generation_driven(m)
    stage: Stage = "running" if m.p.hooks.running() else "prepared" if m.p.hooks.available() else "off"
    return MigrationState(stage=stage, blocked=blocked(m), generation=m.p.generation.target() if driven else None,
                          restart=part_promote.restart_pending(m))


def progress(p: MigrationProgress) -> Progress:
    return Progress(profiles_done=p.clients_done, profiles_total=p.clients_total, devices_done=p.devices_done,
                    devices_total=p.devices_total, complete=p.complete)


def names(rows: list[tuple[str, str]]) -> list[DeviceName]:
    """Пары тела (профиль, устройство) — именами договора."""
    return [DeviceName(profile=profile, device=device) for profile, device in rows]


def _change(pair: tuple[Any, Any]) -> Optional[Change]:
    """Пара «было — стало»; пустая пара тела — неизвестно или не меняется."""
    was, now = pair
    if was == "" and now == "":
        return None
    return Change(was=str(was), now=str(now))


def overview(d: dict[str, Any]) -> Overview:
    return Overview(port=_change(d["port"]), subnet=_change(d["subnet"]), generation=_change(d["generation"]),
                    rows=[ProfileRow(profile=int(client.id), moved=int(moved), live=int(live))
                          for client, moved, live in d["rows"]])


def profile_devices(rows: list[tuple[Any, bool, int]]) -> list[DeviceRow]:
    return [DeviceRow(device=int(old.id), moved=bool(moved), seen=int(seen)) for old, moved, seen in rows]


def profile_progress(t: tuple[int, int, int]) -> ProfileProgress:
    moved, live, visible = t
    return ProfileProgress(moved=moved, live=live, visible=visible)


def start_preview(t: tuple[int, int, int]) -> StartPreview:
    profiles, devices, create = t
    return StartPreview(profiles=profiles, devices=devices, create=create)


def finish_preview(m: Migration) -> FinishPreview:
    pairs, dropped, twinless = part_exits.finish_preview_named(m)
    return FinishPreview(pairs=pairs, dropped=names(dropped), twinless=names(twinless))


def orphan_names(m: Migration) -> list[DeviceName]:
    """Двойники, пережившие отмену, — по именам, одним проходом (имя профиля —
    один раз на профиль; профиля нет — «?»)."""
    owners: dict[int, str] = {}
    return names([part_exits.owned(m, dev, owners) for dev in part_exits.orphans(m)])


def started(res: MigrationStart) -> Started:
    return Started(started=res.started, born=res.born, already=res.already, devices=res.cohort_devices,
                   profiles=res.cohort_clients, failed=names(res.failed_names))


def finished(t: tuple[int, list[tuple[str, str]], list[tuple[str, str]]]) -> Finished:
    """Итог завершения тела — (снято пар, уронены, не закрыты): третье — те, чью пару
    или чьего двойника завершение не довело (повтор доберёт их)."""
    removed, dropped, left = t
    return Finished(pairs=removed, dropped=names(dropped), failed=names(left))


def _holder(dev: Any) -> int:
    """Профиль, у кого конфиг на руках: у переданного устройства — держатель, иначе
    владелец; та же развилка, по которой тело выбирает адресата."""
    if dev.friend_status == FriendStatus.ACTIVE and dev.friend_tg_id and dev.holder_client_id is not None:
        return int(dev.holder_client_id)
    return int(dev.client_id)


def greeting(m: Migration, device: int) -> Optional[Moved]:
    dev = m.p.devices.device(device)
    if dev is None:
        return None
    note = part_watch.greeting(m, dev)
    return None if note is None else Moved(profile=_holder(dev), device=note.device)


def watch(m: Migration) -> WatchFacts:
    """Такт: кто переехал с прошлого такта, затем готовность (один раз за переезд)."""
    moved = [Moved(profile=_holder(dev), device=note.device) for dev, note in part_watch.moved(m)]
    ready = part_watch.ready(m)
    return WatchFacts(moved=moved, ready=None if ready is None else progress(ready))


# ── действия ─────────────────────────────────────────────────────────────────

def prepare(m: Migration, port: Optional[Port], subnet_prefix: str) -> Prepared:
    host_only(m)
    refuse_host(m)
    why = blocked(m)
    if why == "generation":
        raise _generation(m)
    if why is not None:
        raise failed(BLOCKED, blocked=why)
    if port is not None and not 1 <= int(port) <= 65535:
        raise failed(PORT)
    # свободного имени нет — тело откажет кодом `no_name` (ниже, `coded`); подсеть тело ищет только после имени
    if _name_free(m) and not subnet_prefix and not part_state.free_subnet_prefix(m):
        raise failed(SUBNET)
    try:
        res = m._prepare(port, subnet_prefix)
    except ServiceErrorMigration as e:
        err = coded(e)                                    # имени нет, ключи не записались
        if err is not None:
            raise err from None
        cause = e.__context__                             # отказ порта, на котором тело построило слова
        if isinstance(cause, ScriptFailed):
            raise failed(SCRIPT, detail="\n".join(str(cause).splitlines()[-5:])) from None
        if isinstance(cause, IfaceFailed):
            raise failed(SCRIPT, detail=str(cause)) from None
        raise
    iface = res["iface"]
    said = res["port"]
    # порт берётся из вывода скрипта; не назвал — тот, что просили, иначе — у самого интерфейса
    got = int(said) if said.isdigit() else port
    if got is None:
        got = int(m.p.peers.server_params(iface)["listen_port"])
    return Prepared(interface=IfName(iface), port=Port(got), subnet_prefix=res["subnet"].removesuffix(".0/24"))


def start(m: Migration) -> Started:
    host_only(m)
    refuse_host(m)
    if not m.p.hooks.available():
        raise failed(NOT_PREPARED)
    try:
        return started(m._start())
    except ServiceErrorMigration as e:                    # рычаг занят, резолвер не запустился
        err = coded(e)
        if err is not None:
            raise err from None
        raise


def cancel(m: Migration) -> int:
    host_only(m)
    refuse_host(m)
    if part_state.generation_driven(m):
        raise _generation(m)
    try:
        return m._cancel()
    except ServiceErrorMigration as e:                    # рычаг занят
        err = coded(e)
        if err is not None:
            raise err from None
        raise


def finish(m: Migration) -> Finished:
    host_only(m)
    refuse_host(m)
    if not m.p.hooks.running():
        raise failed(NOT_RUNNING)
    try:
        return finished(part_exits.finish_named(m))
    except ServiceErrorMigration as e:                    # рычаг занят
        err = coded(e)
        if err is not None:
            raise err from None
        raise


def birth_twin(m: Migration, device: int) -> int:
    """Двойник по номеру устройства: отказ тела с причиной — кодом, отказ резерва и
    пира — по шагу, который назвало тело (их исключения — соседей, как есть).

    Гостевому экземпляру не отказывает: устройство, выданное им в окне переезда,
    получает двойника в его зоне и базе, как у основы, — прежний слой этого шага
    гостю не закрывал (закрыты `prepare`, `start`, `finish`)."""
    dev = m.p.devices.device(device)
    if dev is None:
        raise failed(NO_DEVICE)
    at: list[str] = []
    try:
        return int(part_start.birth_twin(m, dev, refused_at=at))
    except ServiceErrorMigration as e:                    # конфликт строки двойника
        err = coded(e)
        if err is not None:
            raise err from None
        raise
    except Exception as e:                                # noqa: BLE001
        if at == [part_start.REFUSED_RESERVE]:
            raise _reserve(m) from None
        if at == [part_start.REFUSED_PEER]:
            raise failed(PEER, detail=clip(e, DETAIL_MAX)) from None
        raise
