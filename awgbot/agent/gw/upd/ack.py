"""ack.py — итог шага команды: запись, ответ серверу `upd_ack` (очередью канала — обязан дойти, сессии нет — уйдёт
первыми словами следующей), событие человеку.

Человеку — неудача обновления (`failed`, `rolled_back`, `refused` проверки цели; отказ «занят» — нет: команду сервер
повторит) и откат набора (`reverted`); вариант неудачи — почему пришла команда: ход набора — подробности в чате бота
сервера; догон — сервер повторит сам, пока повторы не кончились (`RETRY_STEPS`).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from awgbot.agent.gw.upd import events as ev
from awgbot.agent.gw.upd.ctx import Ctx, log
from awgbot.agent.gw.upd.model import AckState, Cause, State, Upd
from awgbot.agent.gw.upd.store import Rec
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.reasons import Reason, UpdWhy, pack_reason
from awgbot.proto.events_types import fits
from awgbot.proto.release import VERSION
from awgbot.proto.types import sys_text

ACK_STATES: Final[tuple[AckState, ...]] = ("accepted", "done", "refused", "failed", "rolled_back", "reverted",
                                           "revert_failed")
STATES: Final[tuple[State, ...]] = ("idle", "checking", "accepted", "applying", "reverting", "done", "failed",
                                    "rolled_back", "refused", "reverted", "revert_failed")
ACTIVE: Final = ("checking", "accepted", "applying", "reverting")
TOLD: Final = ("failed", "rolled_back", "refused")          # неудачи, о которых говорим человеку
RETRY_STEPS: Final = 3                  # повторов догона у сервера (30 мин, 2 ч, 6 ч): дальше — «последний»


@dataclass(frozen=True)
class Why:
    """Причина неудачи кодом провода и её данные (`k` — о чём, `n` — число, `detail` — текст системы)."""
    code: UpdWhy
    k: str = ""
    n: int = 0
    detail: str = ""


def plain(tag: object) -> str:
    """Версия полем события и ответа — без буквы «v»."""
    return str(tag or "").strip().removeprefix("v")


def tag(ver: object) -> str:
    v = str(ver or "").strip()
    return v if not v or v.startswith("v") else f"v{v}"


def installed(ctx: Ctx) -> str:
    """Установленная версия (без «v»); не прочитать — своя версия поставки."""
    try:
        return plain(ctx.updates.installed().version) or VERSION
    except Exception as e:                                # noqa: BLE001 — чтение без хоста: своя поставка
        log.info("набор: установленная версия не прочитана: %s", e)
        return VERSION


def body(ctx: Ctx, cmd: Rec, state: AckState, rid: str = "") -> dict[str, Json]:
    out: dict[str, Json] = {"id": rid or str(cmd.get("id") or ""), "state": state,
                            "step": tag(cmd.get("step")) if cmd.get("step") else "", "version": installed(ctx)}
    code = str(cmd.get("reason") or "")
    if code and state in ("refused", "failed", "rolled_back", "revert_failed"):
        k, n = cmd.get("k"), cmd.get("n")
        out["why"] = pack_reason("upd", Reason(code, k=str(k or ""), n=n if isinstance(n, int) else 0,
                                               d=str(cmd.get("detail") or "")))
    return out


def send(ctx: Ctx, kind_body: dict[str, Json]) -> None:
    try:
        ctx.channel.queue("upd_ack", kind_body)
    except Exception as e:                                # noqa: BLE001 — ответ не встал в очередь: сервер повторит
        log.warning("набор: ответ серверу не поставлен в очередь: %s", e)


def current(ctx: Ctx, cmd: Rec) -> None:
    """Ответ на повтор той же команды — по текущему состоянию (проверки и установка идут — `accepted`)."""
    state = str(cmd.get("state") or "")
    state = "accepted" if state in ("checking", "applying") else state
    got = next((s for s in ACK_STATES if s == state), None)
    if got is not None:
        send(ctx, body(ctx, cmd, got))


def cause_of(cmd: Rec) -> Cause:
    if str(cmd.get("why") or "") != "catchup":
        return "fleet"
    tries = cmd.get("tries")
    return "retry" if isinstance(tries, int) and tries < RETRY_STEPS else "final"


def record(ctx: Ctx, cmd: Rec, state: AckState, why: Why | None = None, *, say: bool = True, **extra: object) -> Rec:
    """Записать итог шага и — неудачу или откат (`say`) — сказать человеку одной транзакцией; затем поставить ответ
    серверу. Ответ — после коммита: поток отправки канала читает очередь своим соединением и незакоммиченную
    строку не увидел бы до следующей сессии. Сбой между ними ответа не теряет: сервер повторит команду тем же
    номером, ответ на повтор — по записи."""
    out: Rec = {**cmd, **extra, "state": state, "at": str(ctx.clock.moment())}
    if why is not None:
        out.update(reason=why.code, k=why.k, n=why.n, detail=sys_text(why.detail) if why.detail else "")
    elif state not in ("refused", "failed", "rolled_back", "revert_failed"):
        out.update(reason="", k="", n=0, detail="")
    with ctx.store.tx():
        ctx.store.put(out)
        if say and state in TOLD:
            _say_failed(ctx, out)
        elif say and state == "reverted":
            ctx.events.emit(ev.REVERTED, "", {"version": plain(out.get("target")),
                                              "prev": plain(out.get("revert_to") or out.get("prev"))})
    send(ctx, body(ctx, out, state))
    return out


def _say_failed(ctx: Ctx, cmd: Rec) -> None:
    if cmd.get("reason") == "busy":
        return                                            # занят — сервер повторит команду, человеку сказать нечего
    fields: dict[str, object] = {"version": plain(cmd.get("target")), "state": str(cmd.get("state") or "failed"),
                                 "tries": int(str(cmd.get("tries") or 0))}
    prev = plain(cmd.get("prev"))
    if fits("version", prev):
        fields["prev"] = prev
    if cmd.get("reason"):
        fields["reason"] = str(cmd["reason"])
    need = plain(cmd.get("k"))
    if cmd.get("reason") in ("older", "barrier", "no_step") and fits("version", need):
        fields["need"] = need
    if cmd.get("detail"):
        fields["os"] = str(cmd["detail"])
    ctx.events.emit(ev.FAILED, cause_of(cmd), fields)


def view(cmd: Rec) -> Upd:
    """Команда для чтения: нет — `idle`."""
    state = next((s for s in STATES if s == cmd.get("state")), None)
    if not cmd or state is None:
        return Upd(state="idle", target="", prev="")
    code = str(cmd.get("reason") or "") if state in ("failed", "rolled_back", "refused", "revert_failed") else ""
    why: UpdWhy | None = next((c for c in _UPD if c == code), None)
    need = plain(cmd.get("k")) if code in ("older", "barrier", "no_step", "line") else ""
    tries = cmd.get("tries")
    return Upd(state=state, target=plain(cmd.get("target"))[:24], prev=plain(cmd.get("prev"))[:24],
               why=why if why is not None else "", need=need[:24], cause=cause_of(cmd),
               tries=tries if isinstance(tries, int) and tries >= 0 else 0, detail=str(cmd.get("detail") or "")[:300])


_UPD: Final[tuple[UpdWhy, ...]] = ("busy", "signature", "fetch", "requires", "install", "host", "version", "older",
                                   "line", "not_release", "no_release", "meta", "barrier", "digest", "generation",
                                   "no_step", "not_applied", "revert", "silent", "unknown")

__all__ = ["ACK_STATES", "ACTIVE", "RETRY_STEPS", "STATES", "TOLD", "Why", "body", "cause_of", "current",
           "installed", "plain", "record", "send", "tag", "view"]
