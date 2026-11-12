"""
traffic.py — часть пакета reserve (см. __init__): итоги трафика через резерв.
`rsv_traffic` — {"out": накопитель (мои у резерва), "in": накопитель (его у
меня)}; месячный накопитель — util/monthacc; закрытый месяц — в таблицу
`reserve_traffic_monthly`. «in» считает резерв по счётчикам клона в зоне
(раз в минуту, пока serving); «out» — основа по дельтам реплики против
снимка при возврате.
"""
from __future__ import annotations
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
monthacc: Any = None                                # awgbot.util.monthacc
timeutil: Any = None                                # awgbot.util.timeutil
rsvzone: Any = None                                 # awgbot.infra.rsvzone — в момент вызова
rsvzonenet: Any = None                              # awgbot.infra.rsvzonenet — в момент вызова
ReserveTrafficMixin: Any = None                     # прежний класс-примесь: собирает прежний путь




def _traffic(self) -> dict:
    return self.rsv_get("rsv_traffic")

def _traffic_month(self, direction: str) -> tuple[int, int]:
    """(↑, ↓) направления за текущий месяц — те же числа, что у строки карточки резерва: месяц
    накопителя не текущий — нули (слова итога тогда молчат об объёме, как и карточка)."""
    acc = self._traffic().get(direction) or {}
    if acc.get("month") != timeutil.now().strftime("%Y-%m"):
        return 0, 0
    return max(0, int(acc.get("tx") or 0)), max(0, int(acc.get("rx") or 0))

def _traffic_put(self, direction: str, acc: dict) -> None:
    tr = self._traffic()
    prev = tr.get(direction) or {}
    if prev.get("month") and str(acc.get("month") or "") > str(prev["month"]) and (prev.get("rx") or prev.get("tx")):
        self.db.reserve_traffic_archive(str(prev["month"]), direction, int(prev.get("rx") or 0), int(prev.get("tx") or 0))
    tr[direction] = acc
    self.rsv_put("rsv_traffic", tr)

def reserve_traffic_out_add(self, rx: int, tx: int) -> None:
    """Расход моих пользователей через резерв (дельты реплики) — в итог месяца."""
    month = timeutil.now().strftime("%Y-%m")
    acc = dict(self._traffic().get("out") or {})
    if str(acc.get("month") or "") != month:
        acc = {"month": month, "rx": 0, "tx": 0, "last_rx": 0, "last_tx": 0}
    acc["rx"] = int(acc.get("rx") or 0) + max(0, int(rx))
    acc["tx"] = int(acc.get("tx") or 0) + max(0, int(tx))
    self._traffic_put("out", acc)

def reserve_traffic_in_tick(self) -> None:
    """Раз в минуту при serving: счётчики клона в зоне → накопитель «in»."""
    if self.reserve_in() not in ("serving", "taking"):
        return
    rx, tx = self._clone_counters()
    if rx is None:
        return
    acc = monthacc.account(self._traffic().get("in"), rx, tx, timeutil.now().strftime("%Y-%m"))
    self._traffic_put("in", acc)

def reserve_traffic_in_close(self) -> None:
    """Возврат: последний замер и сброс прошлых значений счётчика (клон уходит)."""
    self.reserve_traffic_in_tick()
    acc = dict(self._traffic().get("in") or {})
    if acc:
        acc["last_rx"], acc["last_tx"] = 0, 0
        self._traffic_put("in", acc)

def _clone_counters(self) -> tuple[int | None, int | None]:
    """Сумма счётчиков пользователей по всем клонам зоны (их читает служба
    хоста внутри пространства зоны). `(None, None)` — не узнать: клонов нет,
    служба хоста отказала или не ответила, хотя бы один клон не прочитан.
    «Не прочитан» нулём не становится: половина суммы в накопителе — и
    следующий полный замер посчитался бы приростом."""
    st = rsvzone.state()
    ifaces = str(st.get("ifaces") or st.get("iface") or "").split()
    if not ifaces:
        return None, None
    from awgbot.common import probenet
    rx = tx = 0
    for iface in ifaces:                                  # все клоны (окно переезда профилей — два)
        try:
            peers = rsvzonenet.peers(iface)
        except rsvzone.ZoneError as e:
            # программа ответила отказом (клон ещё не поднят или уже снят) — молча, как прежде
            # ненулевой код; не дозвались, срок, чужое имя — строка в журнал
            if not (e.code == "failed" and e.why != "timeout"):
                log.info("резерв: счётчики клона не прочитаны: %s", e)
            return None, None
        for p in peers:
            # пиры-зонды кворума (адрес из блока) — не трафик пользователей; пир без рукопожатия несёт нули
            if p.allowed and probenet.is_probe(p.allowed[0]):
                continue
            rx += int(p.rx)
            tx += int(p.tx)
    return rx, tx
