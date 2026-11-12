"""Общее для тестов РФ-доступа через второй сервер (domain/services/reserve/rfpeer):
сервер с двумя своими слотами и парой, ядро хоста моделью (`Kernel`: правило 151,
`AllowedIPs` и рукопожатие пира линка пары, счётчики транзита), зонды слотов —
словарь `probe[слот]` (у слота «шлюзы второго» — `probe[29]`), модельные часы,
журнал перерисовок файервола — что увидела бы таблица (`collect.rfpeer()` в
момент перерисовки), журнал переключений линка активного слота.

Сервер в тестах — «Alpha» (адрес в линке пары 10.99.98.2), второй — «Beta»
(10.99.98.1). Одна и та же фикстура служит обеим ролям: транзитный — когда
вторая сторона ходит через мои шлюзы, просящий — когда я через её.
"""
from __future__ import annotations

import datetime
import time
from dataclasses import dataclass
from typing import Mapping

import pytest

from awgbot.common import config, settings
from awgbot.domain.services.reserve.rfpeer import RF_PEER_ID
from awgbot.infra import rfacct, routing
from awgbot.infra.nftguard import collect
from awgbot.infra import zonexec
from awgbot.infra.routing import base
from awgbot.proto import events_load
from awgbot.render import events as render
from awgbot.util import timeutil

from tests import eventkit
from tests.integration import _reserve_common as rc

ADMIN = config.ADMIN_ID
PEER_PUB = "DUMMY-BETA-PUB="
SELF4, PEER4 = "10.99.98.2", "10.99.98.1"
VSLOT = RF_PEER_ID
PAIR_CONF = (f"[Interface]\nAddress = {SELF4}/30\nListenPort = 47101\nPrivateKey = DUMMY-PRIV=\n\n"
             f"[Peer]\nPublicKey = {PEER_PUB}\nPresharedKey = DUMMY-PSK=\nAllowedIPs = {PEER4}/32\n"
             "PersistentKeepalive = 25-35\n")
RULE151 = f"151:\tfrom {PEER4} iif awgpair lookup {config.ROUTING_TABLE}"


class Kernel:
    """Ядро хоста для транзита: правило 151, пир линка пары (`AllowedIPs` и
    рукопожатие) — через исполнителя (`Policy` ниже, как core: образ и ядро),
    в `rules` — строки, как их печатает `ip rule`. Сам процесс бота программ
    `ip` и `awg` не зовёт (вызов — ошибка теста); прочие команды — «нет
    бинаря», как на машине без обвязки: модель не подменяет того, что не
    описывает. `hs_age` — возраст рукопожатия пира линка пары (None — не
    было); `up`/`dn` — счётчики транзита в таблице учёта; `link_down` —
    интерфейса пары нет; `ip_broken` — `ip` у core не отвечает. `calls` —
    правки `AllowedIPs` пира в ядре (как их записала бы `awg set`)."""

    def __init__(self):
        self.rules: list[str] = []
        self.allowed: list[str] = [f"{PEER4}/32"]
        self.hs_age: float | None = 30
        self.up = self.dn = 0
        self.link_down = False
        self.ip_broken = False
        self.calls: list[list[str]] = []

    def run(self, args, input=None, stdout=None, stderr=None, timeout=None):
        args = list(args)
        if args[0] in ("ip", "awg"):
            raise AssertionError(f"бот зовёт {args[0]} сам, мимо core: {args}")
        raise FileNotFoundError(args[0])

    @property
    def wide(self) -> bool:
        return "0.0.0.0/0" in self.allowed

    def awg_sets(self) -> list[list[str]]:
        return [c for c in self.calls if c[:2] == ["awg", "set"]]


class Policy:
    """Исполнитель политики маршрутизации — как core: образ правила линка пары
    (`rfpeer`) и ядро (`Kernel.rules`). Правка, не меняющая образ, ядра не
    трогает; снесённое из ядра возвращает такт core (`check`), не правка. Слоты
    и маршруты — записью в `slot_policy` (их устройство — предмет других
    тестов). `ip` у core не отвечает (`Kernel.ip_broken`) — отказ слоя.

    Пир линка пары — тоже у исполнителя: `peers` отвечает по `Kernel.allowed`
    и `Kernel.hs_age`, `peer_allowed_live` пишет `Kernel.allowed`; интерфейса
    пары нет (`Kernel.link_down`) — отказ слоя. Прочих интерфейсов, зондов,
    пинга и фактов модель не описывает — «нет инструмента». `reads` — сколько
    раз спрошены пиры линка пары."""

    def __init__(self, kernel: Kernel, policy: list):
        self.k = kernel
        self.rfpeer: str | None = None
        self.policy = policy

    @staticmethod
    def _line(peer4: str) -> str:
        return f"151:\tfrom {peer4} iif awgpair lookup {config.ROUTING_TABLE}"

    def _check_ip(self) -> None:
        if self.k.ip_broken:
            raise base.RoutingError("правило линка пары: служба хоста отказала (timeout) — ip: срок вышел")

    def rfpeer_put(self, table: int, peer4: str | None):
        self._check_ip()
        if peer4 == self.rfpeer:
            return False, ()
        if self.rfpeer is not None and self._line(self.rfpeer) in self.k.rules:
            self.k.rules.remove(self._line(self.rfpeer))
        self.rfpeer = peer4
        if peer4 is not None:
            self.k.rules.append(self._line(peer4))
        return True, ()

    def check(self) -> None:
        """Такт core: правило образа снесли — вернуть."""
        if self.rfpeer is not None and self._line(self.rfpeer) not in self.k.rules:
            self.k.rules.append(self._line(self.rfpeer))

    def policy_seen(self):
        from awgbot.infra.routing.backend import PolicySeen
        self._check_ip()
        standing = self.rfpeer if self.rfpeer is not None and self._line(self.rfpeer) in self.k.rules else None
        return PolicySeen(False, None, {}, standing)

    def rule_put(self, table: int, mark: int):
        return False, ()

    def active_put(self, table: int, link: str):
        return False, ()

    def slot_put(self, table: int, slot: int, link: str, via: str | None):
        self.policy.append(("put", int(slot)))
        return True, ()

    def slot_drop(self, table: int, slot: int):
        self.policy.append(("drop", int(slot)))
        return True, ()

    # ── пир линка пары ───────────────────────────────────────────────────────
    reads = 0

    def peers(self, iface: str) -> list[dict]:
        if iface != "awgpair":
            raise base.RoutingUnavailable(f"пиры {iface}: модель ядра их не описывает")
        self.reads += 1
        if self.k.link_down:
            raise base.RoutingError("пиры awgpair: служба хоста отказала (failed) — awg: Unable to access interface: No such device")
        ts = int(time.time() - self.k.hs_age) if self.k.hs_age is not None else None
        return [{"public_key": PEER_PUB, "endpoint": "203.0.113.20:47101" if ts else None,
                 "allowed_ips": ",".join(self.k.allowed), "last_handshake": ts, "rx": 0, "tx": 0}]

    def peer_allowed_live(self, iface: str, pub: str, allowed) -> None:
        assert iface == "awgpair" and pub == PEER_PUB, (iface, pub)
        self.k.calls.append(["awg", "set", iface, "peer", pub, "allowed-ips", ",".join(allowed)])
        if self.k.link_down:
            raise base.RoutingError("AllowedIPs пира awgpair: служба хоста отказала (failed) — awg: No such device")
        self.k.allowed = list(allowed)

    def _none(self, *a, **kw):
        raise base.RoutingUnavailable("модель ядра этого не описывает")

    live_addrs = probe = ping = facts = _none


class Clock:
    """Модельные часы: `timeutil.now()` и всё, что от него (отметки, интервал
    переключений). `step(сек)` — вперёд."""

    def __init__(self):
        self.t = datetime.datetime(2026, 11, 2, 14, 5, tzinfo=timeutil.TZ)

    def now(self):
        return self.t

    def step(self, seconds: float) -> None:
        self.t = self.t + datetime.timedelta(seconds=seconds)


@pytest.fixture()
def rf(services, fake_awg, fake_routing, make_active_client, monkeypatch, tmp_path):
    """«Alpha» с двумя своими слотами, парой с «Beta», РФ-доступом и моделью ядра.
    `rf.k` — ядро, `rf.probe` — вердикты зондов, `rf.switched` — переключения
    линка активного, `rf.fw` — что увидела таблица при каждой перерисовке,
    `rf.clock` — часы, `rf.slot_policy` — политика слотов (поставлено/снято)."""
    s = services
    admin = make_active_client(name="Админ", tg_id=ADMIN, device_limit=0)
    pi = s.add_device(admin.id, "Pi4")
    pi2 = s.add_device(admin.id, "Pi5")
    s.db.gateway_add(pi.device_id, "awglink", 443, "10.99.99.0/30", slot_id=1)
    s.db.gateway_add(pi2.device_id, "awglink2", 8443, "10.99.99.4/30", slot_id=2)
    awg = tmp_path / "awg-rf"
    awg.mkdir()
    (awg / "awgpair.conf").write_text(PAIR_CONF, encoding="utf-8")
    monkeypatch.setattr(config, "AWG_DIR", str(awg))
    monkeypatch.setattr(config, "SERVER_NAME", "Alpha")
    rc.pair_row(s)
    k = Kernel()
    monkeypatch.setattr(zonexec, "_spawn", k.run)          # запуск программ зоны из бота хоста — провал
    monkeypatch.setattr(rfacct, "read", lambda: rfacct.AcctState(
        handle=7, counters={rfacct.COUNTER_RFP_UP: k.up, rfacct.COUNTER_RFP_DN: k.dn}, rules=6))
    probe = {1: "ok", 2: "ok", VSLOT: "ok"}
    monkeypatch.setattr(s, "_probe_slot", lambda g, active=False: probe[g.id])
    monkeypatch.setattr(s, "_spare_verdict", lambda g, active: probe[g.id])
    monkeypatch.setattr(s, "_rt_standby_interval", lambda: 0)
    monkeypatch.setattr(s, "_rt_window_size", lambda: 10)
    switched: list[str] = []
    monkeypatch.setattr(routing.marking, "switch_active", lambda iface: switched.append(iface))
    policy: list[tuple] = []
    executor = Policy(k, policy)                           # правило 151 и политика слотов — через исполнителя, как core
    monkeypatch.setattr(routing.backend, "get", lambda: executor)
    part = next(m for m in routing._PARTS if "drop_slot_policy" in vars(m))
    monkeypatch.setattr(part, "drop_slot_policy", lambda slot_id, iface="": policy.append(("drop", int(slot_id))))
    monkeypatch.setattr(s, "_run_link_script", lambda mode, env=None: None)

    def pair_script(mode, env=None):
        if mode == "--rollback":                              # как reserve-pair-setup.sh: конфиг линка пары прочь
            (awg / "awgpair.conf").unlink(missing_ok=True)
        return {}
    monkeypatch.setattr(s, "_run_pair_script", pair_script)
    fw: list[dict] = []
    monkeypatch.setattr(s, "_gw_firewall_refresh", lambda strict=False: fw.append(collect.rfpeer()))
    clock = Clock()
    monkeypatch.setattr(timeutil, "now", clock.now)
    settings.set_value("reserve.rf_via_mine", True)
    s.k, s.probe, s.switched, s.fw, s.clock, s.slot_policy, s.policy = k, probe, switched, fw, clock, policy, executor
    return s


# ── состояние второй стороны и такт ─────────────────────────────────────────

def peer_rfp(s, *, offer: bool = True, why: str = "", use: str = "") -> None:
    """Последний `st` второй стороны о транзите — как его кладёт приём `st` на диск."""
    s.rsv_update("rsv_peer_state", rfp={"offer": offer, "why": why, "use": use})


def fresh_handshake(s) -> None:
    """Сбросить кэш рукопожатия линка пары (живёт 10 с в памяти)."""
    cache = s.__dict__.get("_rf_pair_alive_cache")
    if isinstance(cache, dict):
        cache.clear()


def tick(s) -> list:
    """Такт задания живости слотов — как в планировщике: вердикты слотов, затем
    транзит по их итогу. Ответ — сказанное за такт: уведомления прежнего пути и события
    очереди (ждущие забираются из очереди — следующий такт отвечает только за себя)."""
    notes = list(s.routing_liveness_tick())
    notes += s.reserve_rfpeer_tick()
    notes += told(s)
    s.clock.step(30)
    return notes


@dataclass(frozen=True)
class Said:
    """Событие очереди так, как его увидит администратор: имя, адресат (роль и, для проверок
    прежнего вида, аккаунт администратора), срочность, письмо сразу по каталогу, поля и слова
    шаблона (ссылки — именами)."""
    kind: str
    variant: str
    role: str
    pid: int
    urgency: str
    fields: Mapping[str, object]
    tg_id: int
    text: str
    silent: bool
    critical: bool
    force_sound: bool


def told(s) -> list[Said]:
    """Ждущие события очереди — забрать (без действия после доставки) и показать словами."""
    out = []
    for e in eventkit.take(s):
        tpl = render.find(e.kind, e.variant, e.role)
        assert tpl is not None, f"у события {e.name} нет шаблона"
        text = render.resolve_refs(tpl.marked(e.fields, config.TZ), lambda kind, ident: None)
        mail_now = events_load.catalog()[e.kind].resolved(e.variant).mail_now
        out.append(Said(kind=e.kind, variant=e.variant, role=e.role, pid=e.pid, urgency=e.urgency,
                        fields=dict(e.fields), tg_id=int(ADMIN) if e.role == "admin" else 0, text=text,
                        silent=e.urgency == "silent", critical=mail_now, force_sound=e.urgency == "critical"))
    return out


def ticks(s, n: int) -> list:
    out: list = []
    for _ in range(n):
        out += tick(s)
    return out


def settle(s) -> list:
    """Три хороших подряд у всех — рубильник включён, кандидаты готовы."""
    return ticks(s, s._RT_UP_STREAK)


def own_down(s, *slots) -> None:
    for sid in slots or (1, 2):
        s.probe[sid] = "down"


def texts(notes) -> list[str]:
    return [n.text for n in notes]


def crit(notes) -> list[str]:
    return [n.text for n in notes if n.critical]
