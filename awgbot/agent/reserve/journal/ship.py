"""
ship.py — часть пакета journal (см. __init__): своя линия данных к резерву —
события держателя и пачки счётчиков основы.

Направление идёт журналом, когда у обеих сторон `jrn1` (compat.journal_pair):
захват событий включён (`jrn_meta.capture`), пакет на каждое изменение не
собирается — вместо него события пачками ≤ 1 с (такт журнала) и снимок
(`pkg3`, package) по правилам: нет снимка у резерва, разрыв журнала, много
событий после снимка, раз в сутки, смена ключей и частей вне базы.

Сверка до первой отправки в сессии: пока не пришёл `st` резерва с его
взглядом на мою линию (`st.jrn.keep`), не уходит ничего. Снимка этой базы у
резерва нет, у резерва номер больше моего последнего (база потеряла хвост
при пропаже питания или восстановлена) или нужных ему событий у меня уже
нет — снимок со сбросом (`reset`: резерв снимает всё своё по этой линии и
начинает с номера снимка); иначе — досылка с его последнего + 1.
Подтверждённое резервом (`jack`, не дальше отправленного) удаляется; без
подтверждения дольше RESEND_S — повтор с подтверждённого. Смена `K` — тоже
снимок со сбросом: записи под прежним ключом новым не открыть.

Не шлётся ничего, пока идёт возврат (решения нового держателя не уходят под
прежним `K`, который резерв знал), и событий — пока резерв несёт моих
(serving): держатель там, сверка роли переведёт меня в следование.

Пачки счётчиков — по таймеру `pkg_minutes` ± 40 % и с ближайшей пачкой
событий, по одной: неподтверждённая повторяется той же (infra/db/jrn
`jrn_counts_out`), новая — после `jcack`; пока снимок в пути — не
сворачиваются (строки по `cs` снимка учтены в нём, пачки по `cb` — тоже).
Получатели пачек основы — резерв (для открытия) и, в отъезде, гость (лимит по
сумме).
"""
from __future__ import annotations

import time

from awgbot.common import settings
from awgbot.common import backoff
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
HOSTING: Any = None                                 # awgbot.domain.services.reserve.state.HOSTING
_LOCK: Any = None                                   # awgbot.domain.services.reserve.state._LOCK
compat: Any = None                                  # awgbot.domain.services.reserve.compat
from awgbot.common import pairproto    # сборка ставит awgbot.util.pairproto
from awgbot.proto import events as ev
schema_too_old: Any = None                          # awgbot.util.rsvjrn.schema_too_old
timeutil: Any = None                                # awgbot.util.timeutil
event: Any = None                                   # awgbot.util.rsvjrn.event — в момент вызова
ReserveShipMixin: Any = None                        # прежний класс-примесь: собирает прежний путь


EV_LIMIT = 256                    # событий в одной пачке
EV_BYTES = pairproto.CHUNK_BYTES - 4096   # запись целиком в одно сообщение (hex — в MAX_BLOB)
RESEND_S = 20
CHECK_S = 30                      # такт без отметки коммита базу не читает; страховка — полный проход раз в CHECK_S
SNAP_EVENTS = 2000                # событий у резерва после снимка — пора снимок
SNAP_BYTES = 1024 * 1024
SNAP_DAY_S = 24 * 3600
CAPS_TTL_S = 60
EPOCH_STEP_MAX = 1000             # эпоха от второй стороны — не дальше моей на столько (мусор и подделка)
EPOCH_MAX = 2 ** 62


def epoch_sane(e: int, mine: int) -> bool:
    """Эпоха из сообщения второй стороны годится: в пределах заголовка и недалеко от моей."""
    return 0 <= int(e) < EPOCH_MAX and int(e) <= int(mine) + EPOCH_STEP_MAX


def _jrn_caps(self) -> list[str]:
    c = self.__dict__.get("_jrn_caps_cache")
    now = time.monotonic()
    if c is None or now - c[0] > CAPS_TTL_S:
        c = (now, compat.caps())
        self.__dict__["_jrn_caps_cache"] = c
    return c[1]

def reserve_jrn_on(self) -> bool:
    """Моя линия идёт к резерву журналом: пара, `jrn1` у обоих."""
    if not self.reserve_paired():
        return False
    peer = self.reserve_peer_state()
    return compat.journal_pair(self._jrn_caps(), list(peer.get("caps") or []))

def reserve_jrn_moved(self) -> bool:
    """Мои пользователи у резерва ушли журналом: у него открыт снимок `pkg3` (а не
    пакет прежнего пути, если журнал включился, а снимок не успел)."""
    return self.reserve_jrn_on() and bool(self.rsv_get("rsv_pkg_sent").get("jrn"))

def reserve_jrn_sync(self) -> None:
    """Захват — по направлению; смена — снимок (или пакет прежнего пути) заново.
    У гостя захват ставит процесс открытия, а не пара."""
    if getattr(self, "guest", False):
        return
    on = self.reserve_jrn_on()
    if self.__dict__.get("_jrn_on_last") is on and "_jrn_capture_on" in self.__dict__:
        return                                            # направление то же — базу не трогать (такт раз в секунду)
    self.__dict__["_jrn_on_last"] = on
    try:
        changed = self.db.jrn_capture_set(on)
        self.__dict__["_jrn_capture_on"] = bool(self.db.jrn_meta()["capture"])
    except Exception as e:                                # noqa: BLE001
        if not schema_too_old(e):
            raise                                         # замок, сбой диска — наружу, не менять путь молча
        log.debug("резерв: захват журнала не переключён: %s", e)
        return
    if changed:
        on = bool(self.db.jrn_meta()["capture"])
        why = ("журналом правок" if on else
               "пакетом целиком (здесь журнал не пишется: SQLite без JSON-функций или захват не встал)"
               if not compat.journal_capable() else "пакетом целиком (у резерва нет журнала)")
        log.info("резерв: данные для переезда к «%s» — %s", self.reserve_peer_name(), why)
        self.rsv_put("rsv_jrn_out", None)
        self._jrn_sess_reset()
        self.reserve_pkg_mark()

# ── сессия ──────────────────────────────────────────────────────────────
def _jrn_sess(self) -> dict:
    s = self.__dict__.get("_jrn_sess_d")
    if s is None:
        s = self.__dict__["_jrn_sess_d"] = {"ok": False, "hold": True, "sent": 0, "sent_at": 0.0, "top": 0}
    return s

def _jrn_sess_reset(self) -> None:
    """Новая сессия пары (или смена направления): ничего не слать до сверки."""
    self.__dict__["_jrn_sess_d"] = None

def _jrn_out(self) -> dict:
    return self.rsv_get("rsv_jrn_out")

def _jrn_snap_need(self, why: str, *, reset: bool = True) -> None:
    """Снимок раньше событий; reset — резерв снимает всё своё по этой линии."""
    s = self._jrn_sess()
    if not s.get("snap_why"):
        log.info("резерв: журнал к «%s» — сначала снимок (%s)", self.reserve_peer_name(), why)
    s.update(ok=True, hold=True, snap_why=why)
    if reset:
        self.rsv_update("rsv_jrn_out", reset=True)
    self.reserve_pkg_mark()

def reserve_jrn_new_k(self) -> None:
    """Новый `K`: записи у резерва под прежним ключом новым не открыть — снимок со сбросом."""
    if self.reserve_jrn_on() and not getattr(self, "guest", False):
        self._jrn_snap_need("новый ключ пакета")

def reserve_jrn_keep_in(self, keep: dict | None) -> None:
    """Взгляд резерва на мою линию из его `st` — сверка до первой отправки."""
    if not self.reserve_jrn_on():
        return
    self.reserve_gj_moved_sweep(keep)                     # метка перенесённого журнала гостя (gjdisk)
    s = self._jrn_sess()
    line = self.db.jrn_line()
    keep = dict(keep or {})
    try:
        last, cnt_bn = int(keep.get("last") or 0), int(keep.get("cnt_bn") or 0)
    except (TypeError, ValueError):
        last, cnt_bn = 0, 0
    if int(keep.get("size") or 0) > SNAP_BYTES:
        now = time.monotonic()
        prev = self.__dict__.get("_jrn_size_mark_at")
        if prev is None or now - float(prev) > max(1, settings.get_int("reserve.pkg_minutes", 30)) * 60:
            self.__dict__["_jrn_size_mark_at"] = now        # не чаще раза в pkg_minutes: слово резерва — не рычаг
            self.reserve_pkg_mark()                       # плановый снимок: у резерва больше мегабайта событий
    if str(keep.get("line") or "") == line and cnt_bn > self.db.jrn_counts_bn():
        self.db.jrn_counts_raise(cnt_bn)                  # счёт пачек — не ниже принятого резервом
    try:
        keep_e = int(keep.get("e") or 0)
    except (TypeError, ValueError):
        keep_e = 0
    if str(keep.get("line") or "") == line and keep_e and str(self.reserve_peer_state().get("inn") or "idle") \
            not in HOSTING:
        meta = self.db.jrn_raise(keep_e, why="эпоха линии у резерва выше — восстановление из копии")
        if meta is not None:                              # восстановление из копии: jrn_meta в копию не идёт
            log.warning("резерв: эпоха линии поднята до %s по сверке с «%s»", meta["epoch"], self.reserve_peer_name())
    if str(keep.get("line") or "") == line and keep.get("guest_fork"):
        try:
            self.reserve_tail_finalize(int(keep["guest_fork"]))   # точка гостя пришла — отложенный хвост готовить
        except (TypeError, ValueError):
            pass
    if s.get("ok"):
        return
    s["ok"] = True
    meta = self.db.jrn_meta()
    # в следовании свои номера — подтверждённое и применённое: jrn_events пуст (своё — в хвосте), а
    # sqlite_sequence вырос за счёт хвоста — по нему сверка держала бы hold на весь отъезд
    mine = self.db.jrn_last_i() if meta["role"] == "holder" else max(int(meta["acked"]), int(meta["applied"]))
    if str(keep.get("line") or "") != line or not (keep.get("snap") or int(keep.get("snap_i") or 0)):
        self._jrn_snap_need("у резерва нет снимка этой базы")
        return
    if last > mine:
        # после барьера перед отправкой так бывает только при откате базы (восстановление из копии,
        # потеря диска): резерв своё по линии снимет — сказать один раз на расхождение
        if int(self._jrn_out().get("lost_told") or 0) != last:
            with self.db.transaction():
                self.rsv_update("rsv_jrn_out", lost_told=last)
                self.agent.events.emit(ev.evt_reserveJournal_own_changes_lost, "",
                                       {"peer": self.reserve_peer_name(), "lost": last - mine})
        self._jrn_snap_need(f"у резерва события до {last}, здесь до {mine}")
        return
    first = self.db.jrn_first_i()
    if last < mine and (not first or first > last + 1):
        self._jrn_snap_need("событий, которых нет у резерва, здесь уже нет")
        return
    self.db.jrn_acked_set(last)
    s.update(hold=False, sent=last, acked=last, top=max(int(s.get("top") or 0), last), sent_at=0.0, snap_why="",
             ack_at=timeutil.now_iso())                   # сверено — первый такт проверит, что осталось послать

def reserve_jrn_snap_ok(self, marks: dict) -> None:
    """Резерв принял снимок `pkg3`: всё по номер снимка у него — подтверждено."""
    i, cs, cb = int(marks.get("i") or 0), int(marks.get("cs") or 0), int(marks.get("cb") or 0)
    self.db.jrn_acked_set(i)
    self._jrn_sess().update(ack_at=timeutil.now_iso(), acked=max(int(self._jrn_sess().get("acked") or 0), int(i)))
    self.db.jrn_counts_cover(cs, cb)
    self.reserve_jrn_snap_dropped()
    self.rsv_put("rsv_jrn_out", {**self._jrn_out(), "snap_i": i, "reset": False, "snap_next": self._jrn_snap_next()})
    s = self._jrn_sess()
    s.update(ok=True, hold=False, sent=max(int(s.get("sent") or 0), i), top=max(int(s.get("top") or 0), i),
             sent_at=0.0, snap_why="")

def _jrn_snap_begin(self) -> None:
    """Снимок собирается: пачки счётчиков не сворачивать, пока он в пути (строки по `cs`
    снимка учтены в нём) — до `reserve_jrn_snap_ok` или `reserve_jrn_snap_dropped`."""
    self.__dict__["_jrn_snap_pending"] = True

def reserve_jrn_snap_dropped(self) -> None:
    """Снимок принят, не принят или не дошёл — пачки счётчиков снова сворачиваются."""
    self.__dict__.pop("_jrn_snap_pending", None)

def _jrn_snap_next() -> str:
    return timeutil.to_iso(timeutil.shift(timeutil.now(), backoff.jitter(SNAP_DAY_S)))

def reserve_jrn_snap_due(self) -> bool:
    """Пора ли плановый снимок: много событий после снимка или сутки, если события были."""
    out = self._jrn_out()
    if self.db.jrn_last_i() - int(out.get("snap_i") or 0) > SNAP_EVENTS:
        return True
    nxt = str(out.get("snap_next") or "")
    if not nxt or self.db.jrn_last_i() <= int(out.get("snap_i") or 0):
        return False
    try:
        return timeutil.parse_iso(nxt) <= timeutil.now()
    except ValueError:
        return True

# ── такт ────────────────────────────────────────────────────────────────
def _jrn_quiet(self) -> bool:
    """Возврат идёт — журнал молчит: новый держатель пишет под прежним K, который резерв
    знал; после возврата — новый K и снимок со сбросом."""
    return str(self.rsv_get("rsv_out").get("state") or "home") == "returning"

def _jrn_peer_serving(self) -> bool:
    return str(self.reserve_peer_state().get("inn") or "idle") == "serving"

def reserve_jrn_tick(self) -> list[tuple]:
    """Такт журнала (1 с): события и пачки счётчиков к резерву."""
    self.reserve_jrn_sync()
    if not self.reserve_jrn_on() or not self.reserve_online():
        return []
    c9 = self.reserve_c9_deliver_tick()                   # журнал гостя второй стороны — не о моей линии
    if self._jrn_quiet():
        return c9
    return c9 + self._jrn_tick_line()

def _jrn_tick_line(self) -> list[tuple]:
    """Такт своей линии: хвост, отставание сверки, события и пачки счётчиков."""
    s = self._jrn_sess()
    acts: list[tuple] = self.reserve_tail_out() + self.reserve_follow_lag_tick()   # и при hold: хвост и отставание сверки не ждут
    if not s.get("ok") or s.get("hold"):
        return acts
    now = time.monotonic()
    cnt_due = self._jrn_cnt_timer_due(now)
    # в простое — один дешёвый запрос вместо десятка: есть неотправленное (номер последнего события
    # больше отправленного), ждём подтверждения дольше RESEND_S, пора пачку счётчиков; страховка —
    # полный проход раз в CHECK_S
    resend = int(s.get("sent") or 0) > int(s.get("acked") or 0) and now - float(s.get("sent_at") or 0) > RESEND_S
    check = now - float(self.__dict__.get("_jrn_check_at") or 0) > CHECK_S
    if not (resend or cnt_due or check or acts) and self.db.jrn_last_i() <= int(s.get("sent") or 0):
        return acts
    self.__dict__["_jrn_check_at"] = now
    meta = self.db.jrn_meta()
    acked = int(meta["acked"])
    s["acked"] = acked
    if int(s.get("sent") or 0) > acked and now - float(s.get("sent_at") or 0) > RESEND_S:
        s["sent"] = acked                                  # подтверждения нет — повтор с подтверждённого
    if meta["role"] == "holder" and not self._jrn_peer_serving():
        acts += self._jrn_events_out(s, int(meta["epoch"]), now)
    if acts or cnt_due:
        acts += self._jrn_counts_out()
    return acts

def _jrn_events_out(self, s: dict, epoch: int, now: float) -> list[tuple]:
    """События линии после отправленного — подряд, какой бы эпохи они ни были: после следования в
    журнале лежат и применённые события держателя под его эпохой и номерами, они — история линии
    (только своей эпохой досылка «с номера» снова начиналась бы после них, и резерв просил бы их же
    до ближайшего снимка). В одном сообщении — одна эпоха (event.runs); `e` — моя эпоха: по ней
    резерв сверяет, что эпоху линии я не отстал."""
    evs = self.db.jrn_events_after(int(s.get("sent") or 0), EV_LIMIT)
    if not evs:
        return []
    # сначала на диск, потом паре: прочитанное закоммичено, но до диска могло не дойти — резерв
    # кладёт принятое на диск сразу, и после пропажи питания у него оказалось бы то, чего здесь нет
    self.db.jrn_durable()
    k, line = self.reserve_k(), self.db.jrn_line()
    recs = event.runs([event.seal_event(k, line, rec) for rec in evs], EV_BYTES)[0]   # подряд, в одно сообщение
    last = evs[0].i + len(recs) - 1
    s.update(sent=last, top=max(int(s.get("top") or 0), last), sent_at=now, sent_mono=now)
    return [("send", "jev", {"line": line, "e": epoch, "from": evs[0].i, "n": len(recs),
                             "blob": b"".join(recs).hex()})]

def _jrn_cnt_timer_due(self, now: float) -> bool:
    nxt = self.__dict__.get("_jrn_cnt_at")
    if nxt is None:
        self.__dict__["_jrn_cnt_at"] = now + self._jrn_cnt_delay()
        return False
    if now >= nxt:
        self.__dict__["_jrn_cnt_at"] = now + self._jrn_cnt_delay()
        return True
    return False

def _jrn_cnt_delay() -> float:
    return backoff.jitter(max(1, settings.get_int("reserve.pkg_minutes", 30)) * 60)

def _jrn_counts_rec(self, side: str, batch) -> bytes | None:
    """Пачка счётчиков записью под K (основа — сторона a, гость — b);
    больше части канала — не уходит (строкой журнала один раз, до подтверждения следующей)."""
    rec = event.seal_counts(self.reserve_k(), self.db.jrn_line(), side, batch)
    if len(rec) * 2 > pairproto.MAX_BLOB:
        if not self.__dict__.get("_jrn_cnt_big"):
            log.warning("%s: пачка счётчиков %d КБ больше части канала — не уходит",
                        "гость" if getattr(self, "guest", False) else "резерв", len(rec) // 1024)
            self.__dict__["_jrn_cnt_big"] = True
        return None
    return rec

def _jrn_counts_out(self, side: str = "a") -> list[tuple]:
    with _LOCK:                                           # снимок собирается под тем же замком
        if self.__dict__.get("_jrn_snap_pending"):
            return []                                     # строки по cs снимка учтены в нём — не сворачивать
        line = self.db.jrn_line()
        batch = self.db.jrn_counts_out(f"{line}:{side}")
    if batch is None:
        return []
    rec = self._jrn_counts_rec(side, batch)
    if rec is None:
        return []
    return [("send", "jcnt", {"line": line, "side": side, "s": batch.bn, "blob": rec.hex()})]

def reserve_jrn_flush(self) -> list[tuple]:
    """Передача эпохи: всё неотправленное — сейчас (события и счётчики)."""
    if not self.reserve_jrn_on():
        return []
    s = self._jrn_sess()
    if not s.get("ok") or s.get("hold"):
        return []
    meta = self.db.jrn_meta()
    acts = self._jrn_events_out(s, int(meta["epoch"]), time.monotonic()) if meta["role"] == "holder" else []
    return acts + self._jrn_counts_out()

def reserve_jrn_synced_at(self) -> str:
    """С какого времени данные у резерва такие же, как здесь (строка карточки «данные для
    переезда у … от …»): всё подтверждено и связь есть — сейчас; иначе — последнее
    подтверждение этой сессии. Пусто — журнал не идёт (тогда — время снимка)."""
    if not self.reserve_jrn_on():
        return ""
    s = self._jrn_sess()
    if s.get("ok") and not s.get("hold") and self.reserve_online() and self.reserve_jrn_all_acked():
        return timeutil.now_iso()
    return str(s.get("ack_at") or "")

def reserve_jrn_all_acked(self) -> bool:
    """Резерв подтвердил всё моё (события этой эпохи): эпоху можно передавать."""
    meta = self.db.jrn_meta()
    return not self.db.jrn_events_after(int(meta["acked"]), 1, epoch=int(meta["epoch"]))

# ── ответы резерва на мою линию ─────────────────────────────────────────
def _jrn_ack_in(self, i: int) -> None:
    s = self._jrn_sess()
    if int(i) > int(s.get("top") or 0):
        log.warning("резерв: «%s» подтверждает событие %s, а отправлено по %s — пропущено",
                    self.reserve_peer_name(), i, s.get("top") or 0)
        return
    self.db.jrn_acked_set(i)
    s["ack_at"] = timeutil.now_iso()
    s["acked"] = max(int(s.get("acked") or 0), int(i))
    if int(s.get("sent") or 0) < i:
        s["sent"] = i

def _jrn_need_in(self, frm: int) -> None:
    s = self._jrn_sess()
    if frm <= 0:
        self._jrn_snap_need("резерв просит снимок")
        return
    last = self.db.jrn_last_i()
    if frm > last + 1:
        log.warning("резерв: «%s» просит события с %s, а последнее здесь %s — пропущено",
                    self.reserve_peer_name(), frm, last)
        return
    first = self.db.jrn_first_i()
    if first and first <= frm and self._jrn_has(frm):
        s.update(sent=frm - 1, sent_at=0.0)
    elif frm == last + 1:
        s.update(sent=last, sent_at=0.0)
    else:
        self._jrn_snap_need(f"резерв просит события с {frm}, их здесь уже нет")

def _jrn_has(self, i: int) -> bool:
    """Событие с номером i здесь есть. Номера своего хвоста, ушедшего при следовании в jrn_tail,
    в журнале — дыра: досылка с них повторялась бы без конца, их у меня нет — нужен снимок."""
    got = self.db.jrn_events_after(int(i) - 1, 1)
    return bool(got) and got[0].i == int(i)

def _jrn_cack_in(self, bn: int) -> None:
    self.__dict__.pop("_jrn_cnt_big", None)             # следующая слишком большая пачка — снова строкой
    self.db.jrn_counts_acked(int(bn))
