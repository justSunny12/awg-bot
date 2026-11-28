"""tunnel.py — «SMB в туннеле»: имена SMB-серверов локальных сетей шлюзов устройствам администратора через
резолвер администратора.

Шлюзы присылают службы своих сетей (`svc`); при включённом тумблере сервер отдаёт их резолверу администратора
записями (`resolver.admin_records_put`) — в адресах в туннеле сети слота: настоящие через туннель не открываются, а
одинаковые за разными шлюзами так видны оба. Резолвер администратора отвечает только устройствам администратора —
поэтому нужен фильтр входа (без него имена увидят все пользователи); подсети обзора — подсети пользователей и
каждый адрес устройства администратора (/32: приложение на macOS ставит туннелю /32). Включить нельзя без своего
резолвера пользователей, поднятого резолвера администратора и фильтра входа (`failed{why: smb}`); «не узнать» —
`unavailable`, а не «нельзя». Поставленные записи — отпечатком `smb_tunnel_applied` (`-` — записей нет); тот же
набор после отказа не пробуется чаще паузы.
"""
from __future__ import annotations

import hashlib
import logging
import threading
from dataclasses import dataclass, field
from typing import Final

from awgbot.agent.kernel.host import HostRefused, api_error
from awgbot.agent.resolver.model import Record
from awgbot.agent.settings.model import UNWRITABLE
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import SMB, SMB_TUNNEL, SmbBlock, SmbTunnel
from awgbot.agent.slots.snapshot.sess import Memory
from awgbot.agent.slots.store import SlotRow
from awgbot.agent.slots.snapshot import svc as peers
from awgbot.agent.wire.gwchan import services
from awgbot.proto.errors import ApiError, HostRefusal
from awgbot.proto.types import Addr4, Net4, Port

log = logging.getLogger("awgbot.agent.slots")

FAIL_PAUSE_S: Final = 600                 # с — тот же набор записей после отказа не пробуется каждый такт
NONE: Final = "-"                         # отпечаток «записей нет»


@dataclass
class Fail:
    lock: threading.Lock = field(default_factory=threading.Lock)
    digest: str = ""
    why: str = ""
    at: float = 0.0


def on(ctx: Ctx) -> bool:
    return bool(ctx.conf.get(SMB_TUNNEL))


def _unknown(op: str) -> ApiError:
    return api_error(HostRefusal(op=op, code="unavailable"))


def blocker(ctx: Ctx) -> SmbBlock:
    """Что мешает включить; ничего — пусто. Не узнать — `unavailable`."""
    users = ctx.resolver.users()
    if users.installed is None:
        raise _unknown("dns.users_state")
    if not users.installed:
        return "resolver"
    serving = ctx.resolver.admin().serving
    if serving is None:
        raise _unknown("dns.admin_state")
    if not serving:
        return "admin_dns"
    enabled = ctx.filter.get().enabled()
    if enabled is None:
        raise _unknown("fw.enabled")
    return "" if enabled else "filter"


def items(ctx: Ctx, mem: Memory) -> list[services.Service]:
    """Службы всех слотов на связи (не молчащих дольше суток) — в адресах в туннеле сети слота."""
    out: list[services.Service] = []
    for row in ctx.store.rows.all():
        if not peers.seen_recent(ctx, mem, row.id):
            continue
        mine = services.clean(services.pack(peers.own(ctx, row.id)), row.lan_subnets, services.MAX_OWN)
        out += peers.twinned(peers.twins(ctx, row.id), mine)
    return services.clean(services.pack(out), ["0.0.0.0/0"], services.MAX_PEER)


def nets(ctx: Ctx) -> list[str]:
    """Подсети обзора: подсети пользователей и каждый адрес устройства администратора (/32)."""
    return [str(i.subnet) for i in ctx.peers.ifaces()] + [f"{a}/32" for a in sorted({str(x) for x in
                                                                                      ctx.devices.admin_addresses()})]


def sync(ctx: Ctx, mem: Memory, fail: Fail, force: bool = False) -> bool:
    """Свести записи резолвера администратора со службами слотов и тумблером. Ответ — записи менялись."""
    return _sync(ctx, mem, fail, force)[1]


def _sync(ctx: Ctx, mem: Memory, fail: Fail, force: bool) -> tuple[bool, bool]:
    """(записи стоят как надо, менялись ли). Резолвера администратора нет (или не узнать), фильтр входа не
    узнать — ничего не трогается."""
    if ctx.resolver.admin().installed is not True:
        return False, False
    enabled = ctx.filter.get().enabled() if on(ctx) else False
    if enabled is None:
        return False, False                               # не узнать — записи не трогаем
    got = items(ctx, mem) if on(ctx) and enabled else []
    addrs = nets(ctx) if got else []
    feed = services.feed_hash(got)[:16] if got else ""
    digest = hashlib.sha256(f"{feed}|{','.join(addrs)}".encode()).hexdigest()[:16] if got else NONE
    if not force and (ctx.store.state.text("smb_tunnel_applied") or "") == digest:
        return True, False
    with fail.lock:
        if not force and fail.digest == digest and ctx.monotonic() - fail.at < FAIL_PAUSE_S:
            return False, False                           # тот же набор только что не встал — пауза
    records = [Record(name=s.n, host=s.h, addr=Addr4(s.a), port=Port(s.p)) for s in got]
    try:
        changed = ctx.resolver.admin_records_put(records, [Net4(n) for n in addrs], feed)
    except (ApiError, HostRefused) as e:
        with fail.lock:
            if fail.why != str(e):
                log.warning("slots: записи «SMB в туннеле» не поставлены: %s", e)   # один раз на отказ
            fail.digest, fail.why, fail.at = digest, str(e), ctx.monotonic()
        return False, False
    with fail.lock:
        fail.digest, fail.why, fail.at = "", "", 0.0
    with ctx.store.tx(immediate=True):
        ctx.store.state.put("smb_tunnel_applied", digest)
    log.info("slots: записей «SMB в туннеле» у резолвера администратора — %s", len(got))
    return True, bool(changed)


def state(ctx: Ctx) -> SmbTunnel:
    applied = (ctx.store.state.text("smb_tunnel_applied") or NONE) != NONE
    return SmbTunnel(on=on(ctx), blocked=blocker(ctx), applied=applied)


def put(ctx: Ctx, mem: Memory, fail: Fail, turn_on: bool) -> bool:
    """Тумблер: включить можно только когда ничто не мешает; записи — сразу (выключение их снимает). `False` —
    тумблер переставлен, а записи не встали."""
    if turn_on:
        why = blocker(ctx)
        if why:
            raise ApiError("failed", {"why": SMB, "smb": why})
    try:
        ctx.conf.put(SMB_TUNNEL, bool(turn_on))
    except OSError as e:
        raise ApiError("failed", {"why": UNWRITABLE, "file": SMB_TUNNEL.file, "line": _line(e)}) from None
    return _sync(ctx, mem, fail, True)[0]


def slot_on(ctx: Ctx, mem: Memory, row: SlotRow) -> bool:
    """Службы слота сейчас у резолвера администратора: тумблер, фильтр входа, резолвер поставлен, слот на связи.
    Фильтр входа не узнать — порт отвечает `None` (отказов по договору у него нет): служб у резолвера не числим."""
    enabled = ctx.filter.get().enabled()
    return (on(ctx) and enabled is True and ctx.resolver.admin().installed is True
            and peers.seen_recent(ctx, mem, row.id))


def removed(ctx: Ctx, mem: Memory, fail: Fail, last: bool) -> None:
    """Слот снят: его службы уходят из записей; снят последний — тумблер выключается молча."""
    if last and on(ctx):
        try:
            ctx.conf.put(SMB_TUNNEL, False)
        except OSError as e:
            log.warning("slots: «SMB в туннеле» после снятия последнего шлюза не выключен: %s", e)
    sync(ctx, mem, fail, force=True)


def _line(e: OSError) -> int:
    """Строка файла, на которой запись отказала (файл правили руками); 0 — неизвестна."""
    mark = getattr(e.__cause__, "problem_mark", None)
    try:
        return max(0, int(getattr(mark, "line", -1)) + 1)
    except (TypeError, ValueError):
        return 0


__all__ = ["FAIL_PAUSE_S", "Fail", "blocker", "items", "nets", "on", "put", "removed", "slot_on", "state", "sync"]

