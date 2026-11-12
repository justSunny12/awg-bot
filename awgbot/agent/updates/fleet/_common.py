"""_common.py — общее частей набора: состояния хода и шлюза, итог такта, время.

Ход: {"id", "tag", "prev", "main_prev", "digest", "why", "at", "state",
"steps", "undo", "failed_on", "reason", "revert_failed", "msg", "server",
"main_undone"}; main_prev — версия сервера до хода, server — шаг сервера в
пути, main_undone — сервер уже откачен; state — running | rolling_back | done |
rolled_back | rollback_failed. steps — что сделано вперёд по порядку
([["main", тег], ["gw", слот, тег]]), undo — сколько из них ещё не откачено
(откат идёт с конца). msg — живое сообщение [чат, id].

Шлюз: {"id", "run", "target", "prev", "state", "step", "error", "why",
"hold", "tries", "at", "off_since", "next_at", "digest", "lost_from",
"pending"}; state — queued | sent | accepted | done | failed | rolled_back |
refused | lost | reverting | reverted | revert_failed. run — id хода (пусто —
догон или следование вне хода); hold — шлюз держит прежнее до фиксации или
отката этого хода.

Выпуск набора поверх версии сервера (выпуск только для шлюзов) — отдельный
ключ `fleet_release`: его пишет только фиксация хода.

Причины (`reason`, `reason_main` хода, `error` шлюза) хранятся кодом с данными —
словарём `{"why": код, …}` (`why_rec`); у отказа ступени сервера рядом лежат данные
отказа применения (`data`). Слова строит тот, кто показывает. Строка в этих полях —
значение прежнего вида (его писал выпуск, который обновлял себя этим же ходом):
показывается как есть и читается договором прежним переводом слов в код.
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Final, get_args

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.updates.model import FleetFact, FleetWhy, Reason

if TYPE_CHECKING:
    from awgbot.agent.updates.fleet.ops import Fleet

RUN_KEY = "fleet_target"
RELEASE_KEY = "fleet_release"

RUNNING, ROLLING_BACK, DONE, ROLLED_BACK, ROLLBACK_FAILED = (
    "running", "rolling_back", "done", "rolled_back", "rollback_failed")
ACTIVE_RUN = (RUNNING, ROLLING_BACK)            # ход идёт: команды шлёт только он
FAILURES = ("failed", "rolled_back", "refused")  # неудача доступного шлюза — откат набора
IN_FLIGHT = ("queued", "sent", "accepted")      # шаг шлюза ещё не закончен

LOST_AFTER_S = 15 * 60          # шаг шлюза без сессии столько — шлюз недоступен, ход идёт дальше
GW_STEP_MAX_S = 30 * 60         # шлюз на связи без ответа на шаг столько — шаг не удался

Rec = dict[str, Any]


def new_id() -> str:
    return secrets.token_hex(4)


@dataclass
class Out:
    """Что сделать после такта: send — [(слот, вид, тело)], server — действие
    сервера над собой, step — ступень для «apply» (выпуск), facts — что сказать
    администратору, live — живое сообщение изменилось, final — ход закончился.

    Тот же объект ходит через шаги прежнего слоя (откат, шаг сервера) и
    возвращается вызывающему прежнего слоя: notes — его уведомления, их строит
    переходник из facts (и шаг прежнего слоя, который сам строит своё)."""
    send: list[Any] = field(default_factory=list)
    server: str = ""
    step: Any = None
    notes: list[Any] = field(default_factory=list)
    live: bool = False
    final: bool = False
    facts: list[FleetFact] = field(default_factory=list)

    def merge(self, other: "Out") -> "Out":
        self.send += other.send
        self.notes += other.notes
        self.facts += other.facts
        self.server = self.server or other.server
        self.step = self.step or other.step
        self.live = self.live or other.live
        self.final = self.final or other.final
        return self


def now_iso(f: Fleet) -> str:
    return f.clock.moment()


def since(f: Fleet, iso: str) -> float:
    """Секунды от момента до «сейчас» по абсолютному времени; не разобран — 0."""
    try:
        return f.clock.now().timestamp() - f.clock.parse(iso).timestamp()
    except ValueError:
        return 0.0


def after(f: Fleet, seconds: float) -> str:
    """Момент через `seconds` настоящих секунд от «сейчас» строкой хранения."""
    return f.clock.moment(shift(f.clock.now(), seconds))


def shift(at: datetime, seconds: float) -> datetime:
    return datetime.fromtimestamp(at.timestamp() + seconds, timezone.utc)


def v_(ver: str) -> str:
    return ver if ver.startswith("v") else f"v{ver}"


def upd_body(st: Rec) -> Rec:
    return {"id": st["id"], "target": st["target"], "digest": st.get("digest") or "",
            "why": st.get("why") or "fleet", "hold": bool(st.get("hold")),
            "tries": int(st.get("tries") or 0)}           # прошлых неудач: агент скажет, когда повтор


# ── причины и ожидания — кодом с данными ─────────────────────────────────────

_WHYS: Final = frozenset(get_args(FleetWhy))
_DETAIL_MAX: Final = 300                       # предел поля договора (`Detail`)


def why_rec(reason: Reason, data: Rec | None = None) -> Rec:
    """Причина для хранения: код и его данные (пустые поля не пишутся); `data` —
    данные отказа применения у `server_apply_failed`."""
    rec: Rec = {"why": reason.why}
    if reason.detail:
        rec["detail"] = reason.detail[:_DETAIL_MAX]
    if reason.minutes is not None:
        rec["minutes"] = int(reason.minutes)
    if reason.peer:
        rec["peer"] = reason.peer
    if data:
        rec["data"] = data
    return rec


def rec_reason(value: Any) -> Reason | None:
    """Причина из хранимого словаря; не словарь или код не из договора — `None`."""
    if not isinstance(value, dict) or value.get("why") not in _WHYS:
        return None
    minutes = value.get("minutes")
    ok = isinstance(minutes, int) and not isinstance(minutes, bool) and 2 <= minutes <= 60
    return Reason(why=value["why"], detail=str(value.get("detail") or "")[:_DETAIL_MAX],
                  minutes=minutes if ok else None, peer=str(value.get("peer") or ""))


def gw_detail(st: Rec) -> str:
    """Слова шлюза о неудаче, записанные в его состоянии (код `gateway`); строка
    прежнего вида — она сама; нет — пусто."""
    err = st.get("error")
    if isinstance(err, dict):
        return str(err.get("detail") or "") if err.get("why") == "gateway" else ""
    return str(err or "")


def wait_rec(why: str, slot: int | None = None, name: str = "", target: str = "") -> Rec:
    """Почему ход стоит — для памяти процесса: код и данные (у `outside` — слот,
    имя шлюза и цель его команды, как их назвал такт)."""
    if why != "outside":
        return {"why": why}
    return {"why": why, "slot": slot, "name": name, "target": target}


class ReserveRefused(ServiceError):
    """Отказ действия над хостом со стороны пары серверов: код договора с данными
    (`data`: `why`, `peer`, у ожидания — `wait`) и прежний отказ (`error`) — его
    текст и признак разметки остаются текстом этого исключения: прежние
    вызывающие видят тот же отказ."""

    def __init__(self, data: Rec, error: BaseException) -> None:
        super().__init__(str(error))
        self.data: Final = data
        self.error: Final = error
        self.html = bool(getattr(error, "html", False))
