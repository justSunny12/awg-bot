"""identity.py — часть шага 1: кто есть кто — из столбцов профилей в участников.

Прежняя база знала человека одним числом в строке профиля (`clients.tg_id`),
администратора — числом из окружения, администратора второго сервера — числом
в строке пары, а живые коды хранила открытым текстом. Здесь всё это становится
участниками с привязками, ролями и кодами-хэшами; сами столбцы снимает
перестройка таблиц (`rebuild`), ей же достаётся привязка профиля к участнику.

Порядок:
1. каждому профилю с аккаунтом Telegram — участник и привязка (имя, короткое
   имя и отметка сверки — оттуда же);
2. администратор установки (число из окружения): участник его профиля, а если
   профиля нет — новый; роль `admin` и привязка терминала `cli:root`;
3. администратор второго сервера (строка пары): участник с этим аккаунтом, а
   если такого нет — новый; роль `peer_admin`;
4. живые коды — хэшами: приглашение профиля, который ещё ждёт (код у
   активного профиля мёртв и не переносится), и ожидающая передача устройства.

Хэш кода — sha256 его текста: так его сверяет модуль идентичности, и выданные
людям ссылки продолжают работать.
"""
from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Final

from ...migrate import Ctx, Tally

_STORE_TZ: Final = timezone(timedelta(hours=3))        # пояс хранения моментов базы
ADMIN_NAME: Final = "Администратор"
MIGRATE: Final = "system:migrate"                       # кем «выпущены» перенесённые коды

WITH: Final = "с участником"
WITHOUT: Final = "без участника"
TO_CLAIMS: Final = "в коды"
DEAD_CODE: Final = "снят: профиль не ждёт"
NO_CODE: Final = "без кода"
ROLE_GIVEN: Final = "роль участнику"
ROLE_NEW: Final = "новый участник"
NO_PEER_ADMIN: Final = "без администратора"


@dataclass
class Moved:
    """Что перенесено — для сверки после перестройки таблиц."""
    counts: dict[str, Tally] = field(default_factory=dict)
    by_tg: dict[int, int] = field(default_factory=dict)          # аккаунт Telegram → участник
    telegram: int = 0                                            # привязок Telegram заведено
    claims: int = 0                                              # кодов перенесено
    admin: int | None = None                                     # участник-администратор


def _columns(con: sqlite3.Connection, table: str) -> list[str]:
    return [str(r[1]) for r in con.execute(f"PRAGMA table_info({table})")]


def _has(con: sqlite3.Connection, table: str) -> bool:
    return con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is not None


def _sha(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _participant(con: sqlite3.Connection, at: str, name: str = "") -> int:
    cur = con.execute("INSERT INTO participants (name, created_at) VALUES (?, ?)", (name, at))
    return int(cur.lastrowid or 0)


def _bind(con: sqlite3.Connection, pid: int, provider: str, subject: str, at: str, *,
          label: str = "", handle: str = "", seen_at: str | None = None) -> None:
    con.execute("INSERT INTO identities (participant_id, provider, subject, label, handle, seen_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)", (pid, provider, subject, label, handle, seen_at, at))


def run(con: sqlite3.Connection, ctx: Ctx) -> Moved:
    out = Moved()
    now = datetime.now(_STORE_TZ).isoformat(timespec="seconds")
    cols = _columns(con, "clients")
    if "tg_id" not in cols:
        raise RuntimeError("в таблице clients нет столбца tg_id — это не база 4.2")

    # 1. профили с аккаунтом Telegram
    rows = con.execute("SELECT id, tg_id, tg_name, tg_name_at, tg_username, created_at FROM clients ORDER BY id").fetchall()
    for cid, tg, name, seen, handle, created in rows:
        if tg is None:
            continue
        at = str(created or now)
        pid = _participant(con, at)
        _bind(con, pid, "telegram", str(int(tg)), at, label=str(name or ""), handle=str(handle or ""),
              seen_at=None if seen is None else str(seen))
        out.by_tg[int(tg)] = pid
        out.telegram += 1
    out.counts["clients"] = Tally(before=len(rows), accounted={WITH: len(out.by_tg), WITHOUT: len(rows) - len(out.by_tg)})

    # 2. администратор установки
    admin_id = int(ctx.admin_id or 0)
    if admin_id:
        known = out.by_tg.get(admin_id)
        if known is None:
            pid = _participant(con, now, ADMIN_NAME)
            _bind(con, pid, "telegram", str(admin_id), now)
            out.by_tg[admin_id] = pid
            out.telegram += 1
        else:
            pid = known
        con.execute("INSERT INTO participant_roles (participant_id, role) VALUES (?, 'admin')", (pid,))
        _bind(con, pid, "cli", "root", now)
        out.admin = pid
    else:
        ctx.log.warning("схема: шаг %d — администратора в окружении нет: назначь его — sudo awg-bot admin code",
                        ctx.number)

    # 3. администратор второго сервера
    given = fresh = none = 0
    peers = con.execute("SELECT peer_admin_id FROM reserve_peer").fetchall() if _has(con, "reserve_peer") \
        and "peer_admin_id" in _columns(con, "reserve_peer") else []
    for (peer_admin,) in peers:
        peer_admin = int(peer_admin or 0)
        if not peer_admin:
            none += 1
            continue
        known = out.by_tg.get(peer_admin)
        if known is None:
            pid = _participant(con, now)
            _bind(con, pid, "telegram", str(peer_admin), now)
            out.by_tg[peer_admin] = pid
            out.telegram += 1
            fresh += 1
        else:
            pid = known
            given += 1
        con.execute("INSERT OR IGNORE INTO participant_roles (participant_id, role) VALUES (?, 'peer_admin')", (pid,))
    out.counts["reserve_peer"] = Tally(before=len(peers), accounted={ROLE_GIVEN: given, ROLE_NEW: fresh,
                                                                     NO_PEER_ADMIN: none})

    # 4. живые коды
    invites = con.execute("SELECT id, invite_code, activation_status, created_at FROM clients "
                          "WHERE invite_code IS NOT NULL ORDER BY id").fetchall()
    kept = 0
    for cid, code, status, created in invites:
        if str(status) != "pending":
            continue
        con.execute("INSERT INTO claims (code_sha256, purpose, target_id, mode, expires_at, created_by, created_at) "
                    "VALUES (?, 'profile', ?, '', NULL, ?, ?)", (_sha(str(code)), int(cid), MIGRATE, str(created or now)))
        kept += 1
    out.counts["clients.invite_code"] = Tally(before=len(invites), accounted={TO_CLAIMS: kept,
                                                                              DEAD_CODE: len(invites) - kept})
    out.claims += kept
    handed = 0
    friends = con.execute("SELECT device_id, friend_code, friend_status FROM device_friend ORDER BY device_id").fetchall() \
        if _has(con, "device_friend") else []
    for device, code, status in friends:
        if code is None or str(status) != "pending":
            continue
        con.execute("INSERT INTO claims (code_sha256, purpose, target_id, mode, expires_at, created_by, created_at) "
                    "VALUES (?, 'holder', ?, '', NULL, ?, ?)", (_sha(str(code)), int(device), MIGRATE, now))
        handed += 1
    out.counts["device_friend"] = Tally(before=len(friends), accounted={TO_CLAIMS: handed, NO_CODE: len(friends) - handed})
    out.claims += handed
    ctx.log.info("схема: шаг %d — участников с Telegram %d, кодов перенесено %d (приглашений %d, передач %d)",
                 ctx.number, out.telegram, out.claims, kept, handed)
    return out


def verify(con: sqlite3.Connection, ctx: Ctx, moved: Moved) -> None:
    """Сверка после перестройки: то, что перенесено, лежит там, где его будут искать."""
    def one(sql: str) -> int:
        return int(con.execute(sql).fetchone()[0])
    problems = []
    got = one("SELECT COUNT(*) FROM identities WHERE provider = 'telegram'")
    if got != moved.telegram:
        problems.append(f"привязок Telegram {got}, а заведено {moved.telegram}")
    admins = one("SELECT COUNT(*) FROM participant_roles WHERE role = 'admin'")
    if admins != (1 if int(ctx.admin_id or 0) else 0):
        problems.append(f"участников с ролью admin {admins}")
    got = one("SELECT COUNT(*) FROM claims")
    if got != moved.claims:
        problems.append(f"кодов {got}, а перенесено {moved.claims}")
    bound = one("SELECT COUNT(*) FROM clients WHERE participant_id IS NOT NULL")
    want = moved.counts["clients"].accounted[WITH]
    if bound != want:
        problems.append(f"профилей с участником {bound}, а было с аккаунтом Telegram {want}")
    orphans = one("SELECT COUNT(*) FROM clients c WHERE c.participant_id IS NOT NULL "
                  "AND NOT EXISTS (SELECT 1 FROM participants p WHERE p.id = c.participant_id)")
    if orphans:
        problems.append(f"профилей с несуществующим участником {orphans}")
    if problems:
        raise RuntimeError("перенос идентичности не сошёлся: " + "; ".join(problems))
