"""
tail_notes.py — часть пакета journal (см. __init__): уведомление по переносу
хвоста старой эпохи — одно на перенос (tail, c9; у гостя — его свой хвост при
возврате ему права записи, guestj).

Спорное перенос разрешает сам (rsvjrn.rebase: позднее решение главнее), здесь —
только сказать администратору, что вышло. Спорного нет — Т-Ж5 числом. Есть
спорное (и когда все правки хвоста выиграли: значения держателя заменены) — сводное: факт двумя числами (перенесено; заменено более поздними
решениями — `replaced`, то же число, что во всплывашке возврата записи гостю;
нули не выводятся), первые TAIL_LINES_MAX строк по записям отчёта — профиль и устройство
ссылками или экранированным текстом, чьё значение осталось и чьё заменено (`won`
записи), кто занял уникальное; весь список — снимком в базе этого бота (у основы
он переживает `--wipe` резерва), хвост — ссылкой на него. Тексты —
notices/reserve_tail. Т-Ж5 числом — событием (`tail_moved`, у переноса своего хвоста — с
отметкой переноса `mid`: её снимает доставка); сводное — уведомлением: его хвост — ссылка
на снимок списка в базе этого бота. Вариант: `crash` — мой хвост после аварии, `c9` — правки
бота на резерве, `self` — свой хвост перенесён здесь, `rearm` — свой хвост
гостевого экземпляра, которому вернули право записи, `open` — свой хвост
гостевого экземпляра, отложенный открытием по журналу. Имена сторон у гостя — из
его состояния (сервер резерва и основа), у основы — имя второго сервера.
"""
from __future__ import annotations

import dataclasses

from awgbot.common import config

from awgbot.agent.kernel.transit import Notification
from awgbot.agent.reserve.journal.handover import unmoved_count
from awgbot.proto import events as ev
from typing import Any

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
more_line: Any = None                               # awgbot.util.textfmt.tail.more_line — в момент вызова
profile_link: Any = None                            # awgbot.util.textfmt.base.profile_link — в момент вызова
rt: Any = None                                      # awgbot.domain.notices.reserve_tail — в момент вызова
snap_param_sync: Any = None                         # awgbot.infra.db.listsnap.snap_param — в момент вызова
ReserveTailNotesMixin: Any = None                   # прежний класс-примесь: собирает прежний путь


# виды спорного, где правка хвоста проиграла более позднему решению держателя (rsvjrn.rebase);
# строки уже нет, значение занято, отказ базы — не «более позднее решение»: своей строкой, без счёта
_LATER_KINDS = ("column", "delete")


def replaced(disputed: list[dict], total: int = 0) -> int:
    """Сколько правок хвоста заменено более поздними решениями держателя — одно число заголовка
    сводки и всплывашки возврата записи гостю: спорное по колонке и удалению, где осталось значение
    держателя (`won` не `tail`; записи без `won` — держателя). Выигравшая хвостом — в «перенесено».
    `total` больше списка (список отчёта обрезан при передаче) — остаток, которого нет строками,
    считается как прежде, заменённым. Запись без вида строка сводки показывает спором по колонке —
    так она и считается."""
    n = sum(1 for d in disputed
            if str(d.get("kind") or "column") in _LATER_KINDS and str(d.get("won") or "holder") != "tail")
    return n + max(0, int(total) - len(disputed))


def _tail_names(self) -> tuple[str, str]:
    """(второй сервер, основа) для слов уведомления: у гостя — сервер резерва, на котором он
    работает, и сервер основы из его состояния; у основы — имя второго сервера и пусто."""
    if getattr(self, "guest", False):
        gs = self.guest_state()
        return str(gs.get("name") or self.reserve_peer_name()), str(gs.get("own_name") or "")
    return self.reserve_peer_name(), ""


def nothing_moved(moved: int, disputed: list[dict], total: int) -> bool:
    """Сказать о переносе нечего: ничего не перенесено и спорного нет."""
    return not moved and not disputed and not total


def _tail_notes(self, variant: str, moved: int, disputed: list[dict], total: int,
                lost: int | None = None, *, mid: str = "", unmoved: object = None) -> list[Notification]:
    """`lost` — сколько заменено, если оно уже посчитано по полному списку (отметка своего
    переноса хранит список обрезанным); не названо — считается по списку и `total`. Спорного
    нет — Т-Ж5 событием, ответ пуст; `mid` — отметка своего переноса, которую снимет его
    доставка. `unmoved` — непереданный хвост гостя из открытия у сводки С9 (`_c9_unmoved_notes`):
    у события — полем, у сводного — его строкой, а без сводки — отдельным уведомлением."""
    name, _own = self._tail_names()
    if not disputed and not total:
        if not moved:
            return [] if unmoved is None else self._c9_unmoved_notes([], unmoved)
        fields: dict[str, object] = {"peer": name, "moved": int(moved)}
        if mid:
            fields["mid"] = mid
        n = unmoved_count(unmoved)
        if n:
            fields["unmoved"] = n                         # строка о неприменённых правках — под сводкой С9
        self.agent.events.emit(ev.evt_reserveJournal_tail_moved, variant, fields)
        return []
    total = max(total, len(disputed))
    rows = [self._tail_line(d, variant) for d in disputed]
    lines = rows[:rt.TAIL_LINES_MAX]
    more = ""
    if total > rt.TAIL_LINES_MAX:
        # весь список — снимком в базе этого бота (у основы переживает --wipe резерва), хвост — ссылкой на
        # него; чего источник не прислал строками (missing), в журнале этого бота нет — после аварии
        # остаток лежит в журнале бота на резерве
        bot = str(getattr(self, "bot_username", "") or "")
        note = rt.tail_snap_rest(name) if variant == "crash" and total > len(rows) else ""
        param = snap_param_sync(self.db, bot, int(config.ADMIN_ID), "admin", rt.tail_snap_title(variant, name),
                                rows, new=True, n=total, missing=total - len(rows), tail_note=note)
        if param:
            more = more_line(total - len(lines), bot, param)
    text = rt.tail_replaced(variant, name, moved, lines, total, more,
                            replaced=replaced(disputed, total) if lost is None else int(lost))
    notes = [Notification(tg_id=int(config.ADMIN_ID), text=text, silent=True, kind=ev.evt_reserveJournal_tail_replaced,
                          variant=variant)]
    return notes if unmoved is None else self._c9_unmoved_notes(notes, unmoved)

def _c9_unmoved_notes(self, notes: list[Notification], unmoved: object) -> list[Notification]:
    """Отметка С9 закрыта, а гость, остановленный `back` основы, не перенёс хвост из открытия
    (`unmoved` отметки, handover `_released_unmoved_home`): строка о неприменённых правках — та же,
    что в итоге возврата (`jrn_lost`). Сводка С9 есть — её строкой, как строки итога возврата; нет
    (перенесено ноль) — отдельным уведомлением сводки С9."""
    n = unmoved_count(unmoved)
    if not n:
        return notes
    line = rt.jrn_lost(self.reserve_peer_name(), 1, n)
    if notes:
        return [dataclasses.replace(notes[0], text=f"{notes[0].text}\n\n{line}"), *notes[1:]]
    # сводки нет — строке не к чему прилечь: своим уведомлением с событием сводки С9
    return [Notification(tg_id=int(config.ADMIN_ID), text=line, silent=True, kind=ev.evt_reserveJournal_tail_replaced,
                         variant="c9")]

def _tail_line(self, d: dict, variant: str) -> str:
    import html
    bot = str(getattr(self, "bot_username", "") or "")
    client = None
    try:
        if d.get("client_id") is not None:
            client = self.db.get_client(int(d["client_id"]))
    except Exception:                                     # noqa: BLE001 — строка и без владельца
        client = None
    device = ""
    if client is not None:
        profile = profile_link(client, bot)
    else:                                                 # владелец не определён: у строки профиля — её имя
        profile = "" if d.get("table") == "devices" else html.escape(str(d.get("name") or "?"), quote=False)
    if d.get("table") == "devices":
        tail_name = (d.get("tail") or {}).get("name") if isinstance(d.get("tail"), dict) else ""
        device = html.escape(str(d.get("name") or tail_name or "?"), quote=False)
    taken = ""
    tb = d.get("taken_by") or {}
    if tb:
        owner = None
        try:
            owner = self.db.get_client(int(tb.get("client_id") or 0))
        except Exception:                                 # noqa: BLE001
            owner = None
        taken = f"«{html.escape(str(tb.get('name') or '?'), quote=False)}»" + \
            (f" профиля {profile_link(owner, bot)}" if owner is not None else "")
    name, own = self._tail_names()
    return rt.tail_line(d, profile, device, taken, name, variant, own)

def reserve_tail_notes(self) -> list[Notification]:
    """После возврата: уведомление по хвосту этой базы, перенесённому ботом на резерве
    (вариант «crash»: хвост после аварии)."""
    rep = self.rsv_get("rsv_out").get("tail_report") or {}
    if not rep:
        return []
    self.rsv_update("rsv_out", tail_report=None)
    return self._tail_notes("crash", int(rep.get("moved") or 0), list(rep.get("disputed") or []),
                            int(rep.get("total") or 0))
