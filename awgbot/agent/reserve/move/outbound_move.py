"""
outbound_move.py — часть пакета reserve (см. __init__): «мои пользователи» —
переезд кнопкой: проверка и данные диалога, старт (leaving/pkg), срыв
(`_move_fail`: домой, `back` резерву, запись — обратно на себя), слова резерва
на переезде (`open_eph` — `K` конвертом к разовому ключу, `down`, `taken`) и
данные живого сообщения хода (вынесено из outbound: там автомат, такт шагов,
сроки и передача бота).
"""
from __future__ import annotations

import time

from awgbot.common import settings

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.reserve.move import outbound_episode as episode
from awgbot.agent.reserve.move.outbound import PKG_WAIT_S, UP_WAIT_S
from awgbot.proto import events as ev
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
_LOCK: Any = None                                   # awgbot.domain.services.reserve.state._LOCK
seal: Any = None                                    # awgbot.util.rsvpkg.seal
timeutil: Any = None                                # awgbot.util.timeutil
rn: Any = None                                      # awgbot.domain.notices.reserve — в момент вызова
ReserveMoveMixin: Any = None                        # прежний класс-примесь: собирает прежний путь


def reserve_move_check(self) -> str:
    """Пусто — переезд кнопкой возможен; иначе причина (строка карточки)."""
    if not self.reserve_paired():
        return "резерва нет"
    if self.reserve_out() != "home":
        return "пользователи уже не на этом сервере"
    if self.reserve_hosting():
        return f"сейчас здесь пользователи «{self.reserve_peer_name()}» — сначала их возврат"
    if not self.reserve_online():
        return f"«{self.reserve_peer_name()}» не на связи"
    ok, why = self.reserve_directions()["out"]
    if not ok:
        return why
    if not self.reserve_dns_name():
        return "не настроен домен сервера (укажи в «🖥 Сервер AWG»)"
    if not self.reserve_peer_ip():
        return f"адрес «{self.reserve_peer_name()}» не определился"
    if settings.get_bool("reserve.ready", False) is False:
        return "«Готов быть резервом» выключен"
    if "seal1" not in (self.reserve_peer_state().get("caps") or []):
        # ключ пакета уходит только конвертом к разовому ключу процесса открытия; открытым — нет
        return f"«{self.reserve_peer_name()}» не принимает зашифрованный ключ — необходима v4.0.2 или выше"
    return ""

def reserve_move_dialog_data(self) -> dict:
    d = {"name": self.reserve_peer_name(), "record": self.reserve_dns_name(), "target": self.reserve_peer_ip(),
         "manual": not self.reserve_dns_automatic(), "own": self.reserve_own_ip()}
    count = self.reserve_quorum_count() if hasattr(self, "reserve_quorum_count") else {}
    tie = self.reserve_quorum_tie_view() if hasattr(self, "reserve_quorum_tie_view") else {}
    if count and (count.get("role") == "fenced" or tie):
        d["quorum"] = {"y": int(count["y"]), "v": int(count["v"])}          # Т-К18: лишён кворума или ничья
    return d

def reserve_move_start(self, chat_id: int = 0, message_id: int = 0, kind: str = "button", dead_since: str = "") -> dict:
    """«🔀 Перевести»: leaving/pkg, свежий пакет вне очереди. По просьбе
    резерва (случаи 3 и Н3) — тот же путь с видом rf | nogw."""
    why = self.reserve_move_check()
    if why:
        raise ServiceError(why)
    target_ip = self.reserve_peer_ip()                  # резолв имени — до замка
    with _LOCK:
        # поля прошлого эпизода — заново (outbound_episode), свои значения старта — поверх
        out = self.reserve_set_out("leaving", **{**episode.MOVE_START, "kind": str(kind or "button"),
                                                 "dead_since": str(dead_since or ""), "started_at": timeutil.now_iso(),
                                                 "msg": [int(chat_id), int(message_id)] if chat_id else [],
                                                 "target_ip": target_ip, "record": self.reserve_dns_name()})
        self._out_step("pkg", PKG_WAIT_S, pkg_unchanged=False)
        self.reserve_pkg_mark()                           # журнал: такт соберёт снимок, только если изменилось вне базы
        self.__dict__.pop("_leave_exp_seen", None)        # «срок шага замечен» прошлых переездов (outbound_forced)
    log.info("резерв: переезд кнопкой на «%s» начат", self.reserve_peer_name())
    return out

def _move_fail(self, reason: str, released: bool = False, steps=()) -> list[tuple]:
    """Переезд не состоялся: домой, резерву — `back` (снять зону, если он
    её поднял или ещё поднимает), запись — обратно на себя, если успела
    смениться, итог админу. Переход home — под замком и только из leaving (на
    одном из `steps`, если даны): срыв по сроку из такта и `taken` из потока
    канала в одном окне — переход один; кто опоздал, тот ничего не делает."""
    name = self.reserve_peer_name()
    with _LOCK:
        out = self._out()
        if not self._out_is("leaving", steps):
            log.info("резерв: срыв переезда (%s) опоздал — автомат уже %s/%s", reason,
                     out.get("state") or "home", out.get("step") or "")
            return []
        self.reserve_set_out("home", reason=reason, failed_at=timeutil.now_iso(), step="", **episode.HOME,
                             **episode.RETURN_END)
    # «переподключи VPN» — заново на следующий переезд (гость мог успеть разослать), до пакета под ним
    self.reserve_move_notified_reset()
    if out.get("go_sent"):
        # K ушёл резерву — он его знает: новый K и свежий пакет под ним (после `back` резерв
        # сносит прежний пакет, досылка — по отметке)
        self.reserve_new_k()
        self.reserve_pkg_mark()
    record_back, own_unknown, refused = "", False, False
    if out.get("record_set_at") and self.reserve_dns_automatic():
        own = self.reserve_own_ip()
        try:
            if own:
                self.reserve_dns_switch(own)
            else:
                own_unknown = True                        # запись на резерве, а свой адрес не определился
        except ServiceError as e:
            record_back, refused = str(e), True
    elif out.get("record_set_at"):
        record_back = "переезд не состоялся, запись меняется вручную"   # Т-РУ11: вернуть её — дело человека
    log.warning("резерв: переезд на «%s» не состоялся: %s", name, reason)
    if released:
        self.agent.events.emit(ev.evt_reserveSwitch_move_failed, "released", {"peer": name, "reason": reason})
    else:
        self.agent.events.emit(ev.evt_reserveSwitch_move_failed, "not_released", {"peer": name, "reason": reason})
    if own_unknown or (record_back and not self.reserve_own_ip()):
        self._own_unknown_tell()
    elif record_back and refused:                         # отказ провайдера — его словами
        self.agent.events.emit(ev.evt_reserveSwitch_dns_record_change_failed, "provider_refused",
                               {"record": self.reserve_dns_name(), "reason": record_back, "address": self.reserve_own_ip()})
    elif record_back:                                     # запись «вручную»: вернуть её — дело человека
        self.agent.events.emit(ev.evt_reserveSwitch_dns_record_change_failed, "manual",
                               {"record": self.reserve_dns_name(), "address": self.reserve_own_ip()})
    actions: list[tuple] = [("live",)]
    if released:
        # передача могла остановить поллинг (`release`, rsv_poll = away): право отвечать снова
        # решает Telegram — разбудить сразу, а не ждать перепроверки (до 7 мин)
        actions[:0] = [("send", "back", {}), ("wake_poll",)]
        self._pkg_back_sent()                             # резерв по `back` снимет пакет — «тот же» только по его st
    return actions

# ── пакет у резерва после `back` срыва ──────────────────────────────────
def _pkg_back_sent(self) -> None:
    """`back` срыва переезда ушёл: резерв снимает пакет — подтверждённый до этого слова у него теперь
    только со слов его `st` после `back` (`reserve_pkg_peer_view`). Отметка — в записи подтверждённого
    пакета: новый подтверждённый пакет запись сменит, а с ней и отметку."""
    if self.rsv_get("rsv_pkg_sent").get("gen"):
        self.rsv_update("rsv_pkg_sent", back_ts=time.time())

def reserve_pkg_peer_view(self) -> str:
    """Есть ли у резерва подтверждённый пакет после `back` срыва переезда: "" — не о том (`back` не
    было или пакет подтверждён после него), "wait" — `st` резерва после `back` ещё не пришёл, "has" —
    его `st` после `back` назвал этот пакет (слово `back` до него не дошло), "gone" — не назвал. Шаг
    `pkg` следующего переезда при журнале берёт «снимок тот же» только при "" и "has", при "gone"
    шлёт пакет заново: иначе `go_req` просил бы открыть поколение, которого у резерва нет."""
    sent = self.rsv_get("rsv_pkg_sent")
    back = sent.get("back_ts")
    if not back or not sent.get("gen"):
        return ""
    peer = self.reserve_peer_state()
    try:
        after = float(peer.get("at_ts") or 0) > float(back)
    except (TypeError, ValueError):
        after = False
    if not after:
        return "wait"
    pkg = peer.get("pkg") or {}
    same = int(pkg.get("gen") or 0) == int(sent["gen"]) and str(pkg.get("fp") or "") == str(sent.get("fp") or "")
    return "has" if same else "gone"

# ── события канала (переезд) ────────────────────────────────────────────
def reserve_open_eph_in(self, gen: int, eph_hex: str, oid: str) -> list[tuple]:
    """`open_eph` от резерва: разовый ключ его процесса открытия — `K`
    конвертом к нему в `go{sealed, oid}`; шаг up. Повтор на шаге up от того же
    процесса (тот же `oid` и поколение) — `go` снова: резерв повторяет `open_eph`,
    только пока процесс ждёт конверт, значит прежний `go` потерялся (резерв второй
    конверт тому же процессу не передаёт — молча). Срок шага up не продлевается."""
    out = self._out()
    if out.get("state") != "leaving" or int(out.get("gen") or 0) != int(gen):
        return []
    again = out.get("step") == "up" and out.get("go_sent") and str(out.get("oid") or "") == str(oid)
    if out.get("step") != "eph" and not again:
        return []
    try:
        eph = bytes.fromhex(str(eph_hex))
    except ValueError:
        eph = b""                                            # не hex — та же причина, что не та длина
    try:
        sealed = seal.seal_k_to(eph, self.reserve_k(), int(gen), str(oid))
    except seal.PackageError as e:
        return self._move_fail(f"разовый ключ от «{self.reserve_peer_name()}» не годится: {e}", released=True)
    if again:
        log.info("резерв: «%s» снова просит ключ того же открытия — go повторён", self.reserve_peer_name())
    else:
        self._out_step("up", UP_WAIT_S, oid=str(oid))
    self.rsv_update("rsv_out", go_sent=True)                 # K отдан — своя отметка, не слово резерва
    return [("send", "go", {"gen": int(gen), "kind": str(out.get("kind") or "button"),
                            "ttl": int(self.rsv_get("rsv_dns").get("ttl") or 0),
                            "sealed": sealed.hex(), "oid": str(oid)}), ("live",)]

def _word_foreign(out: dict, word: str, oid: str) -> bool:
    """`up`/`taken` с id открытия (ret1) не моего — слово прошлого эпизода; без поля — как прежде."""
    if oid and out.get("oid") and str(oid) != str(out.get("oid")):
        log.warning("резерв: «%s» открытия %s, а моё — %s: слово прошлого эпизода — пропущено", word, oid, out.get("oid"))
        return True
    return False

def reserve_down_in(self, reason: str, rec: bool = False) -> list[tuple]:
    """`down` резерва на переезде: срыв; `back` не нужен — резерв зону снял сам
    (и когда отказал конверту ключа: ждавший его процесс открытия он гасит). Вне
    переезда с `rec` — запись уже сменил его процесс открытия: вернуть её на себя
    (outbound_keep)."""
    out = self._out()
    if out.get("state") == "leaving":
        acts = self._move_fail(f"«{self.reserve_peer_name()}» не поднял профили — {reason}")
        if acts and str(out.get("step") or "") in ("release", "released"):
            # бот уже передавался: поллинг остановлен (`release`, rsv_poll = away) — дома право
            # отвечать снова решает Telegram, разбудить сразу, а не ждать перепроверки (до 7 мин)
            acts.append(("wake_poll",))
        return acts
    if rec and str(out.get("state") or "home") in ("home", "away"):
        return self.reserve_rec_back_mark(reason)
    return []

def reserve_taken_in(self, oid: str = "") -> list[tuple]:
    """`taken` от резерва: гость отвечает в Telegram. Только на шагах
    передачи бота (release/released): запоздалое `taken` прошлого эпизода на шаге pkg/eph/up/record
    переводило бы в away с `poll=away`, пока запись DNS ещё на мне. Вне leaving — это `taken`
    основы на её возврате с меня: её боту у меня вебхук больше не ставить (inbound_tgwait)."""
    with _LOCK:                                           # проверка и переход — одним замком с тактом (срыв по сроку)
        out = self._out()
        if out.get("state") != "leaving":
            self.reserve_peer_tg_taken_in()               # её пользователи у меня, а Telegram она забрала (возврат)
            return []
        if str(out.get("step") or "") not in ("release", "released"):
            log.warning("резерв: «taken» на шаге %s — вне передачи бота, пропущено", out.get("step") or "pkg")
            return []
        if self._word_foreign(out, "taken", oid):
            return []
        self.reserve_set_out("away", kind=str(out.get("kind") or "button"), step="", taken_at=timeutil.now_iso(),
                             last_switch=timeutil.now_iso(), **episode.AWAY_ENTRY)
        self.reserve_set_poll("away")
    log.info("резерв: пользователи и бот — на «%s»", self.reserve_peer_name())
    self._moved_tell(out)
    return [("live",)]

# ── живое сообщение хода ────────────────────────────────────────────────
def reserve_move_live(self) -> dict:
    out = self._out()
    return {"name": self.reserve_peer_name(), "state": str(out.get("state") or "home"), "step": str(out.get("step") or ""),
            "pkg_at": str(out.get("pkg_at") or ""), "up_at": str(out.get("up_at") or ""),
            "record": str(out.get("record") or self.reserve_dns_name()), "target": str(out.get("target_ip") or ""),
            "record_set_at": str(out.get("record_set_at") or ""), "record_fact_at": str(out.get("record_fact_at") or ""),
            "released_at": str(out.get("released_at") or ""), "taken_at": str(out.get("taken_at") or ""),
            "reason": str(out.get("reason") or ""), "manual": not self.reserve_dns_automatic(),
            "msg": list(out.get("msg") or []), "online": self._online_count(), "relay_until": str(out.get("relay_until") or ""),
            "there": int(self.reserve_peer_state().get("there") or 0),
            "own": self.reserve_own_ip(), "merge_report": dict(out.get("merge_report") or {})}

def _online_count(self) -> int:
    try:
        return int(self.db.get_state("online_count") or 0)
    except Exception:                                     # noqa: BLE001
        return 0
