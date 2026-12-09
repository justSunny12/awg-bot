"""ack.py — ответ шлюза на документ (`cfg_ack`): что применено, что ждёт человека, что отклонено, что не
применилось и почему, временный ли отказ — и что из этого сказать администратору.

Ответ человека по одному разделу (или повторный ответ на тот же документ) дополняет сохранённый ответ, а не
стирает ответы по остальным разделам. События — одной записью с ответом и отметкой «сказано» своим ключом
(сохранённый ответ дополняется и заменяется, «впервые» по нему не определить):
- аплинк отклонён на шлюзе — один раз на отпечаток отклонённого (`gwcfg_uplink_declined_told_N`);
- токен бота не применился (не временный отказ) — один раз на отпечаток документа (`gwcfg_token_failed_told_N`):
  новый токен — новый документ, и отказ говорится снова;
- раздел ждёт решения человека на шлюзе без бота — одно событие на раздел и отпечаток ожидания, ушёл из ожидания —
  ждущее снято (`gwcfg_wait_told_N` — раздел → отпечаток); у шлюза с ботом вопрос задаёт его бот, событий нет;
- аплинк после «Применить» на шлюзе не поднялся, и прежний не вернулся (`uplink` в `unreverted`) — один раз на
  появление признака в записи ответа на документ: до слияния его не было, после — есть (памятью служит сама запись;
  бот шлюза без аплинка до человека не дотянется). Расхождения аплинк не касается.
Временный отказ («повтори») об ожидании ничего не говорит — его ответ не трогает ни отметку, ни нити.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Mapping

from awgbot.agent.slots import _awaited as awaited
from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.cfg import desired
from awgbot.agent.slots.cfg import doc as cfg_doc
from awgbot.agent.slots.store import SlotRow
from awgbot.agent.wire.gwchan import doc, prints
from awgbot.agent.wire.gwchan.doc import UplinkConf
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.reasons import pack_reason
from awgbot.proto import events as ev
from awgbot.proto.types import OS_TEXT_MAX, sys_text

log = logging.getLogger("awgbot.agent.slots")


@dataclass(frozen=True)
class Taken:
    """Принятый ответ: отпечаток документа, временный ли отказ, применён ли раздел `env`."""
    hash: str
    retry: bool
    env: bool


def _prints(raw: Json) -> dict[str, str]:
    return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}


def _names(raw: Json | None) -> set[str]:
    return {str(x) for x in raw} if isinstance(raw, list) else set()


def _merge(old: Mapping[str, Json], got: dict[str, Json]) -> dict[str, Json]:
    """Ответ по разделу дополняет сохранённый: тот же документ и не временный отказ — ни новый, ни сохранённый
    (временный отказ ответом не считается: его «документ целиком» не держит следующий ответ). Временный отказ на
    тот же документ поверх окончательного ответа запись не трогает: иначе применённое, отказы и признак «не
    вернулось» пропали бы из чтения, а документ повторно может и не уйти — окончательного ответа не будет."""
    if got.get("retry") and old and old.get("hash") == got["hash"] and not old.get("retry"):
        return dict(old)
    if not old or old.get("hash") != got["hash"] or got.get("retry") or old.get("retry"):
        return got
    applied_raw = got["applied"]
    applied_new = {str(x) for x in applied_raw} if isinstance(applied_raw, list) else set()
    wait_new, declined_new = _prints(got["wait"]), _prints(got["declined"])
    failed_new = dict(got["failed"]) if isinstance(got["failed"], dict) else {}
    done = applied_new | set(declined_new) | set(failed_new)
    old_applied = old.get("applied")
    applied_old = {str(x) for x in old_applied} if isinstance(old_applied, list) else set()
    applied = [s for s in doc.SECTIONS if s in applied_old | applied_new
               and s not in set(declined_new) | set(failed_new)]
    wait = {s: p for s, p in {**_prints(old.get("wait")), **wait_new}.items() if s not in done}
    declined = {s: p for s, p in {**_prints(old.get("declined")), **declined_new}.items()
                if s not in set(applied) | set(failed_new)}
    failed_old = old.get("failed") if isinstance(old.get("failed"), dict) else {}
    assert isinstance(failed_old, dict)
    failed = {s: w for s, w in {**failed_old, **failed_new}.items() if s not in set(applied) | set(declined)}
    # «не вернулось» держится, пока раздел в отказе; раздел, названный новым ответом, судит новый ответ — ответ
    # человека по другому разделу признак не стирает
    named = done | set(wait_new)
    back_new, back_old = _names(got.get("unreverted")), _names(old.get("unreverted"))
    unreverted: list[Json] = [s for s in doc.SECTIONS if s in failed and s in (back_new if s in named else back_old)]
    return {**got, "applied": list(applied), "wait": dict(wait), "declined": dict(declined), "failed": failed,
            "unreverted": unreverted}


def take(ctx: Ctx, row: SlotRow, body: Mapping[str, Json]) -> Taken:
    """Ответ шлюза: сохранить (дополнив прежний) и сказать о нём, что положено."""
    slot = row.id
    a = doc.ack_parse(body)
    got: dict[str, Json] = {
        "gen": int(a.gen), "hash": str(a.hash), "applied": [str(s) for s in a.applied],
        "wait": {str(s): str(p) for s, p in a.wait.items()}, "declined": {str(s): str(p) for s, p in a.declined.items()},
        "failed": {str(s): pack_reason("cfg", r) for s, r in a.failed.items()}, "retry": bool(a.retry),
        "unreverted": [str(s) for s in a.unreverted]}
    ref = _slot.ref(slot, _slot.device_name(ctx, row.device))
    snap = ctx.store.state.snap(slot)
    speak = awaited.no_bot(snap)
    up_wait = _prints(got["wait"]).get("uplink", "")
    # отпечаток ключей — до записи: желаемое собирается чтениями службы хоста, их не держат под замком базы
    up_fp = (up_wait, _uplink_fp(ctx, row, up_wait)) if speak and up_wait and not a.retry else ("", "")
    with ctx.store.tx(immediate=True):
        if ctx.store.rows.get(slot) is None:
            return Taken(hash=str(a.hash), retry=bool(a.retry), env=False)
        old = cfg_doc.ack(ctx, slot)
        rec = _merge(old, got)
        if not a.retry or rec.get("retry"):               # иначе окончательная запись осталась как была
            rec["at"] = str(ctx.clock.moment())
            ctx.store.state.put_json("gwcfg_ack", rec, slot)
            _declined(ctx, slot, rec, ref)
            _token(ctx, slot, rec, ref)
            _uplink_back(ctx, old, rec, ref)
            if not rec.get("retry"):
                _awaited(ctx, slot, rec, ref, speak, up_fp)
    failed = rec.get("failed")
    if isinstance(failed, dict) and failed:
        log.warning("slots: документ слота %s не применён: %s", slot,
                    ", ".join(f"{s}={(w or {}).get('c') if isinstance(w, dict) else w}" for s, w in failed.items()))
    applied = rec.get("applied")
    return Taken(hash=str(rec.get("hash") or ""), retry=bool(a.retry),
                 env=isinstance(applied, list) and "env" in applied)


def _declined(ctx: Ctx, slot: int, rec: Mapping[str, Json], ref: Mapping[str, object]) -> None:
    declined = _prints(rec.get("declined")).get("uplink")
    if declined and declined != (ctx.store.state.text("gwcfg_uplink_declined_told", slot) or ""):
        ctx.store.state.put("gwcfg_uplink_declined_told", declined, slot)
        ctx.events.emit(ev.evt_gateway_uplink_declined, "", {"slot": dict(ref)})


def _token(ctx: Ctx, slot: int, rec: Mapping[str, Json], ref: Mapping[str, object]) -> None:
    failed = rec.get("failed") if isinstance(rec.get("failed"), dict) else {}
    assert isinstance(failed, dict)
    why = failed.get("bot")
    digest = str(rec.get("hash") or "")
    if not isinstance(why, dict) or rec.get("retry") or \
            (ctx.store.state.text("gwcfg_token_failed_told", slot) or "") == digest:
        return
    ctx.store.state.put("gwcfg_token_failed_told", digest, slot)
    fields: dict[str, object] = {"slot": dict(ref), "reason": str(why.get("c") or "unknown")}
    os_text = sys_text(str(why.get("d") or ""), OS_TEXT_MAX)
    if os_text:
        fields["os"] = os_text
    ctx.events.emit(ev.evt_gateway_token_apply_failed, "", fields)


def _uplink_back(ctx: Ctx, old: Mapping[str, Json], rec: Mapping[str, Json], ref: Mapping[str, object]) -> None:
    before = old.get("hash") == rec.get("hash") and "uplink" in _names(old.get("unreverted"))
    if before or rec.get("retry") or "uplink" not in _names(rec.get("unreverted")):
        return
    fields: dict[str, object] = {"slot": dict(ref)}
    failed = rec.get("failed")
    why = failed.get("uplink") if isinstance(failed, dict) else None
    said = str(why.get("d") or "") if isinstance(why, dict) else ""
    os_text = sys_text(said, OS_TEXT_MAX)
    if os_text:
        fields["os"] = os_text
    ctx.events.emit(ev.evt_gateway_uplink_unreverted, "", fields)


def _awaited(ctx: Ctx, slot: int, rec: Mapping[str, Json], ref: Mapping[str, object], speak: bool,
             up_fp: tuple[str, str]) -> None:
    told_raw = ctx.store.state.obj("gwcfg_wait_told", slot)
    told = {s: str(p) for s, p in told_raw.items() if s in awaited.SECTIONS}
    wait = {s: p for s, p in _prints(rec.get("wait")).items() if s in awaited.SECTIONS and p}
    gone = [s for s in awaited.SECTIONS if s in told and wait.get(s) != told[s]]
    new = [s for s in awaited.SECTIONS if s in wait and told.get(s) != wait[s]]
    if not gone and not new:
        return
    keep = {s: p for s, p in told.items() if s not in gone}
    awaited.withdraw_answers(ctx.events, slot, gone)
    if speak:
        for s in new:
            keep[s] = wait[s]
            awaited.say_answer(ctx.events, s, ref, up_fp[1] if s == "uplink" and up_fp[0] == wait[s] else "")
    ctx.store.state.put_json("gwcfg_wait_told", dict(sorted(keep.items())), slot)


def _uplink_fp(ctx: Ctx, row: SlotRow, want: str) -> str:
    """Отпечаток ключей аплинка, как в карточке, — только когда раздел у сервера сейчас тот, что ждёт на шлюзе
    (иначе назвали бы ключи другого конфига)."""
    try:
        got = desired.want(ctx, row).sections.get("uplink")
    except Exception as e:                                # noqa: BLE001 — отпечаток не назвать: событие без него
        log.warning("slots: отпечаток аплинка слота %s не собран: %s", row.id, e)
        return ""
    if not isinstance(got, UplinkConf) or prints.uplink_print(got) != want:
        return ""
    return desired.uplink_fp(got)


__all__ = ["Taken", "take"]
