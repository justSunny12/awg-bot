
"""
liveness.py — часть пакета reserve (см. __init__): живость линка пары —
пропуски keepalive и проба по подозрению.

Источник — счётчик `rx` линка пары (со слов ядра, у службы хоста: `iface.show`,
каждый такт в 5 с): keepalive второй стороны идёт в 25–35 с, и тишина
≥ `suspect_seconds` (40) — пропущен хотя бы один. Тогда проба: `ping` по
каналу пары трижды через 5 с (любой ответ или пакет снимает подозрение);
нет ответа `probe_seconds` (15) — «недоступна» с момента `t0`. Одна
потерянная keepalive «недоступна» не даёт: её закрывает проба. Без подозрения
прикладных сообщений нет (в простое канал молчит).

Состояния: `ok` → `suspect` (с `since`) → `down` (с `t0`); любой признак
жизни (рост `rx`, слово по каналу, `pong`) — снова `ok`. Машина чистая
(`step`), сервис держит её состояние в памяти процесса.
"""
from __future__ import annotations

import time

from awgbot.common import config, settings
from awgbot.domain.services.types import Notification
from awgbot.proto import events as ev
from awgbot.util import timeutil

from awgbot.domain.notices import reserve as rn

from ..gateway_link.common import log

# машина живости — util/livestep (общая с агентом шлюза); имена оставлены для тестов
from awgbot.util.livestep import (Liveness, step, PROBE_EVERY, PROBE_COUNT,  # noqa: E402,F401
                                  ping as _ping, alive as _alive, word as _word, pong as _pong)

__all__ = ["Liveness", "step", "PROBE_EVERY", "PROBE_COUNT", "_ping", "_alive", "_word", "ReserveLivenessMixin"]


PAIR_TICK_S = 5                       # такт живости линка пары (runtime/scheduler/reserve: job_liveness)


def keepalive_upper_s() -> int:
    """Верхняя граница keepalive линка пары — client_config.keepalive_seconds («25-35» или число;
    тот же ключ берёт install/reserve-pair-setup.sh для PersistentKeepalive линка)."""
    raw = str(settings.get("app.client_config.keepalive_seconds", config.KEEPALIVE_SECONDS) or "25-35")
    try:
        return int(raw.split("-")[-1].strip())
    except ValueError:
        return 35


def pair_suspect_floor_s() -> int:
    """Нижняя планка порога подозрения: keepalive плюс такт — тишина короче бывает и у живого
    линка (умолчание 40 = 35 + 5 — ровно планка)."""
    return keepalive_upper_s() + PAIR_TICK_S


def pair_liveness_problem() -> str:
    """`reserve.suspect_seconds` ниже планки — ложные «недоступен» на ровном месте: причина
    строкой (карточка, замечание при запуске); пусто — настройка в порядке. Такт живости
    такую настройку не исполняет, а держит планку."""
    suspect = settings.get_int("reserve.suspect_seconds", 40)
    floor = pair_suspect_floor_s()
    if suspect < floor:
        return (f"Таймаут проверки резерва ({suspect} с) меньше суммы такта и keepalive. Возможны ложные срабатывания "
                f"о недоступности. Автоматически применён безопасный порог: {floor} с")
    return ""


class ReserveLivenessMixin:

    @property
    def _lv(self) -> Liveness:
        lv = self.__dict__.get("_reserve_liveness")
        if lv is None:
            lv = Liveness()
            if str(self.rsv_get("rsv_peer_state").get("down_since") or ""):
                # перезапуск бота посреди «недоступен»: эпизод тот же (отметка на диске, Т-РУ8 ушло) — не
                # «на связи» до первой жизни; первый отсчёт rx — база, не жизнь (`_lv_base`)
                lv.state, lv.told = "down", True
                self.__dict__["_lv_base"] = True
            self.__dict__["_reserve_liveness"] = lv
        return lv

    def _pair_rx(self) -> int | None:
        """Счётчик rx линка пары (`iface.show` у службы хоста — сумма по пирам);
        None — интерфейса нет или не прочитан. Отказ службы хоста — тоже None:
        «не прочитан» — не «тишина», по нему счёт подозрения не сбрасывается и
        жизнью не считается. Гостевой экземпляр службу хоста не спрашивает:
        линк пары — у хоста резерва, из зоны он и прежде не читался."""
        if config.GUEST:
            return None
        from awgbot.infra import coreclient
        from awgbot.proto.errors import RemoteError
        env = self._pair_env()
        try:
            peers = coreclient.iface().show(env["PAIR_IF"])
        except (RemoteError, ValueError):
            return None
        return sum(int(p.rx) for p in peers)

    def reserve_liveness_tick(self, now: float | None = None) -> tuple[str, list[Notification]]:
        """Такт живости (5 с). Возвращает (действие для канала, уведомления):
        "ping" — проба по подозрению; "down" — связи нет, текущую сессию канала
        закрыть (TCP полуоткрыт, сам он этого не заметит до keepalive ядра);
        "up" — связь вернулась, клиенту канала не ждать отступа; "" — ничего."""
        if not self.reserve_paired():
            self.__dict__.pop("_reserve_liveness", None)
            self.__dict__.pop("_lv_base", None)
            return "", []
        now = time.monotonic() if now is None else now
        lv = self._lv
        rx = self._pair_rx()
        if self.__dict__.get("_lv_base") and not lv.pending_up:
            if rx is not None:
                lv.last_rx = rx                               # база счётчика восстановленного «недоступен»
                self.__dict__.pop("_lv_base", None)
            return "", []
        self.__dict__.pop("_lv_base", None)
        act = step(lv, now, rx, suspect_s=max(settings.get_int("reserve.suspect_seconds", 40), pair_suspect_floor_s()),
                   probe_s=settings.get_int("reserve.probe_seconds", 15))   # планка — pair_liveness_problem
        notes: list[Notification] = []
        if act == "down":
            lv.told = True
            # st до потери связи — устаревший, пока не придёт новый (journal/epoch: «гостя нет»)
            self.rsv_update("rsv_peer_state", down_since=timeutil.now_iso(), st_stale=True)
            notes.append(Notification(tg_id=int(config.ADMIN_ID),
                                      text=rn.peer_down(self.reserve_peer_name(), self.reserve_down_since()),
                                      kind=ev.evt_reservePair_peer_down))
            log.warning("резерв: «%s» недоступен — линк пары молчит", self.reserve_peer_name())
            return "down", notes
        if act == "up":
            return "up", self._liveness_up()
        return act, notes

    def _liveness_up(self) -> list[Notification]:
        """Связь вернулась (по счётчику, по слову или по pong): отметка и Т-РУ8 один раз."""
        self.rsv_update("rsv_peer_state", down_since="")
        self.reserve_st_sent_reset()                          # мой st у неё — до потери связи (st_stale): заново
        log.info("резерв: «%s» снова на связи", self.reserve_peer_name())
        return [Notification(tg_id=int(config.ADMIN_ID), text=rn.peer_up(self.reserve_peer_name()),
                             kind=ev.evt_reservePair_peer_up)]

    def reserve_liveness_word(self) -> list[Notification]:
        """Слово по каналу — жизнь; «снова на связи» после «недоступен» отдаст такт."""
        _word(self._lv, time.monotonic())
        return []

    def reserve_pong_in(self, nonce: str) -> list[Notification]:
        _pong(self._lv, time.monotonic(), str(nonce or ""))   # сверка нонса и слово — под замком объекта
        return []

    def reserve_ping_nonce(self) -> str:
        return self._lv.nonce

    def reserve_peer_seen(self) -> str:
        """`ok` / `suspect` / `down` — для карточки и st."""
        return self._lv.state if self.reserve_paired() else "ok"

    def reserve_down_since(self) -> str:
        return str(self.reserve_peer_state().get("down_since") or "")
