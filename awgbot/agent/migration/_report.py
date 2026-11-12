"""_report.py — прогресс и обзор переезда по замороженной когорте."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from awgbot.agent.migration._common import MigrationProgress
from awgbot.agent.migration._ports import HostError

if TYPE_CHECKING:
    from awgbot.agent.migration.ops import Migration


def progress(m: Migration) -> MigrationProgress:
    """Готовность по замороженной когорте. Переехал ⇔ на двойнике был
    хендшейк; пользователь переехал ⇔ переехали ВСЕ его живые устройства («хотя бы
    одно» дало бы число, которое врёт)."""
    cohort = m.p.devices.cohort_ids()
    if not cohort:
        return MigrationProgress()
    twins = m.p.devices.twins_by_origin()
    by_id = {d.id: d for d in m.p.devices.all()}

    done_by_client: dict[int, list[bool]] = {}
    devices_done = 0
    for old_id in cohort:
        old = by_id.get(old_id)
        if old is None:
            continue                                      # удалено в окне — выбыло
        twin = by_id.get(twins.get(old_id, -1))
        moved = bool(twin and twin.last_handshake)
        devices_done += int(moved)
        done_by_client.setdefault(old.client_id, []).append(moved)

    return MigrationProgress(
        clients_done=sum(1 for flags in done_by_client.values() if all(flags)),
        clients_total=len(done_by_client),
        devices_done=devices_done,
        devices_total=sum(len(f) for f in done_by_client.values()),
    )


def pending(m: Migration) -> list[tuple[str, str]]:
    """Кто ещё не переехал: [(профиль, устройство), ...].

    Реальность выглядит как «11 из 12» в течение недели, и админу нужно
    видеть не только что кто-то отстал, но и кто именно.
    """
    cohort = m.p.devices.cohort_ids()
    if not cohort:
        return []
    twins = m.p.devices.twins_by_origin()
    by_id = {d.id: d for d in m.p.devices.all()}
    out: list[tuple[str, str]] = []
    for old_id in sorted(cohort):
        old = by_id.get(old_id)
        if old is None:
            continue
        twin = by_id.get(twins.get(old_id, -1))
        if twin and twin.last_handshake:
            continue
        client = m.p.devices.client(old.client_id)
        out.append((client.name if client else "?", old.name))
    return out


def overview(m: Migration) -> dict[str, Any]:
    """Экран обзора переезда: что меняется (порт, подсеть, поколение ядра —
    только известное) и профили когорты — [(client, переехало, живых)]."""
    d: dict[str, Any] = {"port": ("", ""), "subnet": ("", ""), "generation": ("", ""), "rows": []}
    new_if = m.p.setup.migration_interface()
    if new_if:
        try:
            new_port = int(m.p.peers.server_params(new_if)["listen_port"])
            d["port"] = (int(m.p.setup.server_port() or m.p.setup.get_int("app.network.server_port", 0)), new_port)
        except (HostError, KeyError, TypeError, ValueError):
            pass
    if m.p.setup.migration_subnet_prefix():
        # подсеть — как в «🖥 Сервер AWG»: CIDR, а не префикс
        d["subnet"] = (f"{m.p.setup.subnet_prefix()}.0/24", f"{m.p.setup.migration_subnet_prefix()}.0/24")
    applied, target = m.p.generation.applied(), m.p.generation.target()
    if target > applied:
        d["generation"] = (applied, target)
    cohort = m.p.devices.cohort_ids()
    if not cohort:
        return d
    twins = m.p.devices.twins_by_origin()
    by_id = {x.id: x for x in m.p.devices.all()}
    per: dict[int, list[bool]] = {}
    for old_id in cohort:
        old = by_id.get(old_id)
        if old is None:
            continue
        twin = by_id.get(twins.get(old_id, -1))
        per.setdefault(old.client_id, []).append(bool(twin and twin.last_handshake))
    for cid, flags in per.items():
        client = m.p.devices.client(cid)
        if client is not None:
            d["rows"].append((client, sum(flags), len(flags)))
    return d


def profile_devices(m: Migration, client_id: int) -> list[tuple[Any, bool, int]]:
    """Переезд одного профиля: [(старое устройство, переехало, unix-время
    последнего подключения двойника, иначе старой строки)]."""
    cohort = m.p.devices.cohort_ids()
    twins = m.p.devices.twins_by_origin()
    devices = [x for x in m.p.devices.all() if x.client_id == client_id]
    by_id = {x.id: x for x in devices}
    out = []
    for old in devices:
        if old.id not in cohort:
            continue
        twin: Any = by_id.get(twins.get(old.id, -1))
        moved = bool(twin and twin.last_handshake)
        ts = (twin.last_handshake if moved else old.last_handshake) or 0
        out.append((old, moved, int(ts or 0)))
    return out


def profile_progress(m: Migration, client_id: int) -> tuple[int, int, int]:
    """(переехало, живых в когорте, всего устройств) для одного профиля.

    Третье число считается по НОВОМУ интерфейсу — парами, а не строками: в
    окне каждое устройство задвоено, и наивный счёт показал бы «всего 6» на
    трёхустройственном профиле.
    """
    cohort = m.p.devices.cohort_ids()
    twins = m.p.devices.twins_by_origin()
    devices = [d for d in m.p.devices.all() if d.client_id == client_id]
    by_id = {d.id: d for d in devices}
    live_ids = [d.id for d in devices if d.id in cohort]
    done = 0
    for old_id in live_ids:
        twin_id = twins.get(old_id)
        twin = by_id.get(twin_id) if twin_id else None
        done += int(bool(twin and twin.last_handshake))
    # «Всего» — по ВИДИМЫМ строкам, а не по парам: непарная старая строка
    # (рождение двойника упало) видна человеку и обязана попасть в счёт.
    total = len(m.p.devices.of_profile(client_id))
    return done, len(live_ids), total
