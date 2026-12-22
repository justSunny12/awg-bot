"""outcome.py — итог команды вне хода: событие, повтор по сроку, «откат не удался».

Шлюз на связи, молчащий на команду (`common.silent`), — её неудача; молчащий на откат удержания, сданный в сессию после
хода, — «откат не удался»: удержание сервер больше не ведёт, дальше — обычное ведение вне хода; прежнее, оставшееся у
шлюза (`kept`), фиксируется, когда парк дойдёт до его версии, а пока шлюз новее сервера — лежит: это его источник
возврата (откат из удержания хода, сменившегося другим, этим не судится: запись снимает такт, а ответ шлюза «откат не
удался» — пустая запись без слова: шлюз новее выпуска набора вернёт ведение вслед за сервером, со словом и кнопкой).
«Откат не удался» вне хода — по сроку или ответом шлюза — администратору говорится одним словом на команду: на переходе
записи в `revert_failed` и только о последнем ходе (новый ход к тому же выпуску мог пройти — «не вернулся» было бы
ложной тревогой); поздний ответ после суждения по сроку уточняет причину в записи, второго слова нет (4.2.0 молчал в
обоих случаях). Неудачный догон набор не откатывает: повторы через 30 мин, 2 ч, 6 ч (±40 %), после последнего —
«повторов больше нет». «Занят» шлюз отвечает, когда ведёт другую команду или прождал свободы своей службы хоста весь
срок: на откат удержания это итог, как любая неудача; на возврат вслед за сервером — повтор по тем же срокам, после
последнего — тоже итог. Остаток: возврат вслед за сервером не дошёл и рассужен по сроку — номер у шлюза другой, и
фиксацию оставшегося он пропустит (два обрыва подряд).
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet import plan
from awgbot.agent.updates._fleet.common import FAILURES, Emit, Out, Rec, after, rec_reason, unhold
from awgbot.agent.updates._fleet.state import gw_set, run
from awgbot.agent.updates.github.release import parse_version, plain
from awgbot.agent.updates.model import Reason
from awgbot.common.backoff import jitter
from awgbot.proto import events as ev
from awgbot.proto.types import OS_TEXT_MAX, sys_text

log = logging.getLogger("awgbot.agent.updates")

RETRY_S: Final = (30 * 60, 2 * 3600, 6 * 3600)
RETRY_JITTER: Final = 0.4
RETRY_MAX: Final = len(RETRY_S)


def ref(c: Ctx, slot: int) -> tuple[dict[str, object], str] | None:
    """Поле-ссылка на слот и подпись места — одной строкой слота, без канала: ответ шлюза разбирается в потоке
    слушателя под замком набора, и служба хоста там не читается. Слота нет — `None`."""
    s = plan.slot_of(c, slot)
    if s is None:
        return None
    return {"id": int(slot), "name": str(s.name)}, str(s.label or "")


def _reason_fields(reason: Reason) -> dict[str, object]:
    """Причина для поля события; данные кода (`key` — версия при коде, `generation` — поколение AmneziaWG выпуска при
    коде `generation`) и текст системы — необязательные поля."""
    fields: dict[str, object] = {"reason": reason.why}
    if reason.code:
        fields["code"] = reason.code
    if reason.key:
        fields["key"] = reason.key
    if reason.code == "generation" and reason.n:
        fields["generation"] = reason.n
    if reason.detail:
        fields["os"] = sys_text(reason.detail, OS_TEXT_MAX)
    return fields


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
        fields: dict[str, object] = {**base, **_reason_fields(why), "tries": tries}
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
        r = run(c)
        last = bool(st.get("run")) and st["run"] == r.get("id")
        st["state"] = state
        unhold(st, back=state == "reverted")
        if state == "revert_failed" and not last:
            st["state"], st["error"] = "", ""             # итог отката — только о последнем ходе
        gw_set(c, slot, st)
        if state == "revert_failed" and was != "revert_failed" and last:
            out.emits.append(_not_back(slot, place, st, r))
    return out


def _back_ack(c: Ctx, slot: int, st: Rec, state: str, was: str, place: dict[str, object],
              base: dict[str, object], version: str = "") -> list[Emit]:
    """Итог возврата вслед за сервером: вернулся — «последовал вниз»; не вернулся — слово администратору; оба — одним
    словом на переходе записи (второй ответ или приветствие после ответа молчат). «Занят» — ещё не итог: повтор по
    срокам догона, без слова, не больше `RETRY_MAX` раз подряд; дальше — «не вернулся» с этой причиной. Вернулся ниже
    цели (источник — снимок старше её) — без слова: запись свободна, до цели шлюз доведёт обычный догон ближайшего
    такта. Итог снимает и несданное слово (`pending`): слать больше нечего, а отметка держала бы такт впустую."""
    have, aim_ = parse_version(version), parse_version(str(st.get("target") or ""))
    if state == "reverted" and have is not None and aim_ is not None and have < aim_:
        st.update(state="", tries=0, next_at="", final=False, pending="")
        unhold(st, back=True)
        gw_set(c, slot, st)
        log.info("набор: шлюз слота %s вернулся на v%s ниже цели %s — доведу догоном", slot, plain(version),
                 st.get("target"))
        return []
    why = rec_reason(st.get("error"))
    if st.get("kept") and not (why is not None and why.code == "busy" and why.key):
        st["kept"] = st["id"]                             # шлюз номер записал; занятый своей командой — нет
    if state == "revert_failed" and why is not None and why.why == "gateway" and why.code == "busy":
        if st.get("busy_said") == st.get("id"):           # второй ответ на то же слово: за него уже посчитано
            st["state"] = ""
            gw_set(c, slot, st)
            return []
        tries = int(st.get("tries") or 0) + 1
        if tries <= RETRY_MAX:
            st.update(state="", tries=tries, final=False, pending="", busy_said=st.get("id"),
                      next_at=after(c, int(jitter(RETRY_S[tries - 1], RETRY_JITTER))))
            gw_set(c, slot, st)
            log.info("набор: шлюз слота %s занят — возврат повторю по сроку", slot)
            return []
    st.update(state=state, tries=0, next_at="", final=False, pending="")
    unhold(st, back=state == "reverted")
    gw_set(c, slot, st)
    if was == state:
        return []
    if state == "reverted":
        return [Emit(ev.evt_gateway_followed, "down", base)]
    why = why or Reason(why="gateway")
    fields: dict[str, object] = {"slot": place, "version": plain(str(st.get("prev") or "")), **_reason_fields(why)}
    if fields["version"] == "":
        return []                                         # на чём шлюз остался, не узнать — кнопке вести некуда
    target = plain(str(st.get("target") or ""))
    if target:
        fields["prev"] = target
    log.warning("набор: шлюз слота %s не вернулся с v%s на v%s вслед за сервером — %s", slot, fields["version"],
                target or "?", why.why + (f":{why.code}" if why.code else ""))
    return [Emit(ev.evt_gateway_revert_failed, "back", fields)]


def _not_back(slot: int, place: dict[str, object], st: Rec, r: Rec) -> Emit:
    """Шлюз не вернулся на прежнюю версию после хода: слово администратору и строка журнала службы (журнал
    читает и эксплуатант без чата). Ответ без причины записью уже назван `gateway` (`order.ack`); `or` — для
    записи с неразборной причиной: «шлюз ответил неудачей» без кода (код `revert_failed` повторял бы состояние)."""
    why = rec_reason(st.get("error")) or Reason(why="gateway")
    fields: dict[str, object] = {"slot": place, "version": plain(str(r.get("tag") or "")), **_reason_fields(why)}
    prev = plain(str(st.get("prev") or ""))
    if prev:
        fields["prev"] = prev
    log.warning("набор: шлюз слота %s не вернулся на v%s после отмены хода до v%s — %s", slot, prev or "?",
                fields["version"], why.why + (f":{why.code}" if why.code else ""))
    return Emit(ev.evt_gateway_revert_failed, "run", fields)


__all__ = ["RETRY_JITTER", "RETRY_MAX", "RETRY_S", "outside_ack", "ref"]
