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
notices/reserve_tail. Т-Ж5 числом и сводное — событиями (`tail_moved`, `tail_replaced`;
у переноса своего хвоста — с отметкой переноса `mid`: её снимает доставка). Строки
сводного — размеченные (профиль — меткой ссылки); весь список место пишет снимком в
хранилище бота само, событие несёт его ключ и число записей за строками — ссылку
ставит интерфейс. Вариант: `crash` — мой хвост после аварии, `c9` — правки
бота на резерве, `self` — свой хвост перенесён здесь, `rearm` — свой хвост
гостевого экземпляра, которому вернули право записи, `open` — свой хвост
гостевого экземпляра, отложенный открытием по журналу. Имена сторон у гостя — из
его состояния (сервер резерва и основа), у основы — имя второго сервера.
"""
from __future__ import annotations

import html

from awgbot.common import config, listlink

from awgbot.agent.reserve.journal.handover import unmoved_count
from awgbot.proto import events as ev
from awgbot.render.events import ref
from awgbot.render.words import linked
from typing import Any

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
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
                lost: int | None = None, *, mid: str = "", unmoved: object = None) -> list:
    """`lost` — сколько заменено, если оно уже посчитано по полному списку (отметка своего
    переноса хранит список обрезанным); не названо — считается по списку и `total`. Спорного
    нет — Т-Ж5 событием, есть — сводное событием; ответ пуст. `mid` — отметка своего переноса,
    которую снимет доставка. `unmoved` — непереданный хвост гостя из открытия у сводки С9:
    полем события, а без сводки — отдельным событием сводки С9 (`_c9_unmoved_notes`)."""
    name, _own = self._tail_names()
    n = unmoved_count(unmoved)
    if not disputed and not total:
        if not moved:
            return [] if unmoved is None else self._c9_unmoved_notes(unmoved)
        fields: dict[str, object] = {"peer": name, "moved": int(moved)}
        if mid:
            fields["mid"] = mid
        if n:
            fields["unmoved"] = n                         # строка о неприменённых правках — под сводкой С9
        self.agent.events.emit(ev.evt_reserveJournal_tail_moved, variant, fields)
        return []
    total = max(total, len(disputed))
    rows = [self._tail_line(d, variant) for d in disputed]
    lines = rows[:rt.TAIL_LINES_MAX]
    fields = {"peer": name, "moved": int(moved), "total": total, "rows": lines,
              "replaced": replaced(disputed, total) if lost is None else int(lost)}
    if total > rt.TAIL_LINES_MAX:
        key = _tail_snap(self, variant, name, rows, total, mid)
        if key:
            fields.update(snap=key, more=total - len(lines))
    if mid:
        fields["mid"] = mid
    if n:
        fields["unmoved"] = n                             # строка о неприменённых правках — под сводкой С9
    self.agent.events.emit(ev.evt_reserveJournal_tail_replaced, variant, fields)
    return []

def _tail_snap(self, variant: str, name: str, rows: list[str], total: int, mid: str) -> str:
    """Весь список — снимком в хранилище бота (у основы переживает --wipe резерва): ключ снимка или
    пусто (имени бота нет — ссылки не будет, и снимок не пишется; запись не удалась). Строки снимка —
    со ссылками по имени бота: экран снимка показывает их как есть. Чего источник не прислал
    строками (missing), в журнале этого бота нет — после аварии остаток лежит в журнале бота на
    резерве. Сводка своего переноса (`mid`), выпущенная снова (прежнюю адресату не доставить), —
    тем же снимком: он пишется один раз на процесс, до снятия отметки."""
    kept = self.__dict__.setdefault("_gj_snaps", {}) if mid else {}
    if kept.get(mid):
        return str(kept[mid])
    bot = str(getattr(self, "bot_username", "") or "")
    note = rt.tail_snap_rest(name) if variant == "crash" and total > len(rows) else ""
    param = snap_param_sync(self.db, bot, int(config.ADMIN_ID), "admin", rt.tail_snap_title(variant, name),
                            [linked(r, bot) for r in rows], new=True, n=total, missing=total - len(rows),
                            tail_note=note)
    link = listlink.parse(param) if param else None
    key = link.key if link is not None else ""
    if key and mid:
        kept[mid] = key
    return key

def _c9_unmoved_notes(self, unmoved: object) -> list:
    """Отметка С9 закрыта, а гость, остановленный `back` основы, не перенёс хвост из открытия
    (`unmoved` отметки, handover `_released_unmoved_home`), и сводки С9 нет (перенесено ноль):
    строка о неприменённых правках (та же, что в итоге возврата, `jrn_lost`) — отдельным событием
    сводки С9 без строк спорного. Есть сводка — строка идёт её полем (`_tail_notes`)."""
    n = unmoved_count(unmoved)
    if n:
        self.agent.events.emit(ev.evt_reserveJournal_tail_replaced, "c9",
                               {"peer": self.reserve_peer_name(), "moved": 0, "replaced": 0, "total": 0, "rows": [],
                                "unmoved": n})
    return []

def _profile_mark(client) -> str:
    """Имя профиля — меткой ссылки на его карточку (адрес ставит интерфейс, снимку — по имени бота);
    у профиля самого администратора карточки нет — простым текстом."""
    if client is None:
        return "?"
    if getattr(client, "tg_id", 0) == config.ADMIN_ID:
        return html.escape(str(client.name))
    return ref("profile", int(client.id), html.escape(str(client.name)))

def _tail_line(self, d: dict, variant: str) -> str:
    """Строка сводного по записи спорного — размеченная: профили — метками ссылок."""
    client = None
    try:
        if d.get("client_id") is not None:
            client = self.db.get_client(int(d["client_id"]))
    except Exception:                                     # noqa: BLE001 — строка и без владельца
        client = None
    device = ""
    if client is not None:
        profile = _profile_mark(client)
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
            (f" профиля {_profile_mark(owner)}" if owner is not None else "")
    name, own = self._tail_names()
    return rt.tail_line(d, profile, device, taken, name, variant, own)

def reserve_tail_notes(self) -> list:
    """После возврата: уведомление по хвосту этой базы, перенесённому ботом на резерве
    (вариант «crash»: хвост после аварии)."""
    rep = self.rsv_get("rsv_out").get("tail_report") or {}
    if not rep:
        return []
    self.rsv_update("rsv_out", tail_report=None)
    return self._tail_notes("crash", int(rep.get("moved") or 0), list(rep.get("disputed") or []),
                            int(rep.get("total") or 0))
