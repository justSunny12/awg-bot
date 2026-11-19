"""_rec.py — запись смены ключей линка слота (`gwlink_rekey_N`), очередь отзыва (`gwlink_rekey_cancel_N`), сроки и
события перехода.

Запись: `staged` — новые ключи обеих сторон лежат рядом с живыми (`link.slot_rekey(stage)`), шлюзу уходит
`link_next`; `asked` — шлюз спросил человека; `switched` — ушёл `link_go` (`committed` — сторона сервера на новых
ключах); `hello` слота новым ключом — переход зафиксирован, запись стёрта; `declined` — шлюз отказал (строка карточки
сутки). Поля: `id` (12 hex), `state`, `fp`, `at`, `auto` (`i1` | `join` | пусто), `i1`, `go_at`, `committed`;
у отказа — `why` (код шлюза). Отзыв — `id` смены, которую сервер вернул (срок, отказ переключения, старт, сутки
без решения): шлюз, у которого `link_go` потерялся, иначе сутки держал бы «согласие дано»; уходит ближайшей сессии.

Смена с `auto` администратор не начинал: итог — без звука, отказы — молча (о них скажет строка I1 карточки).
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import KeyPrint, Rekey, RekeyAuto, RekeyStage, SlotId, SlotRoute
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto import events as ev
from awgbot.proto import events_load
from awgbot.proto.types import IfName, Moment

ASK_HOURS: Final = 24          # без решения человека дольше — смена снимается (`link_cancel`), как в 4.2.0
SWITCH_S: Final = 180          # после `link_go` — столько ждём `hello` новым ключом, иначе прежние ключи (4.2.0)
DECLINED_HOURS: Final = 24     # отказ шлюза держится строкой карточки столько (4.2.0)
# после `link_go` — столько ждём до переключения стороны сервера: слово успевает уйти по линку на прежних ключах,
# прежде чем линк переподнимется на новых (как в 4.2.0); это время передачи, а не срок решения; ждёт планировщик
# (такт `slots.rekey_commit`, `Timer.after` — целые секунды)
COMMIT_DELAY_S: Final = 2
LOCK_WAIT_S: Final = 5         # фиксация по `hello` ждёт замок переходов не дольше — иначе шлюз придёт снова (4.2.0)

_STAGE: Final[Mapping[str, RekeyStage]] = {"staged": "staged", "asked": "asked", "declined": "declined"}
BUSY: Final = frozenset({"staged", "asked", "switched"})


def get(ctx: Ctx, slot: int) -> dict[str, Json]:
    return ctx.store.state.obj("gwlink_rekey", int(slot))


def put(ctx: Ctx, slot: int, rec: Mapping[str, Json] | None) -> None:
    """Записать переход (`None` — стереть). Выход из «шлюз спросил человека» снимает ждущее событие о ключах у
    шлюза без бота той же транзакцией."""
    with ctx.store.tx():
        was = get(ctx, slot).get("state")
        ctx.store.state.put_json("gwlink_rekey", dict(rec) if rec else None, int(slot))
        if was == "asked" and (rec or {}).get("state") != "asked":
            thread = answer_thread(slot)
            if thread:
                ctx.events.withdraw(thread)


def active(ctx: Ctx, slot: int) -> bool:
    return get(ctx, slot).get("state") in BUSY


def view(ctx: Ctx, slot: int) -> Rekey:
    """Запись видом договора."""
    rec = get(ctx, slot)
    state = str(rec.get("state") or "")
    if state == "switched":
        stage: RekeyStage = "switched" if rec.get("committed") else "going"
    else:
        stage = _STAGE.get(state, "")
    since = rec.get("go_at") if state == "switched" else rec.get("at")
    return Rekey(stage=stage, since=Moment(str(since)) if stage and since else None,
                 print=KeyPrint(str(rec.get("fp") or "")[:9]) if stage else KeyPrint(""),
                 auto=auto_of(rec) if stage else "", busy=state in BUSY)


def auto_of(rec: Mapping[str, Json]) -> RekeyAuto:
    got = rec.get("auto")
    return "i1" if got == "i1" else "join" if got == "join" else ""


# ── очередь отзыва ───────────────────────────────────────────────────────────
def cancel_queue(ctx: Ctx, slot: int, rid: str) -> None:
    if rid:
        ctx.store.state.put("gwlink_rekey_cancel", rid, int(slot))


def cancel_peek(ctx: Ctx, slot: int) -> str:
    return ctx.store.state.text("gwlink_rekey_cancel", int(slot)) or ""


def cancel_done(ctx: Ctx, slot: int, rid: str) -> None:
    """Отзыв ушёл в сокет — снять, если в очереди всё ещё он (новая стадия могла стереть или заменить)."""
    if rid and cancel_peek(ctx, slot) == rid:
        ctx.store.state.drop("gwlink_rekey_cancel", int(slot))


# ── шлюз без бота и ожидание на шлюзе ────────────────────────────────────────
def answer_thread(slot: int) -> str | None:
    tpl = events_load.catalog()[ev.evt_gateway_answer_awaited].resolved("link").thread
    return None if tpl is None else tpl.key({"slot": {"id": int(slot)}}, "link")


def no_bot(ctx: Ctx, slot: int) -> bool:
    """Своего бота у шлюза нет: решение администратора или снимок без адаптеров; «нет данных» — не «бота нет»."""
    if ctx.store.state.text("gw_bot_off", int(slot)) == "1":
        return True
    snap = ctx.store.state.snap(int(slot))
    return snap is not None and snap.adapters is not None and not snap.adapters


# ── события ──────────────────────────────────────────────────────────────────
def ref(ctx: Ctx, slot: int) -> dict[str, object]:
    row = ctx.store.rows.get(int(slot))
    return _slot.ref(slot, _slot.device_name(ctx, row.device) if row is not None else "")


def said(ctx: Ctx, rec: Mapping[str, Json], slot: int, *, done: bool = False,
         extra: Mapping[str, object] | None = None) -> tuple[dict[str, object], bool] | None:
    """Поля события перехода и «без звука»: смена без вопроса — итог без звука (`done`), отказы — молча (`None`)."""
    auto = bool(rec.get("auto"))
    if auto and not done:
        return None
    fields: dict[str, object] = {"slot": ref(ctx, slot)}
    fields.update({k: v for k, v in (extra or {}).items() if v not in (None, "")})
    return fields, auto


def emit(ctx: Ctx, kind: str, variant: str, rec: Mapping[str, Json], slot: int, *, done: bool = False,
         extra: Mapping[str, object] | None = None) -> None:
    got = said(ctx, rec, slot, done=done, extra=extra)
    if got is not None:
        ctx.events.emit(kind, variant, got[0], quiet=got[1])


def restarted(ctx: Ctx, slot: int, link_if: str) -> None:
    """Линк стороны сервера переподнят (переключение, возврат): маршруты через интерфейс ушли вместе с ним —
    таблицу слота заново сразу (порт `Policy.put`), не тактом. Отказ — строка журнала."""
    _slot.later("таблица слота после переподъёма линка",
                lambda: ctx.policy.get().put(SlotRoute(slot=SlotId(int(slot)), link=IfName(link_if))))


__all__ = ["ASK_HOURS", "BUSY", "COMMIT_DELAY_S", "DECLINED_HOURS", "LOCK_WAIT_S", "SWITCH_S", "active",
           "answer_thread", "auto_of", "cancel_done", "cancel_peek", "cancel_queue", "emit", "get", "no_bot", "put",
           "ref", "restarted", "said", "view"]
