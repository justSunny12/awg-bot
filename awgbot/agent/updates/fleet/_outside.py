"""_outside.py — шлюзы вне хода: hello, удержание прошлого хода, догон и
следование, повторы.

Вне хода набор ведётся по выпуску набора: доступный шлюз не на версии
агента в выпуске получает команду — догон (пропустил ход, выпуск которого
стоит) или следование (сервер сменил версию сам: восстановление, ручной
`awg-bot update`). По одному, резервные первыми: пока шлюз на связи
посреди своей команды, новых не начинаем. Удержание прошлого хода доводится
тем же путём: фиксация — `upd_commit`, откат — `upd_revert`; удержание хода,
который сменился другим, — `upd_commit` по id той команды (агент снимет
прежнее). Неудачный догон набор не откатывает: повторы
30 мин / 2 ч / 6 ч ±40 %, после третьего повтора — факт «повторов нет».

Ответ шлюза, вернувшегося посреди своей команды, — только его `upd_ack`:
сервер не выводит «done» из версии в hello; команду, которую шлюз мог не
получить («sent»), — повторяет тем же id (агент ответит своим фактом).
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from awgbot.agent.updates.fleet import _order, _plan
from awgbot.agent.updates.fleet._common import (ACTIVE_RUN, DONE, FAILURES, GW_STEP_MAX_S, IN_FLIGHT, RELEASE_KEY,
                                                ROLLBACK_FAILED, ROLLED_BACK, Out, Rec, after, gw_detail, now_iso,
                                                since, upd_body, why_rec)
from awgbot.agent.updates.github.release import parse_version
from awgbot.agent.updates.model import FleetFact, Reason
from awgbot.common.backoff import jitter

if TYPE_CHECKING:
    from awgbot.agent.updates.fleet.ops import Fleet

RETRY_S = (30 * 60, 2 * 3600, 6 * 3600)
RETRY_JITTER = 0.4
RETRY_MAX = len(RETRY_S)          # повторов; неудача после последнего — факт «повторов нет» и «🔁 Повторить»


def _due(f: Fleet, iso: str) -> bool:
    if not iso:
        return True
    try:
        return f.clock.now().timestamp() - f.clock.parse(iso).timestamp() >= 0
    except ValueError:
        return True


def hello(f: Fleet, slot: int) -> Out:
    """Шлюз вышел на связь: команда, которую он мог не получить, — снова
    тем же id; вне своего хода посреди чужого — не повторяется (ход сам
    даст ему команду); пропавший посреди шага ждёт своего ответа."""
    with f.p.memory.lock():
        out = Out()
        st = f.slot(slot)
        run = f.p.hooks.run()
        active = run.get("state") in ACTIVE_RUN
        mine = active and bool(st.get("run")) and st.get("run") == run.get("id")
        changed = False
        if st.get("state") == "lost":
            # вернулся: его ответ — только upd_ack (отложенный уйдёт первой же сессией)
            st["state"] = st.pop("lost_from", "") or "accepted"
            st["at"], changed = now_iso(f), True
            out.live = out.live or mine
        if st.get("state") == "sent":
            if active and not mine:
                st["state"], changed = "", True           # догон, не начатый до хода, — ход сделает сам
            else:
                out.send.append((slot, "upd", upd_body(st)))
        if st.get("state") == "done" and not st.get("run"):
            g = next((x for x in _plan.gateways(f) if x["slot"] == slot), None)
            if g is not None and parse_version(g["version"]) != parse_version(st.get("target") or ""):
                st["state"], changed = "", True           # вышел на связь не той версией — решит ведение вне хода
        if st.get("off_since"):
            st["off_since"], changed = "", True
        if changed:
            f.slot_set(slot, st)
        return out.merge(_order.tick(f))


def needs_tick(f: Fleet) -> bool:
    """Нужен ли такт по расписанию: идёт ход, или у какого-то шлюза
    команда в пути, удержание, отложенная отправка, срок повтора. Иначе
    вне хода всё решают hello и ответы шлюзов — такт без дела не нужен."""
    run = f.p.hooks.run()
    if run.get("state") in ACTIVE_RUN:
        return True
    for gw in f.p.slots.rows():
        st = f.slot(gw.id)
        if not st:
            continue
        if st.get("hold") or st.get("pending") or st.get("state") in IN_FLIGHT + ("reverting", "lost"):
            return True
        if st.get("next_at") and not st.get("final") and _due(f, str(st["next_at"])):
            return True
    return False


def outside(f: Fleet, run: Rec, out: Out) -> Out:
    if run.get("state") == ROLLBACK_FAILED:
        return out                                        # до «🔁 Повторить» команд нет
    rel = _plan.release(f)
    want = _plan.gw_target(f, rel) if rel else None
    # догнать пропущенный ход — «catchup»; сервер сменил версию сам — «follow»
    missed = run.get("state") == DONE and str(run.get("tag") or "") == rel
    gws = _plan.gateways(f)
    busy = False
    for g in gws:
        st = f.slot(g["slot"])
        if g["participant"] and g["online"] and st.get("state") in IN_FLIGHT:
            if since(f, str(st.get("at") or "")) >= GW_STEP_MAX_S:
                # ответа нет полчаса — команда не дошла или агент её потерял
                st["error"] = why_rec(_order.NO_ANSWER)
                out.merge(outside_ack(f, g["slot"], st, "failed", _order.NO_ANSWER))
                continue
            busy = True
    for g in gws:
        if not g["participant"]:
            continue
        slot = g["slot"]
        st = f.slot(slot)
        ver = parse_version(g["version"])
        if st.get("hold") and st.get("run"):
            if st["run"] == run.get("id") and run.get("state") == DONE:
                # фиксация — до сдачи в сокет; не ушла — снова на следующей сессии
                out.send.append((slot, "upd_commit", {"id": st["id"]}))
                st["pending"] = "upd_commit"
                f.slot_set(slot, st)
                continue
            prev = parse_version(str(st.get("prev") or ""))
            if st["run"] == run.get("id") and run.get("state") == ROLLED_BACK and prev is not None \
                    and ver != prev and (st.get("state") != "reverting" or st.get("pending") == "upd_revert"):
                st["state"], st["at"], st["pending"] = "reverting", now_iso(f), "upd_revert"
                f.slot_set(slot, st)
                out.send.append((slot, "upd_revert", {"id": st["id"], "to": st["prev"]}))
                out.live = True
                continue
            if st["run"] != run.get("id"):
                # ход сменился другим — прежнее у шлюза держать незачем: его
                # команде — фиксация (агент снимет удержание по её id)
                out.send.append((slot, "upd_commit", {"id": st["id"]}))
                st["pending"] = "upd_commit"
                f.slot_set(slot, st)
                continue
            if st.get("state") in IN_FLIGHT + ("reverting", "lost"):
                continue                                  # ход его ещё ждёт
            st["hold"] = False                            # откат этого хода сюда не дошёл — держать нечего
            f.slot_set(slot, st)
        if st.get("state") in IN_FLIGHT + ("reverting", "lost"):
            continue                                      # ждём ответа
        if want is None or ver == want.version:
            continue
        if st.get("state") == "done" and st.get("target") == want.tag:
            continue                                      # ответил «done» — версию скажет его hello
        if st.get("target") and st.get("target") != want.tag and not st.get("run"):
            # цель сменилась (сервер перешёл на другой выпуск): прежние
            # неудачи и исчерпанные повторы — не о ней
            st.update(tries=0, next_at="", final=False)
            f.slot_set(slot, st)
        if st.get("final") or not _due(f, str(st.get("next_at") or "")) or busy:
            continue
        same = not st.get("run") and st.get("target") == want.tag
        why = "catchup" if missed and ver is not None and ver < want.version else "follow"
        out.send.append(_order.command(f, {}, g, want, why=why, hold=False,
                                       tries=int(st.get("tries") or 0) if same else 0))
        busy = True
    return out


def delivered(f: Fleet, slot: int, what: str, body: Rec) -> None:
    """Команда сдана в сокет (а не только собрана тактом): фиксация снимает
    удержание, откат больше не ждёт повтора. Не сдана — пометка остаётся,
    следующая сессия получит команду снова."""
    with f.p.memory.lock():
        st = f.slot(slot)
        if not st or str(body.get("id") or "") != st.get("id") or st.get("pending") != what:
            return
        st["pending"] = ""
        if what == "upd_commit":
            st["hold"] = False
        f.slot_set(slot, st)


def outside_ack(f: Fleet, slot: int, st: Rec, state: str, reason: Reason | None = None) -> Out:
    """Итог команды вне хода: догнал или последовал — факт; не удалось — повтор
    по сроку или «повторов нет» фактом; откат доведён — удержание снято.
    `reason` — почему не удалось, если не словами шлюза (их берёт сам)."""
    out = Out()
    if f.p.slots.row(slot) is None:
        return out
    if state == "done":
        st.update(tries=0, next_at="", final=False)
        f.slot_set(slot, st)
        if st.get("why") == "catchup":
            out.facts.append(FleetFact(kind="gw_caught_up", slot=slot, version=st["target"]))
        else:
            up = (parse_version(st.get("target") or "") or ()) > (parse_version(st.get("prev") or "") or ())
            out.facts.append(FleetFact(kind="gw_followed_up" if up else "gw_followed_down", slot=slot,
                                       version=st["target"]))
    elif state in FAILURES:
        tries = int(st.get("tries") or 0) + 1
        st["tries"], st["state"] = tries, state
        why = reason or Reason(why="gateway", detail=gw_detail(st) or state)
        if tries > RETRY_MAX:
            st["final"], st["next_at"] = True, ""
            out.facts.append(FleetFact(kind="gw_catchup_given_up", slot=slot, version=st["target"], reason=why,
                                       tries=tries))
        else:
            delay = jitter(RETRY_S[tries - 1], RETRY_JITTER)
            st["next_at"] = after(f, int(delay))
            out.facts.append(FleetFact(kind="gw_catchup_failed", slot=slot, version=st["target"], reason=why,
                                       tries=tries))
        f.slot_set(slot, st)
    elif state in ("reverted", "revert_failed"):
        st["hold"] = False
        f.slot_set(slot, st)
    return out


def release_set(f: Fleet, tag: str) -> None:
    """Выпуск набора поверх версии сервера (выпуск только для шлюзов) —
    пишет только фиксация хода; восстановление снимает."""
    f.store.put(RELEASE_KEY, tag or "")
