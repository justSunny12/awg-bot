"""_rf.py — учёт трафика через шлюзы: дельты по счётчикам таблицы учёта в месяц устройства и в итог
сервера, состав таблицы, отказ учёта.

Показания таблицы только читаются, никогда не сбрасываются: дельты считаются по базам и поколению
«номер загрузки:handle таблицы» — перезагрузка или `flush ruleset` обнуляют счётчики, и всё текущее
значение идёт в дельту (`model.delta`). Имена счётчиков устройства — `d<номер>_up`/`d<номер>_dn`;
устройство без читаемого адреса в состав не идёт (элемент карты «пустота → счётчик» ядро отвергло бы,
и учёт встал бы целиком).
"""
from __future__ import annotations

import ipaddress
import logging
from typing import Final, Sequence

from awgbot.agent.devices.model import Wire
from awgbot.agent.kernel.host import HostRefusal
from awgbot.agent.traffic.model import RfFault, RfFaultCode, delta
from awgbot.agent.traffic.store import Store
from awgbot.core.fw.model import ACCT_DEVICES, ACCT_DN, ACCT_RFP_DN, ACCT_RFP_UP, ACCT_UP, AcctDevice, AcctImage
from awgbot.proto.types import Addr4, Net4, sys_text

# прежнее имя журнала и прежние начала строк: строки об учёте ищут по ним
log = logging.getLogger("awgbot.services")

GEN: Final = "rf_acct_gen"
ERROR: Final = "rf_acct_error"
MONTH_RX: Final = "rf_month_rx"
MONTH_TX: Final = "rf_month_tx"
TOTAL_SAMPLE: Final = "rf_total_sample"
_CODES: Final[frozenset[RfFaultCode]] = frozenset({"read", "apply"})


def names(device: int) -> tuple[str, str]:
    """Имена счётчиков устройства в таблице учёта: (↑, ↓)."""
    return f"d{int(device)}_up", f"d{int(device)}_dn"


def month_total(store: Store) -> tuple[int, int]:
    """Итог сервера за месяц (↑, ↓) — из состояния."""
    return _int(store.state(MONTH_RX)), _int(store.state(MONTH_TX))


def _int(raw: str | None) -> int:
    try:
        return max(0, int(raw or 0))
    except ValueError:
        return 0


# ── отказ учёта ──────────────────────────────────────────────────────────────

def fault_of(code: RfFaultCode, refusal: HostRefusal | None = None, detail: str = "") -> RfFault:
    """Отказ учёта: код и обрезанный текст службы хоста (её код причины и текст системы)."""
    said = " ".join(w for w in ((refusal.why, refusal.detail) if refusal is not None else (detail,)) if w)
    return RfFault(code=code, detail=sys_text(said))


def fault(store: Store) -> RfFault | None:
    """Почему учёт не идёт — из состояния: «код текст»; пусто — идёт."""
    raw = store.state(ERROR) or ""
    code, _, detail = raw.partition(" ")
    if code not in _CODES:
        return None
    return RfFault(code="read" if code == "read" else "apply", detail=sys_text(detail))


def note(store: Store, got: RfFault | None) -> None:
    """Отказ — в состояние для экрана; строка журнала — на смену состояния учёта."""
    raw = "" if got is None else f"{got.code} {got.detail}".strip()
    if not store.state_put(ERROR, raw):
        return
    if got is not None:
        log.warning("учёт РФ-трафика: не идёт — %s", raw)
    else:
        log.info("учёт РФ-трафика: идёт")


# ── дельты ───────────────────────────────────────────────────────────────────

def accumulate(store: Store, image: AcctImage, boot: str, devices: Sequence[Wire],
               at: str) -> dict[int, tuple[int, int]]:
    """Дельты показаний таблицы → итог сервера и месяц устройств (в транзакции опроса). Ответ —
    приросты устройств {номер: (↑, ↓)}."""
    gen = f"{boot}:{int(image.handle)}"
    prev_gen = store.state(GEN) or ""
    cur_up, cur_dn = int(image.counters.get(ACCT_UP, 0)), int(image.counters.get(ACCT_DN, 0))
    raw = (store.state(TOTAL_SAMPLE) or "").split()
    prev_up, prev_dn = ((int(raw[0]), int(raw[1])) if len(raw) == 2 and all(x.isdigit() for x in raw)
                        else (None, None))
    d_up, d_dn = delta(prev_gen, gen, prev_up, cur_up), delta(prev_gen, gen, prev_dn, cur_dn)
    if d_up or d_dn:
        rx, tx = month_total(store)
        store.state_put(MONTH_RX, str(rx + d_up))
        store.state_put(MONTH_TX, str(tx + d_dn))
    if (prev_up, prev_dn) != (cur_up, cur_dn):
        store.state_put(TOTAL_SAMPLE, f"{cur_up} {cur_dn}")
    samples = store.rf_samples()
    grown: dict[int, tuple[int, int]] = {}
    bases: list[tuple[int, int, int]] = []
    for w in devices:
        up_name, dn_name = names(w.device)
        if up_name not in image.counters and dn_name not in image.counters:
            continue                                     # счётчиков ещё нет — ждём постановки таблицы
        cu, cd = int(image.counters.get(up_name, 0)), int(image.counters.get(dn_name, 0))
        s = samples.get(int(w.device))
        pu, pd = (s[0], s[1]) if s else (None, None)
        du, dd = delta(prev_gen, gen, pu, cu), delta(prev_gen, gen, pd, cd)
        if du or dd:
            grown[int(w.device)] = (du, dd)
        if s is None or (pu, pd) != (cu, cd):
            bases.append((int(w.device), cu, cd))
    store.rf_add([(d, du, dd) for d, (du, dd) in grown.items()])
    store.rf_samples_put(bases, at)
    if prev_gen != gen:
        store.state_put(GEN, gen)
    return grown


def transit(image: AcctImage, boot: str) -> tuple[int, int, str]:
    """Транзит второго сервера через свои шлюзы: (↑ в линки слотов, ↓ обратно, поколение «загрузка:handle»);
    счётчиков транзита нет (пары нет) — нули."""
    return (int(image.counters.get(ACCT_RFP_UP, 0)), int(image.counters.get(ACCT_RFP_DN, 0)),
            f"{boot}:{int(image.handle)}")


# ── состав ───────────────────────────────────────────────────────────────────

def counted(wire: Sequence[Wire]) -> list[Wire]:
    """Записи со своими счётчиками: все, кроме устройств в слотах шлюзов (их вторая запись пары
    несёт тот же признак)."""
    return [w for w in wire if not w.gateway]


def members(wire: Sequence[Wire]) -> tuple[AcctDevice, ...]:
    """Устройства состава с читаемым адресом. Больше предела таблицы — `ValueError`."""
    out: list[AcctDevice] = []
    for w in counted(wire):
        try:
            addr = str(ipaddress.IPv4Address(str(w.address).strip().split("/")[0]))
        except ValueError:
            continue
        out.append(AcctDevice(int(w.device), Addr4(addr)))
    if len(out) > ACCT_DEVICES:
        raise ValueError(f"devices {len(out)} > {ACCT_DEVICES}")
    return tuple(out)


def subnets(raw: Sequence[Net4]) -> tuple[Net4, ...]:
    """Подсети пользователей в каноне, без повторов, в прежнем порядке."""
    out: list[Net4] = []
    for n in raw:
        try:
            canon = Net4(str(ipaddress.IPv4Network(str(n).strip(), strict=False)))
        except ValueError:
            continue
        if canon not in out:
            out.append(canon)
    return tuple(out)


__all__ = ["ERROR", "GEN", "MONTH_RX", "MONTH_TX", "TOTAL_SAMPLE", "accumulate", "counted", "fault", "fault_of",
           "members", "month_total", "names", "note", "subnets", "transit"]
