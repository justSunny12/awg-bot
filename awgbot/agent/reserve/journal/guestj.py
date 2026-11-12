"""
guestj.py — часть пакета journal (см. __init__): гость
(гость) с журналом.

Процесс открытия кладёт гостю базу из снимка и событий основы и строку эпохи:
аварийный переезд — гость держатель сразу; переезд кнопкой (и по согласию
основы) — гость следует за основой (её события приходят через бот резерва),
пока основа не передаст бота (`released{epoch, last}`): догнал по `last` —
эпоха его, отметка «ставь вебхук». Основа умерла, не передав бота
(`takeover` от бота резерва), — эпоха + 1 его. Эпоху после гостя взяла основа
(`jstale`, проба кворума) — гость только читает и говорит об этом боту резерва
(`jro{e, at}`); вернуть ему право записи может только администратор резерва
(`takeover{rearm}`), повтор обычного `takeover` её не перекрывает; свой хвост
уступки гость тогда переносит поверх своей базы, а Telegram ему возвращает бот
резерва (`tg_retake`) после ответа «пишу». Вебхук гость с журналом ставит только
держателем.

Держатель пишет решения; события (захват с секретами и историей — гость) и
пачки счётчиков клона (сторона b) ложатся его журналом данных на диск
резерва (`jrn/` каталога гостя, шифротекст под `K`; вместо `rep.bin`) и
уходят основе по локальному каналу через бот резерва; подтверждает основа
(`jack`, `jcack`). На возврат (`stop`) — последние записи, следование и
`released{epoch, last}` вместо реплики; неподтверждённое своё гость
досылает и после этого — пока основа не подтвердит всё (эпоху она берёт по
догону, а не догнав — по сроку шага, без недостающего), не дольше
JRN_AFTER_S (runtime/main/guest.py).
"""
from __future__ import annotations

import time


from awgbot.agent.reserve.journal.handover import JRN_NEED_S
from awgbot.agent.reserve.journal.ship import EV_BYTES, EV_LIMIT, RESEND_S, epoch_sane
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
schema_too_old: Any = None                          # awgbot.util.rsvjrn.schema_too_old
timeutil: Any = None                                # awgbot.util.timeutil
Store: Any = None                                   # awgbot.util.rsvjrn.segments.Store — в момент вызова
event: Any = None                                   # awgbot.util.rsvjrn.event — в момент вызова
rsvzone: Any = None                                 # awgbot.infra.rsvzone — в момент вызова
ReserveGuestJournalMixin: Any = None                # прежний класс-примесь: собирает прежний путь


def guest_jrn_store(self):
    return Store(rsvzone.VAR_DIR / "jrn")

def guest_jrn_on(self) -> bool:
    try:
        return bool(self.guest and self.db.jrn_meta()["capture"])
    except Exception as e:                                # noqa: BLE001
        if schema_too_old(e):
            return False
        raise

def guest_jrn_status(self) -> dict:
    """Эпоха и номера гостя — боту резерва (`reserve_guest_jrn_seen` → `st.jrn.keep.guest_*`
    основе: эпоха, точка расхождения, последний номер)."""
    if not self.guest_jrn_on():
        return {}
    meta = self.db.jrn_meta()
    return {"e": int(meta["epoch"]), "last": self.db.jrn_last_i(), "fork": int(meta["fork_i"])}

def guest_can_take_tg(self, fenced_ok: bool = False) -> bool:
    """Ставить ли вебхук: не при пульте у основы (поле `tg_hold` слова `state` бота резерва —
    pult/peer); с журналом — только держателем (следующий ждёт передачи бота). `fenced_ok` —
    эпоха своя, а права записи нет из-за отметки «вебхук не здесь»: по явному слову бота резерва
    вебхук ставится — он и вернёт право записи."""
    hold = str(self.guest_state().get("tg_hold") or "")
    if hold:
        if self.__dict__.get("_guest_hold_told") != hold:
            self.__dict__["_guest_hold_told"] = hold
            log.info("гость: вебхук не ставлю — %s", hold)
        return False
    self.__dict__.pop("_guest_hold_told", None)
    if not self.guest_jrn_on():
        return True
    meta = self.db.jrn_meta()
    return meta["role"] == "holder" or (fenced_ok and meta["holder"] == "self")

def _gj(self) -> dict:
    s = self.__dict__.get("_gj_d")
    if s is None:
        meta = self.db.jrn_meta()
        own = int(meta["epoch"]) if meta["role"] == "holder" else 0
        s = self.__dict__["_gj_d"] = {"sent": int(meta["acked"]), "top": self.db.jrn_last_i(), "sent_at": 0.0,
                                      "stored": self.guest_jrn_store().last()[1], "cnt_at": 0.0, "need_at": 0.0,
                                      "released": None, "own_e": own}
    return s

# ── такт ────────────────────────────────────────────────────────────────
def guest_jrn_tick(self) -> list[tuple[str, dict]]:
    """Такт журнала гостя: свои события и пачки — основе; догон основы до передачи бота."""
    if not self.guest_jrn_on():
        return []
    out: list[tuple[str, dict]] = []
    if not self.__dict__.get("_gj_rearm_seen"):
        self.__dict__["_gj_rearm_seen"] = True
        out += self._gj_rearm_resume()                    # возврат права записи, оборванный прошлым запуском
    s, meta, now = self._gj(), self.db.jrn_meta(), time.monotonic()
    if meta["role"] == "holder":
        s["own_e"] = int(meta["epoch"])
    own = int(s.get("own_e") or 0)
    if own:
        # своё — и после передачи права записи (возврат), пока основа не подтвердит
        if int(s["sent"]) > int(meta["acked"]) and now - float(s["sent_at"]) > RESEND_S:
            s["sent"] = int(meta["acked"])
        out += self._gj_events(s, own, now)
        if out or now - float(s["cnt_at"]) > self._jrn_cnt_delay():
            out += self._gj_counts(now)
    if meta["role"] != "holder":
        out += self._gj_catch_up(s, meta, now)
    out += [(a[1], a[2]) for a in self.reserve_tail_out() if a[0] == "guest_send"]
    return out

def _gj_events(self, s: dict, epoch: int, now: float) -> list[tuple[str, dict]]:
    evs = self.db.jrn_events_after(int(s["sent"]), EV_LIMIT, epoch=epoch)
    if not evs:
        return []
    k, line = self.reserve_k(), self.db.jrn_line()
    recs = event.runs([event.seal_event(k, line, ev) for ev in evs], EV_BYTES)[0]   # подряд, в одно сообщение
    new = [r for r in recs if event.head(r).n > int(s["stored"])]
    if new:
        self.guest_jrn_store().append_events(new)         # журнал данных гостя на диске — до отправки
        s["stored"] = event.head(new[-1]).n
    last = evs[0].i + len(recs) - 1
    s.update(sent=last, top=max(int(s.get("top") or 0), last), sent_at=now)
    return [("jev", {"line": line, "e": epoch, "from": evs[0].i, "n": len(recs), "blob": b"".join(recs).hex()})]

def _gj_counts(self, now: float) -> list[tuple[str, dict]]:
    line = self.db.jrn_line()
    self._gj()["cnt_at"] = now
    batch = self.db.jrn_counts_out(f"{line}:b")
    if batch is None:
        return []
    rec = self._jrn_counts_rec("b", batch)
    if rec is None:
        return []
    st = self.guest_jrn_store()
    if batch.bn > st.counts_last("b"):
        st.append_counts("b", [rec])                      # на диск — до отправки (перезагрузка резерва)
    return [("jcnt", {"line": line, "side": "b", "s": batch.bn, "blob": rec.hex()})]

def _gj_catch_up(self, s: dict, meta: dict, now: float) -> list[tuple[str, dict]]:
    """Следую за основой (переезд кнопкой): передача бота пришла и догнал — эпоха моя."""
    rel = s.get("released")
    if rel and int(meta["applied"]) >= int(rel["last"]):
        got = self.db.jrn_pass(holder="self", role="holder", why="передача бота", fork_i=int(rel["last"]),
                               epoch=int(rel["epoch"]))
        s["released"] = None
        s.update(sent=int(rel["last"]), stored=max(int(s["stored"]), int(rel["last"])))
        if got is not None:
            log.info("гость: эпоха %s здесь — пишу решения (передача бота по %s)", got["epoch"], rel["last"])
            self.__dict__["_gj_take_tg"] = True
            self._gj_yielded_put(0)                       # основа передала бота своей рукой — прошлое «отдал» не в счёт
        return []
    if rel and now - float(s["need_at"]) > JRN_NEED_S:
        s["need_at"] = now
        return [("jneed", {"line": self.db.jrn_line(), "from": int(meta["applied"]) + 1})]
    return []

def guest_jrn_take_tg(self) -> bool:
    """Эпоха взята после передачи бота — пора ставить вебхук (один раз)."""
    return bool(self.__dict__.pop("_gj_take_tg", False))

# ── от основы (через бот резерва) ───────────────────────────────────────
def guest_jrn_in(self, kind: str, body: dict) -> list[tuple[str, dict]]:
    if not self.guest_jrn_on():
        return []
    s = self._gj()
    try:
        if kind == "jev":
            replies = self._follow_jev_in(body)
            return [(r[1], r[2]) for r in replies if r[0] == "send" and r[1] == "jneed"]
        if kind == "jcnt":
            self._follow_jcnt_in(body)
            return []
        if kind == "jack":
            i = int(body["i"])
            if i <= int(s.get("top") or 0):
                self.db.jrn_acked_set(i, drop=False)       # события — и в журнале на диске: jneed досылает из базы
            return []
        if kind == "jneed":
            frm = int(body["from"])
            if 0 < frm <= self.db.jrn_last_i() + 1:
                s.update(sent=frm - 1, sent_at=0.0)
            return []
        if kind == "jstale":
            e = int(body["e"])
            meta_now = self.db.jrn_meta()
            if meta_now["role"] == "holder" and epoch_sane(e, int(meta_now["epoch"])):
                meta = self.db.jrn_adopt(e, why="основа взяла эпоху", fork_i=int(meta_now["acked"]))
                if meta is not None:
                    self._gj_yielded_put(int(meta["epoch"]))
                if meta is not None and body.get("F") is not None:
                    self.reserve_tail_finalize(int(body["F"]))   # точка расхождения — у основы
                    log.warning("гость: эпоха %s у основы — здесь следование, мои правки после — хвост", meta["epoch"])
            return []
        if kind == "jcack" and str(body.get("side") or "") == "b":
            self.__dict__.pop("_jrn_cnt_big", None)       # следующая слишком большая пачка — снова строкой
            self.db.jrn_counts_acked(int(body["s"]))
            return []
        if kind == "released":
            if str(body.get("line") or "") != self.db.jrn_line():
                log.warning("гость: передача бота не моей линии — пропущена")
                return []
            s["released"] = {"epoch": int(body["epoch"]), "last": int(body["last"])}
            s["need_at"] = 0.0
            return self._gj_catch_up(s, self.db.jrn_meta(), time.monotonic())
        if kind == "takeover":
            if body.get("rearm") is True:
                return self._gj_rearm()                   # администратор резерва вернул право записи
            return self._gj_takeover()
        if kind == "jtail":                                # хвост основы после аварии — держатель здесь
            return [(a[1], a[2]) for a in self.reserve_tail_in(body) if a[0] == "guest_send"]
        if kind == "jtail_ok":                             # мой хвост (С9) основа перебазировала
            self.reserve_tail_ok_in(body)
            return []
    except (KeyError, TypeError, ValueError) as e:
        log.warning("гость: «%s» не того вида: %s", kind, e)
    return []

def _gj_takeover(self) -> list[tuple[str, dict]]:
    """Основа не передала бота и не на связи (бот резерва решил забрать Telegram сам) —
    эпоха + 1 моя, держатель с последнего применённого."""
    meta = self.db.jrn_meta()
    if meta["holder"] == "self":
        # эпоха уже моя: держатель — нечего брать; огорожен (старт гостя без состава, без большинства
        # «да») — ограждение снимают состав и голоса, а не повтор takeover на каждый hello (иначе
        # эпоха + 1 и вебхук до первого большинства)
        return []
    e = self._gj_yielded()
    if e:
        # эпоху после меня взяла основа (её `jstale` или проба кворума с большей эпохой): слово бота
        # резерва повторяется на каждый hello гостя, пока идёт принудительный захват, и перекрыло бы
        # её эпоху — два писателя. Новая эпоха гостю — только новым решением (передача бота, переезд)
        if self.__dict__.get("_gj_yield_told") != e:
            self.__dict__["_gj_yield_told"] = e
            log.warning("гость: эпоху %s после меня взяла основа — «основа не передала бота» её не перекрывает", e)
        return []
    got = self.db.jrn_pass(holder="self", role="holder", why="основа не передала бота",
                           fork_i=int(meta["applied"]))
    if got is not None:
        log.warning("гость: основа не передала бота — эпоха %s здесь", got["epoch"])
        self._gj()["released"] = None
        self.__dict__["_gj_take_tg"] = True
    return []

REARM_DONE = {"e": 0, "rearm": True}      # ответ боту резерва: пишу снова по его слову (он вернёт и Telegram)


class _TailDisputed(Exception):
    """Перенос своего хвоста после возврата права записи дал бы спорное: перенос откатывается
    целиком — спорное здесь некому показать, а снятое с хвоста пропало бы молча."""


def _gj_rearm(self) -> list[tuple[str, dict]]:
    """`takeover{rearm}`: администратор резерва вернул право записи — основа взяла эпоху после меня и
    снова пропала (её не видно дольше порога живости). Эпоха + 1 моя с последнего применённого, свой
    хвост — поверх своей базы, отметки уступки — сняты, вебхук — сюда, как при «основа не передала
    бота»; боту резерва — `jro{e: 0, rearm}` (и `kept` — сколько правок хвоста осталось неперенесёнными).
    Держатель уже я — ничего (возврат, оборванный после эпохи, — доделать); отметки уступки нет —
    обычные правила `takeover`, взял эпоху — тот же ответ.

    Порядок — чтобы обрыв на любом шаге не терял правок и не давал второго писателя: отметка «возврат
    идёт» (`rsv_qlog.rearm`) → эпоха → хвост → отметки уступки вместе с «возврат идёт» одной записью.
    Оборвалось до эпохи — отметка снимается на старте (эпохи нет — решения человека тоже: он видел
    «нет связи»); после — первый такт журнала доделывает хвост и отметки (`_gj_rearm_resume`)."""
    meta = self.db.jrn_meta()
    if meta["holder"] == "self":
        if self.rsv_get("rsv_qlog").get("rearm"):
            return self._gj_rearm_finish()
        return []
    e = self._gj_yielded()
    if not e:
        out = self._gj_takeover()
        return out + [("jro", dict(REARM_DONE))] if self.db.jrn_meta()["holder"] == "self" else out
    if not epoch_sane(int(meta["epoch"]), e):
        log.warning("гость: эпоха %s при отметке уступки %s — вне разумного, право записи не беру", meta["epoch"], e)
        return []
    self.rsv_update("rsv_qlog", rearm={"e": int(e), "at": timeutil.now_iso()})
    got = self.db.jrn_pass(holder="self", role="holder", why="администратор резерва вернул право записи",
                           fork_i=int(meta["applied"]))
    if got is None:
        self.rsv_update("rsv_qlog", rearm=None)
        return []
    log.warning("гость: администратор резерва вернул право записи — эпоха %s здесь (после эпохи %s основы)",
                got["epoch"], e)
    return self._gj_rearm_finish()

def _gj_rearm_finish(self) -> list[tuple[str, dict]]:
    """Эпоха моя по решению администратора резерва: хвост, затем отметки уступки и «возврат идёт» —
    одной записью (эпоха — до них: не встала — отметки на месте, и повтор слова о том же не
    перекроет её; хвост — до них: оборвалось на нём — первый такт доделает), вебхук — сюда."""
    kept = self._gj_rearm_tail()
    qlog = self.rsv_get("rsv_qlog")
    marks = {k: None for k in ("yielded", "adopted", "rearm") if qlog.get(k)}
    if marks:
        self.rsv_update("rsv_qlog", **marks)
    self.__dict__.pop("_gj_yield_told", None)
    self._gj()["released"] = None
    self.__dict__["_gj_take_tg"] = True
    return [("jro", {**REARM_DONE, **({"kept": kept} if kept else {})})]

def _gj_rearm_tail(self) -> int:
    """Свой хвост после возврата права записи. Отложенный (`hold`: точки расхождения не было — правки
    так и лежат в базе) — прочь, как при возврате эпохи правилом лидера кворума (quorum/fence).
    Откаченный и ждущий отправки (`wait`: основа назвала точку) — поверх своей базы тем же телом,
    что «перенести здесь» (tail: `reserve_tail_self`), но без уведомлений: администратору основы
    отсюда не сказать, а администратор резерва увидит итог всплывашкой; основе `jtail` больше не
    идёт — хвоста нет. Спорное или отказ базы — перенос откатывается целиком, хвост остаётся как был
    (строкой журнала); ответ — сколько правок в нём осталось (0 — перенесено или нечего)."""
    if self.db.jrn_tail_held():
        self.db.jrn_tail_drop_held()
        log.info("гость: отложенный хвост снят — правки остаются в базе, держатель здесь")
    if not self.reserve_tail_pending():
        return 0
    evs = self.db.jrn_tail_rows()
    before = self.db.jrn_last_i()

    def whole(_conn, rpt) -> None:
        if rpt.disputed:
            raise _TailDisputed(len(rpt.disputed))
    try:
        rpt = self.db.jrn_rebase(evs, before_commit=whole, sender=bool(getattr(self, "guest", False)))
    except _TailDisputed as ex:
        log.warning("гость: свой хвост (%d событий) не перенесён после возврата права записи — спорных %s, "
                    "хвост остаётся", len(evs), ex)
        return len(evs)
    except Exception as ex:                                # noqa: BLE001 — замок и отказ базы: хвост на месте
        log.error("гость: свой хвост (%d событий) не перенесён после возврата права записи: %s", len(evs), ex)
        return len(evs)
    self._tail_self_done(before)
    log.info("гость: свой хвост перенесён после возврата права записи: %d событий, перенесено %d, пропущено %d",
             len(evs), rpt.moved, rpt.skipped)
    return 0

def _gj_rearm_resume(self) -> list[tuple[str, dict]]:
    """Первый такт журнала процесса: возврат права записи оборвался (отметка `rsv_qlog.rearm` на
    месте). Эпоха не взята — отметка прочь (решения нет: бот резерва вернул свой факт, человек видел
    «нет связи»); взята — доделать хвост и отметки, боту резерва — тот же ответ."""
    if not self.rsv_get("rsv_qlog").get("rearm"):
        return []
    if self.db.jrn_meta()["holder"] != "self":
        self.rsv_update("rsv_qlog", rearm=None)
        log.warning("гость: возврат права записи оборвался до взятия эпохи — отметка снята")
        return []
    log.warning("гость: возврат права записи оборвался после взятия эпохи — доделываю")
    return self._gj_rearm_finish()

def guest_jrn_ro(self) -> dict:
    """Слово `jro` боту резерва: эпоху после меня взяла основа, и я не пишу — `{e, at}` (её эпоха и
    когда уступил); иначе `{e: 0}`. Держатель — я (и огороженный кворумом или отметкой «вебхук
    не здесь») — не уступка: `{e: 0}`."""
    if not self.guest_jrn_on() or self.db.jrn_meta()["holder"] == "self":
        return {"e": 0}
    mark = self._gj_yield_mark()
    return {"e": int(mark.get("e") or 0), "at": str(mark.get("at") or "")} if mark else {"e": 0}

def _gj_yield_mark(self) -> dict:
    """Отметка уступки (`rsv_qlog.yielded` или `adopted`) с эпохой; нет — пусто."""
    qlog = self.rsv_get("rsv_qlog")
    for key in ("yielded", "adopted"):
        mark = qlog.get(key) or {}
        if int(mark.get("e") or 0):
            return dict(mark)
    return {}

def _gj_yielded(self) -> int:
    """Эпоха, которую основа взяла после того, как её держал гость (0 — не брала). Отметка — в базе
    гостя (`rsv_qlog`: `yielded` — по `jstale`, `adopted` — по пробе кворума), переживает перезапуск
    юнита и уходит с хранилищем зоны."""
    return int(self._gj_yield_mark().get("e") or 0)

def _gj_yielded_put(self, e: int) -> None:
    if e:
        self.rsv_update("rsv_qlog", yielded={"e": int(e), "at": timeutil.now_iso()})
    elif self.rsv_get("rsv_qlog").get("yielded"):
        self.rsv_update("rsv_qlog", yielded=None)

# ── возврат ─────────────────────────────────────────────────────────────
def guest_jrn_drained(self) -> bool:
    """Основа подтвердила все мои события эпохи, которую я держал, и мой хвост (С9:
    основа взяла эпоху раньше) перебазирован."""
    meta = self.db.jrn_meta()
    own = int(self._gj().get("own_e") or 0) or int(meta["epoch"])
    return not self.db.jrn_events_after(int(meta["acked"]), 1, epoch=own) and not self.reserve_tail_pending()

def guest_jrn_release(self) -> dict:
    """Возврат: решений больше не пишу (следование), основе — до какого номера моё."""
    meta = self.db.jrn_meta()
    last = self.db.jrn_last_i()
    epoch = int(meta["epoch"])
    if meta["holder"] == "self":
        # и огороженный держатель (старт без состава или без большинства «да») отдаёт эпоху основе:
        # иначе он остался бы self/follower под прежней e, пробы голосующих сняли бы ограждение — и
        # гость снова писал бы под той же эпохой, что основа (два писателя до bye)
        self._gj()["own_e"] = epoch
        # право записи — основе (эпоха + 1 у неё), но свои события остаются в базе — досылаются,
        # пока основа не подтвердит (не хвост: она их ждёт и применит)
        self.db.jrn_pass(holder="peer", role="follower", why="возврат: право записи — основе", fork_i=last,
                         epoch=epoch, keep_own=True)
        self._gj_yielded_put(int(self.db.jrn_meta()["epoch"]))   # отдал своей рукой — `takeover` не перекроет
    return {"line": self.db.jrn_line(), "epoch": epoch, "last": last}
