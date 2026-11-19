"""held.py — фиды локальной сети для шлюзов с VPN-транзитом: хранение, отпечаток, доставка, ответы шлюзов.

Поход за фидами (источники, период, неполные сборы) — у маршрутизации: она отдаёт собранное `feeds_put`. Слоты
кладут фиды в свой файл (`feeds_path` сборки; не назван — только в памяти) целиком через временный, отпечаток —
правило провода `link.feeds_hash` (одно на сервере и шлюзе). Тот же отпечаток — только отметка удачной сверки
(`gwlink_lan_feeds_checked`): шлюзам на связи уходит «у тебя актуальные» (`lists_ok`), иначе их запас на своё
скачивание протухал бы. Другой — файл заменяется и уходит шлюзам с транзитом. Файл в копию не идёт: после
восстановления отпечаток пуст, и маршрутизация идёт за фидами сразу.

Доставка — один раз за сессию на отпечаток (отвергнутые фиды не шлются снова до новой сессии или новых фидов);
метка отправленного — «отпечаток@сверка»: подтверждение уходит при подключении и после каждой удачной сверки, а
доставка самих фидов уже подтверждает текущую. Тело больше куска конверта — частями (`lists_part`); частей больше
предела — не шлётся (шлюз качает сам). Отпечаток файла держится в памяти по метке файла (время, inode, размер).
"""
from __future__ import annotations

import base64
import json
import logging
import os
import tempfile
import threading
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Mapping, Sequence

from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._ports import Out
from awgbot.agent.slots.model import Delivery, FeedsHeld
from awgbot.agent.slots.snapshot.sess import Memory, ack_put, delivery
from awgbot.agent.slots.store import SlotRow
from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan import link as wlink
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment, Net4

log = logging.getLogger("awgbot.agent.slots")

WRITE: Final = "write"                   # файл фидов не записан — прежние остаются


@dataclass
class Held:
    """Память фидов: содержимое без файла (`feeds_path` не назван) и отпечаток файла по его метке."""
    lock: threading.Lock = field(default_factory=threading.Lock)
    mem: dict[str, Json] = field(default_factory=dict)
    stamp: tuple[int, int, int] | None = None
    cached: dict[str, Json] = field(default_factory=dict)


def _nets_text(nets: Sequence[Net4]) -> str:
    return "\n".join(sorted({str(n) for n in nets})) + "\n"


def load(ctx: Ctx, held: Held) -> dict[str, Json]:
    """Фиды `{hash, domains, nets, at}`; нет или не разобрать — пусто."""
    path = ctx.feeds_path
    if path is None:
        with held.lock:
            return dict(held.mem)
    try:
        st = path.stat()
    except OSError:
        return {}
    stamp = (int(st.st_mtime_ns), int(st.st_ino), int(st.st_size))
    with held.lock:
        if held.stamp == stamp:
            return dict(held.cached)
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        got = {}
    rec: dict[str, Json] = got if isinstance(got, dict) and isinstance(got.get("hash"), str) else {}
    with held.lock:
        held.stamp, held.cached = stamp, dict(rec)
    return rec


def _write(path: Path, rec: Mapping[str, Json]) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".lan-feeds.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def checked(ctx: Ctx) -> str:
    return ctx.store.state.text("gwlink_lan_feeds_checked") or ""


def put(ctx: Ctx, held: Held, domains: str, nets: Sequence[Net4], checked_at: Moment | None) -> bool:
    """Фиды от маршрутизации. Ответ — сменились (новые надо раздать). Не записались — `failed{why: write}`."""
    nets_text = _nets_text(nets)
    digest = wlink.feeds_hash(domains, nets_text)
    if digest != str(load(ctx, held).get("hash") or ""):
        rec: dict[str, Json] = {"hash": digest, "domains": domains, "nets": nets_text, "at": str(ctx.clock.moment())}
        path = ctx.feeds_path
        if path is None:
            with held.lock:
                held.mem = rec
        else:
            try:
                _write(path, rec)
            except OSError as e:
                log.warning("slots: фиды локальной сети не записаны: %s", e)
                raise ApiError("failed", {"why": WRITE, "os": str(e.strerror or "")[:64]}) from None
        changed = True
        log.info("slots: фиды локальной сети обновлены")
    else:
        changed = False
    if checked_at is not None:
        with ctx.store.tx(immediate=True):
            ctx.store.state.put("gwlink_lan_feeds_checked", str(checked_at))
    return changed


def held_of(ctx: Ctx, held: Held) -> FeedsHeld:
    rec = load(ctx, held)
    at = rec.get("at")
    chk = checked(ctx)
    return FeedsHeld(hash=str(rec.get("hash") or "")[:64], at=Moment(at) if isinstance(at, str) and at else None,
                     checked_at=Moment(chk) if chk else None)


def deliver(ctx: Ctx, held: Held, mem: Memory, row: SlotRow) -> list[Out]:
    """Фиды слоту с VPN-транзитом на связи, если его отпечаток фидов не совпал с нашим (или подтверждение)."""
    s = mem.get(row.id)
    if s is None or not row.lan_mode:
        return []
    rec = load(ctx, held)
    digest = str(rec.get("hash") or "")
    if not digest:
        return []
    mark = f"{digest}@{checked(ctx)}"
    with mem.lock:
        if s.lists_have == digest:
            if s.lists_sent == mark:
                return []
            s.lists_sent = mark                            # метка ДО отправки: такт и слово не шлют дважды
            return [("lists_ok", {"hash": digest})]
        if s.lists_sent.split("@", 1)[0] == digest:
            return []
        s.lists_sent = mark
    packed = zlib.compress(json.dumps({"domains": rec.get("domains") or "", "nets": rec.get("nets") or ""},
                                      ensure_ascii=False).encode(), 9)
    z = base64.b64encode(packed).decode()
    parts = [z[i:i + envelope.CHUNK] for i in range(0, len(z), envelope.CHUNK)] or [""]
    if len(parts) > envelope.MAX_CHUNKS:
        log.warning("slots: фиды слишком велики (%s частей) — не шлю, шлюз качает сам", len(parts))
        return []
    log.info("slots: слоту %s уходят фиды локальной сети (%s ч.)", row.id, len(parts))
    if len(parts) == 1:
        return [("lists", {"hash": digest, "z": z})]
    return [("lists_part", {"hash": digest, "i": i, "n": len(parts), "z": part}) for i, part in enumerate(parts)]


def ack(ctx: Ctx, mem: Memory, slot: int, body: dict[str, Json]) -> None:
    s = mem.get(slot)
    if s is not None and body.get("ok") is True:
        with mem.lock:
            s.lists_have = str(body.get("hash") or "")[:64]
    ack_put(ctx, "gwlink_lists", "lists", slot, body)


def lists(ctx: Ctx, held: Held, mem: Memory, row: SlotRow) -> Delivery:
    digest = str(load(ctx, held).get("hash") or "")
    s = mem.get(row.id)
    return delivery(ctx, "gwlink_lists", "lists", row.id, digest,
                    sent=s is not None and bool(digest) and s.lists_sent.split("@", 1)[0] == digest)


__all__ = ["Held", "WRITE", "ack", "checked", "deliver", "held_of", "lists", "load", "put"]
