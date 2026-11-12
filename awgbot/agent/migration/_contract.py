"""_contract.py — итоги тел переезда — типами договора, отказы — кодами.

Тела отвечают прежними объектами (кортежи, словари, строки устройств, итоги
`MigrationStart` и `MigrationProgress`) и отказывают прежними словами; здесь —
слой над ними для операций договора. Условия, у которых в договоре есть код,
проверяются до тела в том же порядке и теми же шагами, что у тела (резерв,
почему переезд не затеять, порт, подсеть, есть ли второй интерфейс); отказ
службы хоста при подъёме интерфейса опознаётся по исключению порта, на котором
тело построило свои слова. Отказ тела, кода для которого в договоре нет (замок
рычага занят, резолвер не запустился, имя интерфейса не нашлось, ключи не
записались, конфликт строки двойника), уходит как есть.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from awgbot.agent.enums import FriendStatus
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.migration import _promote as part_promote
from awgbot.agent.migration import _state as part_state
from awgbot.agent.migration import _watch as part_watch
from awgbot.agent.migration._common import IF_CANDIDATES, MigrationProgress, MigrationStart, ServiceErrorMigration
from awgbot.agent.migration._ports import IfaceFailed, ScriptFailed
from awgbot.agent.migration.model import (AWAY, BLOCKED, HOSTING, NOT_PREPARED, NOT_RUNNING, PORT, SCRIPT, SUBNET,
                                          Blocked, Change, DeviceRow, Finished, FinishPreview, MigrationState, Moved,
                                          Overview, Pending, Prepared, ProfileRow, Progress, Stage, Started,
                                          StartPreview, WatchFacts)
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName, Port

if TYPE_CHECKING:
    from awgbot.agent.migration.ops import Migration


def failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


# ── проверки до тела ─────────────────────────────────────────────────────────

def refuse_host(m: Migration) -> None:
    """Действие над хостом, пока пользователи у второго сервера пары или его
    пользователи здесь, — отказ кодом. Спрашивается тот же порт резерва, что
    тело зовёт первым шагом, — те же условия и тот же порядок."""
    try:
        m.p.reserve.refuse_if_away()
    except ServiceError:
        raise failed(AWAY if m.p.reserve.away() else HOSTING) from None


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


def pending(rows: list[tuple[str, str]]) -> list[Pending]:
    return [Pending(profile=profile, device=device) for profile, device in rows]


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


def profile_progress(t: tuple[int, int, int]) -> Progress:
    """Один профиль: переехал ⇔ переехали все его живые устройства — то же правило,
    что у счёта профилей в готовности переезда; профиля без устройств в составе
    в счёте нет."""
    done, live, _total = t
    return Progress(profiles_done=int(live > 0 and done >= live), profiles_total=int(live > 0), devices_done=done,
                    devices_total=live, complete=done >= live)


def start_preview(t: tuple[int, int, int]) -> StartPreview:
    profiles, devices, create = t
    return StartPreview(profiles=profiles, devices=devices, create=create)


def finish_preview(t: tuple[int, list[str], list[str]]) -> FinishPreview:
    pairs, dropped, twinless = t
    return FinishPreview(pairs=pairs, dropped=list(dropped), twinless=list(twinless))


def started(res: MigrationStart) -> Started:
    return Started(started=res.started, born=res.born, already=res.already, devices=res.cohort_devices,
                   profiles=res.cohort_clients, failed=list(res.failed))


def finished(t: tuple[int, list[str], list[str]]) -> Finished:
    """Итог завершения тела — (снято пар, уронены, не закрыты): третье — те, чью пару
    или чьего двойника завершение не довело (повтор доберёт их)."""
    removed, dropped, left = t
    return Finished(pairs=removed, dropped=list(dropped), twinless=list(left))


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
    refuse_host(m)
    why = blocked(m)
    if why is not None:
        raise failed(BLOCKED, blocked=why)
    if port is not None and not 1 <= int(port) <= 65535:
        raise failed(PORT)
    # свободного имени нет — отказ тела словами (кода нет); подсеть тело ищет только после имени
    if _name_free(m) and not subnet_prefix and not part_state.free_subnet_prefix(m):
        raise failed(SUBNET)
    try:
        res = m._prepare(port, subnet_prefix)
    except ServiceErrorMigration as e:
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
    refuse_host(m)
    if not m.p.hooks.available():
        raise failed(NOT_PREPARED)
    return started(m._start())


def cancel(m: Migration) -> int:
    refuse_host(m)
    if part_state.generation_driven(m):
        raise failed(BLOCKED, blocked="generation")
    return m._cancel()


def finish(m: Migration) -> Finished:
    refuse_host(m)
    if not m.p.hooks.running():
        raise failed(NOT_RUNNING)
    return finished(m._finish())
