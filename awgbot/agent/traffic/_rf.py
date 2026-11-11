"""_rf.py — учёт трафика через шлюзы: дельты по счётчикам таблицы учёта в
месяц устройства и в итог сервера, ошибка учёта.

Показания таблицы только читаются, никогда не сбрасываются: дельты считаются
по базам и поколению «номер загрузки:handle таблицы» — перезагрузка или
`flush ruleset` обнуляют счётчики, и всё текущее значение идёт в дельту.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Final

from awgbot.agent.traffic.store import Store
from awgbot.core.fw.model import ACCT_DN, ACCT_UP

if TYPE_CHECKING:
    from awgbot.agent.traffic.ops import Ports, RfState

# прежнее имя журнала: строки об учёте ищут по нему
log = logging.getLogger("awgbot.services")

GEN: Final = "rf_acct_gen"
ERROR: Final = "rf_acct_error"
MONTH_RX: Final = "rf_month_rx"
MONTH_TX: Final = "rf_month_tx"
TOTAL_SAMPLE: Final = "rf_total_sample"


def delta(prev_gen: str, gen: str, prev: int | None, cur: int) -> int:
    """Сколько прибавить к месяцу по одному счётчику: поколения не было —
    только база; поколение другое — всё текущее; базы нет — всё текущее;
    показание упало — всё текущее; иначе разность."""
    if not prev_gen:
        return 0
    if prev_gen != gen or prev is None or cur < prev:
        return max(0, int(cur))
    return int(cur) - int(prev)


def month_total(store: Store) -> tuple[int, int]:
    """Итог сервера за месяц (↑, ↓) — из состояния."""
    return int(store.state_get(MONTH_RX) or 0), int(store.state_get(MONTH_TX) or 0)


def error(store: Store) -> str:
    return store.state_get(ERROR) or ""


def accumulate(store: Store, ports: "Ports", st: "RfState", at: str) -> None:
    """Дельты счётчиков таблицы → месяц (в транзакции опроса)."""
    gen = f"{ports.host.boot_id()}:{int(st.handle)}"
    prev_gen = store.state_get(GEN) or ""
    # итог сервера
    cur_up = int(st.counters.get(ACCT_UP, 0))
    cur_dn = int(st.counters.get(ACCT_DN, 0))
    raw = (store.state_get(TOTAL_SAMPLE) or "").split()
    prev_up, prev_dn = ((int(raw[0]), int(raw[1])) if len(raw) == 2 and all(x.isdigit() for x in raw)
                        else (None, None))
    d_up = delta(prev_gen, gen, prev_up, cur_up)
    d_dn = delta(prev_gen, gen, prev_dn, cur_dn)
    if d_up or d_dn:
        store.state_put(MONTH_RX, str(int(store.state_get(MONTH_RX) or 0) + d_up))
        store.state_put(MONTH_TX, str(int(store.state_get(MONTH_TX) or 0) + d_dn))
    if (prev_up, prev_dn) != (cur_up, cur_dn):
        store.state_put(TOTAL_SAMPLE, f"{cur_up} {cur_dn}")
    # устройства
    samples = store.rf_samples()
    deltas: list[tuple[int, int, int]] = []
    bases: list[tuple[int, int, int]] = []
    for dev_id, _addr in ports.devices.rf_devices():
        up_name, dn_name = ports.host.rf_names(dev_id)
        if up_name not in st.counters and dn_name not in st.counters:
            continue                                     # счётчиков ещё нет — ждём постановки таблицы
        cu, cd = int(st.counters.get(up_name, 0)), int(st.counters.get(dn_name, 0))
        s = samples.get(dev_id)
        pu, pd = (s[0], s[1]) if s else (None, None)
        du, dd = delta(prev_gen, gen, pu, cu), delta(prev_gen, gen, pd, cd)
        if du or dd:
            deltas.append((dev_id, du, dd))
        if s is None or (pu, pd) != (cu, cd):
            bases.append((dev_id, cu, cd))
    store.rf_add(deltas)
    store.rf_samples_put(bases, at)
    if prev_gen != gen:
        store.state_put(GEN, gen)


def note_error(store: Store, err: str) -> None:
    """Одна строка журнала на смену состояния учёта, значение — в состояние для панели."""
    err = " ".join((err or "").split())[:200]
    if err == error(store):
        return
    store.state_put(ERROR, err)
    if err:
        log.warning("учёт РФ-трафика: не идёт — %s", err)
    else:
        log.info("учёт РФ-трафика: идёт")
