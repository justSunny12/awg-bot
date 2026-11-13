"""
inbound.py — часть пакета quorum (см. __init__): слова каналов о кворуме.

Канал пары: `qprobe{l, g, conf}` — мой интерфейс зонда к AWG второй линии;
`qview{l, g, w, since, e, i}` — взгляд второго сервера (на мою линию — для
карточки и ничьей; на свою — если он голосующий о клоне); `qstate{l, e,
holder, r}` — эпоха и роль держателя. Гостевой канал: `qview` шлюзов основы
о её линии (кандидату), с эпохой последнего ответа основы шлюзу (`le`,
хранится во взгляде шлюза, решений по ней здесь нет). Канал конфигурации:
`qview` своих шлюзов о моей линии — о сервере дома (`tgt = h`) и, в отъезде, о моём клоне у резерва
(`tgt = r`, аварийный возврат). Снимок шлюза (`quo`) — взгляд и поколение, как
поле `rsv`.
"""
from __future__ import annotations

import time

from awgbot.agent.kernel import rsvkeys
from awgbot.common.quorum import VIEWS
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
timeutil: Any = None                                # awgbot.util.timeutil
ReserveQuorumInboundMixin: Any = None               # прежний класс-примесь: собирает прежний путь



def _qgwviews(self) -> dict:
    """Взгляды шлюзов по линиям: узел → {w, since, e, g, at, via}."""
    return self.__dict__.setdefault("_rsv_qgwviews", {})

# ── канал пары ──────────────────────────────────────────────────────────
def reserve_quorum_pair_in(self, kind: str, body: dict) -> list[tuple]:
    if kind == "qprobe":
        self.reserve_qprobe_in(str(body.get("l") or ""), int(body.get("g") or 0), str(body.get("conf") or ""))
        return []
    if kind == "qview":
        w = str(body.get("w") or "")
        if w not in VIEWS:
            return []
        node = self._quorum_peer_node()
        self._qgwviews[node] = {"w": w, "since": str(body.get("since") or ""), "e": int(body.get("e") or 0),
                                "g": int(body.get("g") or 0), "l": str(body.get("l") or ""), "at": timeutil.now_iso(),
                                "i": dict(body.get("i") or {}), "via": "pair"}
        log.info("кворум: «%s» — %s линию %s", self.reserve_peer_name(),
                 {"see": "видит", "uns": "не видит", "sus": "сомневается", "held": "видит (держит «нет»)", "new": "ещё не смотрел"}.get(w, w),
                 body.get("l"))
        return []
    if kind == "qstate":
        self.__dict__["_quo_peer_state"] = {"l": str(body.get("l") or ""), "e": int(body.get("e") or 0),
                                            "holder": str(body.get("holder") or ""), "r": str(body.get("r") or ""),
                                            "at": timeutil.now_iso()}
        if hasattr(self, "reserve_st_sent_reset"):
            self.reserve_st_sent_reset()                  # вторая сторона приняла эпоху и ждёт моего свежего st — факта, несу ли я её пользователей
        if str(body.get("l") or "") == self.reserve_quorum_side() and int(body.get("e") or 0) > self.reserve_quorum_epoch() \
                and hasattr(self, "reserve_quorum_adopt"):
            self.reserve_quorum_adopt(int(body.get("e") or 0), f"«{self.reserve_peer_name()}» (qstate)")
        return []
    if kind == "qpause":
        v = self._qvoters.get(f"awgq{str(body.get('l') or '')}h") if hasattr(self, "_qvoters") else None
        if v is not None:
            from awgbot.common.quorum.voter import pause_seconds
            import time as _t
            v.pause(_t.monotonic(), pause_seconds(body, timeutil))  # dur — длительность, until — по своим часам
            log.info("кворум: «%s» просит паузу до %s", self.reserve_peer_name(), body.get("until"))
        return []
    if kind == "qmem":
        return self.reserve_qmem_in(body)
    if kind == "qmem_ok":
        return self.reserve_qmem_ok_in(body)
    if kind == "qkeys":
        return self.reserve_qkeys_in(body)
    if kind == "qkeys_ok":
        return self.reserve_qkeys_ok_in(body)
    return []

def _quorum_peer_node(self) -> str:
    from awgbot.common import probenet
    side = self.reserve_quorum_side()
    return probenet.other_side(side) if side else "?"

# ── гостевой канал (шлюзы основы о её линии) ────────────────────────────
def reserve_quorum_guest_in_kind(self, slot: int, kind: str, body: dict) -> list[tuple]:
    """Слово шлюза основы по гостевому каналу: `qview` — взгляд; `qshare` — точка
    ключа кворума (этап решения)."""
    if kind == "qview":
        return self.reserve_quorum_guest_view_in(int(slot), body)
    if kind == "qshare" and hasattr(self, "reserve_quorum_qshare_in"):
        return self.reserve_quorum_qshare_in(int(slot), body)
    return []

def reserve_quorum_link_in(self, slot: int, kind: str, msg: dict) -> list[tuple]:
    """Слово своего шлюза по каналу конфигурации: `qview` — взгляд на мою линию."""
    if kind == "qview":
        return self.reserve_quorum_gw_view_in(int(slot), msg)
    return []

def reserve_quorum_guest_view_in(self, slot: int, body: dict) -> list[tuple]:
    w = str(body.get("w") or "")
    if w not in VIEWS:
        return []
    l = str(body.get("l") or "")
    node = f"{l}{int(slot)}" if l else f"?{int(slot)}"
    view = {"w": w, "since": str(body.get("since") or ""), "e": int(body.get("e") or 0),
            "g": int(body.get("g") or 0), "l": l, "at": timeutil.now_iso(),
            "i": dict(body.get("i") or {}), "via": "guest"}
    le = body.get("le")
    if isinstance(le, int) and not isinstance(le, bool) and le >= 0:
        view["le"] = le
    elif "le" in (prev := self._qgwviews.get(node) or {}):
        # поля нет — «не знаю»: шлюз прежней версии его не шлёт, новый — пока сервер ему не ответил;
        # последняя названная эпоха ответа остаётся, а не затирается нулём
        view["le"] = prev["le"]
    self._qgwviews[node] = view
    log.info("кворум: шлюз %s линии %s — %s", slot, l, "видит" if w in ("see", "held") else ("не видит" if w == "uns" else w))
    return []

# ── канал конфигурации (свои шлюзы о моей линии) ────────────────────────
def reserve_quorum_gw_view_in(self, slot: int, body: dict) -> list[tuple]:
    w = str(body.get("w") or "")
    if w not in VIEWS:
        return []
    side = self.reserve_quorum_side()
    node = f"{side}{int(slot)}" if side else f"?{int(slot)}"
    t = "r" if str(body.get("tgt") or "h") == "r" else "h"  # цель зонда: основа дома или её клон у резерва (поле
    #                                                     tgt: t — вид сообщения в конверте канала)
    self._qgwviews[node if t == "h" else node + ":r"] = {
        "w": w, "since": str(body.get("since") or ""), "e": int(body.get("e") or 0),
        "g": int(body.get("g") or 0), "l": str(body.get("l") or side), "at": timeutil.now_iso(),
        "i": dict(body.get("i") or {}), "via": "link", "t": t}
    return []

def reserve_quorum_snapshot_in(self, slot: int, quo: dict | None) -> None:
    """Поле `quo` снимка шлюза: взгляд на основу (моя линия) и клон."""
    if not isinstance(quo, dict):
        return
    side = self.reserve_quorum_side()
    if not side:
        return
    node = f"{side}{int(slot)}"
    w = str(quo.get("w") or "")
    if w in VIEWS:
        cur = self._qgwviews.get(node) or {}
        if cur.get("via") != "link" or cur.get("w") != w:
            self._qgwviews[node] = {"w": w, "since": str(quo.get("since") or ""), "e": int(quo.get("e") or 0),
                                    "g": int(quo.get("g") or 0), "l": side, "at": timeutil.now_iso(), "via": "snap"}
    self._quorum_point_given_in(int(slot), quo.get("pg"))

def _quorum_point_given_in(self, slot: int, pg) -> None:
    """`quo.pg` снимка — шлюз отдавал точку кандидату: многочлен текущего `M` (номер не
    ниже первого многочлена этого поколения) — ключ мог стать известен второму серверу,
    даже если тот промолчал (`st.exposed`): отметка `compromised`, поколение — по пути
    домой (reserve_compromised_settle); новое `M` даёт новый многочлен, и прежний
    сигнал шлюза перестаёт совпадать."""
    if not isinstance(pg, dict) or not hasattr(self, "reserve_mark_compromised") or not hasattr(self, "reserve_qkeys"):
        return
    q_given = int(pg.get("q") or 0)
    qk = self.reserve_qkeys()
    if not q_given or self.reserve_compromised():
        return
    qf = rsvkeys.m_print_of(pg.get("qf"))
    if qf and qk.get("m_qfs_full"):
        # отпечаток отданного многочлена и полный список многочленов текущего `M`: решает он, а не
        # номер (после восстановления из копии номера идут заново)
        if qf not in (qk.get("m_qfs") or []):
            log.info("кворум: шлюз %s отдавал точку многочлена %s не этого ключа (отпечаток чужой) — ключ не тронут",
                     slot, q_given)
            return
    else:
        floor = int(qk.get("m_q_gen") or qk.get("q_gen") or 0)
        if not floor or q_given < floor:
            return
    self.reserve_mark_compromised(f"шлюз {slot} отдавал точку ключа кворума (многочлен {q_given}, {pg.get('at') or '?'})")

# ── просьба кандидата по каналу пары ────────────────────────────────────
def reserve_ask_in(self, case: str, since: str, kind: str = "dead") -> list[tuple]:
    """`ask{q}` кандидата: он набрал «нет» большинством — я лишён кворума (или вот-вот):
    отдаю эпоху сам путём кнопки; занят — `ask_no{busy}`, кандидат переспросит. `kind` —
    вид переезда для текстов (Р6): `dead` — не отвечаю никому, `rf` — резерв видит, шлюзы нет."""
    name = self.reserve_peer_name()
    if case != "q":
        log.warning("кворум: просьба «%s» неизвестного вида %r — не отвечаю", name, case)
        return []
    ld = self.__dict__.get("_rsv_qleader")
    if ld is not None and int(ld.v) >= 2 and not ld.q2 and not ld.fenced:
        # у меня большинство «да»: просьба расходится с моим счётом (цифры времени, подмена слова) —
        # пользователей не отдаю; кандидат, не получив согласия, идёт по точкам — их дадут только
        # шлюзы, которые сами меня не видят. Ограждён или «да» не больше половины (ничья) — отдаю
        from awgbot.common.quorum import members as qm
        y = int(ld.yes_count(time.monotonic()))
        if qm.majority(y, int(ld.v)):
            log.warning("кворум: «%s» просит отдать пользователей, а у меня «да» %d из %d — не отдаю", name, y, ld.v)
            return [("send", "ask_no", {"reason": "quorum"})]
    why = self.reserve_move_check()
    if why:
        log.info("кворум: просьба «%s» по кворуму — занят: %s", name, why)
        return [("send", "ask_no", {"reason": "busy"})]
    kind = kind if kind in ("dead", "rf") else "dead"
    log.warning("кворум: по решению кворума перевожу пользователей на «%s» (с %s, вид %s)", name, since, kind)
    self.reserve_move_start(kind=kind, dead_since=since)
    return [("live",)]

def reserve_ask_no_in(self, reason: str) -> list[tuple]:
    """`ask_no{busy}` лидера на мою просьбу: исполнение ждёт `ask_seconds` и просит снова (до трёх раз)."""
    ex = self.__dict__.get("_quo_exec")
    if ex and str(ex.get("stage") or "") == "ask" and str(reason or "") == "busy":
        ex["busy"] = int(ex.get("busy") or 0) + 1
        ex["at"] = time.monotonic()
        log.info("кворум: «%s» занят — переспрошу через ask_seconds", self.reserve_peer_name())
    elif ex and str(ex.get("stage") or "") == "ask" and str(reason or "") == "quorum":
        # у лидера большинство «да» — ответ окончательный: ждать ask_seconds незачем, путь по точкам сразу
        # (точки дадут только шлюзы, которые его сами не видят)
        ex["at"] = time.monotonic() - 10 ** 6
        log.info("кворум: «%s» отказал — у него кворум; путь по точкам без ожидания", self.reserve_peer_name())
    return []

def reserve_quorum_gw_views(self, l: str, t: str = "h") -> dict:
    """Взгляды узлов на линию `l` (шлюзы и второй сервер), как они известны мне;
    `t` — цель: сервер линии дома (`h`) или его клон у второй стороны (`r`)."""
    return {n.split(":", 1)[0]: v for n, v in list(self._qgwviews.items())    # копия: qview вставляют потоки слов
            if str(v.get("l") or "") == l and str(v.get("t") or "h") == t}
