"""
_wait.py — копии (см. __init__): после восстановления ждём выхода шлюзов на
связь (факт, не отметка).

Ожидание — ключ `restore_wait` {"at", "empty", "slots": {номер: {name, label,
link_if}}}. Ответы — фактами: кто вышел на связь (`Back`) и кто не вышел за срок
(`Late`); о каждом факте модуль выпускает событие очереди администратору (без
звука, слова — шаблоны интерфейса). Имя и подпись шлюза в событии — по строке
слота сейчас; слот снят с сервера после копии — из отчёта восстановления и без
ссылки на карточку (`removed`).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from awgbot.proto import events as ev

if TYPE_CHECKING:
    from awgbot.agent.backups.ops import Backups

WAIT_KEY = "restore_wait"


@dataclass(frozen=True)
class Back:
    """Шлюз слота вышел на связь; `rec` — его запись из отчёта восстановления."""
    slot: int
    rec: dict[str, Any]


@dataclass(frozen=True)
class Late:
    """Шлюзы, не вышедшие на связь за срок, по номеру слота; `empty` — сервер был
    пустым (свой путь вернуть шлюз)."""
    empty: bool
    slots: tuple[Back, ...]


def _gw(m: Backups, slot: int, rec: dict[str, Any]) -> dict[str, Any]:
    """Поля шлюза события ожидания."""
    gw = m.p.slots.gateway(slot)
    if gw is not None:
        return {"slot": {"id": int(slot), "name": str(m.p.slots.name(gw))}, "label": str(gw.label or ""),
                "removed": False}
    return {"slot": {"id": int(slot), "name": str(rec.get("name", "") or "")},
            "label": str(rec.get("label", "") or ""), "removed": True}


def _back(m: Backups, b: Back) -> None:
    m.events.emit(ev.evt_backup_gateway_back, "", _gw(m, b.slot, b.rec))


def _late(m: Backups, late: Late) -> None:
    """Кто не вышел за срок — одно событие на слот. Ссылку на чат бота шлюза ставит интерфейс."""
    for b in late.slots:
        fields = _gw(m, b.slot, b.rec)
        link_if = str(b.rec.get("link_if") or "")
        if link_if:
            fields["iface"] = link_if
        if late.empty:
            m.events.emit(ev.evt_backup_gateway_not_back, "empty_server", fields)
        else:
            fields["no_bot"] = bool(m.p.slots.no_bot(b.slot))
            m.events.emit(ev.evt_backup_gateway_not_back, "same_link", fields)


def start(m: Backups, report: dict[str, Any]) -> list[Back]:
    """Отчёт ушёл: по каждому слоту, к которому бэкап применён, ждём hello.
    Пустой сервер — свой текст на случай, если шлюз не выйдет. Слот, чья
    сессия в этом процессе уже открыта (запись hello: на старте её снимает
    сброс сессий, ставит только hello этого процесса), на связь вышел до
    отчёта — его не ждём, а сразу отвечаем тем же «на связи»; иначе такт
    канала, поднявший слушатель раньше отчёта, через срок сказал бы «не
    вышел» о подключённом шлюзе."""
    m.p.reserve.refuse_if_away()
    slots, back = {}, []
    for s in (report or {}).get("slots") or []:
        if not (isinstance(s, dict) and s.get("case") != "removed" and s.get("slot")):
            continue
        slot = int(s["slot"])
        rec = {"name": s.get("name", ""), "label": s.get("label", ""), "link_if": s.get("link_if", "")}
        if m.p.slots.session(slot):
            back.append(Back(slot, rec))
            continue
        slots[str(slot)] = rec
    with m.kernel.tx():                   # ожидание и «уже на связи» — одним шагом
        if not slots:
            m.store.put(WAIT_KEY, "")
        else:
            m.store.put(WAIT_KEY, json.dumps(
                {"at": m.clock.moment(), "empty": bool(report.get("empty")), "slots": slots},
                ensure_ascii=False))
        for b in back:
            _back(m, b)
    return back


def wait(m: Backups) -> dict[str, Any]:
    w = m.store.get_json(WAIT_KEY, {})
    return w if isinstance(w, dict) and isinstance(w.get("slots"), dict) else {}


def _save(m: Backups, w: dict[str, Any]) -> None:
    m.store.put(WAIT_KEY, json.dumps(w, ensure_ascii=False) if w.get("slots") else "")


def hello(m: Backups, slot_id: int) -> Back | None:
    """Шлюз вышел на связь после восстановления — один раз."""
    # ожидание почти всегда пусто: сначала чтение без замка — замок записи на каждый
    # hello слота при занятой базе отзывался бы «database is locked» и ронял приём
    if str(int(slot_id)) not in ((m.p.hooks.wait().get("slots") or {})):
        return None
    # чтение и запись ожидания — под замком записи: hello двух слотов (потоки
    # приёма) или hello и такт (поток канала) иначе затирали друг другу снятое,
    # и вышедший на связь шлюз через 15 минут шёл в «не вышел»
    with m.store.tx(immediate=True):
        w = m.p.hooks.wait()
        rec = (w.get("slots") or {}).pop(str(int(slot_id)), None)
        if rec is None:
            return None
        _save(m, w)
        got = Back(int(slot_id), rec)
        _back(m, got)
    return got


def tick(m: Backups) -> Late | None:
    """Такт канала: кто не вышел за срок — по одному на слот, дальше ожидание
    снимается; ждать ещё или ждать некого — None."""
    if not m.p.hooks.wait():                                  # пусто — без замка (такт канала раз в 5 с)
        return None
    limit = m.p.setup.restore_wait_min() * 60
    with m.store.tx(immediate=True):                         # см. hello
        w = m.p.hooks.wait()
        if not w:
            return None
        try:
            age = m.clock.now().timestamp() - m.clock.parse(str(w.get("at"))).timestamp()
        except ValueError:
            age = limit
        if age < limit:
            return None
        m.store.put(WAIT_KEY, "")
        late = Late(bool(w.get("empty")),
                    tuple(Back(int(n), rec)
                          for n, rec in sorted((w.get("slots") or {}).items(), key=lambda x: int(x[0]))))
        _late(m, late)
    return late
