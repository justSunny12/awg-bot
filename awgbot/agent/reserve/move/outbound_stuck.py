"""
outbound_stuck.py — часть пакета reserve (см. __init__): «мои пользователи» —
зависший вебхук резерва (вынесено из outbound).

Право отвечать осталось у вебхука резерва, хотя пользователей он не несёт
(возврат оборвался после передачи бота, резерв перезагрузился без гостя):
запись указывает на меня, а резерв говорит `in = idle` STUCK_IDLE_S подряд или
пары нет на связи дольше STUCK_PAIR_S — `("take_home",)`: `deleteWebhook`,
поллинг, home без возврата, новый `K`. Проверяют такт away и такт home (в home
основа следует по слову Telegram — journal/epoch — и без этого стояла бы без
права записи бессрочно). Счёт «подряд» начинается заново при смене состояния
направления и права отвечать (state: reserve_set_out, reserve_set_poll): отметка
прежнего эпизода не подтверждает новый.
"""
from __future__ import annotations


from awgbot.common import config
from awgbot.common import backoff, livestep

from awgbot.agent.kernel.transit import Notification
from awgbot.agent.reserve.move import outbound_episode as episode
from awgbot.agent.reserve.move.outbound import STUCK_IDLE_S, STUCK_PAIR_S
from awgbot.proto import events as ev
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
timeutil: Any = None                                # awgbot.util.timeutil
rn: Any = None                                      # awgbot.domain.notices.reserve — в момент вызова
ReserveStuckMixin: Any = None                       # прежний класс-примесь: собирает прежний путь


def _webhook_stuck(self, out: dict, now: float) -> bool:
    """Право отвечать осталось у вебхука резерва, хотя пользователей он не несёт:
    запись указывает на меня (проба не чаще раза в 2 мин), а резерв говорит
    `in = idle` (или пары нет на связи дольше STUCK_PAIR_S). Возврат оборвался
    после передачи бота — снять вебхук и поллить самому."""
    if not livestep.mono_due(out.get("stuck_probe"), now, backoff.jitter(120)):
        return False
    self.rsv_update("rsv_out", stuck_probe=now)
    own = self.reserve_own_ip()
    stuck = False
    points = self.reserve_dns_points_to(own) if own else False
    if points is None:
        return False                                      # запись не прочиталась — ни «да», ни «нет»: счёт как был
    if points:
        peer = self.reserve_peer_state()
        if self._peer_alive(peer):                        # живым словом, не флагом сеанса (journal/epoch)
            stuck = str(peer.get("inn") or "idle") == "idle"
        else:
            since = str(peer.get("down_since") or "")
            try:
                stuck = bool(since) and timeutil.elapsed(timeutil.parse_iso(since)) >= STUCK_PAIR_S
            except ValueError:
                stuck = False
    if not stuck:
        if out.get("stuck_since"):
            self.rsv_update("rsv_out", stuck_since="")
        return False
    since_iso = str(out.get("stuck_since") or "")
    if not since_iso:
        self.rsv_update("rsv_out", stuck_since=timeutil.now_iso())
        return False
    try:
        return timeutil.elapsed(timeutil.parse_iso(since_iso)) >= STUCK_IDLE_S
    except ValueError:
        return False

def reserve_stuck_home(self) -> list[tuple]:
    """deleteWebhook прошёл (take): пользователи и так здесь — домой без возврата. По
    рычагу «без резерва» (await_merge) — домой с ожиданием его реплики."""
    name = self.reserve_peer_name()
    out = self._out()
    forced = bool(out.get("await_merge"))
    self.reserve_set_poll("mine")
    # по рычагу возврат ещё идёт (реплику ждут): его причина и ошибка слияния остаются до его конца
    self.reserve_set_out("home", step="", kind=str(out.get("kind") or "") if forced else "",
                         await_merge=forced, last_switch=timeutil.now_iso(), **episode.HOME,
                         **({} if forced else episode.RETURN_END))
    if self.reserve_quorum_adopted():
        # эпоха принята по кворуму, а пользователи и запись здесь, резерв моих не несёт — отметка
        # принятия снята: роль дома вернёт эпоху сюда (иначе — следование бессрочно, Q8)
        self.rsv_update("rsv_qlog", adopted=None)
        self.__dict__.pop("_quo_adopt_wait_told", None)
    if not forced:
        self.reserve_new_k()
        self.reserve_pkg_mark()
        log.warning("резерв: вебхук «%s» снят — запись на мне, пользователей он не нёс; поллю сам", name)
        notes = [Notification(tg_id=int(config.ADMIN_ID), text=rn.webhook_stuck_removed(name),
                              kind=ev.evt_channel_reserve_hold_removed)]
        # из away без моего `go` пакет открывали без моего K; из home — только по отметке compromised
        notes += self.reserve_keys_after_foreign_open(out, by_out=str(out.get("state") or "") == "away",
                                                      why="возврат после аварийного переезда")
        return [("live",), ("notify", notes)]
    journal = bool(self.reserve_jrn_on())                 # пара без журнала — реплика, как прежде
    log.warning("резерв: пользователи возвращены без данных с «%s» — %s, когда он выйдет на связь%s", name,
                "его изменения перенесутся" if journal else "изменения из его реплики применятся",
                "; конфликтующие записи будут отброшены" if journal else "")
    fix = self._forced_record_fix(out)
    notes = [Notification(tg_id=int(config.ADMIN_ID), text=rn.forced_home(name, journal, not fix),
                          kind=ev.evt_reserveSwitch_forced_home, variant="journal" if journal else "replica")]
    if fix:
        # запись меняет человек, и по последней проверке она не здесь: просьба — своим уведомлением и со
        # звуком, как та же просьба при переезде и возврате (в итоге без звука её было не заметить)
        notes.append(Notification(tg_id=int(config.ADMIN_ID), force_sound=True,
                                  text=rn.record_manual_forced(str(fix.get("name") or ""), str(fix.get("own") or ""),
                                                               str(fix.get("current") or "")),
                                  kind=ev.evt_reserveSwitch_dns_record_manual_needed, variant="forced"))
    return [("live",), ("notify", notes)]

def _forced_record_fix(self, out: dict) -> dict:
    """«Вернуть без резерва» при записи «вручную»: запись меняет человек, а «запись на этом
    сервере» — только по факту последней проверки (надзор вебхука в отъезде читает её у
    авторитетного сервера), сделанной после переезда; указывает не сюда или такой проверки
    нет — просьба сменить её отдельным уведомлением ({name, own, current}). Автоматическая запись
    (рычаг сменил её через API, отказ — своим уведомлением) и записи нет — пусто."""
    record = self.reserve_dns_name()
    if not record or self.reserve_dns_automatic():
        return {}
    d = self.rsv_get("rsv_dns")
    own = self.reserve_own_ip()
    cur = str(d.get("current") or "")
    try:
        fresh = timeutil.parse_iso(str(d.get("checked_at") or "")) >= timeutil.parse_iso(str(out.get("since") or ""))
    except (TypeError, ValueError):
        fresh = False
    if fresh and own and list(d.get("addrs") or [cur]) == [own]:
        return {}
    return {"name": record, "own": own, "current": cur if fresh and cur != own else ""}
