"""
follow.py — часть пакета journal (см. __init__): основа в следовании.

Пока решения пишет гость, у основы остаются сессии
пользователей, ещё не переподключившихся к резерву. Их блокировки решает
держатель: гость шлёт адреса заблокированных устройств
(сообщение `blocks`, обратное прежнему), основа держит DROP по ним, а не по
своей устаревшей базе. Месячный сброс в следовании откладывается: его делает
держатель, а после возврата он уже учтён (`reserve_monthly_settle`).

С журналом (`jrn1` у обоих) решения держателя приходят событиями и ложатся в
базу (`_follow_jev_in`: строго подряд, разрыв — `jneed`; пиры — при смене ключа,
адреса, интерфейса или PSK; блокировки — по итогу; сводка эпохи для Т-РУ5б),
пачки счётчиков клона складываются (`_follow_jcnt_in`); сообщения `blocks` нет.
Отставание дольше минуты — Т-Ж2 в карточке и Т-Ж6.

Начато без живого `st` (`rsv_follow.point`, journal/epoch) — события держателя ждут свежий `st`:
он сверяет точку гостя, применять их по точке начала значило бы пропустить его события до неё.

Сторож невозможного: при уходе в следование точка держателя оказалась раньше моего
подтверждённого без отметки разрыва (резерв не подтверждал мне событий после неё).
Его события тогда не применяются вовсе (`rsv_follow.halt`) — иначе базы разошлись бы
молча; администратору — Т-Ж6 с причиной, один раз; снимает это конец следования
(возврат, «вернуть без резерва») — решение человека.
"""
from __future__ import annotations

import html

from awgbot.common import config
from awgbot.proto import events      # не «ev»: здесь так зовут событие журнала

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.transit import ServiceError
import logging
from typing import Any

log = logging.getLogger("awgbot.services")
_CLOCK = Clock()

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
AWAY_REFUSED: Any = None                            # awgbot.domain.services.reserve.away.AWAY_REFUSED
_LOCK: Any = None                                   # awgbot.domain.services.reserve.state._LOCK
timeutil: Any = None                                # awgbot.util.timeutil
awg: Any = None                                     # awgbot.infra.awg — в момент вызова
event: Any = None                                   # awgbot.util.rsvjrn.event — в момент вызова
rsvjrn: Any = None                                  # awgbot.util.rsvjrn — в момент вызова
rt: Any = None                                      # awgbot.domain.notices.reserve_tail — в момент вызова
ReserveFollowMixin: Any = None                      # прежний класс-примесь: собирает прежний путь


def _e(s) -> str:
    return html.escape(str(s or ""), quote=False)


def reserve_holder_blocks_in(self, addrs: list[str]) -> None:
    """`blocks` от гостя: DROP оставшимся здесь сессиям по его решениям.
    Только пока держатель — вторая сторона (`holder == "peer"`): лишённый кворума лидер
    тоже «следует» (holder self, role follower), но пользователи у него, а слово `blocks`
    от второй стороны тогда не решения держателя."""
    if not self._holder_is_peer():
        log.info("резерв: блокировки от «%s» вне следования за ним — пропущены", self.reserve_peer_name())
        return
    clean = sorted({str(a) for a in addrs if a})[:4096]
    self.rsv_update("rsv_follow", blocks=clean, blocks_at=timeutil.now_iso())
    try:
        self.reconcile_blocks(True)
    except Exception as e:                                # noqa: BLE001
        log.warning("резерв: блокировки держателя не наложены: %s", e)

def _holder_is_peer(self) -> bool:
    """Право записи — у второй стороны (следование за ней), а не ограждение лидера."""
    try:
        return str(self.db.jrn_meta()["holder"]) == "peer"
    except Exception as e:                                # noqa: BLE001
        log.warning("резерв: держатель журнала не прочитан (%s) — считаю, что не вторая сторона", e)
        return False

def reserve_holder_blocks(self) -> list[str] | None:
    """Адреса для DROP в следовании; None — не следование или держатель их ещё не прислал
    (тогда — по своей базе: решения в ней с начала следования не меняются)."""
    if not self._holder_is_peer() or self.reserve_jrn_moved():
        return None                                       # журнал: решения держателя уже в моей базе
    f = self.rsv_get("rsv_follow")
    if not f.get("blocks_at"):
        return None
    return [str(a) for a in (f.get("blocks") or [])]

# ── месячный сброс ──────────────────────────────────────────────────────
def reserve_monthly_defer(self, ym: str) -> None:
    """Сброс месяца пришёлся на следование: его сделал держатель."""
    with _LOCK:
        if str(self.rsv_get("rsv_follow").get("monthly_deferred") or "") >= ym:
            return
        self.rsv_update("rsv_follow", monthly_deferred=ym)
    log.info("резерв: месячный сброс %s — у бота на «%s»", ym, self.reserve_peer_name())

def reserve_monthly_settle(self) -> None:
    """Слияние реплики прошло: сброс, сделанный держателем, учтён — отметка месяца
    здесь (иначе догон на старте сбросил бы месяц второй раз)."""
    ym = str(self.rsv_get("rsv_follow").get("monthly_deferred") or "")
    if ym and str(self.db.get_state("last_monthly_reset") or "") < ym:
        self.db.set_state("last_monthly_reset", ym)
        log.info("резерв: месячный сброс %s учтён слиянием", ym)
    if ym:
        self.rsv_update("rsv_follow", monthly_deferred="")

HALT_WHY = "его журнал расходится с уже подтверждённым — изменения не применяются до возврата"


def reserve_follow_halt(self, fork: int, acked: int) -> None:
    """Уход в следование с точкой держателя `fork` раньше подтверждённого `acked` (без отметки
    разрыва): его события здесь не применяются до конца следования (шапка)."""
    self.rsv_update("rsv_follow", halt={"fork": int(fork), "acked": int(acked)})
    log.error("резерв: точка бота на «%s» %s раньше подтверждённого здесь %s — следование остановлено, его события "
              "не применяются до возврата", self.reserve_peer_name(), fork, acked)

def reserve_follow_clear(self) -> None:
    """Конец следования: блокировки держателя прочь; отложенный месячный сброс
    остаётся — его учитывает слияние после возврата (reserve_monthly_settle). Чтение и
    запись — под замком: параллельная отметка месяца (reserve_monthly_defer) иначе терялась."""
    with _LOCK:
        f = self.rsv_get("rsv_follow")
        self.rsv_put("rsv_follow", {"monthly_deferred": f["monthly_deferred"]} if f.get("monthly_deferred") else None)
    self.__dict__.pop("_follow_seen_top", None)
    self.__dict__.pop("_follow_lag_since", None)
    self.__dict__.pop("_follow_point_told", None)

# ── журнал: события и счётчики держателя ────────────────────────────────
def _follow_jev_in(self, body: dict) -> list[tuple]:
    """События держателя линии (гость — через резерв; у гостя,
    следующего до передачи бота, — события основы): применить строго подряд с
    `applied + 1`, затем пиры и блокировки по итогу; `jack` — после применения.
    Следующий принимает эпоху держателя как есть (в любую сторону: смена роли без
    событий поднимает мою, а держатель — один); держатель здесь на события эпохи
    меньше своей отвечает `jstale`, остальное пропускает (роль решает сверка)."""
    from awgbot.agent.reserve.journal.ship import epoch_sane
    line, e_body = str(body["line"]), int(body["e"])
    meta = self.db.jrn_meta()
    top = int(body.get("from") or 0) + int(body.get("n") or 0) - 1
    if top > int(self.__dict__.get("_follow_seen_top") or 0):
        self.__dict__["_follow_seen_top"] = top            # что держатель уже прислал — мерка отставания
    if meta["role"] != "follower" or meta["holder"] != "peer":
        c9 = self.rsv_get("rsv_c9") if not getattr(self, "guest", False) else {}
        if c9 and e_body == int(c9.get("e") or -1):
            return self.reserve_c9_tail_in(body, c9)      # «вернуть без резерва»: его правки — хвост
        if e_body < int(meta["epoch"]):
            # точка расхождения — с какого номера моя эпоха: бывшему держателю — для хвоста
            if self.__dict__.get("_follow_stale_told") != e_body:
                self.__dict__["_follow_stale_told"] = e_body
                log.info("резерв: события эпохи %s от «%s» при моей %s — отклонены (jstale, точка %s)",
                         e_body, self.reserve_peer_name(), meta["epoch"], meta["fork_i"])
            return [("send", "jstale", {"line": line, "e": int(meta["epoch"]), "F": int(meta["fork_i"])})]
        log.info("резерв: события эпохи %s от «%s», а эпоха здесь — пропущены", e_body, self.reserve_peer_name())
        return []
    if not epoch_sane(e_body, int(meta["epoch"])):
        log.warning("резерв: события эпохи %s от «%s» — вне разумного, пропущены", e_body, self.reserve_peer_name())
        return []
    if not getattr(self, "guest", False) and self.rsv_get("rsv_follow").get("point"):
        # следование начато без живого st: точку гостя сверяет свежий st — применённое по точке
        # начала пропустило бы его события до неё как уже применённые; держатель повторит без jack
        self.reserve_follow_point_check()
        if self.rsv_get("rsv_follow").get("point"):
            if not self.__dict__.get("_follow_point_told"):
                self.__dict__["_follow_point_told"] = True
                log.info("резерв: события держателя не применяю — жду свежий st «%s» с точкой гостя",
                         self.reserve_peer_name())
            return []
        self.__dict__.pop("_follow_point_told", None)
        meta = self.db.jrn_meta()                         # точка могла переставиться
    try:
        k = self.reserve_k()
        evs = [event.open_event(k, r, line) for r in event.split(bytes.fromhex(str(body["blob"])))]
    except (ValueError, event.RecordError) as e:
        log.warning("резерв: события от «%s» не открылись: %s", self.reserve_peer_name(), e)
        return [("send", "jneed", {"line": line, "from": int(meta["applied"]) + 1})]
    if any(ev.e != e_body for ev in evs):
        return [("send", "jneed", {"line": line, "from": int(meta["applied"]) + 1})]
    halt = {} if getattr(self, "guest", False) else self.rsv_get("rsv_follow").get("halt")
    if halt:
        if self.__dict__.get("_follow_halt_told") != halt:                # строка — раз на остановку
            self.__dict__["_follow_halt_told"] = halt
            log.warning("резерв: события держателя с %s не применяю — следование остановлено (точка %s, "
                        "подтверждено %s)", evs[0].i if evs else "—", halt.get("fork"), halt.get("acked"))
        return []
    if evs and self.db.jrn_tail_held():
        if evs[0].i == int(meta["applied"]) + 1:
            self.reserve_tail_finalize(int(meta["applied"]))   # точка — моя же: держатель начал сразу после
            meta = self.db.jrn_meta()
        else:
            # мой хвост отложен, а точку расхождения держатель не назвал: из разрыва в номерах её
            # не угадывать — ждать st резерва (точка гостя); держатель повторит без подтверждения
            log.info("резерв: события держателя с %s, мой хвост ждёт точку расхождения — жду её", evs[0].i)
            return []
    applied = int(meta["applied"])
    evs = [ev for ev in evs if ev.i > applied]
    if evs and [ev.i for ev in evs] != list(range(applied + 1, applied + 1 + len(evs))):
        if self.__dict__.get("_follow_need_told") != applied + 1:          # один раз на номер
            self.__dict__["_follow_need_told"] = applied + 1
            log.info("резерв: события держателя с %s, применено по %s — прошу досылку", evs[0].i, applied)
        return [("send", "jneed", {"line": line, "from": applied + 1})]   # разрыв или перестановка — не применять
    if e_body != int(meta["epoch"]):
        self.db.jrn_adopt_epoch(e_body)                   # держатель один — номер его эпохи и здесь
    if evs:
        before = self._follow_watch(evs)
        # события второй стороны: гость шлёт основе, основа — гостю
        res = self.db.jrn_apply(evs, sender=not getattr(self, "guest", False))
        self._follow_after(res.done, before)
        if any(ev.t == "devices" for ev in res.done):
            self.db.jrn_keys_restore()                    # закрытые ключи откаченных устройств — на место
        for ev, why in res.lost:
            log.warning("резерв: событие %s (%s %s) не встало: %s", ev.i, ev.op, ev.t, why)
        applied = res.last
        self.db.jrn_durable()                             # подтверждаю только то, что уже на диске
    return [("send", "jack", {"line": line, "i": applied})] + self._jrn_back_caught_up()

def _follow_jcnt_in(self, body: dict) -> list[tuple]:
    """Пачка счётчиков второй стороны — сложить: у основы — клона (b), расход через
    резерв — в итог; у гостя — оставшихся на основе сессий (a)."""
    line = str(body["line"])
    try:
        side, batch = event.open_counts(self.reserve_k(), bytes.fromhex(str(body["blob"])), line)
    except (ValueError, event.RecordError) as e:
        log.warning("резерв: пачка счётчиков от «%s» не открылась: %s", self.reserve_peer_name(), e)
        return []
    guest = bool(getattr(self, "guest", False))
    if side != ("a" if guest else "b") or batch.bn != int(body["s"]):
        return []
    got = self.db.jrn_counts_apply(batch)
    if got is None:
        return []                                         # месяц пачки новее моего — повторит после сброса
    if got and not guest:
        rx = sum(v[0] for devs in batch.months.values() for v in devs.values())
        tx = sum(v[1] for devs in batch.months.values() for v in devs.values())
        try:
            self.reserve_traffic_out_add(rx, tx)
        except Exception as e:                            # noqa: BLE001
            log.info("резерв: расход через резерв не учтён: %s", e)
    return [("send", "jcack", {"line": line, "side": "b", "s": batch.bn})]

def _follow_watch(self, evs=()) -> dict:
    """Что запомнить до применения: профиль администратора и аккаунты Telegram профилей,
    которым пачка меняет участника (после применения прежний аккаунт уже не прочесть)."""
    admin = self.db.get_client_by_tg(int(config.ADMIN_ID))
    tg = {}
    for ev in evs:
        if self._rebound(ev):
            cl = self.db.get_client(int(ev.k.get("id") or 0))
            if cl is not None and cl.tg_id:
                tg.setdefault(int(cl.id), int(cl.tg_id))
    return {"admin": int(admin.id) if admin is not None else 0, "tg": tg}

def _rebound(ev) -> bool:
    """Правка профиля, сменившая непустого участника: аккаунт Telegram профиля — у привязок
    участника, смена аккаунта видна сменой участника (первая привязка — активация, не смена)."""
    old, c = (ev.o or {}).get("participant_id"), ev.c or {}
    return ev.t == "clients" and ev.op == "U" and bool(old) and "participant_id" in c \
        and c.get("participant_id") != old

def _follow_after(self, done: list, before: dict) -> None:
    """Пиры и блокировки по применённому; сводка эпохи для Т-РУ5б."""
    out = self.rsv_get("rsv_out")
    rep = dict(out.get("jrn_report") or {})
    for k in ("clients", "devices", "extensions", "blocks", "peers_added", "peers_removed"):
        rep[k] = int(rep.get(k) or 0)
    lost = list(rep.get("lost") or [])
    skip = [int(x) for x in (out.get("tail_skip") or [])][:2]   # мой хвост, перебазированный держателем, — не «с резерва»
    blocks = False
    name = self.reserve_peer_name()
    # прежний аккаунт профиля: запомнен до применения; у событий, уже лёгших в базу (С9), —
    # из удалённой привязки прежнего участника (участник без профиля уходит со своими привязками)
    gone = {}
    for ev in done:
        o = ev.o or {}
        if ev.t == "identities" and ev.op == "D" and o.get("provider") == "telegram" and o.get("participant_id"):
            gone.setdefault(int(o["participant_id"]), o.get("subject"))
    for ev in done:
        if len(skip) == 2 and skip[0] <= ev.i <= skip[1]:
            if ev.t == "devices":
                rep["peers_added"] += self._follow_peer(awg, ev)
                rep["peers_removed"] += self._follow_peer_gone(awg, ev)
            blocks = blocks or "block_reason" in (ev.c or {})
            continue
        if ev.t == "clients":
            if ev.op == "I":
                rep["clients"] += 1
            if self._rebound(ev):
                cid = int(ev.k.get("id") or 0)
                cl = self.db.get_client(cid)
                old_tg = (before.get("tg") or {}).get(cid) or gone.get(int(ev.o["participant_id"]))
                new_tg = cl.tg_id if cl is not None else None
                if old_tg and str(new_tg) != str(old_tg):
                    cname = cl.name if cl is not None else f"#{ev.k.get('id')}"
                    lost.append(f"⚠️ У профиля «{_e(cname)}» на «{_e(name)}» сменён Telegram-аккаунт "
                                f"({old_tg} → {new_tg}) — проверь, что это сделал ты")
            blocks = blocks or "block_reason" in (ev.c or {})
        elif ev.t == "client_subscription" and ev.op == "U":
            # продление — срок вырос (напоминания и истечение пишут ту же строку), по профилю один раз
            new_end, old_end = str((ev.c or {}).get("period_end") or ""), str((ev.o or {}).get("period_end") or "")
            cid = int((ev.k or {}).get("client_id") or 0)
            if new_end and new_end > old_end and cid not in rep.setdefault("extended", []):
                rep["extended"].append(cid)
                rep["extensions"] += 1
        elif ev.t == "client_block_histories" and ev.op == "I":
            rep["blocks"] += 1
        elif ev.t == "devices":
            blocks = blocks or "block_reason" in (ev.c or {})
            if ev.op == "I":
                rep["devices"] += 1
                if before.get("admin") and int((ev.c or {}).get("client_id") or 0) == before["admin"]:
                    lost.append(f"⚠️ У профиля администратора появилось устройство «{_e((ev.c or {}).get('name'))}», "
                                f"заведённое на «{_e(name)}» — проверь, что это твоё")
            rep["peers_added"] += self._follow_peer(awg, ev)
            rep["peers_removed"] += self._follow_peer_gone(awg, ev)
    rep["lost"] = lost
    self.rsv_update("rsv_out", jrn_report=rep)
    if blocks:
        try:
            self.reconcile_blocks(True)
        except Exception as e:                            # noqa: BLE001
            log.warning("резерв: блокировки по решениям держателя не наложены: %s", e)

def _follow_peer(self, awg, ev) -> int:
    """Устройство появилось или сменило ключ, адрес, интерфейс — пир по строке базы
    после применения (прежний ключ снимается)."""
    c, old = ev.c or {}, ev.o or {}
    keys = ("public_key", "address", "iface", "preshared_key")
    if ev.op not in ("I", "U"):
        return 0
    # событие U несёт строку целиком — пир трогаем, только если сменилось то, что в нём
    if ev.op == "U" and not any(k in c and c.get(k) != old.get(k) for k in keys):
        return 0
    if ev.op == "U" and old.get("public_key"):
        try:
            awg.remove_peer(str(old["public_key"]), awg.iface_of(old.get("iface") if "iface" in old else c.get("iface")))
        except Exception as e:                            # noqa: BLE001
            log.info("резерв: прежний пир не снят: %s", e)
    try:
        dev = self.db.get_device(int(ev.k.get("id") or 0))
    except Exception as e:                                # noqa: BLE001
        log.info("резерв: устройство %s по событию не прочитано — пир не поставлен: %s", ev.k.get("id"), e)
        dev = None
    if dev is None or not dev.public_key or getattr(dev, "is_gateway", 0):
        return 0
    try:
        awg.add_peer(dev.public_key, dev.preshared_key or "", dev.address, awg.iface_of(dev.iface))
        return 1
    except Exception as e:                                # noqa: BLE001
        log.warning("резерв: пир устройства «%s» не добавлен: %s", dev.name, e)
        return 0

def _follow_peer_gone(awg, ev) -> int:
    if ev.op != "D" or not (ev.o or {}).get("public_key"):
        return 0
    try:
        awg.remove_peer(str(ev.o["public_key"]), awg.iface_of((ev.o or {}).get("iface")))
        return 1
    except Exception as e:                                # noqa: BLE001
        log.info("резерв: пир удалённого устройства не снят: %s", e)
        return 0

# ── отставание (Т-Ж1, Т-Ж2, Т-Ж6) ───────────────────────────────────────
FOLLOW_LAG_S = 60

def _follow_lag(self) -> tuple[bool, int, int]:
    """(отстаю ли дольше FOLLOW_LAG_S, применено, последнее у бота на резерве). Последнее —
    по тому, что он прислал (`_follow_seen_top`, и не применённое тоже), а не только по
    `st.jrn.keep.guest_last`: `st` уходит по смене линии, эпохи и снимка, в следовании
    число в нём застывает."""
    import time
    meta = self.db.jrn_meta()
    applied = int(meta["applied"])
    try:
        last = int((self.reserve_peer_state().get("jrn_keep") or {}).get("guest_last") or 0)
    except (TypeError, ValueError):
        last = 0
    last = max(last, int(self.__dict__.get("_follow_seen_top") or 0))
    now = time.monotonic()
    if last <= applied:
        self.__dict__.pop("_follow_lag_since", None)
        return False, applied, last
    since = self.__dict__.setdefault("_follow_lag_since", now)
    return now - since > self.FOLLOW_LAG_S, applied, last

def reserve_follow_view(self) -> dict:
    """Строка карточки в отъезде с журналом: «следуют за ботом … актуальны на <дата и время>» или «догоняют»."""
    if not self.reserve_following() or not self.reserve_jrn_moved():
        return {}
    lag, applied, _last = self._follow_lag()
    return {"lag": lag, "at": self._follow_fresh_at(applied)}


VIEW_BACK = 64                    # сколько последних применённых событий смотреть ради момента «актуальны на»


def _follow_fresh_at(self, applied: int) -> str:
    """Момент, на который данные здесь актуальны: самый поздний среди последних применённых событий
    держателя, а не момент последнего по номеру — перенесённая правка хвоста несёт момент своего решения
    (rsvjrn.moments.stamp), он раньше соседних. Последнего применённого события здесь нет — пусто, как прежде."""
    rows = [ev for ev in self.db.jrn_events_after(max(0, applied - VIEW_BACK), VIEW_BACK) if ev.i <= applied]
    if not rows or rows[-1].i != applied:
        return ""
    best = None
    for ev in rows:
        try:
            m = timeutil.parse_iso(ev.at)
        except (TypeError, ValueError):
            continue
        if m.tzinfo is not None and (best is None or m > best[0]):
            best = (m, ev.at)
    return best[1] if best is not None else rows[-1].at

def reserve_follow_lag_tick(self) -> list[tuple]:
    """Т-Ж6: отставание дольше минуты — один раз на расхождение; догнал — 🟢."""
    if not self.reserve_following() or not self.reserve_jrn_moved():
        return []
    lag, applied, last = self._follow_lag()
    told = bool(self.rsv_get("rsv_follow").get("lag_told"))
    halt = bool(self.rsv_get("rsv_follow").get("halt"))   # остановлено (сторож) — «снова следуют» само не наступит
    if (lag or halt) and not told:
        self.rsv_update("rsv_follow", lag_told=True)
        fields: dict[str, object] = {"peer": self.reserve_peer_name(), "reason": "halt" if halt else "lag"}
        if not halt:
            log.warning("резерв: журнал отстаёт от бота на «%s»: применено %s, у него %s", self.reserve_peer_name(),
                        applied, last)
            at = _moment(self.reserve_follow_view().get("at"))
            if at:
                fields["at"] = at                         # по какой момент данные есть; не известен — «отстают»
        self.agent.events.emit(events.evt_reserveJournal_follow_stalled, "", fields)
        return []
    if told and not halt and not lag and last <= applied:
        self.rsv_update("rsv_follow", lag_told=False)
        self.agent.events.emit(events.evt_reserveJournal_follow_ok, "", {"peer": self.reserve_peer_name()})
    return []


def _moment(value: object) -> str:
    """Момент события журнала — строкой хранения с поясом (поле события); наивная строка — пояса
    хранения, как её показывают; пусто или не разобрать — пусто."""
    try:
        return str(_CLOCK.moment(_CLOCK.parse(str(value)))) if value else ""
    except (TypeError, ValueError):
        return ""

# ── отказ базы ──────────────────────────────────────────────────────────
def reserve_refusal(self, exc: BaseException) -> ServiceError | None:
    """Отказ базы в записи решения (следование) — словами раздела; не отказ — None."""
    if rsvjrn.is_refusal(exc):
        return ServiceError(AWAY_REFUSED.format(name=self.reserve_peer_name()))
    return None
