"""common.py — общее частей набора: состояния хода и шлюза, итог такта, время, причины кодом.

Ход (`fleet_target`): {"id", "tag", "prev", "digest", "why", "at", "state", "steps", "undo", "failed_on", "reason",
"revert_failed", "reason_main", "server", "main_undone", "expect", "expect_at", "busy_at", "revert_at",
"commit_at", "off", "unlisted_at", "restored"}; `prev` — тег версии сервера до хода (она же — выпуск парка до хода: откат сервера идёт к ней, шлюз
без своей записи `prev` — тоже), `server` — шаг сервера в пути, `main_undone` —
сервер уже откачен; `busy_at` — первое «занято» перед шагом (живёт до команды шлюзу, принятой ступени сервера или
отката); `off` — обрывы шлюзов в ходе вперёд: {"слот": момент}; `unlisted_at` — выпуска хода не стало в списке;
`restored` — откату есть кого возвращать: хост встал на выпуск хода или начал вставать (`rollback.begin`);
`revert_at` — первая попытка отката сервера (от неё — срок повторов запуска); `commit_at` — фиксация сервера не
принята службой хоста (такт повторяет её до срока); `state` — running | rolling_back | done | rolled_back |
rollback_failed (словарь — `store`); `steps` — что сделано вперёд по порядку
([["gw", слот, тег], ["main", тег]]), `undo` — сколько из них ещё не откачено (откат идёт с конца).

Шлюз (`gwupd_<слот>`): {"id", "run", "target", "prev", "state", "step", "error", "why", "hold", "tries", "at",
"off_since", "next_at", "digest", "pending", "kept", "back", "resent", "commit_said", "committed",
"busy_said", "freed"}; `run` — номер хода (пусто — возврат вслед за сервером, вне хода); `tries`, `next_at` — повторы такого возврата
«занятому» шлюзу; `off_since` — первый такт, заставший
шлюз без сессии посреди его команды вне хода; `freed` — шлюз без сессии посреди своей команды дольше `LOST_AFTER_S`: ход
откатился, вне хода очередь за шлюзом отпущена, довоз I1 (`outside.in_flight`) — тоже; обе отметки снимает приветствие;
`hold` — шлюз держит прежнее до фиксации или отката этого хода (снятое догадкой «откат сюда не дошёл» возвращает ответ
шлюза на шаг — `order.ack`); `kept` — откат из удержания не удался: прежнее у шлюза могло остаться, а сервер его больше
не ведёт (`hold` снят) — снимет его фиксация, когда парк дойдёт до версии шлюза (`outside.leftover`); значение — номер
команды, который шлюз знает: чужой он пропустит, а у возврата, до шлюза не дошедшего, номер свой; `pending` — команда
фиксации или отката, ещё не сданная в сессию; `back` — момент открытия сессии, от которого шлюзу, вернувшемуся после
срока ответа, дана минута (`silent`); `resent` — номер слова (команды, возврата вслед за сервером или отката удержания),
повтор которого приветствием уже дал полный срок (один раз на слово; новая сдача слова на прежней записи отметку
снимает); `commit_said` — номер команды, фиксация которой сдана в сессию: приветствие повторит её один раз и отметку
снимет; `committed` — фиксация этой команды сдана: удержания у шлюза больше нет, и дошедший позже ответ на шаг его не
возвращает; `busy_said` — номер возврата, за чей «занят» повтор уже посчитан.

Причины (`reason`, `reason_main` хода, `error` шлюза) хранятся кодом с данными (`why_rec`): слова строит тот,
кто показывает.

Шлюз на связи молчит на свою команду (шаг или откат), когда от неё прошло `GW_STEP_MAX_S`, а с открытия первой
сессии, застигнутой тактом после этого срока, — `BACK_GRACE_S` (`silent`): вернувшийся после срока шлюз сдаёт готовый
ответ первыми словами сессии, и признать его молчащим в первую же секунду — потерять ответ. Минута одна на срок
команды: запас нужен на одну доставку, и шлюз, чья сессия рвётся раньше минуты, новыми сессиями её не продлевает;
новый срок команды (новый момент `at`) — новая минута.

Первые `START_GRACE_S` жизни процесса откат ждёт шлюзы без сессии (`order.awaited`): шлюз переподключается за секунды, и такт на старте иначе счёл бы недоступными всех.
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Final, get_args

from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates.model import FleetWhy, Reason
from awgbot.proto.types import Moment

FAILURES: Final = ("failed", "rolled_back", "refused")  # неудача доступного шлюза — откат набора
IN_FLIGHT: Final = ("queued", "sent", "accepted")       # шаг шлюза ещё не закончен

# шлюз без сессии столько — ход откатывается, а вне хода очередь и I1 идут дальше; больше окна сторожа шлюза
LOST_AFTER_S: Final = 15 * 60
GW_STEP_MAX_S: Final = 30 * 60         # шлюз на связи без ответа на шаг столько — шаг не удался
SPAWN_GRACE_S: Final = 90              # установщик успевает взять замок
STEP_MAX_S: Final = 20 * 60            # ступень сервера (с ядром) или его откат дольше — не удались
BACK_GRACE_S: Final = 60               # вернувшемуся после срока ответа шлюзу — на сдачу готового ответа
START_GRACE_S: Final = 60              # первые секунды процесса: откат ждёт переподключения шлюзов

NO_ANSWER: Final = Reason(why="gw_no_answer")
LOST: Final = Reason(why="gw_lost")
REVERT_NO_ANSWER: Final = Reason(why="gw_revert_no_answer")

Rec = dict[str, Any]
Send = tuple[int, str, Rec]            # слот, вид слова, тело


def new_id() -> str:
    return secrets.token_hex(4)


@dataclass(frozen=True)
class Emit:
    kind: str
    variant: str
    fields: dict[str, object]


@dataclass
class Out:
    """Что сделать после такта: `send` — слова шлюзам; `server` — действие сервера над собой («apply» со
    ступенью `step`, «commit», «revert»); `emits` — события; `live` — ход изменился (слово хода дополняется);
    `final` — ход закончился."""
    send: list[Send] = field(default_factory=list)
    server: str = ""
    step: Any = None                   # выпуск ступени сервера (`Release` пакета выпусков)
    emits: list[Emit] = field(default_factory=list)
    live: bool = False
    final: bool = False

    def merge(self, other: "Out") -> "Out":
        self.send += other.send
        self.emits += other.emits
        self.server = self.server or other.server
        self.step = self.step or other.step
        self.live = self.live or other.live
        self.final = self.final or other.final
        return self


def now_iso(c: Ctx) -> Moment:
    return c.clock.moment()


def since(c: Ctx, iso: str) -> float:
    """Секунды от момента до «сейчас»; не разобран — 0."""
    try:
        return (c.clock.now() - c.clock.parse(iso)).total_seconds()
    except (TypeError, ValueError):
        return 0.0


def after(c: Ctx, seconds: float) -> Moment:
    return c.clock.moment(c.clock.now() + timedelta(seconds=seconds))


def due(c: Ctx, iso: str) -> bool:
    if not iso:
        return True
    try:
        return c.clock.parse(iso) <= c.clock.now()
    except (TypeError, ValueError):
        return True


def _at(c: Ctx, value: Any) -> datetime | None:
    """Момент хранения датой; пусто или не разобран — `None`."""
    try:
        return c.clock.parse(str(value)) if value else None
    except (TypeError, ValueError):
        return None


def fresh_back(c: Ctx, st: Rec) -> datetime | None:
    """Действующая отметка `back` команды `st`: только позже её момента. Отметка не позже — о прежнем сроке (настоящая
    ставится после срока ответа), минуты не даёт и такт не будит; правило одно для суждения и для будильника."""
    at, back = _at(c, st.get("at")), _at(c, st.get("back"))
    return back if at is not None and back is not None and back > at else None


def silent(c: Ctx, st: Rec, g: Rec) -> bool:
    """Шлюз на связи (`g` — его строка) молчит на команду `st`: срок ответа от её момента вышел и минута от отметки
    `back` — тоже. Отметка ставится один раз на срок команды — моментом сессии, застигнутой после срока, если та
    открыта меньше минуты; отметка не позже момента команды — о прежнем сроке и не считается (настоящая всегда позже
    него), поэтому новый срок чистки не требует. Момент сессии не назван или не разобран — судит один срок."""
    at, now = _at(c, st.get("at")), c.clock.now()
    if at is None or (now - at).total_seconds() < GW_STEP_MAX_S:
        return False
    back = fresh_back(c, st)
    if back is None:
        back = _at(c, g.get("since"))
        if back is None:
            return True
        if (now - back).total_seconds() < BACK_GRACE_S:
            st["back"] = str(g["since"])                  # в записи, а не в памяти: перезапуск минуту не раздаёт
            c.store.gw_put(int(g["slot"]), st)
    return (now - back).total_seconds() >= BACK_GRACE_S


def started(c: Ctx) -> datetime:
    return c.mem.started if c.mem.started.tzinfo is not None else c.mem.started.replace(tzinfo=timezone.utc)


def v_(ver: str) -> str:
    return ver if not ver or ver.startswith("v") else f"v{ver}"


def unhold(st: Rec, *, back: bool) -> None:
    """Откат кончился, сервер удержание больше не ведёт: шлюз вернулся (`back`) — прежнего у него нет, не вернулся —
    оно могло остаться (`kept`). Запись не сохраняется."""
    left = "" if back else st.get("kept") or (st.get("id") if st.get("hold") else "")
    st["hold"] = False
    st.pop("kept", None)
    if left:
        st["kept"] = left


def upd_body(st: Rec) -> Rec:
    """Тело слова `upd` — шага хода: другого обновления шлюза нет."""
    return {"id": st["id"], "target": st["target"], "digest": str(st.get("digest") or "").removeprefix("sha256:"),
            "why": "fleet", "hold": bool(st.get("hold")), "tries": 0}


# ── причины — кодом с данными ────────────────────────────────────────────────

_WHYS: Final = frozenset(get_args(FleetWhy))
DETAIL_MAX: Final = 300


def why_rec(reason: Reason, data: Rec | None = None) -> Rec:
    rec: Rec = {"why": reason.why}
    if reason.code:
        rec["code"] = reason.code[:32]
    if reason.detail:
        rec["detail"] = reason.detail[:DETAIL_MAX]
    if reason.key:
        rec["key"] = reason.key[:32]
    if reason.n > 0:
        rec["n"] = reason.n
    if reason.minutes is not None:
        rec["minutes"] = int(reason.minutes)
    if data:
        rec["data"] = data
    return rec


def rec_reason(value: Any) -> Reason | None:
    """Причина из хранимого словаря; не словарь или код не из договора — `None`."""
    if not isinstance(value, dict) or value.get("why") not in _WHYS:
        return None
    minutes = value.get("minutes")
    ok = isinstance(minutes, int) and not isinstance(minutes, bool) and 2 <= minutes <= 60
    key, n = value.get("key"), value.get("n")
    return Reason(why=value["why"], code=str(value.get("code") or "")[:32],
                  detail=str(value.get("detail") or "")[:DETAIL_MAX], minutes=minutes if ok else None,
                  key=key[:32] if isinstance(key, str) else "",
                  n=n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else 0)


__all__ = ["BACK_GRACE_S", "Emit", "FAILURES", "GW_STEP_MAX_S", "IN_FLIGHT", "LOST", "LOST_AFTER_S", "NO_ANSWER",
           "Out", "REVERT_NO_ANSWER", "Rec", "SPAWN_GRACE_S", "START_GRACE_S", "STEP_MAX_S", "Send", "after", "due", "new_id", "now_iso",
           "rec_reason", "silent", "since", "started", "unhold", "upd_body", "v_", "why_rec"]
