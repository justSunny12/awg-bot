"""
watch.py — часть стороны резерва на шлюзе (класс — в `ops`): наблюдатель резерва —
счётчик `rx` линка `awgrsv`, пропуски keepalive и проба `ping` по гостевому
каналу по подозрению (util/livestep). Взгляд на сервер AWG — зонд кворума
(quorum.py), наблюдателя основы здесь нет. Строка панели (Т-РА1), здоровье
(Т-РА2) и поле `rsv` снимка.
"""
from __future__ import annotations

import time

from typing import TYPE_CHECKING

from awgbot.agent.gw._kit import log
from awgbot.agent.gw.reserve._ports import Action
from awgbot.common import settings
from awgbot.common import livestep
from awgbot.render import timeutil

if TYPE_CHECKING:
    from awgbot.agent.gw.reserve.ops import GwReserve


def _rsv_thresholds(self: "GwReserve") -> tuple[int, int]:
    return (settings.get_int("app.gateway.reserve_suspect_seconds", 40),
            settings.get_int("app.gateway.reserve_probe_seconds", 15))

# ── такт ────────────────────────────────────────────────────────────────
def reserve_watch_tick(self: "GwReserve", now: float | None = None) -> list[Action]:
    """Такт 5 с: оба наблюдателя. Действия: ("gw_ping", нонс) — проба основы по
    каналу конфигурации; ("guest", "ping", {n}) — проба резерва; ("guest",
    "seen", {...}) — взгляд сменился; ("push",) — снимок серверу; ("open"/"close") —
    пересылка. Заметки о резерве — события очереди событий агента, не действия."""
    actions: list[Action] = []
    # проба адреса сервера AWG по подсказке резерва — до проверки раздела: раздел могли снять
    # посреди пробы, а её итог (адрес оставить или вернуть прежний) должен наступить
    try:
        actions += self.srvaddr.tick()
    except Exception as e:                                # noqa: BLE001
        log.info("reserve: проба адреса сервера AWG: %s", e)
    if not self.reserve_present():
        return actions
    if not self._rsv_legacy_notes_done:
        try:
            self.reserve_legacy_notes_drop()              # прежняя очередь заметок — раз за процесс
            self._rsv_legacy_notes_done = True
        except Exception as e:                            # noqa: BLE001
            log.info("reserve: прежняя очередь заметок не разобрана: %s", e)
    now = time.monotonic() if now is None else now
    suspect_s, probe_s = self._rsv_thresholds()
    if hasattr(self, "reserve_counters_reset"):
        self.reserve_counters_reset()                     # счётчики линка — свежие на этот такт
    # резерв — по awgrsv
    lr = self._rsv_lv_reserve
    act = livestep.step(lr, now, self._reserve_rx(), suspect_s=suspect_s, probe_s=probe_s)
    if act == "ping":
        actions.append(("guest", "ping", {"n": lr.nonce}))
    elif act == "down":
        self._rsv_reserve_since = timeutil.now_iso()
        try:
            from awgbot.agent.gw.reserve.section import STORE_LOCK
            with STORE_LOCK:
                cur = self.reserve_section()
                cur["reserve_down_last"] = self._rsv_reserve_since   # для Т-РА3 (Н3) после возврата связи
                self._write(cur, self._RSV_STORE)
        except Exception as e:                            # noqa: BLE001
            log.info("reserve: момент потери резерва не записан: %s", e)
        log.warning("reserve: резерв не отвечает по awgrsv")
        actions.append(("push",))
    elif act == "up":
        self._rsv_reserve_since = ""
        log.info("reserve: резерв снова на связи")
        actions.append(("push",))
    # пересылка — по правилу раздела каждый такт (факт записи кэшируется): событие
    # `state{serving}` приходит раньше факта записи, а раздел основы с `away`
    # применяется без действий
    try:
        actions += self.reserve_forward_decide()
    except Exception as e:                                # noqa: BLE001
        log.info("reserve: решение о пересылке: %s", e)
    for fn in (self.reserve_link_retry_tick, self.p.tgvia.reserve_tgvia_tick):
        try:
            actions += fn(now)
        except Exception as e:                            # noqa: BLE001
            log.info("reserve: %s: %s", fn.__name__, e)
    return actions

# ── счётчики ────────────────────────────────────────────────────────────
def _reserve_rx(self: "GwReserve") -> int | None:
    c = self.reserve_counters_cached() if hasattr(self, "reserve_counters_cached") else self.p.link.counters()
    return int(c[0]) if c else None

# ── слова ───────────────────────────────────────────────────────────────
def reserve_guest_pong_in(self: "GwReserve", nonce: str) -> None:
    livestep.pong(self._rsv_lv_reserve, time.monotonic(), str(nonce or ""))

def reserve_guest_word(self: "GwReserve") -> None:
    livestep.word(self._rsv_lv_reserve, time.monotonic())

# ── связь с резервом ────────────────────────────────────────────────────
def reserve_seen(self: "GwReserve") -> tuple[str, str]:
    """Связь с резервом: (ok | suspect | down, с какого момента)."""
    if not self.p.link.present():
        return "absent", ""
    lv = self._rsv_lv_reserve
    return lv.state, str(self._rsv_reserve_since or "") if lv.state == "down" else ""
