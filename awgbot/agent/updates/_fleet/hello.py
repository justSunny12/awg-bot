"""hello.py — шлюз вышел на связь: повтор слова, которое он мог не получить, судьба шага хода, который его больше не
ведёт.

Ответ шлюза, вернувшегося посреди своей команды, — только его `upd_ack`: сервер не выводит «done» из версии в
приветствии; команду, которую шлюз мог не получить («sent»), он повторяет тем же номером — и в идущем ходе: команда вне
хода ведёт к версии, на которой сервер стоял, когда её дали (не выше цели хода), её повтор безопасен, а запись `sent`
держит ход до её итога (сброс отпустил бы ход, и команда хода тому же шлюзу, занятому ею, получила бы «занят» — откат
всего хода). Шаг хода повторяется, только пока его ход — последний и идёт или зафиксирован (`outside.leads`); шаг хода,
который его больше не ведёт (ход в откате, откачен, откат не удался, сменился другим), не повторяется никогда: шлюз не
ставит выпуск, от которого парк отказался. Дальше — по тому, пропадал ли шлюз. Не было его дольше `LOST_AFTER_S` (запись
пришла из `lost` или несёт `freed`) — шаг сбрасывается: до `accepted` шлюз столько не идёт — слова он не получил либо
ответы уже в его очереди; ведёт такт по фактам, удержание в записи остаётся (шлюз успел обновиться — откат из него, ход
сменился — фиксация, на прежней версии — снять). Не пропадал (сессия мигнула) — запись не трогается: слово сдано в живую
сессию, шлюз им занят (проверки до `accepted` идут минуты), и сброс отпустил бы очередь и новый ход к занятому шлюзу —
«занят» и откат всего хода; ждём ответа обычным сроком от команды. Остаток: шлюз, выключенный посреди проверок дольше
`LOST_AFTER_S` и включённый, когда ход уже повторили, — запись сброшена, а он доделывает прежнее. Сданный в сессию
возврат — вслед за сервером или откат удержания последнего хода (в откате или после него) — приветствие повторяет тем же
номером (шлюз повтор второго возврата не запустит, а на повтор после возврата ответит `reverted`); откат удержания
другого хода не повторяется. Срок ответа у всех трёх повторов — от повтора, один раз на слово (`resent`; новая сдача
слова на прежней записи отметку снимает): повтор, возможно, первое слово, которое шлюз получит, а вернувшемуся после
срока `silent` дал бы минуту — занятому шлюзу ложное «не обновился», в ходе — откат всего хода. Остаток: повтор тоже не
дошёл, шлюз вернулся позже срока от него и снова не ответил за минуту — прежний исход (два обрыва подряд и медленный
шлюз; бессрочное продление хуже).
"""
from __future__ import annotations

from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet.common import Out, Rec, now_iso, upd_body
from awgbot.agent.updates._fleet.outcome import outside_ack
from awgbot.agent.updates._fleet.outside import leads
from awgbot.agent.updates._fleet.state import gw, gw_set, run
from awgbot.agent.updates.github.release import parse_version
from awgbot.agent.updates.store import ACTIVE_RUN, ROLLED_BACK, ROLLING_BACK


def hello(c: Ctx, slot: int, version: str) -> Out:
    """Шлюз вышел на связь (`version` — его выпуск по приветствию): команда, которую он мог не получить, — снова тем же
    номером (`send` — слова в эту же сессию) — и команда вне хода в идущем ходе (ход ждёт её итога); шаг хода — пока
    его ход последний и идёт или зафиксирован, иначе не повторяется: пропадавшему — сброс (дальше ведёт такт), не
    пропадавшего ждём; пропавший посреди шага ждёт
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
        gone = st.get("state") == "lost" or bool(st.get("freed"))      # шлюза не было дольше срока
        if st.get("state") == "lost":
            st["state"] = st.pop("lost_from", "") or "accepted"
            st["at"], changed = now_iso(c), True
            out.live = mine
        if st.get("state") == "sent":
            if leads(st, r):
                changed = _resent(c, st) or changed
                out.send.append((slot, "upd", upd_body(st)))
            elif gone:
                st["state"], changed = "", True           # шаг хода, который его больше не ведёт, — ведёт такт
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


__all__ = ["hello"]
