"""
_events.py — копии (см. __init__): доставка копии на почту, месячная копия и
копия по событию.

Без ключевой фразы копий нет вовсе — ни месячной, ни по кнопке, ни по
событию. Копия по событию: смена ключей линка, назначение, замена и снятие
слота, смена токена бота шлюза, порта канала или адреса сервера ставят
отметку backup_event_due; такт копии по событию (`_ticks.event_tick`, его зовёт
задача планировщика) снимает копию, когда с последнего события прошло ≥ 10
минут и смены ключей в работе нет; отметка снимается только по доставке.
Автобэкапы выключены — событий нет.

Месячную копию снимает такт `_ticks.monthly`, расписание, доставку в чат и
повтор ведёт планировщик; здесь — факты: какой месяц сейчас и какой закрыт, о
каком месяце уже сказали «копия не снята — фразы нет».
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from awgbot.agent.backups._archive import extra, write_archive
from awgbot.agent.backups._crypto import encryption_enabled

if TYPE_CHECKING:
    from awgbot.agent.backups.ops import Backups

EVENT_KEY = "backup_event_due"
EVENT_FILE_KEY = "backup_event_file"   # {"at", "path"} — собранная, но не доставленная копия по событию
EVENT_SETTLE_S = 600              # с последнего события до копии
MONTH_KEY = "last_backup"              # «год-месяц» последней доставленной (или отвергнутой) месячной копии
NOKEY_KEY = "backup_nokey_noticed"     # «год-месяц» пропущенной копии, о которой сказали


@dataclass(frozen=True)
class Month:
    """Месячная копия: какой сейчас месяц и какой закрыт (`None` — ни один)."""
    ym: str
    last: str | None


# ── доставка на почту ────────────────────────────────────────────────────────

def channel(m: Backups) -> str:
    """telegram | email; email — только при настроенной почте, иначе Telegram."""
    ch = str(m.p.setup.backup_channel() or "telegram").lower()
    return "email" if ch == "email" and m.p.mail.account() is not None else "telegram"


def email_send(m: Backups, paths: list[str], subject: str, body: str) -> None:
    """Файлы копии — вложениями на сам ящик. Только шифрованные: в БД
    приватные ключи. Тему и тело пишет вызывающий."""
    acc = m.p.mail.account()
    if acc is None:
        m.p.mail.refuse("ящик не настроен")
    if not encryption_enabled(m):
        m.p.mail.refuse("резервная копия без шифрования по почте не отправляется — "
                        "задай ключевую фразу: 💾 Бэкапы → 🔐 Шифрование")
    att = []
    for p in paths:
        att.append((os.path.basename(p), m.p.files.read(Path(p))))
    m.p.mail.send(acc, acc.login, subject, body, att)
    m.p.mail.mark_ok()


def make(m: Backups) -> list[str]:
    """Одна резервная копия — один шифрованный архив: БД (вместе со
    слотовыми ключами), conf/*.yaml, env, конфиги awg-интерфейсов, линки
    слотов и выданные шлюзовые стороны, метка схемы 2 с описью шлюзов.
    Без фразы — BackupKeyMissing. Разворачивается `awg-bot restore`."""
    return write_archive(m, "main", extra(m))


# ── месячная копия: факты планировщику ───────────────────────────────────────

def month(m: Backups) -> Month:
    return Month(m.clock.now().strftime("%Y-%m"), m.store.get(MONTH_KEY))


def month_done(m: Backups, ym: str) -> None:
    m.store.put(MONTH_KEY, ym)


def nokey_noticed(m: Backups) -> str:
    return m.store.get(NOKEY_KEY) or ""


def nokey_noted(m: Backups, ym: str) -> None:
    m.store.put(NOKEY_KEY, ym)


# ── копия по событию ─────────────────────────────────────────────────────────

def event_mark(m: Backups, kind: str, slot: int | None = None) -> None:
    """Событие, после которого нужна свежая копия. Без фразы и при
    выключенных автобэкапах — ничего."""
    if not m.p.setup.backup_enabled() or not encryption_enabled(m):
        return
    why: dict[str, Any] = {"kind": str(kind)}
    if slot:
        gw = m.p.slots.gateway(slot)
        if gw is not None:
            why.update(name=m.p.slots.name(gw), label=gw.label or "", slot=int(slot))
    due = m.store.get_json(EVENT_KEY, {})
    items = [w for w in (due.get("why") or []) if isinstance(w, dict)] if isinstance(due, dict) else []
    if why not in items:
        items.append(why)
    m.store.put(EVENT_KEY, json.dumps({"at": m.clock.moment(), "why": items[-16:]}, ensure_ascii=False))


def _age(m: Backups, at: str) -> float:
    return m.clock.now().timestamp() - m.clock.parse(at).timestamp()


def event_take(m: Backups) -> dict[str, Any] | None:
    """Отметка, по которой пора снимать копию; рано, нет или смена ключей
    идёт — None. Автобэкапы выключили после события — отметка снимается."""
    due = m.store.get_json(EVENT_KEY, {})
    if not isinstance(due, dict) or not due.get("at"):
        return None
    if not m.p.setup.backup_enabled():
        m.store.put(EVENT_KEY, "")
        return None
    settle = m.p.setup.event_settle_s()
    try:
        age = _age(m, str(due["at"]))
    except ValueError:
        age = settle
    if age < settle or m.p.hooks.rekey_busy() is not None:
        return None
    return due


def event_done(m: Backups, at: str) -> None:
    """Копия по событию доставлена: отметка снимается, если за это время
    новых событий не было (иначе следующая копия — по ним)."""
    due = m.store.get_json(EVENT_KEY, {})
    if isinstance(due, dict) and str(due.get("at") or "") == str(at):
        m.store.put(EVENT_KEY, "")
    m.store.put(EVENT_FILE_KEY, "")


def event_paths(m: Backups, due: dict[str, Any]) -> list[str]:
    """Файл копии по этой отметке: собранный, но не доставленный в прошлый
    такт, — тот же (не собирать каждые 5 минут новый); иначе — новый."""
    kept = m.store.get_json(EVENT_FILE_KEY, {})
    if isinstance(kept, dict) and kept.get("at") == due.get("at") and m.p.files.exists(str(kept.get("path"))):
        return [str(kept["path"])]
    paths = m.p.hooks.make()
    m.store.put(EVENT_FILE_KEY, json.dumps({"at": due.get("at"), "path": paths[0]}))
    return paths


def event_covered(m: Backups, made_at: str) -> None:
    """Доставлена копия, снятая не раньше последнего события (кнопка,
    месячная): отметка события закрыта — второй копии не будет."""
    due = m.store.get_json(EVENT_KEY, {})
    if not isinstance(due, dict) or not due.get("at"):
        return
    try:
        if m.clock.parse(made_at).timestamp() - m.clock.parse(str(due["at"])).timestamp() >= 0:
            m.store.put(EVENT_KEY, "")
            m.store.put(EVENT_FILE_KEY, "")
    except ValueError:
        return
