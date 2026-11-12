"""
_slots.py — копии (см. __init__): шлюзы глазами копии — кто держит копию
(смена ключей линка, подключение командой, приглашение пары), что сказать в
подписи копии (шлюзы, кто не на связи, причина копии по событию) и строки
раздела «💾 Бэкапы» по слотам.

Подпись копии — фактами: текст и ссылки на экраны строит вызывающий.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from awgbot.agent.backups.ops import Backups


@dataclass(frozen=True)
class BackupBusy:
    """Из-за кого копия ждёт: слот и его имя; joining — подключение командой,
    иначе смена ключей линка."""
    slot: int
    name: str
    joining: bool


@dataclass(frozen=True)
class GwLine:
    """Шлюз в подписи копии; `offline` — (когда был на связи, когда прислал
    настройки), если сейчас его нет на связи, а настройки он присылал."""
    name: str
    label: str
    slot: int
    offline: tuple[str, str] | None


@dataclass(frozen=True)
class Why:
    """Причина копии по событию; `name` пусто — без слота; `slot` 0 — слот снят
    (ссылки на него нет)."""
    kind: Any
    name: Any
    label: Any
    slot: int


@dataclass(frozen=True)
class Caption:
    gateways: tuple[GwLine, ...]
    why: tuple[Why, ...]
    partial: bool


def _keep_at(m: Backups, slot: int) -> str:
    keep = m.p.slots.keep(int(slot))
    return str(keep.get("at") or "") if isinstance(keep, dict) else ""


def rekey_busy(m: Backups) -> BackupBusy | None:
    """Из-за кого копия ждёт факта — фиксации или возврата: сопряжение
    (линк на ключах токена, прежние — в .join-prev, которого в копии нет;
    у нового слота строки ещё нет) или смена ключей линка (на диске
    .next/.prev, шлюз может быть уже на новых); None — никто."""
    joining = m.p.slots.join_busy()
    if joining is not None:
        return BackupBusy(joining[0], joining[1], True)
    if m.p.reserve.invite_live():
        return BackupBusy(0, "второй сервер", True)      # приглашение пары: ключ стороны принявшего ещё в базе
    for gw in m.p.slots.gateways():
        if m.p.slots.rekey_active(gw.id):
            return BackupBusy(gw.id, m.p.slots.name(gw), False)
    return None


def caption(m: Backups, due: dict[str, Any] | None = None) -> Caption:
    """Подпись копии в чате и тело письма: шлюзы, отклонения; копия по событию —
    с причиной."""
    lines = []
    for gw in m.p.slots.gateways():
        name = m.p.slots.name(gw)
        seen, keep_at = m.p.slots.seen(gw.id), _keep_at(m, gw.id)
        off = (seen, keep_at) if seen and keep_at and not m.p.slots.session(gw.id) else None
        lines.append(GwLine(name, gw.label or "", gw.id, off))
    why = []
    for w in (due or {}).get("why") or []:
        if isinstance(w, dict):
            slot = int(w.get("slot") or 0)
            live = bool(slot) and m.p.slots.gateway(slot) is not None      # снятый — без ссылки
            why.append(Why(w.get("kind"), w["name"] if w.get("name") else "", w.get("label", ""),
                           slot if live else 0))
    return Caption(tuple(lines), tuple(why), bool(m.live.partial))


def slot_states(m: Backups) -> list[tuple[Any, ...]]:
    """[(слот, «имя», подпись, состояние, seen, keep_at)] — строки раздела,
    только где есть что сказать: агент не сохраняет настройки (старше
    3.4.0), настройки ещё не приходили, шлюз не на связи."""
    out = []
    for gw in m.p.slots.gateways():
        seen = m.p.slots.seen(gw.id)
        keep_at = _keep_at(m, gw.id)
        caps = m.p.slots.caps(gw.id)
        if (seen or m.p.slots.session(gw.id)) and "keep1" not in caps:
            state = "outdated"
        elif not keep_at:
            state = "waiting"
        elif seen and not m.p.slots.session(gw.id):
            state = "offline"
        else:
            continue
        out.append((gw.id, m.p.slots.name(gw), gw.label or "", state, seen, keep_at))
    return out
