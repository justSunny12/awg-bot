"""restore.py — тексты событий восстановления из резервной копии: отчёт после
восстановления (итог по шлюзам и устройства, которые не встали) и отказ.

Слова те же, что у прежних функций текста (`domain/notices/backup`,
`domain/notices/fleet`, `bot/texts/settings/backup`): там они теперь берутся
отсюда. Шлюз — «имя» (подпись), имя — меткой ссылки на карточку слота, снятый
— без ссылки; профиль — меткой ссылки на его карточку.
"""
from __future__ import annotations

from datetime import datetime, tzinfo
from typing import Any, Final, Sequence

from awgbot.proto import events as ev
from awgbot.render.events import Shown, ref, template
from awgbot.render.moment import iso_dt
from awgbot.render.words import entity, esc_blank as esc, esc_q, gw_ref, items, now, nth, text, ver

LOST_SHOWN: Final = 5
LOST_TITLE: Final = "⚠️ Не восстановлено из резервной копии"
WAITING: Final = "🟡 жду выхода на связь"

DONE_CASE: Final = {
    "rekeyed": "ключи линка оставлены текущие",
    "device": "в резервной копии было другое устройство — связь оставлена текущей",
    "twin": "устройство в переезде — оставлено текущим",
    "added": "добавлен после создания резервной копии — оставлен как есть",
    "restored": "восстановлен из резервной копии",
}


# ── отказ ────────────────────────────────────────────────────────────────────

def failed_text(reason: str) -> str:
    """Восстановление из чата не прошло — ничего не изменилось."""
    return f"⚠️ Восстановление из резервной копии не удалось: {esc_q(reason)}"


def version_failed_text(version: str, reason: str, cur: str) -> str:
    """Отказ перехода на выпуск копии (новым процессом, прежняя версия)."""
    return (f"⚠️ Переход на {esc_q(ver(version))} не удался: {esc_q(reason)} — ничего не изменилось, работает "
            f"{esc_q(ver(cur))}")


def version_done_line(version: str) -> str:
    """Строка в отчёте после восстановления с переходом."""
    return f"Версия: {esc_q(ver(version))} — как в резервной копии"


# ── отчёт ────────────────────────────────────────────────────────────────────

def lost_row(device: Any, client: str, address: Any) -> str:
    """Устройство, которое не встало; `client` — имя профиля готовой разметкой."""
    return (f"устройство «{esc(device)}» профиля {client} не восстановлено: "
            f"его адрес <code>{esc(address)}</code> уже у устройства шлюза")


def report(when: str, slots: Sequence[tuple[str, str, str]], rows: Sequence[str], total: int,
           more: str = "") -> str:
    """Отчёт администратору после восстановления: итог по каждому шлюзу
    (`slots` — [(случай, шлюз, устройство снятого)] готовой разметкой) и
    устройства, которые не встали (`rows` — первые из `total`; хвост — `more`
    готовой ссылкой, пусто — словами)."""
    head = f"✅ Восстановлено из резервной копии от {when}"
    lines = []
    for case, gw, dev in slots:
        if case == "removed":
            lines.append(f"• {gw} — снят после создания резервной копии, она к нему не применена; устройство {dev} "
                         "осталось в твоём профиле — удали его, если не нужно")
            continue
        tail = " · ".join(x for x in (DONE_CASE.get(case, ""), WAITING) if x)
        lines.append(f"• {gw} — {tail}")
    parts = [head]
    if lines:
        parts.append("🛰 Шлюзы:\n" + "\n".join(lines))
    if total:
        out = [f"• {r}" for r in rows[:LOST_SHOWN]]
        rest = total - LOST_SHOWN
        if rest > 0:
            out.append(more or f"… и ещё {rest}")
        parts.append("\n".join(out))
    if any(case != "removed" for case, _gw, _dev in slots):
        parts.append("Свои списки шлюзов: добавленное после создания резервной копии сохранится, удалённое — вернётся")
    return "\n\n".join(parts)


def with_version(text_: str, version: str) -> str:
    """Отчёт с переходом на выпуск копии: строка версии — сразу под заголовком."""
    if not version:
        return text_
    head, _, tail = text_.partition("\n")
    return head + "\n" + version_done_line(version) + ("\n" + tail if tail else "")


def done_text(at_iso: str, slots: Sequence[tuple[str, str, str]], rows: Sequence[str], total: int, *,
              tz: tzinfo, ref_at: datetime | None, more: str = "", version: str = "") -> str:
    return with_version(report(iso_dt(at_iso, tz, ref_at, "?"), slots, rows, total, more), version)


# ── шаблоны ──────────────────────────────────────────────────────────────────

def _slots(s: Shown) -> list[tuple[str, str, str]]:
    labels, cases = items(s, "labels"), items(s, "cases")
    out = []
    for i, g in enumerate(items(s, "gateways")):
        slot, name = entity(g)
        case = str(nth(cases, i))
        out.append((case, gw_ref(name, str(nth(labels, i)), slot=0 if case == "removed" else slot), gw_ref(name)))
    return out


def _rows(s: Shown) -> list[str]:
    profiles, addresses = items(s, "lost_profiles"), items(s, "lost_addresses")
    rows = []
    for i, device in enumerate(items(s, "lost_devices")[:LOST_SHOWN]):
        ident, name = entity(nth(profiles, i, None))
        client = ref("profile", ident, esc_q(name)) if ident else esc(name)
        rows.append(lost_row(device, client, nth(addresses, i)))
    return rows


@template(ev.evt_backup_restore_done)
def _done(s: Shown) -> str:
    return done_text(text(s, "at"), _slots(s), _rows(s), len(items(s, "lost_devices")), tz=s.tz, ref_at=now(s.tz),
                     version=text(s, "version"))


@template(ev.evt_backup_restore_failed, variants=["plain"])
def _failed(s: Shown) -> str:
    return failed_text(text(s, "reason"))


@template(ev.evt_backup_restore_failed, variants=["version_switch"])
def _version_failed(s: Shown) -> str:
    return version_failed_text(text(s, "version"), text(s, "reason"), text(s, "prev"))
