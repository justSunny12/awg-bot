"""
handover.py — часть пакета journal (см. __init__): передача права записи при
переезде кнопкой и возврате, когда направление идёт журналом.

Реплики нет — у второй стороны уже есть всё подтверждённое:

- переезд кнопкой (основа): свои события подтверждены резервом → эпоха второй
  стороне одной транзакцией (здесь следование) → `released{epoch, last}`;
  резерв отдаёт это гостю, тот догоняет события основы по `last`, берёт
  эпоху и ставит вебхук — без перезапуска;
- возврат (гость → резерв → основа): гость ждёт подтверждений основы на
  последние записи (не дольше JRN_DRAIN_S гостя), уходит в следование и говорит
  `released{epoch, last}`; основа берёт эпоху, догнав по `last` (иначе — `jneed`
  раз в JRN_NEED_S, по сроку шага — без недостающего), — без слияния и
  перезапуска, отчёт Т-РУ5б — сводка эпохи;
- гость только читает (основа взяла эпоху после него и снова пропала): факт —
  его словом `jro{e, at}` в `rsv_in.guest_ro` до конца приёма; право записи
  ему возвращает только администратор резерва — `takeover{rearm}`, пока приём
  идёт и второй сервер недоступен; ответ гостя «пишу» (`jro{e: 0, rearm}`)
  возвращает ему и Telegram, если основа его забирала (`tg_retake`, как после
  пульта), — сначала право записи, затем вебхук: гость с журналом ставит его
  только держателем.
"""
from __future__ import annotations

import json
import time
import logging
from typing import Any

from awgbot.agent.reserve.journal.ship import EPOCH_MAX
from awgbot.common import livestep, pairid1

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
HOSTING: Any = None                                 # awgbot.domain.services.reserve.state.HOSTING
_LOCK: Any = None                                   # awgbot.domain.services.reserve.state._LOCK
RELEASED_WAIT_S: Any = None                         # awgbot.domain.services.reserve.outbound.RELEASED_WAIT_S
timeutil: Any = None                                # awgbot.util.timeutil
event: Any = None                                   # awgbot.util.rsvjrn.event — в момент вызова
rt: Any = None                                      # awgbot.domain.notices.reserve_tail — в момент вызова
ReserveHandoverMixin: Any = None                    # прежний класс-примесь: собирает прежний путь



JRN_NEED_S = 10                   # возврат и догон гостя: просьба досылки `jneed` — не чаще
UNMOVED_MAX = EPOCH_MAX           # непереданных записей хвоста — в пределе номеров журнала, как эпоха


def unmoved_count(raw: object) -> int:
    """Поле `unmoved` слова `released` (сколько записей хвоста из открытия гость так и не перенёс):
    целое от 1 до предела; не по форме (не целое, логическое, отрицательное, сверх предела) — как без
    поля, 0."""
    return raw if type(raw) is int and 0 < raw < UNMOVED_MAX else 0


def _release_jrn(self, out: dict) -> dict | None:
    """Передача бота с журналом: всё моё у резерва (подтверждено) — эпоха второй
    стороне одной транзакцией (здесь следование), `released{epoch, last}` без реплики:
    гость догонит события по `last` и возьмёт эпоху."""
    meta = self.db.jrn_hand_over(why="передача бота")     # проверка и переход — одной транзакцией
    if meta is None:
        log.warning("резерв: не все правки подтверждены резервом — передачу бота откладываю")
        return None
    epoch, last = int(meta["epoch"]), int(meta["fork_i"])
    self._out_step("released", RELEASED_WAIT_S, released_at=timeutil.now_iso(), poll_woken=0)
    self.reserve_set_poll("away", why="released")
    log.info("резерв: бот передан «%s» — эпоха %s, правки по %s", self.reserve_peer_name(), epoch, last)
    return {"gen": int(out.get("gen") or 0), "blob": "", "epoch": epoch, "last": last}

def reserve_released_jrn_store(self, epoch: int, last: int) -> list[tuple]:
    """`released{epoch, last}` от основы (кнопка, журнал): гостю — он догонит события
    основы по `last`, возьмёт эпоху и поставит вебхук; гость не перезапускается."""
    inn = self._inn()
    if str(inn.get("state") or "") != "taking":
        log.info("резерв: released вне приёма — пропущен")
        return []
    self.rsv_update("rsv_in", replica_at=timeutil.now_iso(), jrn_released={"epoch": int(epoch), "last": int(last)})
    return [("guest", "released", {"line": self.reserve_keep_line(), "epoch": int(epoch), "last": int(last)})]

def reserve_guest_hello_jrn(self) -> list[tuple]:
    """Гость (пере)подключился к локальному каналу: передача бота от основы, если она
    уже была, — ему снова (она живёт у него только в памяти)."""
    inn = self._inn()
    if str(inn.get("state") or "") not in ("taking", "serving"):
        return []
    if inn.get("tg_take_forced"):
        return [("guest", "takeover", {})]                # основа не передала бота — эпоха гостю
    rel = inn.get("jrn_released")
    if str(inn.get("state") or "") != "taking" or not rel:
        return []
    return [("guest", "released", {"line": self.reserve_keep_line(), "epoch": int(rel["epoch"]),
                                   "last": int(rel["last"])})]

def reserve_guest_journal_release(self) -> list[tuple]:
    """Возврат, а гостя нет (резерв перезагрузился посреди обслуживания): его журнал
    данных на диске — основе как есть (записи под её K, номера подряд от точки
    расхождения), затем `released{epoch, last}`; основа применит и возьмёт эпоху."""
    from awgbot.agent.reserve.journal.ship import EV_BYTES
    line = self.reserve_keep_line()
    if not line:
        return []
    st = self.guest_jrn_store()
    recs = [r for r in st.events() if event.head(r).line == line]
    cnts = [r for r in st.counts("b") if event.head(r).line == line]
    if not recs:
        return []                                         # своих событий гость не оставил — прежний ответ
    acts: list[tuple] = []
    for group in event.runs(recs, EV_BYTES):
        g0 = event.head(group[0])
        acts.append(("send", "jev", {"line": line, "e": g0.e, "from": g0.n, "n": len(group),
                                     "blob": b"".join(group).hex()}))
    for r in cnts:
        acts.append(("send", "jcnt", {"line": line, "side": "b", "s": event.head(r).n, "blob": r.hex()}))
    last = event.head(recs[-1])
    acts.append(("send_released", {"gen": int(self.rsv_get("rsv_pkg_in").get("gen") or 0), "blob": "",
                                   "epoch": last.e, "last": last.n}))
    log.warning("резерв: гостя нет — основе журнал данных гостя с диска: событий %d, пачек %d", len(recs), len(cnts))
    return acts

def reserve_guest_released_jrn(self, body: dict) -> list[tuple]:
    """Возврат с журналом: гость передал право записи (`released{epoch, last}`) — основе. Число
    непереданных записей его хвоста из открытия (`unmoved`) — основе как есть, если она говорит новой
    формой канала: сторона прежнего выпуска поля не знает (повтор на `back_req` берёт тот же `jrn_back`)."""
    inn = self._inn()
    if str(inn.get("state") or "") != "releasing":
        return []
    if str(body.get("line") or "") != self.reserve_keep_line():
        log.warning("резерв: гость передал право записи не той линии — пропущено")
        return []
    rel = {"epoch": int(body.get("epoch") or 0), "last": int(body.get("last") or 0)}
    unmoved = unmoved_count(body.get("unmoved"))
    if unmoved and pairid1.speaks(self.reserve_peer_state().get("caps")) is True:
        rel["unmoved"] = unmoved
    self.rsv_update("rsv_in", released_at=timeutil.now_iso(), jrn_back=rel)
    # `back` основы ждал остановки гостя (inbound_back `_back_after_released`) — доделать снятие зоны
    return self._back_after_released([("send_released", {"gen": int(inn.get("gen") or 0), "blob": "", **rel})])

def reserve_released_jrn_in(self, epoch: int, last: int, unmoved: object = None) -> list[tuple]:
    """Возврат с журналом: бот на резерве передал право записи по `last`. Слияния и
    перезапуска нет — база здесь уже несёт его правки (следование); эпоха — сюда
    (шаг take_tg), отчёт Т-РУ5б — сводка эпохи. `unmoved` — сколько записей хвоста из
    открытия гость не перенёс (сюда они не придут): в отчёт строкой о неприменённых
    правках; не по форме — как без поля."""
    out = self._out()
    if out.get("state") != "returning" or out.get("step") != "back_req":
        return self._released_unmoved_home(out, int(epoch), unmoved)
    n = unmoved_count(unmoved)
    if n or out.get("jrn_unmoved"):
        # в Т-РУ5б — строкой при взятии эпохи; число — последнего released (прежнее, оставшееся от
        # сорвавшегося возврата, не переживает новое слово без поля)
        self.rsv_update("rsv_out", jrn_unmoved=n or None)
    if self.db.jrn_meta()["role"] == "holder":
        # «вернуть без резерва» (С9): эпоха и так здесь, правки бота на резерве — хвостом при
        # получении; не всё перенесено — ждать (jneed), по сроку — без недостающего
        c9 = self.rsv_get("rsv_c9")
        said: list[tuple] = []
        if c9 and int(c9.get("e") or -1) != int(epoch):
            # отметка другой эпохи (прошлый эпизод, не снятый фактом): её upto — не о номерах
            # этого released, jneed по ней просил бы хвост, которого у гостя нет; что она успела
            # перенести, — администратору её сводкой, а не молча вместе с ней
            log.warning("резерв: отметка С9 эпохи %s при released эпохи %s от «%s» — устарела, снята",
                        c9.get("e"), epoch, self.reserve_peer_name())
            notes = self.reserve_c9_notes()
            said = [("notify", notes)] if notes else []
            c9 = {}
        if c9 and int(c9.get("upto") or 0) < int(last):
            self.rsv_update("rsv_out", jrn_back={"epoch": int(epoch), "last": int(last), "mono": time.monotonic(),
                                                 "need": time.monotonic(), "boot": self._host_boot(), "c9": True})
            return [("send", "jneed", {"line": self.db.jrn_line(), "from": int(c9.get("upto") or 0) + 1})]
        return said + self._jrn_back_take(int(epoch), int(last))
    applied = int(self.db.jrn_meta()["applied"])
    if applied < int(last):
        # не догнала: эпоху не беру, пока правки бота на резерве не применены (он ждёт и досылает)
        self.rsv_update("rsv_out", jrn_back={"epoch": int(epoch), "last": int(last), "mono": time.monotonic(),
                                             "need": time.monotonic(), "boot": self._host_boot()})
        log.info("резерв: бот на «%s» передал право записи по %s, применено по %s — догоняю",
                 self.reserve_peer_name(), last, applied)
        return [("send", "jneed", {"line": self.db.jrn_line(), "from": applied + 1})]
    return self._jrn_back_take(int(epoch), int(last))

def _released_unmoved_home(self, out: dict, epoch: int, unmoved: object) -> list[tuple]:
    """`released` вне возврата. Основа дома после срыва переезда, её `back` остановил живого гостя
    (inbound_back `_back_after_released`), а тот не перенёс хвост из открытия: сколько в нём записей
    (`unmoved`) — в отметку С9 той же эпохи (итог скажет её закрытие, journal/c9 `reserve_c9_notes`,
    c9wait «не ждать»); отметки нет или она другой эпохи — ждать нечего, сразу отдельным
    уведомлением. Без числа, вне дома и у гостя — пропущен, как прежде."""
    n = unmoved_count(unmoved)
    if not n or getattr(self, "guest", False) or str(out.get("state") or "home") != "home":
        log.info("резерв: released вне возврата — пропущен")
        return []
    c9 = self.rsv_get("rsv_c9")
    try:
        same = bool(c9) and int(c9.get("e")) == int(epoch)
    except (TypeError, ValueError):
        same = False                                      # порченая отметка — не эта эпоха
    name = self.reserve_peer_name()
    if same:
        self.rsv_update("rsv_c9", unmoved=n)
        log.warning("резерв: гость на «%s» остановлен, хвост из открытия не перенесён (%d записей) — скажу при "
                    "снятии отметки С9 эпохи %s", name, n, epoch)
        return []
    log.warning("резерв: гость на «%s» остановлен, хвост из открытия не перенесён (%d записей), отметки С9 "
                "эпохи %s нет — говорю сразу", name, n, epoch)
    notes = self._c9_unmoved_notes([], n)
    return [("notify", notes)] if notes else []

def _jrn_back_caught_up(self) -> list[tuple]:
    """После применения: возврат ждал догона и догнал — эпоха сюда."""
    jb = self.rsv_get("rsv_out").get("jrn_back") if not getattr(self, "guest", False) else None
    if not jb or int(self.db.jrn_meta()["applied"]) < int(jb.get("last") or 0):
        return []
    return self._jrn_back_take(int(jb.get("epoch") or 0), int(jb.get("last") or 0))

def _jrn_back_prior_boot(jb: dict, boot: str, now: float) -> bool:
    """Отметки догона записаны в прежней загрузке хоста: признак загрузки другой — или (отметка
    прежнего вида, без признака) момент начала впереди нынешних часов."""
    if livestep.mono_boot_lost(jb.get("boot"), boot):
        return True
    try:
        mark = float(jb.get("mono") or 0)
    except (TypeError, ValueError):
        return False
    return bool(mark) and mark > now + 1.0

def reserve_jrn_back_tick(self, out: dict) -> list[tuple]:
    """Возврат ждёт догона: просьба досылки раз в JRN_NEED_S; не догнала за срок шага —
    эпоха сюда всё равно (номера — после последнего у бота на резерве), недостающее —
    строкой журнала. Отметки — на монотонных часах с признаком загрузки хоста. Записанные
    до перезагрузки (признак другой или отметка впереди часов) — срок заново на этой
    загрузке и просьба сразу: правки гостя резерв отдаёт по первой просьбе (из хранилища или
    журнала гостя на диске), а взятая без них эпоха теряет их насовсем — «без недостающего»
    только по сроку, вышедшему уже на этой загрузке."""
    jb = dict(out.get("jrn_back") or {})
    now = time.monotonic()
    boot = self._host_boot()
    applied = int(self.rsv_get("rsv_c9").get("upto") or 0) if jb.get("c9") else int(self.db.jrn_meta()["applied"])
    if applied >= int(jb.get("last") or 0):
        return self._jrn_back_take(int(jb.get("epoch") or 0), int(jb.get("last") or 0))
    if _jrn_back_prior_boot(jb, boot, now):
        self.rsv_update("rsv_out", jrn_back={**jb, "mono": now, "need": now, "boot": boot})
        log.info("резерв: догон правок бота на «%s» пережил перезагрузку — срок заново, прошу с %s",
                 self.reserve_peer_name(), applied + 1)
        return [("send", "jneed", {"line": self.db.jrn_line(), "from": applied + 1})]
    if livestep.mono_since(jb.get("mono"), now) > RELEASED_WAIT_S:
        log.error("резерв: правки бота на «%s» с %s по %s не пришли — возврат без них",
                  self.reserve_peer_name(), applied + 1, jb.get("last"))
        if not jb.get("c9"):
            self.db.jrn_bump(int(jb.get("last") or 0))
        self.rsv_update("rsv_out", jrn_lost=[applied + 1, int(jb.get("last") or 0)])   # в Т-РУ5б — строкой
        return self._jrn_back_take(int(jb.get("epoch") or 0), int(jb.get("last") or 0))
    if livestep.mono_since(jb.get("need"), now) > JRN_NEED_S:
        self.rsv_update("rsv_out", jrn_back={**jb, "need": now})
        return [("send", "jneed", {"line": self.db.jrn_line(), "from": applied + 1})]
    return []

def _jrn_back_take(self, epoch: int, last: int) -> list[tuple]:
    out = self._out()
    report = dict(out.get("jrn_report") or {})
    report.setdefault("lost", [])
    lost = list(out.get("jrn_lost") or [])
    if len(lost) == 2 and int(lost[1]) >= int(lost[0]):
        report["lost"].append(rt.jrn_lost(self.reserve_peer_name(), int(lost[0]), int(lost[1])))
    unmoved = unmoved_count(out.get("jrn_unmoved"))
    if unmoved:
        # хвост из открытия, который гость не перенёс, — те же неприменённые правки гостевого экземпляра
        report["lost"].append(rt.jrn_lost(self.reserve_peer_name(), 1, unmoved))
    mine = list(out.get("jrn_lost_mine") or [])
    if len(mine) == 2 and int(mine[1]) >= int(mine[0]):
        report["lost"].append(rt.jrn_mine_lost(self.reserve_peer_name(), int(mine[0]), int(mine[1])))
    report.pop("extended", None)
    log.info("резерв: сводка эпохи %s: %s", epoch, json.dumps(report, ensure_ascii=False))
    self.reserve_monthly_settle()
    # сводка и шаг — одной записью: оборвись процесс между двумя, шаг остался бы back_req без отметок
    # догона, а повтор того же released собрал бы сводку заново из уже снятых — пустой
    self._out_step("take_tg", take_tg_tries=0, take_tg_told=False,   # эпоха — здесь (reserve_epoch_sync)
                   guest_stopped=True, merge_report=report, jrn_report=None, jrn_back=None, jrn_lost=None,
                   jrn_lost_mine=None, tail_skip=None, **({"jrn_unmoved": None} if "jrn_unmoved" in out else {}))
    return [("take_tg",), ("live",)]

# ── гость только читает: факт и возврат права записи ────────────────────
REARM_WORD = ("takeover", {"rearm": True})

def reserve_guest_ro_in(self, body: dict) -> None:
    """Слово гостя `jro{e, at}` (на каждый hello и по смене): эпоху `e` после него взяла основа, он
    не пишет; `e` 0 — пишет снова или уступки не было. Факт — `rsv_in.guest_ro`, только пока приём
    идёт; то же значение второй раз не пишется."""
    try:
        e = int((body or {}).get("e") or 0)
    except (TypeError, ValueError):
        e = 0
    with _LOCK:
        inn = self._inn()
        cur = inn.get("guest_ro") or None
        if str(inn.get("state") or "") not in HOSTING:
            return
        if e <= 0:
            if cur:
                self.rsv_update("rsv_in", guest_ro=None)
                log.info("резерв: гостевой экземпляр «%s» снова пишет решения", self.reserve_peer_name())
            return
        new = {"e": e, "at": str((body or {}).get("at") or "")[:40]}
        if cur == new:
            return
        self.rsv_update("rsv_in", guest_ro=new)
    log.warning("резерв: гостевой экземпляр «%s» только читает — эпоху %s взяла основа", self.reserve_peer_name(), e)

def reserve_guest_ro_view(self) -> dict:
    """Факт «гостевой экземпляр только читает» для карточки: `{e, at}`, пока пользователи второй стороны
    здесь и не возвращаются (serving: на возврате гость отдаёт эпоху сам — это не уступка); иначе пусто."""
    inn = self._inn()
    ro = inn.get("guest_ro") or {}
    if str(inn.get("state") or "") != "serving" or not isinstance(ro, dict) or not int(ro.get("e") or 0):
        return {}
    return {"e": int(ro["e"]), "at": str(ro.get("at") or "")}

def reserve_guest_rearm_check(self) -> str:
    """Можно ли вернуть гостю право записи: пусто — можно; иначе код — приём не идёт (`not_serving`),
    гость не сказал, что только читает (`not_ro`), второй сервер не недоступен (`peer_seen`)."""
    if str(self._inn().get("state") or "") != "serving":
        return "not_serving"
    if not self.reserve_guest_ro_view():
        return "not_ro"
    if self.reserve_peer_seen() != "down":
        return "peer_seen"
    return ""

def reserve_guest_rearm_take(self) -> dict | None:
    """Нажатие «да»: проверка заново и снятие факта — под одним замком (второе нажатие видит факт
    снятым и слова гостю не даёт). `{word, ro}` — слово гостю и снятый факт (для `undo`, если слово
    не ушло или гость не ответил); устарело — None, ничего не меняется. Отметка `rearm_ask` — слово
    ушло, ответа ещё нет: её снимает ответ гостя, и `undo` после него факт не возвращает."""
    with _LOCK:
        why = self.reserve_guest_rearm_check()
        if why:
            log.info("резерв: вернуть право записи гостевому экземпляру — устарело (%s)", why)
            return None
        ro = self.reserve_guest_ro_view()
        self.rsv_update("rsv_in", guest_ro=None, rearm_ask=timeutil.now_iso())
    log.warning("резерв: администратор вернул право записи гостевому экземпляру «%s» (эпоха основы %s)",
                self.reserve_peer_name(), ro.get("e"))
    return {"word": (REARM_WORD[0], dict(REARM_WORD[1])), "ro": ro}

def reserve_guest_rearm_undo(self, ro: dict) -> None:
    """Слово гостю не ушло или он не ответил — факт обратно, если приём идёт, гость за это время не
    сказал своё и его ответа на слово не было (ответ после срока снимет факт снова)."""
    with _LOCK:
        inn = self._inn()
        asked = bool(inn.get("rearm_ask"))
        if asked:
            self.rsv_update("rsv_in", rearm_ask=None)
        if asked and str(inn.get("state") or "") in HOSTING and not inn.get("guest_ro") \
                and int((ro or {}).get("e") or 0):
            self.rsv_update("rsv_in", guest_ro={"e": int(ro["e"]), "at": str(ro.get("at") or "")})

def _rearm_tg_taken(self, inn: dict) -> bool:
    """Основа забирала Telegram за время короткого возврата: гость сказал «вебхук не здесь», основа
    прислала `taken`, или пульт у неё (её `st.tg_pult` без отдачи)."""
    pult = str(self.reserve_peer_state().get("tg_pult") or "")
    return bool(inn.get("webhook_foreign") or inn.get("peer_tg_taken")
                or (pult and str(inn.get("pult_back") or "") != pult))

def reserve_guest_rearm_tg_view(self) -> bool:
    """Диалогу: вернёт ли кнопка гостю и Telegram (основа его забирала) — цена словами."""
    inn = self._inn()
    return str(inn.get("state") or "") == "serving" and self._rearm_tg_taken(inn)

def reserve_guest_rearm_done(self, body: dict) -> list[tuple]:
    """Ответ гостя на `takeover{rearm}` — `jro{e: 0, rearm}`: он снова пишет. Факт «только читает» и
    отметка `rearm_ask` — прочь. Основа забирала Telegram — вернуть гостю, как при отдаче пульта
    (pult/peer `reserve_pult_back_in`): отметки «вебхук не здесь» и `taken` снимаются, пульт основы
    считается отданным, гостю — `tg_retake`; `rearm_tg` держит явное `tg{foreign}` и повтор
    `tg_retake` на hello гостя, пока он не скажет, что вебхук снова его. Не забирала — ничего
    сверх снятия факта. Ответ после срока ожидания кнопки — то же: право записи гость уже взял,
    вебхук без него оградил бы гостя снова."""
    superseded = int((body or {}).get("superseded") or 0)
    with _LOCK:
        inn = self._inn()
        state = str(inn.get("state") or "")
        if state not in HOSTING:
            return []
        fields: dict[str, Any] = {k: None for k in ("guest_ro", "rearm_ask") if inn.get(k)}
        tg = state == "serving" and self._rearm_tg_taken(inn)
        if tg:
            pult = str(self.reserve_peer_state().get("tg_pult") or "")
            fields.update(webhook_foreign=False, peer_tg_taken="", rearm_tg=timeutil.now_iso())
            if pult and str(inn.get("pult_back") or "") != pult:
                fields.update(pult_back=pult, pult_retaken="")
        if fields:
            self.rsv_update("rsv_in", **fields)
    name = self.reserve_peer_name()
    log.warning("резерв: гостевой экземпляр «%s» снова пишет решения по слову администратора%s", name,
                f" — правок хвоста заменено более поздними решениями основы: {superseded}" if superseded else "")
    if not tg:
        return []
    log.warning("резерв: Telegram бота «%s» — снова гостю (основа его забирала)", name)
    return [("guest", "tg_retake", {})]

def reserve_guest_rearm_tg_pending(self) -> bool:
    """Telegram возвращён гостю кнопкой, а он ещё не сказал, что вебхук снова его: на hello гостя —
    `tg_retake` снова (слово прежней сессии могло не дойти, а вебхук прошлой постановки — чужой)."""
    inn = self._inn()
    return str(inn.get("state") or "") == "serving" and bool(inn.get("rearm_tg"))
