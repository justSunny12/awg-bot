"""
tie.py — часть пакета quorum (см. __init__): ничья — громкая тревога обоим
админам и громкий отбой.

Ничья — v чётно, «да» = «нет» = v/2 без молчащих дольше T_tie. Кандидат
(правило `util/quorum/candidate`) шлёт Т-К5б своему админу и Т-К5в админу
спорного сервера в его роли (с кнопкой аварийного кода; окно кода открыто,
пока свой взгляд «не вижу»); лидер, у которого «да» ровно половина и столько
же «нет» по копиям `qview`, — Т-К5 своему админу поимённо. Одно сообщение на
эпизод каждому; ничьей нет ≥ `tie_clear_s` — Т-К6 тем же адресатам. Отметка
эпизода — `rsv_qlog.tie_cand` / `tie_lead`. Сказанная ничья, кончившаяся переездом,
закрывается фактом переезда Т-К6 с исходом «переехали»: машины ничьей на время
переезда сняты, и отметка иначе дожила бы до возврата. Факт — у кандидата приём
состоялся (`serving`/`releasing`), у лидера — его пользователи у резерва (`away`,
`returning`); шаги, с которых переезд ещё срывается (приём `taking`, передача
`leaving`), ничего не закрывают: сорвался — ничья продолжается тем же эпизодом
(отметка «сказано» в записи — ни отбоя, ни второй тревоги). Счёт отбоя — по машине
до её снятия: у лидера — последнего такта ничьей дома, у кандидата — последнего
такта перед приёмом (`_quo_ctie`).
"""
from __future__ import annotations

from awgbot.common import config

from awgbot.proto import events as ev
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
timeutil: Any = None                                # awgbot.util.timeutil
rn: Any = None                                      # awgbot.domain.notices.reserve — в момент вызова
ReserveQuorumTieMixin: Any = None                   # прежний класс-примесь: собирает прежний путь


def reserve_quorum_tie(self, c, now: float) -> list[tuple]:
    """Эпизод ничьей у кандидата: Т-К5б, Т-К5в, окно кода при своём «не вижу»."""
    from awgbot.agent.kernel.transit import Notification
    name = self.reserve_peer_name()
    since = _episode_iso(now, c.tie_since)
    see = [self._quorum_node_name(n, c.l) for n in c.see_nodes()]
    no = [self._quorum_node_name(n, c.l) for n in c.no_nodes()]
    info, said = self._quorum_tie_info(c)
    self.rsv_update("rsv_qlog", tie_cand={"episode": since, "told": True, "side": "cand", "l": c.l})
    to = self._quorum_peer_admin_to()
    notes = [Notification(tg_id=int(config.ADMIN_ID), force_sound=True, keyboard="quorum_tie_cand",
                          text=rn.quorum_tie_candidate(name, since, see, no, info, said, bool(to)),
                          kind=ev.evt_reserveQuorum_tie, variant="candidate")]
    notes += [Notification(tg_id=uid, force_sound=True, keyboard="peer_code",
                           text=rn.quorum_tie_peer(name, since, see, no, info, said),
                           kind=ev.evt_reserveQuorum_tie, variant="candidate") for uid in to]
    actions: list[tuple] = [("notify", notes)]
    if c.own == "uns" and not self.reserve_code_window()["open"]:
        actions += self.reserve_code_window_quiet(True)   # окно кода — пока свой взгляд «не вижу» и ничья длится
    log.warning("кворум: ничья о «%s» с %s — видят %s, не видят %s", name, since, see, no)
    return actions

def reserve_quorum_tie_over(self, c) -> list[tuple]:
    tie = dict(self.rsv_get("rsv_qlog").get("tie_cand") or {})
    if not tie.get("told"):
        return []
    outcome = "moved" if self.reserve_hosting() else "stayed"
    actions = self._quorum_tie_close(tie, len(c.see_nodes()), c.v, outcome)
    if self.reserve_code_window()["open"] and not self.__dict__.get("_quo_exec"):
        actions += self.reserve_code_window_quiet(False)
    return actions

def _quorum_tie_close(self, tie: dict, y: int, v: int, outcome: str) -> list[tuple]:
    """Отбой сказанной ничьей кандидата (Т-К6) обоим администраторам — тем же, кому ушла тревога."""
    from awgbot.agent.kernel.transit import Notification
    name = self.reserve_peer_name()
    self.rsv_update("rsv_qlog", tie_cand={**tie, "told": False, "over": timeutil.now_iso()})
    notes = [Notification(tg_id=int(config.ADMIN_ID), force_sound=True, text=rn.quorum_tie_over(name, y, v, outcome),
                          kind=ev.evt_reserveQuorum_tie_over, variant=outcome)]
    notes += [Notification(tg_id=uid, force_sound=True, text=rn.quorum_tie_over(name, y, v, outcome),
                           kind=ev.evt_reserveQuorum_tie_over, variant=outcome) for uid in self._quorum_peer_admin_to()]
    log.info("кворум: ничьей о «%s» больше нет — %s", name, outcome)
    return [("notify", notes)]

def reserve_quorum_tie_moved(self) -> list[tuple]:
    """Кандидат: пользователи спорного сервера здесь (приём состоялся) — сказанная ничья
    кончилась переездом. Отбой с исходом «переехали» — сейчас, один раз: машины кандидата,
    пока пользователи здесь, нет, и без этого отметка «сказано» доживала бы до возврата —
    тогда отбой пришёл бы о давно кончившемся эпизоде и с исходом «остались». Пока приём
    идёт (`taking`: код проверяется, процесс открытия работает), исход ещё не известен —
    отбоя нет, счёт машины запоминается до её снятия (этот же такт её снимет). Срыв приёма
    вернёт машину кандидата с отметкой «сказано» из записи — та же ничья. Счёта нет
    (перезапуск посреди приёма) — отметка снимается без уведомления, строкой журнала. Окно
    кода закрывает своё правило (`_quorum_code_settle`)."""
    tie = dict(self.rsv_get("rsv_qlog").get("tie_cand") or {})
    if not self.reserve_hosting() or not tie.get("told"):
        if not tie.get("told"):
            self.__dict__.pop("_quo_ctie", None)
        return []
    c = self.__dict__.get("_rsv_qcand")
    if c is not None:
        self.__dict__["_quo_ctie"] = {"y": len(c.see_nodes()), "v": int(c.v)}
    if self.reserve_in() == "taking":
        return []
    count = self.__dict__.pop("_quo_ctie", None)
    if count:
        return self._quorum_tie_close(tie, int(count["y"]), int(count["v"]), "moved")
    self.rsv_update("rsv_qlog", tie_cand={**tie, "told": False, "over": timeutil.now_iso()})
    log.info("кворум: ничья о «%s» кончилась переездом — счёта голосов нет (перезапуск), отбой без уведомления",
             self.reserve_peer_name())
    return []

def _quorum_peer_admin_to(self) -> list[int]:
    """Аккаунты администратора спорного сервера для его копии тревоги и отбоя: открывшие этот бот
    (не открывал никто — некому); один человек на обоих серверах — некому: своё он получает
    администратором этого сервера, копия роли была бы вторым сообщением ему же."""
    return self.reserve_peer_admin_targets() if hasattr(self, "reserve_peer_admin_targets") else []

def _quorum_tie_info(self, c) -> tuple[dict | None, str]:
    """Справка о трафике спорного сервера — из `qview{see, i}` видящих; (справка, чья)."""
    best, who = None, ""
    for n in c.see_nodes():
        vt = c.votes.get(n)
        if vt is None or not vt.info or not vt.info.at:
            continue
        if best is None or vt.info.at > best.at:
            best, who = vt.info, self._quorum_node_name(n, c.l)
    if best is None:
        return None, ""
    return best.to_dict(), who

# ── лидер ───────────────────────────────────────────────────────────────
def reserve_quorum_leader_tie_tick(self, ld, now: float) -> list[tuple]:
    """Лидер видит ничью: «да» ровно v/2 и столько же «нет» по копиям qview — дольше
    T_tie — Т-К5 поимённо; прошло — Т-К6."""
    from awgbot.agent.kernel.transit import Notification
    if ld.v % 2:
        return []
    yes = set(ld.yes_nodes(now))
    views = self.reserve_quorum_gw_views(ld.l)
    peer_node = self._quorum_peer_node()
    no = {n for n, gv in views.items() if gv.get("w") == "uns" and n in ld.voters and n not in yes}
    if peer_node in ld.voters and peer_node not in yes and (views.get(peer_node) or {}).get("w") == "uns":
        no.add(peer_node)
    tie_now = len(yes) == ld.v // 2 and len(no) == ld.v // 2
    if "_quo_ltie" not in self.__dict__:
        tie0 = dict(self.rsv_get("rsv_qlog").get("tie_lead") or {})
        told0 = bool(tie0.get("told"))                    # после перезапуска эпизод не повторяется
        self.__dict__["_quo_ltie"] = {"since": None, "told": told0, "gone": None}
    st = self.__dict__["_quo_ltie"]
    st["y"], st["v"] = len(yes), int(ld.v)                # счёт последнего такта дома — отбою при уходе к резерву
    t = self.reserve_quorum_timing()
    name = str(config.SERVER_NAME or "")
    if tie_now:
        st["gone"] = None
        if st["since"] is None:
            st["since"] = now
        if not st["told"] and now - st["since"] >= t.tie_s:
            st["told"] = True
            since = _episode_iso(now, st["since"])
            self.rsv_update("rsv_qlog", tie_lead={"episode": since, "told": True, "side": "lead", "l": ld.l})
            see_n = [self._quorum_node_name(n, ld.l) for n in sorted(yes)]
            no_n = [self._quorum_node_name(n, ld.l) for n in sorted(no)]
            info = self._quorum_info().to_dict()
            log.warning("кворум: ничья о «%s» — видят %s, не видят %s", name, see_n, no_n)
            return [("notify", [Notification(tg_id=int(config.ADMIN_ID), force_sound=True, keyboard="quorum_tie",
                                             keyboard_arg=self.reserve_peer_name(),
                                             text=rn.quorum_tie_leader(name, self.reserve_peer_name(), since, see_n, no_n, info),
                                             kind=ev.evt_reserveQuorum_tie, variant="leader")])]
        return []
    if st["told"]:
        if st["gone"] is None:
            st["gone"] = now
        if now - st["gone"] >= t.tie_clear_s:
            st.update(since=None, told=False, gone=None)
            return self._quorum_ltie_close(len(yes), ld.v, "fenced" if ld.fenced else "stayed")
    else:
        st["since"] = None
    return []

def _quorum_ltie_close(self, y: int, v: int, outcome: str) -> list[tuple]:
    """Отбой ничьей лидера (Т-К6) своему администратору; отметка в записи — прочь."""
    from awgbot.agent.kernel.transit import Notification
    tie = dict(self.rsv_get("rsv_qlog").get("tie_lead") or {})
    if tie.get("told"):
        self.rsv_update("rsv_qlog", tie_lead={**tie, "told": False, "over": timeutil.now_iso()})
    name = str(config.SERVER_NAME or "")
    return [("notify", [Notification(tg_id=int(config.ADMIN_ID), force_sound=True,
                                     text=rn.quorum_tie_over(name, y, v, outcome, mine=True),
                                     kind=ev.evt_reserveQuorum_tie_over, variant=outcome)])]

def reserve_quorum_leader_tie_moved(self) -> list[tuple]:
    """Лидер: мои пользователи у резерва (отъезд состоялся: `away`, `returning`) — сказанная
    ничья о моём сервере кончилась переездом. Отбой с исходом «переехали» — сейчас, один раз;
    без этого память ничьей доживала бы до возврата, и через минуту дома пришёл бы отбой с
    исходом «остались». Несказанная — молча. На шагах передачи (`leaving`: запись, передача
    бота) такта ничьей нет, но переезд ещё срывается — отбоя нет, память ничьей ждёт: сорвался —
    машина дома продолжает тот же эпизод. Счёт — последнего такта ничьей дома (машину лидера к
    этому моменту уже сменила машина отъезда: её заводит и ответчик на первой пробе); его нет
    (перезапуск) — отметка снимается без уведомления."""
    side = self.reserve_quorum_side() if not getattr(self, "guest", False) else ""
    if not side or self.reserve_out() not in ("away", "returning"):
        return []
    st = self.__dict__.pop("_quo_ltie", None) or {}
    tie = dict(self.rsv_get("rsv_qlog").get("tie_lead") or {})
    if not st.get("told") and not tie.get("told"):
        return []
    if st.get("v"):
        return self._quorum_ltie_close(int(st.get("y") or 0), int(st["v"]), "moved")
    if tie.get("told"):
        self.rsv_update("rsv_qlog", tie_lead={**tie, "told": False, "over": timeutil.now_iso()})
    log.info("кворум: ничья о «%s» кончилась переездом — счёта голосов нет (перезапуск), отбой без уведомления",
             str(config.SERVER_NAME or ""))
    return []

def reserve_quorum_tie_view(self, side: str = "lead") -> dict:
    """Для карточки: {since} — ничья длится; пусто — нет. `side` — чья: `lead` —
    о моём сервере (блок «📤», Т-К18), `cand` — о втором (блок «📥»)."""
    tie = dict(self.rsv_get("rsv_qlog").get("tie_cand" if side == "cand" else "tie_lead") or {})
    return {"since": str(tie.get("episode") or "")} if tie.get("told") else {}


def _episode_iso(now: float, since_mono: float | None) -> str:
    """Момент начала эпизода (монотонное время такта → ISO): «с HH:MM» — когда ничья началась, не когда о ней сказали."""
    back = max(0.0, float(now) - float(since_mono)) if since_mono is not None else 0.0
    return timeutil.to_iso(timeutil.shift(timeutil.now(), -back))


__all__ = ["ReserveQuorumTieMixin"]
