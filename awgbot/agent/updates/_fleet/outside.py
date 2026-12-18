"""outside.py — шлюзы вне хода: приветствие, удержание прошлого хода, догон и следование, повторы.

Вне хода набор ведётся по выпуску набора — версии сервера из сохранённого списка (её в списке нет — выпуск, удалённый с
GitHub, сервер на нём по базе хотфикса — шлюзов не ведём, строка журнала раз на значение): шлюз-участник ниже неё
получает команду — догон (пропустил ход, выпуск которого стоит) или следование (сервер сменил версию сам: ручное
обновление). Версия парка — версия сервера, и ведение идёт в обе стороны: участник на связи новее выпуска набора (сервер
вернулся откатом по снимку) получает `upd_revert{to}` — номер записи с удержанием, иначе новый; запись `reverting`,
`why=back`. Намерение отдельно не хранится: факт «на связи и новее выпуска набора» судит такт, его будит приветствие.
Ветка стоит раньше фиксации чужого удержания: возвращённая база несёт удержание хода, которого уже нет, а `upd_commit`
снял бы у шлюза источник возврата. Итог возврата — что раньше: ответ `reverted` или приветствие версией цели; не
вернулся — слово администратору, самоповтора нет (до «🔁 Повторить» у шлюза); отказ «занят своей командой» итогом не
считается — повтор по срокам догона. По одному, резервные первыми, как в ходе: пока шлюз посреди своей команды (шаг в
пути или сданный в сессию возврат — вслед за сервером или из удержания после отката хода), новых не начинаем — на связи
он или нет: сессия рвётся ровно тогда, когда установщик шлюза останавливает его агент. Без сессии очередь держится не
дольше `LOST_AFTER_S` от обрыва (отметка `off_since`); по сроку — отметка `freed`, команду получает следующий, а шлюз,
вернувшись, сдаёт свой ответ, как прежде. То же суждение (`holding`) держит и ход, начатый, пока шлюз посреди своей
команды вне хода: ни команды хода другому шлюзу, ни ступени сервера до его ответа или до срока; будильник закрытия
сессии (`away`), надобность такта и порт довоза I1 (`in_flight`, со сроком — запись с `freed` не держит) — по нему же.
После неудавшегося отката набор стоит до «🔁 Повторить»: новых команд нет (приветствие повторяет лишь сданное вне хода
слово), обрывы и сроки не отмечаются — шлюз посреди своей команды держит довоз I1 до ответа или «🔁 Повторить».
Пока идёт установка — новых тоже не начинаем. Исключение — сам возврат из удержания после отката хода: его шлюз получает
сразу, как вышел на связь, никого не ожидая (путь к доказанному состоянию без сети, как шаги отката хода, — так же в
4.2.0); сданный — держит очередь, как любая команда. Удержание прошлого хода доводится тем же путём: фиксация —
`upd_commit`, откат — `upd_revert`; удержание хода, сменившегося другим, — `upd_commit` по номеру той команды. Неудачный
догон набор не откатывает: повторы через 30 мин, 2 ч, 6 ч (±40 %), после последнего — «повторов больше нет».

Ответ шлюза, вернувшегося посреди своей команды, — только его `upd_ack`: сервер не выводит «done» из версии в
приветствии; команду, которую шлюз мог не получить («sent»), он повторяет тем же номером — и в идущем ходе: команда вне
хода ведёт к версии, на которой сервер стоял, когда её дали (не выше цели хода), её повтор безопасен, а запись `sent`
держит ход до её итога (сброс отпустил бы ход, и команда хода тому же шлюзу, занятому ею, получила бы «занят» — откат
всего хода). Шаг хода повторяется, только пока его ход — последний и идёт или зафиксирован; шаг хода, который его больше
не ведёт (ход в откате, откачен, откат не удался, сменился другим), сбрасывается: шлюз не ставит выпуск, от которого
парк отказался, а дальше ведёт такт по фактам — удержание в записи остаётся (шлюз успел обновиться — откат из него,
ход сменился — фиксация, на прежней версии — снять). Сданный в сессию возврат — вслед за сервером или откат удержания
последнего хода (в откате или после него) — приветствие повторяет тем же номером (шлюз повтор второго возврата не
запустит, а на повтор после возврата ответит `reverted`); откат удержания другого хода не повторяется. Срок ответа у
всех трёх повторов — от повтора, один раз на слово (`resent`; новая сдача слова на прежней записи отметку снимает):
повтор, возможно, первое слово, которое шлюз получит, а вернувшемуся после срока `silent` дал бы минуту — занятому
шлюзу ложное «не обновился», в ходе — откат всего хода. Остаток: повтор тоже не дошёл, шлюз вернулся позже срока от
него и снова не ответил за минуту — прежний исход (два обрыва подряд и медленный шлюз; бессрочное продление хуже). Шлюз
на связи, молчащий на команду (`common.silent`), — её неудача; молчащий на откат удержания, сданный в сессию после хода,
— «откат не удался»: удержание снято, дальше — обычное ведение вне хода (удержание хода, сменившегося другим, этим не
судится: сначала `upd_commit`, как в 4.2.0, запись закроет такт после его сдачи). «Откат не удался» вне хода — по сроку
или ответом шлюза — администратору говорится одним словом на команду: на переходе записи в `revert_failed` и только о
последнем ходе (новый ход к тому же выпуску мог пройти — «не вернулся» было бы ложной тревогой); поздний ответ после
суждения по сроку уточняет причину в записи, второго слова нет (4.2.0 молчал в обоих случаях). Наставший срок повтора у
шлюза на выпуске набора или новее его снимается: повторять нечего, а несданный срок держал бы такт.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.updates import _aim as aim
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet import plan
from awgbot.agent.updates._fleet.common import (FAILURES, IN_FLIGHT, LOST_AFTER_S, NO_ANSWER, REVERT_NO_ANSWER, Emit,
                                                Out, Rec, Send, after, due, new_id, now_iso, rec_reason, silent, since,
                                                upd_body, v_, why_rec)
from awgbot.agent.updates._fleet.state import gw, gw_set, run
from awgbot.agent.updates.github.release import Release, parse_version, plain
from awgbot.agent.updates.model import Reason
from awgbot.agent.updates.store import ACTIVE_RUN, DONE, ROLLBACK_FAILED, ROLLED_BACK, ROLLING_BACK, RUNNING
from awgbot.common.backoff import jitter
from awgbot.proto import events as ev
from awgbot.proto.types import OS_TEXT_MAX, sys_text

log = logging.getLogger("awgbot.agent.updates")

RETRY_S: Final = (30 * 60, 2 * 3600, 6 * 3600)
RETRY_JITTER: Final = 0.4
RETRY_MAX: Final = len(RETRY_S)


def hello(c: Ctx, slot: int, version: str) -> Out:
    """Шлюз вышел на связь (`version` — его выпуск по приветствию): команда, которую он мог не получить, — снова тем же
    номером (`send` — слова в эту же сессию) — и команда вне хода в идущем ходе (ход ждёт её итога); шаг хода — пока
    его ход последний и идёт или зафиксирован, иначе сбрасывается (дальше ведёт такт); пропавший посреди шага ждёт
    своего ответа (`live` — пропавший шлюз хода вернулся: слово хода дополняется). Возврат вслед за сервером, на чью
    цель шлюз вышел версией, — итог раньше ответа (событие в `emits`). Сданный возврат — вслед за сервером или откат
    удержания последнего хода (в откате или после него) — снова тем же номером. Срок ответа на повтор — от него, один
    раз на слово (`_resent`)."""
    with c.mem.lock:
        out = Out()
        st = gw(c, slot)
        if not st:
            return out
        if st.get("state") == "reverting" and st.get("why") == "back":
            have, aim_ = parse_version(version), parse_version(str(st.get("target") or ""))
            if have is not None and aim_ is not None and have <= aim_:
                out.merge(outside_ack(c, slot, st, "reverted", was="reverting", version=version))
            elif st.get("pending") != "upd_revert":
                # сданное слово могло не дойти (сессия оборвалась после сдачи) — тот же номер: шлюз повтор второго
                # возврата не запустит. Несданное шлёт такт, которого будит это же приветствие, — не дважды
                if _resent(c, st):
                    gw_set(c, slot, st)
                out.send.append((slot, "upd_revert", {"id": st["id"], "to": st["target"]}))
        r = run(c)
        if st.get("state") == "reverting" and st.get("why") != "back" and not st.get("pending") and st.get("run") \
                and st["run"] == r.get("id") and r.get("state") in (ROLLING_BACK, ROLLED_BACK):
            # сданный откат удержания последнего хода мог не дойти — тот же номер; откат удержания другого хода не
            # повторяется: вернул бы шлюз к версии до давнего хода
            if _resent(c, st):
                gw_set(c, slot, st)
            out.send.append((slot, "upd_revert", {"id": st["id"], "to": st.get("prev") or r.get("prev")}))
        active = r.get("state") in ACTIVE_RUN
        mine = active and bool(st.get("run")) and st.get("run") == r.get("id")
        changed = False
        if st.get("state") == "lost":
            st["state"] = st.pop("lost_from", "") or "accepted"
            st["at"], changed = now_iso(c), True
            out.live = mine
        if st.get("state") == "sent":
            if st.get("run") and not (st["run"] == r.get("id") and r.get("state") in (RUNNING, DONE)):
                st["state"], changed = "", True           # шаг хода, который его больше не ведёт, — ведёт такт
            else:
                changed = _resent(c, st) or changed
                out.send.append((slot, "upd", upd_body(st)))
        if st.get("state") == "done" and not st.get("run"):
            if parse_version(version) != parse_version(str(st.get("target") or "")):
                st["state"], changed = "", True           # вышел на связь не той версией — решит ведение вне хода
        if st.get("off_since") or st.get("freed"):
            st["off_since"], changed = "", True
            st.pop("freed", None)
        if changed:
            gw_set(c, slot, st)
        return out


def _resent(c: Ctx, st: Rec) -> bool:
    """Срок ответа на слово, которое приветствие повторяет тем же номером: повтор, возможно, первое слово, которое шлюз
    получит, — срок от него, но один раз на слово (`resent`): у сессии, рвущейся чаще срока, итог откладывается не
    больше чем на срок, дальше минуту вернувшемуся даёт `silent`. Изменил запись — `True` (запись не сохранена)."""
    if st.get("resent") == st.get("id"):
        return False
    st["at"], st["resent"] = now_iso(c), st.get("id")
    return True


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
        # удержание хода, сменившегося другим, сначала фиксируется (`upd_commit` ниже), как в 4.2.0
        moved = bool(st.get("hold") and st.get("run") and st["run"] != r.get("id"))
        if st.get("state") == "reverting" and not st.get("pending") and not moved and silent(c, st, g):
            st["error"] = why_rec(REVERT_NO_ANSWER)       # откат сдан в сессию, ответа нет — «откат не удался»
            out.merge(outside_ack(c, g["slot"], st, "revert_failed", was="reverting"))
            continue
        if st.get("state") in IN_FLIGHT and silent(c, st, g):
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
            if st["run"] != r.get("id"):
                out.send.append((slot, "upd_commit", {"id": st["id"]}))
                st["pending"] = "upd_commit"
                gw_set(c, slot, st)
                continue
            if st.get("state") in IN_FLIGHT + ("reverting", "lost"):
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
    gw_set(c, g["slot"], rec)
    log.info("набор: шлюз слота %s новее выпуска набора — возврат на %s", g["slot"], want.tag)
    return (g["slot"], "upd_revert", {"id": rec["id"], "to": want.tag})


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


def outside_ack(c: Ctx, slot: int, st: Rec, state: str, reason: Reason | None = None, was: str = "",
                version: str = "") -> Out:
    """Итог команды вне хода: догнал или последовал — событие; не удалось — повтор по сроку или «повторов
    больше нет»; откат доведён — удержание снято; откат не удался — удержание снято и слово администратору
    (`was` — состояние записи до суждения: слово — только на переходе в `revert_failed`; `version` — версия шлюза
    из ответа или приветствия)."""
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
    elif state in ("reverted", "revert_failed") and st.get("why") == "back":
        out.emits += _back_ack(c, slot, st, state, was, place, base, version)
    elif state in ("reverted", "revert_failed"):
        st["state"], st["hold"] = state, False
        gw_set(c, slot, st)
        r = run(c)
        if state == "revert_failed" and was != "revert_failed" and st.get("run") and st["run"] == r.get("id"):
            out.emits.append(_not_back(slot, place, st, r))
    return out


def _back_ack(c: Ctx, slot: int, st: Rec, state: str, was: str, place: dict[str, object],
              base: dict[str, object], version: str = "") -> list[Emit]:
    """Итог возврата вслед за сервером: вернулся — «последовал вниз»; не вернулся — слово администратору; оба —
    одним словом на переходе записи (второй ответ или приветствие после ответа молчат). «Занят своей командой» — не
    итог: повтор по срокам догона, без слова. Вернулся ниже цели (источник — снимок старше её) — без слова: запись
    свободна, до цели шлюз доведёт обычный догон ближайшего такта. Итог снимает и несданное слово (`pending`): слать
    больше нечего, а отметка держала бы такт впустую."""
    have, aim_ = parse_version(version), parse_version(str(st.get("target") or ""))
    if state == "reverted" and have is not None and aim_ is not None and have < aim_:
        st.update(state="", hold=False, tries=0, next_at="", final=False, pending="")
        gw_set(c, slot, st)
        log.info("набор: шлюз слота %s вернулся на v%s ниже цели %s — доведу догоном", slot, plain(version),
                 st.get("target"))
        return []
    why = rec_reason(st.get("error"))
    if state == "revert_failed" and why is not None and why.why == "gateway" and why.code == "busy":
        tries = int(st.get("tries") or 0) + 1
        st.update(state="", tries=tries, final=False, pending="",
                  next_at=after(c, int(jitter(RETRY_S[min(tries, RETRY_MAX) - 1], RETRY_JITTER))))
        gw_set(c, slot, st)
        log.info("набор: шлюз слота %s занят своей командой — возврат повторю по сроку", slot)
        return []
    st.update(state=state, hold=False, tries=0, next_at="", final=False, pending="")
    gw_set(c, slot, st)
    if was == state:
        return []
    if state == "reverted":
        return [Emit(ev.evt_gateway_followed, "down", base)]
    why = why or Reason(why="gateway")
    fields: dict[str, object] = {"slot": place, "version": plain(str(st.get("prev") or "")), "reason": why.why}
    if fields["version"] == "":
        return []                                         # на чём шлюз остался, не узнать — кнопке вести некуда
    target = plain(str(st.get("target") or ""))
    if target:
        fields["prev"] = target
    if why.code:
        fields["code"] = why.code
    if why.detail:
        fields["os"] = sys_text(why.detail, OS_TEXT_MAX)
    log.warning("набор: шлюз слота %s не вернулся с v%s на v%s вслед за сервером — %s", slot, fields["version"],
                target or "?", why.why + (f":{why.code}" if why.code else ""))
    return [Emit(ev.evt_gateway_revert_failed, "back", fields)]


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
    return Emit(ev.evt_gateway_revert_failed, "run", fields)


__all__ = ["away", "delivered", "heading", "hello", "holding", "in_flight", "needs_tick", "outside", "outside_ack",
           "ref"]
