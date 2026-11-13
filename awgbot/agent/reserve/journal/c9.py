"""
c9.py — часть пакета journal (см. __init__): «вернуть без резерва» (С9) —
правки бота на резерве хвостом.

Основа взяла эпоху сама (`reserve_c9_arm`; отметка прошлого эпизода другой эпохи
заменяется): события бота на резерве эпохи, которую она сменила, приходят его
же записями (живой гость при встрече или возврате; его журнал данных с диска
резерва — резерв шлёт сам) и перебазируются здесь при получении
(`reserve_c9_tail_in`, подтверждение — `jack`); записи запечатаны прежним `K` —
он отложен в отметке `rsv_c9`. Какие правки жду (эпоха и `upto`), основа
говорит в `st.jrn.mine.c9`: гостя у резерва нет — его журнал с диска шлёт
сам резерв (c9deliver), а нет журнала — слово `jc9none`, по которому отметка
снимается фактом (`reserve_c9_none_in`). Пока ждём эти правки
(`rsv_out.await_merge`) — обновление отказывает (tail
`reserve_refuse_update_if_waiting`, сторож терминала — `c9_wait_raw` в tail).
Спорное решает общее правило переноса (rsvjrn.rebase: позднее решение главнее —
правка гостя позже решения здесь ложится поверх, иначе заменена), разбора
человеком нет; что заменено, копится в отметке (`rsv_c9.disputed`, записи с
`won`). Итог — одно уведомление (Т-Ж5 или сводное с заменённым) после возврата
или снятия отметки фактом (`reserve_c9_notes`); перенос, строки и уведомления —
общие с хвостом (tail). Гость, остановленный `back` основы дома, не перенёс хвост
из открытия — число его записей в отметке (`unmoved`, handover
`_released_unmoved_home`): строкой в итоге, а без итога — отдельным уведомлением.
"""
from __future__ import annotations

import json

from awgbot.agent.kernel import state as _state

from awgbot.agent.kernel.transit import Notification
from awgbot.agent.reserve.journal import gjdisk
from awgbot.agent.reserve.journal.handover import unmoved_count
from awgbot.agent.reserve.journal.tail import DISPUTED_MAX
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
HOSTING: Any = None                                 # awgbot.domain.services.reserve.state.HOSTING
timeutil: Any = None                                # awgbot.util.timeutil
event: Any = None                                   # awgbot.util.rsvjrn.event — в момент вызова
ReserveC9Mixin: Any = None                          # прежний класс-примесь: собирает прежний путь


PREV_MAX = 3                      # сводок заменённых отметок, ждущих слова, — последние столько


def reserve_c9_arm(self, guest_e: int, point: int | None = None) -> None:
    """Эпоха гостя guest_e взята без его released (роль эпохи, рычаг) — отметка С9 под
    неё, одним правилом для всех мест заведения. Отметка той же эпохи — на месте (повтор
    такта, рычаг после сверки роли: перенесённое не сбрасывать); другой эпохи — прошлый
    эпизод, не снятый фактом: заменяется (момент, F/upto — по новой точке взятия), иначе
    правки нового гостя ушли бы в jstale. Правки гостя прошлой эпохи, не пришедшие
    хвостом, больше не жду — как при «не ждать»; новое ожидание покажет плашка карточки. `point` —
    после какого номера жду его правки, если не после точки взятия эпохи (journal/gjdisk).
    Сводка заменённой (перенесено, заменено, непереданный хвост из открытия) уходит в новую
    отметку (`prev`) той же записью: заводят отметку места без канала уведомлений (сверка роли),
    скажут её ближайший итог или такт дома (`reserve_c9_prev_take`)."""
    c9 = self.rsv_get("rsv_c9")
    try:
        same = bool(c9) and int(c9.get("e")) == int(guest_e)
    except (TypeError, ValueError):
        same = False                                      # порченая отметка — не эта эпоха
    if same:
        return
    if c9:
        log.warning("резерв: отметка С9 прошлого эпизода (эпоха %s) заменена на эпоху %s — правки бота на «%s» "
                    "эпохи %s после %s больше не жду (перенесено %s)", c9.get("e"), guest_e, self.reserve_peer_name(),
                    c9.get("e"), c9.get("upto"), c9.get("moved") or 0)
    self.reserve_c9_start(guest_e, point, prev=_c9_unsaid(c9) if c9 else [])

def reserve_c9_start(self, guest_e: int, point: int | None = None, prev: list[dict] | None = None) -> None:
    """Основа взяла эпоху без резерва: события бота на резерве эпохи guest_e после моей
    точки взятия эпохи — хвост; они придут его же записями (живой гость при встрече или
    возврате, журнал данных гостя с диска резерва — резерв шлёт сам) и перебазируются
    здесь при получении. `prev` — несказанные сводки отметок, которые эта заменяет."""
    fork = int(self.db.jrn_meta()["fork_i"]) if point is None else int(point)
    # записи гостя запечатаны прежним K — он здесь ещё сменится (снятый вебхук, новый пакет): открывать ими;
    # at_ts — момент заведения для срока «не ждать?» карточки (c9wait), at — то же строкой для диагностики
    now = timeutil.now()
    rec = {"e": int(guest_e), "F": fork, "upto": fork, "moved": 0, "disputed": [], "total": 0,
           "at": timeutil.to_iso(now), "at_ts": now.timestamp(), "k": self.reserve_k().hex()}
    if prev:
        rec["prev"] = list(prev)
    self.rsv_put("rsv_c9", rec)
    log.warning("резерв: правки бота на «%s» эпохи %s после %s — хвостом при встрече", self.reserve_peer_name(),
                guest_e, fork)

def _c9_said(c9: dict) -> dict | None:
    """Что сказала бы сводка отметки при снятии: перенесено, спорное, непереданный хвост из
    открытия; сказать нечего — None."""
    try:
        s = {"e": int(c9.get("e") or 0), "moved": int(c9.get("moved") or 0),
             "disputed": [d for d in (c9.get("disputed") or []) if isinstance(d, dict)][:DISPUTED_MAX],
             "total": int(c9.get("total") or 0), "unmoved": unmoved_count(c9.get("unmoved"))}
    except (TypeError, ValueError):
        return None                                       # порченая отметка — сказать нечего
    return s if s["moved"] or s["disputed"] or s["total"] or s["unmoved"] else None

def _c9_unsaid(c9: dict) -> list[dict]:
    """Несказанные сводки, которые уносит замена отметки: её прежние (`prev`) и её собственная."""
    chain = [p for p in (c9.get("prev") or []) if isinstance(p, dict)]
    own = _c9_said(c9)
    return (chain + ([own] if own else []))[-PREV_MAX:]

def _c9_summary_notes(self, s: dict) -> list[Notification]:
    """Сводка одной отметки (Т-Ж5 — событием, или сводное с заменённым), с непереданным хвостом из открытия."""
    return self._tail_notes("c9", int(s.get("moved") or 0), list(s.get("disputed") or []), int(s.get("total") or 0),
                            unmoved=s.get("unmoved"))

def _c9_prev_notes(self, c9: dict) -> list[Notification]:
    """Сводки заменённых отметок, которые несёт `c9` (`prev`), — по порядку, старшие первыми."""
    out: list[Notification] = []
    for p in c9.get("prev") or []:
        if isinstance(p, dict):
            out += self._c9_summary_notes(p)
    return out

def reserve_c9_prev_take(self) -> list[Notification]:
    """Сводки заменённых отметок, ждущие слова, — сейчас; из отметки — прочь (до слов, как у
    снятия: `reserve_c9_notes`). Нынешнюю отметку не трогает."""
    c9 = self.rsv_get("rsv_c9")
    if getattr(self, "guest", False) or not c9 or not c9.get("prev"):
        return []
    self.rsv_update("rsv_c9", prev=None)
    return self._c9_prev_notes(c9)

def reserve_c9_st_part(self, meta: dict) -> dict:
    """`st.jrn.mine.c9` — какие правки бота на резерве жду: эпоха гостя и что из неё уже
    перенесено (`upto`). Только пока держатель здесь: правки приходят хвостом С9 только
    держателю, следующему они легли бы событиями держателя (journal/follow)."""
    if getattr(self, "guest", False) or meta.get("role") != "holder" or meta.get("holder") != "self":
        return {}
    c9 = self.rsv_get("rsv_c9")
    try:
        return {"e": int(c9["e"]), "upto": int(c9.get("upto") or 0)} if c9 else {}
    except (KeyError, TypeError, ValueError):
        return {}

def _c9_home_without_lever(self) -> bool:
    out = self._out()
    return str(out.get("state") or "home") == "home" and not out.get("await_merge")

def reserve_c9_settle(self) -> list[Notification]:
    """Дома без рычага (срыв переезда после передачи бота, снятый зависший вебхук): отметку
    С9 роль эпохи заводит на случай живого гостя — его правки придут хвостом при встрече.
    Снимается фактом, что ждать их неоткуда: резерв живым словом, сказанным после моего
    перехода домой, гостя не несёт, и его журнал на диске не новее перенесённого (журнал
    новее резерв доставит сам — c9deliver, — отметка ждёт его, а не снимается). По
    одной лишь смене состояния — нет: гость за мёртвым линком мог жить и писать. Итог
    перенесённого — уведомление о переносе (`reserve_c9_notes`)."""
    if getattr(self, "guest", False) or not self.rsv_get("rsv_c9"):
        return []
    # сводки отметок, которые эта заменила, — окончательные: их эпизоды ждать нечего
    prev = self.reserve_c9_prev_take()
    self.reserve_c9_stamp()                               # отметка прежней версии без момента — отсчёт отсюда
    out = self._out()
    if not self._c9_home_without_lever():
        return prev                                       # рычаг: ждёт _tick_await_merge (или _forced_no_merge)
    peer = self.reserve_peer_state()
    if not self._peer_alive(peer) or str(peer.get("inn") or "idle") in HOSTING:
        return prev
    if peer.get("at_ts") is not None and out.get("at_ts") is not None:
        fresh = float(peer["at_ts"]) > float(out["at_ts"])
    else:
        fresh = str(peer.get("at") or "") > str(out.get("since") or "")
    if not fresh or self.reserve_disk_waiting():
        return prev
    c9 = self.rsv_get("rsv_c9")
    notes = self.reserve_c9_notes()                      # отметка снята — и только потом слово об этом в журнале
    log.info("резерв: «%s» на связи без моего гостя — правок бота на резерве эпохи %s после %s не будет, отметка "
             "С9 снята (перенесено %s)", self.reserve_peer_name(), c9.get("e"), int(c9.get("upto") or 0),
             int(c9.get("moved") or 0))
    return prev + notes

def reserve_c9_none_in(self, body: dict) -> list[tuple]:
    """`jc9none{e, last}` резерва: журнала моего бота эпохи e у него после last нет. Отметка
    той же эпохи, всё по last здесь уже перенесено и рычага нет — снять фактом (итог —
    уведомление о переносе). С рычагом отметку ведёт возврат; last дальше перенесённого — журнал ещё
    идёт (резерв видел мой upto раньше подтверждения) — ждать его."""
    if getattr(self, "guest", False):
        return []
    c9 = self.rsv_get("rsv_c9")
    try:
        e, last = int(body["e"]), int(body["last"])
        same = bool(c9) and int(c9.get("e")) == e
    except (KeyError, TypeError, ValueError):
        return []
    name = self.reserve_peer_name()
    if not same:
        log.info("резерв: «%s»: журнала бота эпохи %s у него нет — здесь такого ожидания нет, пропущено", name, e)
        return []
    if not self._c9_home_without_lever():
        log.info("резерв: «%s»: журнала бота эпохи %s у него нет — отметку С9 ведёт возврат", name, e)
        return []
    upto = int(c9.get("upto") or 0)
    if last > upto:
        log.info("резерв: «%s»: журнал бота эпохи %s у него по %s, здесь перенесено по %s — жду его",
                 name, e, last, upto)
        return []
    notes = self.reserve_c9_notes()                      # отметка снята — и только потом слово об этом в журнале
    log.info("резерв: «%s»: журнала бота эпохи %s после %s у него нет — правок больше не будет, отметка С9 снята "
             "(перенесено %s)", name, e, upto, int(c9.get("moved") or 0))
    return [("notify", notes)] if notes else []

def reserve_disk_waiting(self) -> bool:
    """Гостя у резерва нет, но его журнал на диске новее того, что здесь уже есть: в С9 —
    перенесённого хвостом (доставляет его резерв сам, c9deliver; отметка не снимается,
    пока он не дошёл), в следовании — применённого (возврат заберёт его, не «пусто»)."""
    keep = self.reserve_peer_state().get("jrn_keep") or {}
    try:
        gj_e, gj_last = int(keep.get("gj_e") or -1), int(keep.get("gj_last") or 0)
    except (TypeError, ValueError):
        return False
    c9 = self.rsv_get("rsv_c9")
    if c9:
        return gj_e == int(c9.get("e") or -2) and gj_last > int(c9.get("upto") or 0)
    if self.reserve_following():
        return gj_last > int(self.db.jrn_meta()["applied"])
    return False

def reserve_c9_tail_in(self, body: dict, c9: dict) -> list[tuple]:
    """Записи бота на резерве эпохи, которую я сменил: строго подряд после перенесённого —
    перенести (держатель — я), подтвердить ему; итог — к уведомлению после возврата."""
    line, e = str(body["line"]), int(body["e"])
    try:
        k = bytes.fromhex(str(c9["k"])) if c9.get("k") else self.reserve_k()   # ключ времени его эпохи
        evs = [event.open_event(k, r, line) for r in event.split(bytes.fromhex(str(body["blob"])))]
    except (ValueError, event.RecordError) as ex:
        log.warning("резерв: правки бота на «%s» не открылись: %s", self.reserve_peer_name(), ex)
        return []
    upto = int(c9.get("upto") or 0)
    evs = [ev for ev in evs if ev.i > upto and ev.e == e]
    if not evs:
        return [("send", "jack", {"line": line, "i": upto})]
    if [ev.i for ev in evs] != list(range(upto + 1, upto + 1 + len(evs))):
        return [("send", "jneed", {"line": line, "from": upto + 1})]
    before = self.db.jrn_last_i()
    now_ts = timeutil.now().timestamp()

    def mark(conn, rpt) -> None:
        raw = _state.get(conn, "rsv_c9")
        try:
            cur = json.loads(raw) if raw else {}
        except ValueError:
            cur = {}
        if not cur:
            return                                        # возврат уже снял ожидание — не воскрешать
        if evs[-1].i > int(cur.get("upto") or 0):
            cur["got_ts"] = now_ts                        # журнал идёт — «не ждать?» карточки ждёт (c9wait)
        cur.update(upto=max(int(cur.get("upto") or 0), evs[-1].i), moved=int(cur.get("moved") or 0) + rpt.moved,
                   total=int(cur.get("total") or 0) + len(rpt.disputed),
                   disputed=(list(cur.get("disputed") or []) + rpt.disputed)[:DISPUTED_MAX])
        _state.put(conn, "rsv_c9", json.dumps(cur, ensure_ascii=False))
        gjdisk.moved_put(conn, e, int(cur["upto"]))       # метка снимка переживёт снятие отметки С9
    try:
        rpt = self.db.jrn_rebase(evs, before_commit=mark, sender=not getattr(self, "guest", False),
                                 now=timeutil.now_iso())   # правки второй стороны; момент решения — не позже переноса
    except Exception as ex:                                # noqa: BLE001
        log.error("резерв: правки бота на «%s» не перенесены: %s", self.reserve_peer_name(), ex)
        return []
    self._tail_side_effects(before, report=True)   # правки гостя — в сводку Т-РУ5б и «проверь глазами»
    log.info("резерв: правки бота на «%s» %s…%s: перенесено %d, спорных %d, пропущено %d", self.reserve_peer_name(),
             evs[0].i, evs[-1].i, rpt.moved, len(rpt.disputed), rpt.skipped)
    if rpt.disputed:
        log.info("резерв: правки бота на «%s»: спорные: %s", self.reserve_peer_name(), rpt.disputed)
    return [("send", "jack", {"line": line, "i": evs[-1].i})]

def reserve_c9_notes(self) -> list[Notification]:
    """После возврата: одно уведомление по правкам бота на резерве, перенесённым сюда (Т-Ж5 или
    сводное с заменённым более поздними решениями); гость не перенёс хвост из открытия (`unmoved`
    отметки) — строкой в нём или, если сказать больше нечего, отдельным уведомлением. Перед ним —
    сводки отметок прошлых эпизодов, которые эта заменила и ещё не сказала (`prev`)."""
    c9 = self.rsv_get("rsv_c9")
    if not c9:
        return []
    self.rsv_put("rsv_c9", None)
    # сначала — сводки отметок, которые эта заменила; своя — с непереданным хвостом из открытия гостя
    return self._c9_prev_notes(c9) + self._c9_summary_notes(c9)
