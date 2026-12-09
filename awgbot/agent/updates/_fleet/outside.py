"""outside.py — шлюзы вне хода: приветствие, удержание прошлого хода, догон и следование, повторы.

Вне хода набор ведётся по выпуску набора: шлюз-участник не на версии агента в выпуске получает команду — догон
(пропустил ход, выпуск которого стоит) или следование (сервер сменил версию сам: ручное обновление). Следование —
только вверх: сервер, вернувшийся откатом по снимку, шлюзы за собой вниз не ведёт. По одному, резервные первыми:
пока шлюз на связи посреди своей команды, новых не начинаем; пока идёт установка — тоже. Удержание прошлого хода
доводится тем же путём: фиксация — `upd_commit`, откат — `upd_revert`; удержание хода, сменившегося другим, —
`upd_commit` по номеру той команды. Неудачный догон набор не откатывает: повторы через 30 мин, 2 ч, 6 ч (±40 %),
после последнего — «повторов больше нет».

Ответ шлюза, вернувшегося посреди своей команды, — только его `upd_ack`: сервер не выводит «done» из версии в
приветствии; команду, которую шлюз мог не получить («sent»), он повторяет тем же номером. Шлюз на связи, молчащий
на команду (`common.silent`), — её неудача; молчащий на откат удержания, сданный в сессию после хода, — «откат не
удался»: удержание снято, дальше — обычное ведение вне хода (удержание хода, сменившегося другим, этим не судится:
сначала `upd_commit`, как в 4.2.0, запись закроет такт после его сдачи). «Откат не удался» вне хода — по сроку или
ответом шлюза — администратору говорится одним словом на команду: на переходе записи в `revert_failed` и только о
последнем ходе (новый ход к тому же выпуску мог пройти — «не вернулся» было бы ложной тревогой); поздний ответ
после суждения по сроку уточняет причину в записи, второго слова нет (4.2.0 молчал в обоих случаях). Наставший срок повтора у шлюза на выпуске
набора или новее его снимается: повторять нечего, а несданный срок держал бы такт.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.updates import _aim as aim
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet import plan
from awgbot.agent.updates._fleet.common import (FAILURES, IN_FLIGHT, NO_ANSWER, REVERT_NO_ANSWER, Emit, Out, Rec, after,
                                                due, now_iso, rec_reason, silent, upd_body, why_rec)
from awgbot.agent.updates._fleet.state import gw, gw_set, run
from awgbot.agent.updates.github.release import parse_version, plain
from awgbot.agent.updates.model import Reason
from awgbot.agent.updates.store import ACTIVE_RUN, DONE, ROLLBACK_FAILED, ROLLED_BACK
from awgbot.common.backoff import jitter
from awgbot.proto import events as ev
from awgbot.proto.types import OS_TEXT_MAX, sys_text

log = logging.getLogger("awgbot.agent.updates")

RETRY_S: Final = (30 * 60, 2 * 3600, 6 * 3600)
RETRY_JITTER: Final = 0.4
RETRY_MAX: Final = len(RETRY_S)


def hello(c: Ctx, slot: int, version: str) -> Out:
    """Шлюз вышел на связь (`version` — его выпуск по приветствию): команда, которую он мог не получить, — снова
    тем же номером (`send` — слова в эту же сессию); догон, не начатый до хода, ход сделает сам; пропавший посреди
    шага ждёт своего ответа (`live` — пропавший шлюз хода вернулся: слово хода дополняется)."""
    with c.mem.lock:
        out = Out()
        st = gw(c, slot)
        if not st:
            return out
        r = run(c)
        active = r.get("state") in ACTIVE_RUN
        mine = active and bool(st.get("run")) and st.get("run") == r.get("id")
        changed = False
        if st.get("state") == "lost":
            st["state"] = st.pop("lost_from", "") or "accepted"
            st["at"], changed = now_iso(c), True
            out.live = mine
        if st.get("state") == "sent":
            if active and not mine:
                st["state"], changed = "", True
            else:
                out.send.append((slot, "upd", upd_body(st)))
        if st.get("state") == "done" and not st.get("run"):
            if parse_version(version) != parse_version(str(st.get("target") or "")):
                st["state"], changed = "", True           # вышел на связь не той версией — решит ведение вне хода
        if st.get("off_since"):
            st["off_since"], changed = "", True
        if changed:
            gw_set(c, slot, st)
        return out


def needs_tick(c: Ctx) -> bool:
    """Нужен ли такт: идёт ход или не сдана фиксация сервера — да; после неудавшегося отката — нет (до «🔁 Повторить»
    шлюзам делать нечего); иначе — есть шлюз, у которого есть ожидание и открыта сессия. Без сессии ожидание такт не
    держит: открытие сессии будит такт всегда (`kick` приветствия), закрытие — когда у шлюза команда в пути (очередь
    «по одному» держит только шлюз на связи). Иначе вне хода всё решают приветствия и ответы шлюзов."""
    r = run(c)
    if r.get("state") in ACTIVE_RUN or r.get("commit_at"):
        return True
    if r.get("state") == ROLLBACK_FAILED or c.slots is None:
        return False
    return any(_waiting(c, gw(c, slot)) and c.slots.channel_alive(slot) for slot in c.store.gw_slots())


def _waiting(c: Ctx, st: Rec) -> bool:
    """У шлюза есть ожидание: команда в пути или откат, удержание, несданное слово, наступивший срок повтора."""
    if st.get("state") in IN_FLIGHT + ("reverting",) or st.get("hold") or st.get("pending"):
        return True
    return bool(st.get("next_at")) and not st.get("final") and due(c, str(st["next_at"]))


def outside(c: Ctx, r: Rec, out: Out, busy: bool, each: plan.Rows) -> Out:
    if r.get("state") == ROLLBACK_FAILED:
        return out                                        # до «🔁 Повторить» команд нет
    rel = aim.release(c)
    want = plan.gw_target(c, rel) if rel else None
    missed = r.get("state") == DONE and str(r.get("tag") or "") == rel
    rows = each()
    held = busy
    for g in rows:
        st = gw(c, g["slot"])
        if not (g["participant"] and g["online"]):
            continue
        # удержание хода, сменившегося другим, сначала фиксируется (`upd_commit` ниже), как в 4.2.0
        moved = bool(st.get("hold") and st.get("run") and st["run"] != r.get("id"))
        if st.get("state") == "reverting" and not st.get("pending") and not moved and silent(c, st, g):
            st["error"] = why_rec(REVERT_NO_ANSWER)       # откат сдан в сессию, ответа нет — «откат не удался»
            out.merge(outside_ack(c, g["slot"], st, "revert_failed", was="reverting"))
            continue
        if st.get("state") in IN_FLIGHT:
            if silent(c, st, g):
                st["error"] = why_rec(NO_ANSWER)
                out.merge(outside_ack(c, g["slot"], st, "failed", NO_ANSWER))
                continue
            held = True
    for g in rows:
        if not g["participant"]:
            continue
        slot = int(g["slot"])
        st = gw(c, slot)
        ver = parse_version(g["version"])
        if st.get("hold") and st.get("run"):
            if st["run"] == r.get("id") and r.get("state") == DONE:
                out.send.append((slot, "upd_commit", {"id": st["id"]}))
                st["pending"] = "upd_commit"
                gw_set(c, slot, st)
                continue
            prev = parse_version(str(st.get("prev") or ""))
            if st["run"] == r.get("id") and r.get("state") == ROLLED_BACK and prev is not None \
                    and ver != prev and (st.get("state") != "reverting" or st.get("pending") == "upd_revert"):
                st["state"], st["at"], st["pending"] = "reverting", now_iso(c), "upd_revert"
                gw_set(c, slot, st)
                out.send.append((slot, "upd_revert", {"id": st["id"], "to": st["prev"]}))
                out.live = True
                continue
            if st["run"] != r.get("id"):
                out.send.append((slot, "upd_commit", {"id": st["id"]}))
                st["pending"] = "upd_commit"
                gw_set(c, slot, st)
                continue
            if st.get("state") in IN_FLIGHT + ("reverting", "lost"):
                continue
            st["hold"] = False                            # откат этого хода сюда не дошёл — держать нечего
            gw_set(c, slot, st)
        if st.get("state") in IN_FLIGHT + ("reverting", "lost"):
            continue
        if want is None or ver is None:
            continue
        if ver >= want.version:                           # на выпуске набора или новее (вниз не ведём)
            if st.get("next_at") and not st.get("final") and due(c, str(st["next_at"])):
                st["next_at"] = ""                        # повторять нечего — срок такт не держит
                gw_set(c, slot, st)
            continue
        if st.get("state") == "done" and st.get("target") == want.tag:
            continue                                      # ответил «done» — версию скажет его приветствие
        if st.get("target") and st.get("target") != want.tag and not st.get("run"):
            st.update(tries=0, next_at="", final=False)   # цель сменилась: прежние неудачи — не о ней
            gw_set(c, slot, st)
        if st.get("final") or not due(c, str(st.get("next_at") or "")) or held:
            continue
        from awgbot.agent.updates._fleet.order import command
        same = not st.get("run") and st.get("target") == want.tag
        why = "catchup" if missed else "follow"
        out.send.append(command(c, {}, g, want, why=why, hold=False, tries=int(st.get("tries") or 0) if same else 0))
        held = True
    return out


def delivered(c: Ctx, slot: int, what: str, body: Rec) -> None:
    """Слово сдано в сессию: фиксация снимает удержание, откат больше не ждёт повтора."""
    with c.mem.lock:
        st = gw(c, slot)
        if not st or str(body.get("id") or "") != st.get("id") or st.get("pending") != what:
            return
        st["pending"] = ""
        if what == "upd_commit":
            st["hold"] = False
        gw_set(c, slot, st)


def ref(c: Ctx, slot: int) -> tuple[dict[str, object], str] | None:
    """Поле-ссылка на слот и подпись места — одной строкой слота, без канала: ответ шлюза разбирается в потоке
    слушателя под замком набора, и служба хоста там не читается. Слота нет — `None`."""
    s = plan.slot_of(c, slot)
    if s is None:
        return None
    return {"id": int(slot), "name": str(s.name)}, str(s.label or "")


def outside_ack(c: Ctx, slot: int, st: Rec, state: str, reason: Reason | None = None, was: str = "") -> Out:
    """Итог команды вне хода: догнал или последовал — событие; не удалось — повтор по сроку или «повторов
    больше нет»; откат доведён — удержание снято; откат не удался — удержание снято и слово администратору
    (`was` — состояние записи до суждения: слово — только на переходе в `revert_failed`)."""
    out = Out()
    got = ref(c, slot)
    if got is None:
        return out
    place, label = got
    base: dict[str, object] = {"slot": place, "version": plain(str(st.get("target") or ""))}
    if label:
        base["label"] = label
    if state == "done":
        st.update(tries=0, next_at="", final=False)
        gw_set(c, slot, st)
        if st.get("why") == "catchup":
            out.emits.append(Emit(ev.evt_gateway_caught_up, "", base))
        else:
            up = (parse_version(str(st.get("target") or "")) or ()) > (parse_version(str(st.get("prev") or "")) or ())
            if up:
                out.emits.append(Emit(ev.evt_gateway_followed, "up", base))
    elif state in FAILURES:
        tries = int(st.get("tries") or 0) + 1
        st["tries"], st["state"] = tries, state
        why = reason or rec_reason(st.get("error")) or Reason(why="gateway", code=state)
        fields: dict[str, object] = {**base, "reason": why.why, "tries": tries}
        if why.code:
            fields["code"] = why.code
        if why.detail:
            fields["os"] = sys_text(why.detail, OS_TEXT_MAX)
        if tries > RETRY_MAX:
            st["final"], st["next_at"] = True, ""
            out.emits.append(Emit(ev.evt_gateway_catchup_failed, "final", fields))
        else:
            st["next_at"] = after(c, int(jitter(RETRY_S[tries - 1], RETRY_JITTER)))
            out.emits.append(Emit(ev.evt_gateway_catchup_failed, "retry", fields))
        gw_set(c, slot, st)
    elif state in ("reverted", "revert_failed"):
        st["state"], st["hold"] = state, False
        gw_set(c, slot, st)
        r = run(c)
        if state == "revert_failed" and was != "revert_failed" and st.get("run") and st["run"] == r.get("id"):
            out.emits.append(_not_back(slot, place, st, r))
    return out


def _not_back(slot: int, place: dict[str, object], st: Rec, r: Rec) -> Emit:
    """Шлюз не вернулся на прежнюю версию после хода: слово администратору и строка журнала службы (журнал
    читает и эксплуатант без чата). Ответ без причины записью уже назван `gateway` (`order.ack`); `or` — для
    записи с неразборной причиной: «шлюз ответил неудачей» без кода (код `revert_failed` повторял бы состояние)."""
    why = rec_reason(st.get("error")) or Reason(why="gateway")
    fields: dict[str, object] = {"slot": place, "version": plain(str(r.get("tag") or "")), "reason": why.why}
    prev = plain(str(st.get("prev") or ""))
    if prev:
        fields["prev"] = prev
    if why.code:
        fields["code"] = why.code
    if why.detail:
        fields["os"] = sys_text(why.detail, OS_TEXT_MAX)
    log.warning("набор: шлюз слота %s не вернулся на v%s после отмены хода до v%s — %s", slot, prev or "?",
                fields["version"], why.why + (f":{why.code}" if why.code else ""))
    return Emit(ev.evt_gateway_revert_failed, "", fields)


__all__ = ["delivered", "hello", "needs_tick", "outside", "outside_ack", "ref"]
