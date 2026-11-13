"""
fence.py — часть пакета quorum (см. __init__): решения лидера — лишение
кворума и возврат к лидерству через журнал (`jrn_fence`/`jrn_unfence`),
старт без права записи, принятие чужой эпохи по пробе (`jrn_adopt`),
плановая пауза (`qpause`), загородка бота.

Лишённый кворума лидер — держатель `self` с ролью `follower`: запрет решений
в базе и выключенные задания — те же, что у следования; Telegram
обслуживается только экранами резерва (Т-К10 админу, Т-К9 остальным). Отметка
эпизода — `rsv_qlog.fenced` (строка Т-К2, Т-К7 один раз). Режима «только
наблюдать» нет: решения — всегда, когда кворум включён и v ≥ 2
(`reserve_quorum_decisions`); при одном голосующем (v = 1) ограждения нет —
судьбу сервера не решает один голос.
"""
from __future__ import annotations

import time

from awgbot.common import config

from awgbot.proto import events as ev
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
timeutil: Any = None                                # awgbot.util.timeutil
HOSTING: Any = None                                 # awgbot.domain.services.reserve.state.HOSTING
epoch_sane: Any = None                              # awgbot.domain.services.reserve.journal.ship.epoch_sane — в момент вызова
rn: Any = None                                      # awgbot.domain.notices.reserve — в момент вызова
rsvactions: Any = None                              # awgbot.runtime.rsvactions — в момент вызова
ReserveQuorumFenceMixin: Any = None                 # прежний класс-примесь: собирает прежний путь


def reserve_quorum_fenced(self) -> bool:
    """Лишён ли кворума этот процесс (для загородки бота): по отметке такта."""
    return bool(self.__dict__.get("_quo_fenced"))

def reserve_quorum_barred(self) -> bool:
    """Решений от админа не исполнять: лишён кворума по отметке такта или по
    журналу (держатель `self` с ролью `follower` — так и после перезапуска,
    пока такт отметку не поставил). Страховка доменных действий за загородкой бота."""
    return self.reserve_quorum_fenced() or self._quorum_jrn_fenced()

def _quorum_jrn_fenced(self) -> bool:
    try:
        meta = self.db.jrn_meta()
    except Exception:                                     # noqa: BLE001
        return False
    return meta["holder"] == "self" and meta["role"] == "follower"

# ── действия лидера ─────────────────────────────────────────────────────
def reserve_quorum_fence_apply(self, act: str, ld) -> list[tuple]:
    """`fence` / `unfence` / `start` правила лидера → журнал и события администратору."""
    now = time.monotonic()
    y, v = ld.yes_count(now), ld.v
    name = str(config.SERVER_NAME or "")
    qlog = self.rsv_get("rsv_qlog")
    fenced = dict(qlog.get("fenced") or {})
    if act in ("fence", "start"):
        why = "кворум: да %d из %d" % (y, v) if act == "fence" else "кворум: старт — жду большинства «да»"
        meta = self.db.jrn_fence(why=why)
        if meta is None and not self._quorum_jrn_fenced():
            return []
        self.__dict__["_quo_fenced"] = True
        if not fenced.get("since") or fenced.get("on") is False:
            fenced = {"on": True, "since": timeutil.now_iso(), "told": False, "start": act == "start"}
        fenced["on"] = True
        self.rsv_update("rsv_qlog", fenced=fenced)
        if act == "fence" and not fenced.get("told"):
            fenced["told"] = True
            self.rsv_update("rsv_qlog", fenced=fenced)
            self.agent.events.emit(ev.evt_reserveQuorum_fenced, "", {"server": name, "yes": int(y), "voters": int(v),
                                                                     "since": str(fenced["since"])})
        return []
    if act == "unfence":
        if self.__dict__.get("_guest_hook_foreign"):
            return []                                     # гость: вебхук у основы — «да» голосов права записи не вернут
        why_u = "кворум: да %d из %d" % (y, v)
        meta_now = self.db.jrn_meta()
        adopted = dict(qlog.get("adopted") or {})
        if meta_now["holder"] == "peer" and adopted:
            # эпоху принял по пробе (кандидат забирал). «Да» большинства — не доказательство, что
            # пользователей не взяли (это обычное Q2): к записи — только по факту живой второй
            # стороны, сказавшей после принятия, что моих пользователей у неё нет
            if not self._quorum_adopted_idle_fact(adopted):
                # строка — одна на эпизод принятия (эпоха и момент записи `adopted`): эпизод снимают и пути
                # мимо этого места (возврат эпохи журналом, срыв переезда), и отметка «сказано» на процесс
                # съела бы строку следующего эпизода
                episode = [int(adopted.get("e") or 0), str(adopted.get("at") or "")]
                if self.__dict__.get("_quo_adopt_wait_told") != episode:
                    self.__dict__["_quo_adopt_wait_told"] = episode
                    log.warning("кворум: большинство «да» снова здесь, но эпоху %s держит «%s» — жду её слова",
                                meta_now["epoch"], self.reserve_peer_name())
                ld.fence_now(now)                         # правило спросит снова через окно U
                return []
            meta = self.db.jrn_pass(holder="self", role="holder", why=why_u, fork_i=int(meta_now["applied"]))
            self.db.jrn_tail_drop_held()
            self.rsv_update("rsv_qlog", adopted=None)
            self.__dict__.pop("_quo_adopt_wait_told", None)
            if meta is not None and hasattr(self, "reserve_follow_clear"):
                self.reserve_follow_clear()
            log.warning("кворум: «%s» на связи без моих пользователей, большинство «да» здесь — эпоха %s здесь",
                        self.reserve_peer_name(), (meta or meta_now)["epoch"])
        else:
            meta = self.db.jrn_unfence(why=why_u)
        self.__dict__["_quo_fenced"] = False
        told = bool(fenced.get("told"))
        if fenced:
            self.rsv_update("rsv_qlog", fenced={**fenced, "on": False, "until": timeutil.now_iso()})
        if meta is not None and told:
            self.agent.events.emit(ev.evt_reserveQuorum_unfenced, "", {"server": name, "yes": int(y), "voters": int(v)})
        return []
    return []

def reserve_quorum_unfence_if_off(self, structural: bool = False) -> None:
    """Кворум выключен или я больше не лидер своей линии, а ограждение кворума стоит —
    снять: лидер без голосующих решений не лишается. `structural` — выключено заведомо не
    «ненадолго у меня» (вторая сторона без новой формы канала: голосования с ней нет вовсе,
    принять моих пользователей она теперь не может) — причины выключения не разбираются, но
    снимается не раньше её слова о том, что моих пользователей она не несёт: она могла забрать
    их, пока я лежал, а прежнее моё `st` у неё говорило «готов»."""
    if not self.__dict__.get("_quo_fenced") and not (self.rsv_get("rsv_qlog").get("fenced") or {}).get("on"):
        return
    if hasattr(self, "reserve_quorum_guest_phase") and self.reserve_quorum_guest_phase() == "waiting":
        return                                            # гость ждёт состав: это не «кворум выключен»
    if hasattr(self, "reserve_out") and self.reserve_out() in ("leaving", "away", "returning"):
        return                                            # в ходе переезда (по просьбе лидера) ограждение держится
    if structural and not self._quorum_peer_says_not_hosting():
        return                                            # до её слова после старта и пока мои у неё — второй писатель
    why = self.reserve_quorum_off_reasons() if hasattr(self, "reserve_quorum_off_reasons") else []
    if not structural and why and all(c in ("keys", "not_acked") for c in why):
        # выключено только у меня и ненадолго (ключи, подтверждение состава): вторая сторона может ещё
        # решать. Цифры (`timing:`) — не ненадолго: линия в `st.quo` выключена, кандидат второй стороны
        # без `active` не решает, и снять ограждение было бы некому — снимаю, как при структурном выключении
        return
    if self._quorum_jrn_fenced() and not self.__dict__.get("_guest_hook_foreign"):   # гость: вебхук у основы
        self.db.jrn_unfence(why="кворум выключен")
        log.info("кворум: ограждение снято — кворум выключен или лидер не здесь")
    self.__dict__["_quo_fenced"] = False
    fenced = dict(self.rsv_get("rsv_qlog").get("fenced") or {})
    if fenced:
        self.rsv_update("rsv_qlog", fenced={**fenced, "on": False, "until": timeutil.now_iso()})

def _quorum_fence_episode_close(self, keep_since: bool = False) -> None:
    """Эпизод «без кворума» кончился мимо правила лидера: эпоху принял от второй стороны
    (`reserve_quorum_adopt`), машина лидера пересоздана после возврата домой с правом записи или
    подстроилась под журнал, которому право записи вернули мимо неё (`_quorum_machine_sync`).
    Отметка эпизода закрыта (`on` прочь, `until`), иначе следующее лишение кворума взяло бы её
    продолжением со «сказано» прошлого — без уведомления, с моментом давнего эпизода в карточке;
    «сказано» остаётся: правило лидера, вернувшее запись после принятия, скажет «кворум вернулся»,
    как прежде. `keep_since` — эпоху держит вторая сторона, а без кворума этот сервер по-прежнему:
    карточка называет начало закрытого эпизода, если он был; иначе момента нет."""
    fenced = dict(self.rsv_get("rsv_qlog").get("fenced") or {})
    on = bool(fenced.get("on"))
    if on:
        self.rsv_update("rsv_qlog", fenced={**fenced, "on": False, "until": timeutil.now_iso()})
    self.__dict__["_quo_fenced_since"] = str(fenced.get("since") or "") if keep_since and on else ""

def reserve_quorum_unfence_unpaired(self) -> None:
    """Пары нет, а журнал огорожен кворумом (держатель `self` с ролью `follower`): снять. Голосующих
    без пары нет, такт кворума без пары выходит сразу, и снять ограждение было бы некому — запрет
    решений в базе стоял бы навсегда, новое сопряжение тоже не записалось бы (роль администратора
    второго сервера — решение). Зовут удаление пары (до сверки эпохи), старт процесса и такт без
    пары — последние двое лечат сервер, запертый так прежде."""
    if getattr(self, "guest", False) or config.GUEST or self.reserve_paired():
        return
    self.__dict__["_quo_fenced"] = False
    if not self._quorum_jrn_fenced():
        return
    if self.db.jrn_unfence(why="кворум: пары нет") is not None:
        log.warning("кворум: пары нет, а журнал огорожен — ограждение снято")

def _quorum_peer_says_not_hosting(self) -> bool:
    """Вторая сторона в этом процессе сказала своё состояние, и моих пользователей у неё нет:
    её `st` принят после старта (отметку устаревшего `st` ставит старт процесса и потеря связи,
    снимает только приём `st`) и её состояние приёма — не из HOSTING."""
    peer = self.reserve_peer_state()
    if peer.get("st_stale") or not peer.get("at"):
        return False
    return str(peer.get("inn") or "idle") not in HOSTING

def reserve_quorum_adopt(self, e: int, who: str) -> None:
    """Проба или слово несут эпоху больше моей: эпоху держит другая сторона —
    следование без приращения (`jrn_adopt`); ограждение кворума при этом не
    нужно (держатель — не я), но машина лидера огораживается (её «да» не должны
    снимать ограждение, пока эпоху не вернул журнал). Отметка принятия — на диске
    (`rsv_qlog.adopted`) и раньше записи в журнал: страховка такта в другом потоке и
    после перезапуска эпоху не вернёт — вернёт правило лидера по факту второй
    стороны; второй стороне уходит `qstate` — её свежий `st` и есть этот факт.
    В ходе передачи кнопкой (leaving до released) эпоха пробы — поднятая кандидатом
    после «забираю», а не факт: передачу делает моя рука (hand_over), принимать нечего."""
    mine = self.reserve_quorum_epoch()
    skip = ""
    if not epoch_sane(int(e), int(mine)):
        skip = "insane"
    elif hasattr(self, "reserve_out") and self.reserve_out() == "leaving":
        skip = "leaving"
    if skip:
        told = self.__dict__.setdefault("_quo_adopt_skip_told", set())
        if (int(e), skip) not in told:                    # строка журнала один раз на (эпоха, причина): пробы идут каждые секунды
            told.add((int(e), skip))
            if skip == "insane":
                log.warning("кворум: эпоха %s от %s — вне разумного при моей %s, не принимаю", e, who, mine)
            else:
                log.info("кворум: эпоха %s от %s в ходе передачи — не принимаю (передачу делаю сам)", e, who)
        return
    self.__dict__.pop("_quo_adopt_skip_told", None)
    word = {"kind": "probe", "e": int(e), "who": str(who)[:64]}
    if hasattr(self, "_gj_yield_ready") and not self._gj_yield_ready(word):
        return                                            # гость: хвост из открытия сначала (journal/guestj_yield)
    self.rsv_update("rsv_qlog", adopted={"e": int(e), "at": timeutil.now_iso(), "at_ts": timeutil.now().timestamp(),
                                         "who": str(who)[:64]})
    try:
        meta = self.db.jrn_adopt(int(e), why=f"кворум: эпоха {int(e)} у {who}", fork_i=self._quorum_adopt_fork())
    except Exception as err:                              # noqa: BLE001
        self.rsv_update("rsv_qlog", adopted=None)
        log.warning("кворум: эпоха %s от %s не принята: %s", e, who, err)
        return
    if meta is None:
        if self.db.jrn_meta()["holder"] != "peer":
            self.rsv_update("rsv_qlog", adopted=None)
        return
    self.__dict__["_quo_fenced"] = False
    self._quorum_fence_episode_close(keep_since=True)     # эпоху держит вторая сторона — ограждение кончилось
    self.__dict__["_quo_qstate_due"] = True               # второй стороне — qstate: пусть скажет свежий st
    ld = self.__dict__.get("_rsv_qleader")
    if ld is not None and not ld.q2:
        ld.fence_now(time.monotonic())                    # «да» большинства одного не вернут запись
    peer_fork = int((self.reserve_peer_state().get("jrn_keep") or {}).get("guest_fork") or 0)
    if peer_fork and hasattr(self, "reserve_tail_finalize"):
        self.reserve_tail_finalize(peer_fork)             # точка гостя уже известна — хвост готовить сразу
    log.warning("кворум: эпоха %s у %s — здесь следование", e, who)

def _quorum_adopt_fork(self) -> int:
    """Точка расхождения для принятия эпохи по пробе: подтверждённое резервом (мои события
    после него — в хвост, не затираются событиями гостя); если его `st` уже несёт точку
    гостя в моих номерах — она (как при `jstale`, journal/route)."""
    meta_now = self.db.jrn_meta()
    acked = int(meta_now["acked"])
    peer = self.reserve_peer_state()
    fork = int((peer.get("jrn_keep") or {}).get("guest_fork") or 0) if str(peer.get("inn") or "") == "serving" else 0
    if fork and acked <= fork <= max(self.db.jrn_last_i(), acked) + 1:
        return fork
    return acked

def reserve_quorum_adopted(self) -> bool:
    """Эпоха принята по кворуму и ещё не возвращена (отметка на диске)."""
    return bool(self.rsv_get("rsv_qlog").get("adopted"))

def _quorum_peer_idle_fact(self, since_iso: str, since_ts: float | None = None) -> bool:
    """Вторая сторона жива, её `st` получен после отметки (по at_ts — доли секунды; без
    него — по ISO) и говорит, что моих пользователей у неё нет: только такой факт
    возвращает запись сюда."""
    peer = self.reserve_peer_state()
    if not (self.reserve_online() and self.reserve_peer_seen() != "down" and not peer.get("st_stale")):
        return False
    if str(peer.get("inn") or "idle") in HOSTING:
        return False
    if since_ts is not None and peer.get("at_ts") is not None:
        return float(peer["at_ts"]) > float(since_ts)
    return str(peer.get("at") or "") > str(since_iso or "")

def _quorum_adopted_idle_fact(self, adopted: dict) -> bool:
    """Факт «моих у второй стороны нет» после принятия эпохи: увиденный однажды
    (`idle_seen` — автомат вернулся домой по нему) остаётся фактом и когда её `st`
    потом устарел; новое «забираю» — новая отметка принятия без него."""
    if adopted.get("idle_seen"):
        return True
    return self._quorum_peer_idle_fact(str(adopted.get("at") or ""), adopted.get("at_ts"))

# ── плановая пауза ──────────────────────────────────────────────────────
def reserve_quorum_pause_actions(self, seconds: int | None = None) -> list[tuple]:
    """`qpause{l, until}` второму серверу и своим шлюзам перед плановой остановкой
    (обновление, перезапуск бота): до срока их «не вижу» кандидату не уходит. Без срока —
    предел паузы (`reserve.quorum.pause_seconds`): дольше голосующие всё равно не держат."""
    m = self.reserve_quorum_mine() if hasattr(self, "reserve_quorum_mine") else None
    if m is None or not self.reserve_quorum_active():
        return []
    if seconds is None:
        seconds = self.reserve_quorum_timing().pause_s
    until = timeutil.to_iso(timeutil.shift(timeutil.now(), int(seconds)))
    body = {"l": m.l, "until": until, "dur": int(seconds)}   # dur — длительность: часы сторон могут расходиться
    actions: list[tuple] = []
    if self.reserve_online() and not self.reserve_peer_below_floor():   # её голосования нет — паузы ей тоже
        actions.append(("send", "qpause", body))
    from awgbot.common.quorum import members as qm
    for node in m.gateways:
        try:
            actions.append(("gwlink", qm.parse_node(node)[1], "qpause", body))
        except ValueError:
            continue
    return actions

def reserve_quorum_pause_cancel_sync(self) -> None:
    """Плановая остановка не состоялась (ступень обновления не запустилась): `qpause{dur: 0}`
    — пауза снята. Голосующие любой сборки понимают это как паузу до «сейчас» (`dur` 0,
    `until` — сейчас): их «не вижу» снова идёт обычным счётом no_s от последнего ответа.
    Паузы не было — слово лишнее, но безвредное."""
    self.reserve_quorum_pause_sync(0)

def reserve_quorum_pause_sync(self, seconds: int | None = None) -> None:
    """То же из синхронного кода (шаг обновления сервера): действия — на цикл событий."""
    actions = self.reserve_quorum_pause_actions(seconds)
    if not actions:
        return
    try:
        rsvactions.run_threadsafe(actions)
    except Exception as e:                                # noqa: BLE001
        log.info("кворум: qpause не ушла: %s", e)
