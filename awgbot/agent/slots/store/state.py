"""state.py — ключи состояния модуля slots (`st_slots`): единственное место, где имя ключа — строка.

Ключ слота лежит как «<имя>_<номер слота>» (форма `…_N` реестра владения), общий — под своим именем. Имена —
закрытые перечни `SlotKey` и `CommonKey`; части модуля зовут ключ константой имени и номером слота и держат форму
своего значения сами над `text`/`obj`/`arr` (запись того же значения не пишется и не будит соседей: прежнее
правило записи слотов). Формы, которые читает основа модуля, — типами ниже: журнал снятых, «чужая линия», снимок
шлюза, голова заявки сопряжения.

Таблица «ключи слота» (`SLOT_KEYS`) — одна: снятие слота убирает все ключи слота, замена устройства в слоте —
только помеченные `DEVICE` (они описывают стоящее на шлюзе; помеченные `SLOT` — свойства места: смена ключей
линка, расхождение, бот, ручной порт, пинг, копия настроек, заявка). Без одной таблицы ключи слота чистили три
ручных перечня, и новый слот с тем же номером наследовал хвосты прежнего.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Final, Literal, Mapping, get_args

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State as Seam
from awgbot.agent.wire.gwchan import snapshot as wire_snapshot
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.snapshot import Snapshot

TABLE: Final = "st_slots"

SlotKey = Literal[
    # документ конфигурации
    "gwcfg_gen", "gwcfg_hash", "gwcfg_ack", "gwcfg_link_err", "gwcfg_uplink_err", "gwcfg_env_err",
    "gwcfg_token_failed_told",
    # канал: сессия, снимок, ответы шлюза, доставки
    "gwlink_session", "gwlink_seen", "gwlink_snap", "gwlink_snap_rev", "gwlink_snap_at", "gwlink_snap_ts",
    "gwlink_error", "gwlink_line", "gwlink_unread_told", "gwlink_silent", "gwlink_srv_ep", "gwlink_lists", "gwlink_svc",
    "gwlink_peer_svc", "gwlink_own_upto", "gwlink_own_ack", "gwlink_own_rej", "gwlink_i1",
    # смена ключей линка
    "gwlink_rekey", "gwlink_rekey_cancel",
    # место: расхождение, бот, ручной порт, пинг, копия настроек, заявка
    "gw_drift_notified", "gw_bot_me", "gw_token_push", "gw_link_port_hand", "routing_gw_ping",
    "gwkeep", "gw_join",
]
CommonKey = Literal["gw_removed", "gw_chport_cur", "gw_chport_prev", "gw_i1_none_told",
                    "gwlink_own_lists", "gwlink_lan_feeds_checked", "lanmap_text", "lanmap_error",
                    "smb_tunnel_applied"]

SLOT: Final = "slot"          # снимается только со слотом: свойство места
DEVICE: Final = "device"      # снимается и при замене устройства: описывает стоящее на шлюзе

SLOT_KEYS: Final[Mapping[SlotKey, Literal["slot", "device"]]] = {
    "gwcfg_gen": DEVICE, "gwcfg_hash": DEVICE, "gwcfg_ack": DEVICE, "gwcfg_link_err": DEVICE,
    "gwcfg_uplink_err": DEVICE, "gwcfg_env_err": DEVICE, "gwcfg_token_failed_told": DEVICE,
    "gwlink_session": DEVICE, "gwlink_seen": DEVICE, "gwlink_snap": DEVICE, "gwlink_snap_rev": DEVICE,
    "gwlink_snap_at": DEVICE, "gwlink_snap_ts": DEVICE, "gwlink_error": DEVICE, "gwlink_unread_told": DEVICE,
    # «шлюз молчит» сказано — о стоящем на шлюзе: новое устройство молчания прежнего не наследует
    "gwlink_silent": DEVICE,
    "gwlink_srv_ep": DEVICE, "gwlink_lists": DEVICE, "gwlink_svc": DEVICE, "gwlink_peer_svc": DEVICE,
    "gwlink_own_upto": DEVICE, "gwlink_own_ack": DEVICE, "gwlink_own_rej": DEVICE,
    # план довоза I1 — с устройством: новое устройство неудач прежнего не наследует
    "gwlink_i1": DEVICE,
    # «чужая линия» — о стоящем на шлюзе: новое устройство приходит сопряжением, а оно уже назвало линию сервера
    "gwlink_line": DEVICE,
    # замена устройства снимает смену ключей своим путём; со слотом — ключи
    "gwlink_rekey": SLOT, "gwlink_rekey_cancel": SLOT,
    "gw_drift_notified": SLOT, "gw_bot_me": SLOT, "gw_token_push": SLOT,
    "gw_link_port_hand": SLOT, "routing_gw_ping": SLOT,
    # копия настроек нужна новому устройству слота — переживает замену; выбор «не переносить» снимает из неё
    # настройки верным кодом (`snapshot/keep.drop_settings`), счёт месяца остаётся
    "gwkeep": SLOT,
    "gw_join": SLOT,
}

REMOVED_KEEP_DAYS: Final = 183          # журнал снятых: полгода …
REMOVED_MAX: Final = 32                 # … и не больше стольких записей


def key(name: SlotKey, slot: int) -> str:
    return f"{name}_{int(slot)}"


@dataclass(frozen=True)
class Line:
    """Слот чужой линии (`gwlink_line_N`): выпуск и линия шлюза (`None` — не известен: положено переносом), нужный
    выпуск, обновляться ли шлюзу, с какого момента, давал ли вход событие."""
    version: str | None
    line: str | None
    need: str
    gateway: bool
    since: str
    told: bool


@dataclass(frozen=True)
class JoinHead:
    """Голова записи сопряжения `gw_join_N` — то, что видит основа: заявка, её вид и стадия, линк заявки.
    Запись целиком (форма — части сопряжения) — `obj("gw_join", slot)`."""
    id: str
    kind: str
    state: str
    link_if: str
    port: int
    cidr: str


def _loads(raw: str | None) -> Json:
    if not raw:
        return None
    try:
        out: Json = json.loads(raw)
    except ValueError:
        return None
    return out


def _dumps(value: Json) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


class State:
    def __init__(self, kernel: Kernel, *, owner: str, strict: bool = False, clock: Clock | None = None) -> None:
        self._seam: Final = Seam(kernel, TABLE, owner=owner, strict=strict, clock=clock)

    @staticmethod
    def _key(name: SlotKey | CommonKey, slot: int | None) -> str:
        if name in get_args(SlotKey):
            if slot is None:
                raise ValueError(f"ключ {name} — ключ слота: нужен номер")
            return f"{name}_{int(slot)}"
        if slot is not None:
            raise ValueError(f"ключ {name} — общий: номер не нужен")
        return name

    # ── строкой и JSON ───────────────────────────────────────────────────────
    def text(self, name: SlotKey | CommonKey, slot: int | None = None) -> str | None:
        """Значение строкой; ключа нет или пусто — `None`."""
        return self._seam.get(self._key(name, slot)) or None

    def put(self, name: SlotKey | CommonKey, value: str, slot: int | None = None) -> bool:
        """Записать; то же значение не пишется. Ответ — была ли запись. Пусто — ключ снимается."""
        k = self._key(name, slot)
        if not value:
            if not self._seam.has(k):
                return False
            self._seam.delete(k)
            return True
        return self._seam.put(k, value, skip_same=True)

    def obj(self, name: SlotKey | CommonKey, slot: int | None = None) -> dict[str, Json]:
        """Объект JSON; нет, мусор или не объект — пустой (новой копией на каждый вызов)."""
        got = _loads(self.text(name, slot))
        return got if isinstance(got, dict) else {}

    def arr(self, name: SlotKey | CommonKey, slot: int | None = None) -> list[Json]:
        """Список JSON; нет, мусор или не список — пустой."""
        got = _loads(self.text(name, slot))
        return got if isinstance(got, list) else []

    def put_json(self, name: SlotKey | CommonKey, value: Json, slot: int | None = None) -> bool:
        """Записать значение JSON (ключи по порядку — то же значение не пишется); `None`, `{}`, `[]` — снять."""
        return self.put(name, "" if value in (None, {}, []) else _dumps(value), slot)

    def drop(self, name: SlotKey | CommonKey, slot: int | None = None) -> None:
        self.put(name, "", slot)

    # ── ключи слота целиком ──────────────────────────────────────────────────
    def forget_slot(self, slot: int) -> None:
        """Слот снят: все ключи слота."""
        for name in SLOT_KEYS:
            self.drop(name, slot)

    def forget_device(self, slot: int) -> None:
        """Устройство в слоте сменилось: ключи о стоящем на шлюзе."""
        for name, when in SLOT_KEYS.items():
            if when == DEVICE:
                self.drop(name, slot)

    # ── журнал снятых слотов ─────────────────────────────────────────────────
    def removed(self) -> list[dict[str, Json]]:
        """Записи журнала снятых `{slot, link_gw_pub, device_pub, at[, tail]}` по порядку; не объект — мимо."""
        return [r for r in self.arr("gw_removed") if isinstance(r, dict)]

    def removed_put(self, items: list[dict[str, Json]]) -> None:
        self.put_json("gw_removed", list(items[-REMOVED_MAX:]))

    # ── «чужая линия» ────────────────────────────────────────────────────────
    def line(self, slot: int) -> Line | None:
        got = self.obj("gwlink_line", slot)
        if not got:
            return None
        def opt(v: Json) -> str | None:
            return str(v) if isinstance(v, str) and v else None
        return Line(version=opt(got.get("version")), line=opt(got.get("line")), need=str(got.get("need") or ""),
                    gateway=got.get("gateway") is not False, since=str(got.get("since") or ""),
                    told=got.get("told") is True)

    def line_put(self, slot: int, rec: Line | None) -> bool:
        """Записать состояние (`None` — снять); ответ — была ли запись."""
        if rec is None:
            return self.put("gwlink_line", "", slot)
        return self.put_json("gwlink_line", {"version": rec.version, "line": rec.line, "need": rec.need,
                                             "gateway": rec.gateway, "since": rec.since, "told": rec.told}, slot)

    # ── снимок шлюза ─────────────────────────────────────────────────────────
    def snap_stored(self, slot: int) -> dict[str, Json]:
        """Принятый снимок в хранимой форме (`wire.gwchan.snapshot.sanitize`); не было — пусто."""
        return self.obj("gwlink_snap", slot)

    def snap(self, slot: int) -> Snapshot | None:
        stored = self.snap_stored(slot)
        return wire_snapshot.of(stored) if stored else None

    def snap_put(self, slot: int, stored: Mapping[str, Json]) -> bool:
        return self.put_json("gwlink_snap", dict(stored), slot)

    # ── заявка сопряжения ────────────────────────────────────────────────────
    def join_head(self, slot: int) -> JoinHead | None:
        """Открытая заявка слота (`id` назван); нет — `None`."""
        got = self.obj("gw_join", slot)
        if not got.get("id"):
            return None
        port = got.get("port")
        return JoinHead(id=str(got["id"]), kind=str(got.get("kind") or ""), state=str(got.get("state") or ""),
                        link_if=str(got.get("link_if") or ""),
                        port=port if isinstance(port, int) and not isinstance(port, bool) else 0,
                        cidr=str(got.get("cidr") or ""))


__all__ = ["CommonKey", "DEVICE", "JoinHead", "Line", "REMOVED_KEEP_DAYS", "REMOVED_MAX", "SLOT", "SLOT_KEYS",
           "SlotKey", "State", "TABLE", "key"]
