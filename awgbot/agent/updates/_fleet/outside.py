"""outside.py — шлюзы вне хода: удержание прошлого хода, догон и следование, суждение «посреди своей команды»
(приветствие — `hello`, итог команды — `outcome`).

Вне хода набор ведётся по выпуску набора — версии сервера из сохранённого списка (её в списке нет — выпуск, удалённый с
GitHub, сервер на нём по базе хотфикса — шлюзов не ведём, строка журнала раз на значение): шлюз-участник ниже неё
получает команду — догон (пропустил ход, выпуск которого стоит) или следование (сервер сменил версию сам: ручное
обновление). Версия парка — версия сервера, и ведение идёт в обе стороны: участник на связи новее выпуска набора (сервер
вернулся откатом по снимку) получает `upd_revert{to}` — номер записи с удержанием, иначе новый; запись `reverting`,
`why=back`. Намерение отдельно не хранится: факт «на связи и новее выпуска набора» судит такт, его будит приветствие.
Ветка стоит раньше фиксации чужого удержания: возвращённая база несёт удержание хода, которого уже нет, а `upd_commit`
снял бы у шлюза источник возврата. Шаг хода, который его больше не ведёт (`leads`), занимает шлюз, как любая команда, —
до ответа или до срока, но молчание на него не «не обновился… повторю»: повтора не будет, запись сбрасывается строкой
журнала, и шлюз ведётся по фактам. Итог возврата — что раньше: ответ `reverted` или приветствие версией цели; не
вернулся — слово администратору, самоповтора нет (до «🔁 Повторить» у шлюза); отказ «занят» итогом не считается, пока не
кончились повторы по срокам догона. По одному, резервные первыми, как в ходе: пока шлюз посреди своей команды (шаг в
пути или сданный в сессию возврат — вслед за сервером или из удержания после отката хода), новых не начинаем — на связи
он или нет: сессия рвётся ровно тогда, когда установщик шлюза останавливает его агент. Без сессии очередь держится не
дольше `LOST_AFTER_S` от обрыва (отметка `off_since`); по сроку — отметка `freed`, команду получает следующий, а шлюз,
вернувшись, сдаёт свой ответ, как прежде. То же суждение (`holding`) держит и ход, начатый, пока шлюз посреди своей
команды вне хода: ни команды хода другому шлюзу, ни ступени сервера до его ответа или до срока; будильник закрытия
сессии (`away`), надобность такта и порт довоза I1 (`in_flight`, со сроком — запись с `freed` не держит) — по нему же.
После неудавшегося отката набор стоит до «🔁 Повторить»: новых команд нет (приветствие повторяет лишь команду вне хода,
по которой ждёт ответа), обрывы и сроки не отмечаются — шлюз посреди своей команды держит довоз I1 до ответа или «🔁
Повторить» (повторённый ход отметит обрыв сам). Пока идёт установка — новых тоже не начинаем. Исключение — сам возврат
из удержания после отката хода: его шлюз получает сразу, как вышел на связь, никого не ожидая (путь к доказанному
состоянию без сети, как шаги отката хода, — так же в 4.2.0); сданный — держит очередь, как любая команда. Удержание
прошлого хода доводится тем же путём: фиксация — `upd_commit`, откат — `upd_revert`. Итог отката из удержания судится,
говорится и хранится только о последнем ходе: запись такого отката хода, сменившегося другим, снимается (удержание
остаётся), и шлюз ведётся по фактам — новее выпуска набора — возврат вслед за сервером из того же удержания, иначе
`upd_commit` по номеру той команды, но не посреди шага: шаг ещё может кончиться выше сервера. Удержание, оставшееся у
шлюза после неудавшегося отката (`kept`), сервер не ведёт, но фиксирует (`leftover`), как только шлюз не новее выпуска
набора: в такте, зафиксировавшем ход (`order.commit`), и по приветствию; пока шлюз новее — это его источник возврата.
Итог отката хода, сменившегося другим («не вернулся»), снимается вместе с ходом: шлюз снова ведётся вниз. Сданная
фиксация будит такт (`tick.process`): отставший шлюз получает догон сразу. Наставший срок повтора у шлюза на выпуске
набора или новее его снимается: повторять нечего, а несданный срок держал бы такт.
"""
from __future__ import annotations

import logging

from awgbot.agent.updates import _aim as aim
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet import plan
from awgbot.agent.updates._fleet.common import (IN_FLIGHT, LOST_AFTER_S, NO_ANSWER, REVERT_NO_ANSWER, Out, Rec, Send,
                                                due, new_id, now_iso, silent, since, unhold, v_, why_rec)
from awgbot.agent.updates._fleet.outcome import outside_ack
from awgbot.agent.updates._fleet.state import gw, gw_set, run
from awgbot.agent.updates.github.release import Release, parse_version
from awgbot.agent.updates.store import ACTIVE_RUN, DONE, ROLLBACK_FAILED, ROLLED_BACK, RUNNING

log = logging.getLogger("awgbot.agent.updates")


def needs_tick(c: Ctx) -> bool:
    """Нужен ли такт: идёт ход или не сдана фиксация сервера — да; после неудавшегося отката — нет: ни команд, ни
    отметок обрыва и срока (до «🔁 Повторить» шлюзам делать нечего); иначе — есть шлюз, у которого есть ожидание и
    открыта сессия, или шлюз без сессии посреди своей команды, очередь за которым такт должен отметить (обрыв ещё не
    отмечен) или отпустить (срок `LOST_AFTER_S` от обрыва вышел; конец срока будит такт сам — `tick._deadline`). Внутри
    срока такт не нужен: очередь стоит. Открытие сессии будит такт всегда (`kick` приветствия), закрытие — когда шлюз
    посреди своей команды (`away`). Иначе вне хода всё решают приветствия и ответы шлюзов."""
    r = run(c)
    if r.get("state") in ACTIVE_RUN or r.get("commit_at"):
        return True
    if r.get("state") == ROLLBACK_FAILED or c.slots is None:
        return False
    return any(_wants(c, slot) for slot in c.store.gw_slots())


def _wants(c: Ctx, slot: int) -> bool:
    assert c.slots is not None
    st = gw(c, slot)
    if not _waiting(c, st):
        return False
    if c.slots.channel_alive(slot):
        return True
    return _away(st) and not st.get("freed") and \
        (not st.get("off_since") or since(c, str(st["off_since"])) >= LOST_AFTER_S)


def _away(st: Rec) -> bool:
    """Шлюз посреди своей команды: шаг в пути или возврат, уже сданный в сессию, — любого вида (вслед за сервером
    или из удержания после отката хода). Несданный возврат — не «посреди»: его слово повторит такт."""
    return st.get("state") in IN_FLIGHT or (st.get("state") == "reverting" and not st.get("pending"))


def leads(st: Rec, r: Rec) -> bool:
    """Ведёт ли ещё команду записи тот, кто её дал: команда вне хода — да; шаг хода — пока его ход последний и идёт или
    зафиксирован. Одно суждение приветствию (повторять ли шаг) и суду срока."""
    return not st.get("run") or (st["run"] == r.get("id") and r.get("state") in (RUNNING, DONE))


def heading(st: Rec) -> str:
    """Куда шлюз идёт своей командой: у возврата из удержания после отката хода — `prev` (цель записи — версия,
    с которой он уходит), иначе — `target`."""
    if st.get("state") == "reverting" and st.get("why") != "back":
        return str(st.get("prev") or "")
    return str(st.get("target") or "")


def in_flight(c: Ctx) -> bool:
    """Какой-либо шлюз посреди своей команды (`_away`) — в ходе набора или вне его — и держит очередь: запись с
    `freed` (без сессии дольше `LOST_AFTER_S` от обрыва) не держит; после неудавшегося отката набора обрыв не
    отмечается — держит до ответа шлюза или «🔁 Повторить». Чтение записей, без каналов: порту довоза I1."""
    return any(_away(st) and not st.get("freed") for st in (gw(c, s) for s in c.store.gw_slots()))


def away(c: Ctx, slot: int) -> bool:
    """Шлюз `slot` посреди своей команды (`_away`) — чтение записи без строки слота: будильнику закрытия сессии."""
    return _away(gw(c, slot))


def holding(c: Ctx, g: Rec, st: Rec) -> bool:
    """Шлюз (`g` — строка слота, `st` — его запись) посреди своей команды держит очередь: на связи — пока не молчит
    (`silent`), без сессии — не дольше `LOST_AFTER_S` от обрыва (`_held_away`). Одно суждение для очереди вне хода и
    для хода."""
    if not _away(st):
        return False
    return not silent(c, st, g) if g["online"] else _held_away(c, int(g["slot"]), st)


def _held_away(c: Ctx, slot: int, st: Rec) -> bool:
    """Шлюз без сессии держит очередь: посреди своей команды и не дольше `LOST_AFTER_S` от обрыва (отметка
    `off_since` — первым тактом без сессии). Срок вышел — `freed`: очередь идёт дальше, запись команды остаётся."""
    if not _away(st) or st.get("freed"):
        return False
    if not st.get("off_since"):
        st["off_since"] = now_iso(c)
        gw_set(c, slot, st)
        return True
    if since(c, str(st["off_since"])) < LOST_AFTER_S:
        return True
    st["freed"] = True
    gw_set(c, slot, st)
    log.info("набор: шлюз слота %s без связи посреди своей команды дольше срока — очередь идёт дальше", slot)
    return False


def _waiting(c: Ctx, st: Rec) -> bool:
    """У шлюза есть ожидание: команда в пути или откат, удержание, несданное слово, наступивший срок повтора."""
    if st.get("state") in IN_FLIGHT + ("reverting",) or st.get("hold") or st.get("pending"):
        return True
    return bool(st.get("next_at")) and not st.get("final") and due(c, str(st["next_at"]))


def outside(c: Ctx, r: Rec, out: Out, busy: bool, each: plan.Rows) -> Out:
    if r.get("state") == ROLLBACK_FAILED:
        return out                                        # до «🔁 Повторить» команд нет
    rel = aim.release(c)
    want = aim.release_of(c, rel) if rel else None
    _unlisted(c, rel if rel and want is None else "")
    missed = r.get("state") == DONE and str(r.get("tag") or "") == rel
    rows = each()
    held = busy
    for g in rows:
        st = gw(c, g["slot"])
        if not g["online"]:
            held = _held_away(c, int(g["slot"]), st) or held
            continue
        if not g["participant"]:
            continue
        if st.get("state") == "reverting" and st.get("hold") and st.get("run") and st["run"] != r.get("id"):
            st["state"], st["pending"] = "", ""           # откат хода, сменившегося другим: дальше — по фактам
            gw_set(c, g["slot"], st)
            continue
        if st.get("state") == "revert_failed" and st.get("run") and st["run"] != r.get("id"):
            st["state"], st["error"] = "", ""             # итог отката — только о последнем ходе
            gw_set(c, g["slot"], st)
            continue
        if st.get("state") == "reverting" and not st.get("pending") and silent(c, st, g):
            st["error"] = why_rec(REVERT_NO_ANSWER)       # откат сдан в сессию, ответа нет — «откат не удался»
            out.merge(outside_ack(c, g["slot"], st, "revert_failed", was="reverting"))
            continue
        if st.get("state") in IN_FLIGHT and silent(c, st, g):
            if not leads(st, r):
                st["state"] = ""
                gw_set(c, g["slot"], st)
                log.info("набор: шлюз слота %s не ответил на шаг хода, который его больше не ведёт, — шаг снят",
                         g["slot"])
                continue
            st["error"] = why_rec(NO_ANSWER)
            out.merge(outside_ack(c, g["slot"], st, "failed", NO_ANSWER))
            continue
        if _away(st):
            held = True                                   # шаг в пути или сданный возврат любого вида — по одному
    for g in rows:
        if not g["participant"]:
            continue
        slot = int(g["slot"])
        st = gw(c, slot)
        ver = parse_version(g["version"])
        # удержание последнего хода доводится своим словом (фиксация или откат хода), не возвратом
        own_hold = bool(st.get("hold") and st.get("run") and st["run"] == r.get("id"))
        if not own_hold and want is not None and _down(g, st, want, ver):
            # раньше фиксации чужого удержания: оно и есть источник возврата у шлюза
            if not held and _ready(c, st, want):
                out.send.append(_back(c, g, st, want))
                held = True
            elif st.get("why") != "back" and st.get("next_at") and not st.get("final") and due(c, str(st["next_at"])):
                st["next_at"] = ""                        # срок прежнего догона — не о возврате, такт не держит
                gw_set(c, slot, st)
            continue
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
                st.pop("resent", None)                    # новая сдача — новое слово: её повтор даст свой срок
                gw_set(c, slot, st)
                out.send.append((slot, "upd_revert", {"id": st["id"], "to": st["prev"]}))
                out.live = True
                continue
            if r.get("state") == ROLLED_BACK and st.get("state") == "reverting" and st.get("pending") == "upd_revert" \
                    and ver is not None and ver == prev:
                st["state"], st["pending"] = "", ""       # несданный откат, а шлюз уже на прежней — слать нечего
            if st.get("state") in IN_FLIGHT + ("reverting", "lost"):
                continue
            if st["run"] != r.get("id"):                  # ход сменился другим, шлюз не посреди его шага
                out.send.append((slot, "upd_commit", {"id": st["id"]}))
                st["pending"] = "upd_commit"
                gw_set(c, slot, st)
                continue
            st["hold"] = False                            # откат этого хода сюда не дошёл — держать нечего
            gw_set(c, slot, st)
        if (st.get("state") == "reverting" and st.get("why") == "back" and st.get("pending") == "upd_revert"
                and want is not None and g["online"] and ver is not None):
            # несданный возврат, который больше не нужен (`_down` выше ложно: шлюз уже не новее выпуска набора —
            # цель сменилась, пока слово лежало): снять без слова, дальше — как у шлюза без команды
            st.update(state="", pending="", at=now_iso(c))
            gw_set(c, slot, st)
        if st.get("state") in IN_FLIGHT + ("reverting", "lost"):
            continue
        if want is None or ver is None:
            continue
        left = leftover(c, g, st, want.version)
        if left is not None:
            out.send.append(left)
            continue
        if ver >= want.version:                           # на выпуске набора (новее — ветка возврата выше)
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


def leftover(c: Ctx, g: Rec, st: Rec, top: tuple[int, ...]) -> Send | None:
    """Фиксация удержания, оставшегося у шлюза после неудавшегося отката: шлюз на связи, не посреди команды и не новее
    `top` — версии, до которой дошёл парк. Номер — тот, который шлюз знает (`kept`), а не номер записи: возврат вслед
    за сервером мог до шлюза не дойти. Нечего или рано — `None`."""
    ver = parse_version(g["version"])
    if not st.get("kept") or not g["participant"] or st.get("state") in IN_FLIGHT + ("reverting", "lost") \
            or ver is None or ver > top:
        return None
    st["pending"] = "upd_commit"
    gw_set(c, g["slot"], st)
    return (g["slot"], "upd_commit", {"id": st["kept"]})


def _unlisted(c: Ctx, rel: str) -> None:
    """Строка журнала раз на значение: выпуска набора `rel` нет в сохранённом списке — шлюзы вне хода не ведутся."""
    if rel != c.mem.unlisted and rel:
        log.warning("набор: выпуска %s нет в списке выпусков — шлюзы вне хода к нему не ведутся", rel)
    c.mem.unlisted = rel


def _down(g: Rec, st: Rec, want: Release, ver: tuple[int, ...] | None) -> bool:
    """Участник на связи новее выпуска набора и не посреди своей команды (возврат, ещё не сданный в
    сессию, — не «посреди»: его слово такт повторит). Шлюз не на связи — ничего, пока не выйдет."""
    if ver is None or ver <= want.version or not g["online"]:
        return False
    state = st.get("state")
    if state in IN_FLIGHT + ("lost",):
        return False
    return state != "reverting" or (st.get("why") == "back" and st.get("pending") == "upd_revert")


def _ready(c: Ctx, st: Rec, want: Release) -> bool:
    """Возврат слать сейчас: запись с итогом не берётся (самоповтора после «не вернулся» нет — только «🔁
    Повторить»), отказ «занят» ждёт своего срока."""
    if st.get("state") == "revert_failed":
        return False
    if st.get("state") == "reverted" and st.get("why") == "back" and st.get("target") == want.tag:
        return False
    return st.get("why") != "back" or due(c, str(st.get("next_at") or ""))


def _back(c: Ctx, g: Rec, st: Rec, want: Release) -> Send:
    """Команда возврата вслед за сервером и запись слота `reverting`. Номер — записи с удержанием (шлюз вернётся
    из него) или несданного возврата (повтор того же слова), иначе новый."""
    same = st.get("why") == "back" and st.get("target") == want.tag
    keep = bool(st.get("id")) and (bool(st.get("hold")) or (same and st.get("state") == "reverting"))
    rec: Rec = {"id": str(st["id"]) if keep else new_id(), "run": "", "target": want.tag,
                "prev": v_(g["version"]) if g["version"] else "", "state": "reverting", "step": "", "error": "",
                "why": "back", "hold": False, "at": now_iso(c), "digest": "", "pending": "upd_revert",
                "tries": int(st.get("tries") or 0) if same else 0, "next_at": "", "final": False}
    if st.get("hold") or st.get("kept"):
        rec["kept"] = st.get("kept") or st["id"]          # не вернётся — прежнее у него останется
    gw_set(c, g["slot"], rec)
    log.info("набор: шлюз слота %s новее выпуска набора — возврат на %s", g["slot"], want.tag)
    return (g["slot"], "upd_revert", {"id": rec["id"], "to": want.tag})


def delivered(c: Ctx, slot: int, what: str, body: Rec) -> bool:
    """Слово сдано в сессию: фиксация снимает удержание, откат больше не ждёт повтора. Ответ — снято ли удержание:
    тогда шлюзу, отставшему от выпуска набора, пора догон, и такт будится."""
    with c.mem.lock:
        st = gw(c, slot)
        led = what == "upd_commit" and not st.get("hold") and st.get("kept") or st.get("id")
        if not st or str(body.get("id") or "") != led or st.get("pending") != what:
            return False
        st["pending"] = ""
        if what == "upd_commit":
            unhold(st, back=True)
            if st.get("state") == "revert_failed":        # возвращаться больше не на что — и итог ни о чём
                st["state"], st["error"] = "", ""
            # ответа у фиксации нет: приветствие повторит её один раз
            st["commit_said"], st["committed"] = led, True
        gw_set(c, slot, st)
        return what == "upd_commit"


__all__ = ["away", "delivered", "heading", "holding", "in_flight", "leads", "leftover", "needs_tick", "outside"]
