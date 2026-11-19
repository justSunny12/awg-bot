"""_label.py — метка копии (`state/backup-meta.json` внутри архива) и опись шлюзов в ней.

Метка лежит ВНУТРИ архива: имя файла переименуют, а роль, момент, выпуск, линию базы, шаг схемы её
базы и чей это сервер (номера Telegram администратора на момент копии — сверка «своя ли копия» из чата)
восстановление читает отсюда. Опись шлюзов — что сервер знает о каждом слоте на момент копии, в
том числе о шлюзе не на связи (`seen`, `keep_at` говорят, насколько свежо): по ней план восстановления
сопоставляет копию с текущими слотами. Ключи линка — открытые ключи пиров из конфигов, которые легли в
ту же копию (сторона сервера — пир шлюза, выданная шлюзовая сторона — пир сервера); ключи устройства
слота и его двойника — из снимка базы, который лёг в копию.
"""
from __future__ import annotations

import io
import json
import socket
import tarfile
from typing import Any, Final, Mapping, Sequence

from awgbot.agent.backups._ctx import Ctx
from awgbot.agent.slots.model import Slot
from awgbot.proto.errors import ApiError
from awgbot.proto.release import VERSION

SCHEMA: Final = 3                          # метка с полями базы: db_step, db_rev
NAME: Final = "state/backup-meta.json"
ROLE: Final = "main"                       # копии бывают только у сервера AWG
_SQLITE: Final = b"SQLite format 3\x00"

Rec = dict[str, Any]
Devices = Mapping[int, tuple[str, int | None]]   # номер устройства → (открытый ключ, двойник переезда)


def head(raw: bytes | None) -> tuple[int, int] | None:
    """(номер схемы, редакция) из заголовка файла базы SQLite без открытия базы (`PRAGMA user_version`,
    `PRAGMA application_id`); не база — `None`."""
    if raw is None or len(raw) < 100 or not raw.startswith(_SQLITE):
        return None
    return int.from_bytes(raw[60:64], "big", signed=True), int.from_bytes(raw[68:72], "big", signed=True)


def peer_pub(text: str) -> str:
    """`PublicKey` первого блока `[Peer]` конфига; нет — пусто."""
    section = ""
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            if section == "peer":
                return ""
            section = s[1:-1].strip().lower()
            continue
        if section == "peer" and "=" in s and not s.startswith(("#", ";")):
            k, _, v = s.partition("=")
            if k.strip().lower() == "publickey":
                return v.strip()
    return ""


def link_pubs(files: Mapping[str, bytes], link: str) -> tuple[str, str]:
    """(ключ шлюзовой стороны линка, ключ стороны сервера): пир в конфиге сервера — шлюз, пир в выданном
    конфиге шлюза — сервер. Файлов нет — пусто."""
    def pub(name: str) -> str:
        raw = files.get(name)
        return peer_pub(raw.decode("utf-8", "replace")) if raw is not None else ""
    return pub(f"awg/{link}.conf"), pub(f"root/gw-{link}.conf")


def _twin(devs: Mapping[int, tuple[str, int | None]], dev: int) -> str:
    own = devs.get(dev)
    for d, (pub, twin) in devs.items():
        if twin == dev or (own is not None and own[1] == d):
            return pub
    return ""


def gateways(ctx: Ctx, slots: Sequence[Slot], files: Mapping[str, bytes], devs: Devices) -> list[Rec]:
    """Опись слотов для метки; `devs` — устройства снимка базы, который лёг в копию."""
    out: list[Rec] = []
    for s in slots:
        gw_pub, vps_pub = link_pubs(files, str(s.link))
        agent, seen = "", ""
        try:
            ch = ctx.slots.channel(s.id)
            agent, seen = str(ch.version or ""), str(ch.seen_at or "")
        except ApiError:
            pass
        keep = ctx.slots.keep_block(s.id)
        dev = devs.get(int(s.device))
        out.append({"slot": int(s.id), "link_if": str(s.link), "name": str(s.name), "label": str(s.label),
                    "device_pub": dev[0] if dev is not None else "", "twin_pub": _twin(devs, int(s.device)),
                    "link_gw_pub": gw_pub, "link_vps_pub": vps_pub, "agent": agent, "seen": seen,
                    "keep_at": str(keep.at) if keep is not None else ""})
    return out


def admins(ctx: Ctx) -> tuple[str, ...]:
    """Чей это сервер: номера Telegram администратора (`identity.admin()`, привязки поставщика `telegram`);
    администратора нет — пусто. В метке — при снятии; при осмотре — здешние, тем же чтением."""
    admin = ctx.identity.admin()
    return tuple(str(b.subject) for b in admin.bindings if b.provider == "telegram") if admin is not None else ()


def label_admins(label: Mapping[str, Any]) -> tuple[str, ...] | None:
    """Номера Telegram администратора из метки копии; нет поля или пусто — `None`: сверять не по чему."""
    got = label.get("admins")
    if not isinstance(got, list):
        return None
    out = tuple(str(x) for x in got if isinstance(x, (str, int)) and not isinstance(x, bool))
    return out or None


def build(ctx: Ctx, slots: Sequence[Slot], files: Mapping[str, bytes], raw_db: bytes | None, devs: Devices,
          line: str) -> Rec:
    """Метка копии. Шаг и редакция схемы, линия базы (`line`) — того снимка, что лёг в копию; снимка нет —
    шаг кода (`partial`: базы в копии нет — восстановлению и человеку)."""
    from awgbot.agent.kernel import migrate
    got = head(raw_db)
    step, rev = got if got is not None else (migrate.latest(), migrate.STEPS[-1].rev if migrate.STEPS else 0)
    inst = ctx.updates.installed()
    label: Rec = {"schema": SCHEMA, "role": ROLE, "created_at": ctx.clock.moment(), "hostname": socket.gethostname(),
                  "version": VERSION, "awg_gen": int(inst.generation), "digest": str(inst.digest),
                  "db_line": line, "db_step": step, "db_rev": rev, "admins": list(admins(ctx)),
                  "gateways": gateways(ctx, slots, files, devs)}
    if raw_db is None:
        label["partial"] = True
    return label


def read(plain: bytes) -> Rec | None:
    """Метка из распакованного архива; не архив или метки нет — `None`."""
    try:
        with tarfile.open(fileobj=io.BytesIO(plain), mode="r:*") as tar:
            f = tar.extractfile(NAME)
            meta = json.loads(f.read().decode()) if f else None
    except Exception:                                  # noqa: BLE001 — не архив, не JSON
        return None
    return meta if isinstance(meta, dict) else None


__all__ = ["Devices", "NAME", "ROLE", "SCHEMA", "admins", "build", "gateways", "head", "label_admins", "link_pubs",
           "peer_pub", "read"]
