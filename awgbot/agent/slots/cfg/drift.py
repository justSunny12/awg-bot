"""drift.py — расхождение настроек обвязки шлюза по его снимку: чтение элементами и событие один раз на набор.

Сверяется то, что реально стоит на шлюзе (блок `bundle` снимка), с тем, что сервер выдал бы сейчас (ключи обвязки
раздела `env`). Снимка нет — расхождений не выдумываем. Элементы: `env` — ключ обвязки (что у сервера, что на
шлюзе); устройства администратора, если разошлись их адреса, — каждое отдельно: у сервера, но не на шлюзе
(`admin_missing`), на шлюзе — адрес живого устройства другого профиля (`admin_alien`) или удалённого устройства
(`admin_gone`); `contract` — шлюз отверг конфиг линка текущего документа (`link_unreverted` — и не вернул прежний);
`env_unreverted` — шлюз не применил настройки обвязки и не вернул прежние: стоящее тогда может совпасть с выданным,
и элементов `env` нет, а на шлюзе всё равно не то, что было, — элемент идёт сам по себе, и отбоя, пока признак стоит,
нет. Элемент об устройстве несёт и его имя (у удалённого — последнее, из истории); в подпись набора имя не входит:
переименование — не новое расхождение.

Событие — только о том, что канал сам не закроет: документ уходит шлюзу при каждом подключении, поэтому пока
шлюз не на связи — молчим (расхождение скажем, когда вернётся), а на связи ждём итога доставки; остаётся то, что шлюз
отверг в ответе на текущий документ. Одно событие на набор (подпись набора — отметка `gw_drift_notified_N`
одной записью с событием), сошлось после него — один отбой. Событие несёт и причину отказа — одну: отказ
транзакции env + link один на оба раздела, документ, отвергнутый целиком, — свой; причины аплинка
сюда не идут (у аплинка своё событие и карточка слота). На подпись набора причина не влияет.
"""
from __future__ import annotations

import hashlib
import ipaddress
import logging
from typing import Collection, Final, Mapping

from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.cfg import desired
from awgbot.agent.slots.cfg import doc as cfg_doc
from awgbot.agent.slots.model import Drift, DriftItem, DriftKey, DriftKind, SlotId, Value
from awgbot.agent.slots.store import SlotRow
from awgbot.agent.wire.gwchan import link as wlink
from awgbot.agent.wire.gwchan.doc import EnvKey
from awgbot.agent.wire.gwchan.snapshot import Snapshot
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, OS_TEXT_MAX, sys_text

log = logging.getLogger("awgbot.agent.slots")

KEYS: Final[tuple[tuple[EnvKey, DriftKey], ...]] = (
    ("ADMIN_IPS", "admin_ips"), ("LAN_SUBNETS", "lan_subnets"), ("LAN_MODE", "lan_mode"), ("RESOLVER", "resolver"),
    ("PEER_LAN_NETS", "peer_lan_nets"))
VALUE_MAX: Final = 512                   # значение элемента в чтении (`model.Value`)
EVENT_CUT: Final = 160                   # значение в событии: длиннее — обрезается, целиком — на экране
ADMIN_MAX: Final = 64                    # адресов устройств администратора из снимка — не больше


def _cut(v: str, limit: int) -> str:
    return v if len(v) <= limit else v[:limit - 1] + "…"


def _norm(v: object) -> str:
    return " ".join(str(v if v is not None else "").split())


def _ip_key(a: str) -> tuple[int, int]:
    try:
        return 0, int(ipaddress.IPv4Address(a.split("/")[0]))
    except ValueError:
        return 1, 0


def _pairs(ctx: Ctx, row: SlotRow, snap: Snapshot | None) -> list[tuple[EnvKey, DriftKey, str, str]] | None:
    """Разошедшиеся ключи обвязки целиком: (ключ, ключ элемента, у сервера, на шлюзе); снимка с обвязкой нет или
    выданное не собрать — `None`."""
    if snap is None or snap.bundle is None:
        return None
    try:
        env = desired.issued(ctx, row)
    except Exception as e:                                # noqa: BLE001 — выданное не собрать: судить не по чему
        if ctx.live.tell_once(f"{row.id}:drift_env:{e}"):
            log.warning("slots: расхождение слота %s не сверено: %s", row.id, e)
        return None
    out = []
    for key, dk in KEYS:
        mine, theirs = _norm(env.get(key, "")), _norm(snap.bundle.get(wlink.snap_field(key), ""))
        if mine != theirs:
            out.append((key, dk, mine, theirs))
    return out


def _admin(ctx: Ctx, mine: str, theirs: str) -> list[DriftItem]:
    want = set(mine.split())
    have = {t for t in theirs.split()[:ADMIN_MAX] if _ip_key(t)[0] == 0}
    missing, extra = sorted(want - have, key=_ip_key), sorted(have - want, key=_ip_key)
    if not missing and not extra:
        return []
    try:
        known = {str(n.address): n for n in ctx.devices.names([Addr4(a.split("/")[0]) for a in missing + extra])}
    except Exception:                                     # noqa: BLE001 — имён не узнать: адреса лишних — удалёнными
        known = {}
    out = []
    for a in missing + extra:
        of = known.get(a.split("/")[0])
        name = "" if of is None else of.name
        if a in want:
            out.append(DriftItem(kind="admin_missing", key="", mine=Value(a), theirs="", name=name))
            continue
        kind: DriftKind = "admin_gone" if of is None or of.archived else "admin_alien"
        out.append(DriftItem(kind=kind, key="", mine="", theirs=Value(a), name=name))
    return out


def _failed(ctx: Ctx, slot: int) -> tuple[Mapping[str, object], Collection[str], bool]:
    """Разделы, которые шлюз отверг в ответе на текущий документ (не временный отказ), с причинами, те из них
    (`env`, `link`), чьё прежнее значение он не вернул, и окончательный ли это ответ на текущий документ; иначе пусто
    и `False`. Невернувшийся аплинк сюда не идёт: о нём своё событие (`ack.py`), а здесь он держал бы отбой
    расхождения обвязки."""
    was = cfg_doc.ack(ctx, slot)
    _gen, digest = cfg_doc.gen(ctx, slot)
    failed, back = was.get("failed"), was.get("unreverted")
    if not was or was.get("retry") or was.get("hash") != digest or not isinstance(failed, dict):
        return {}, (), False
    return dict(failed), {str(s) for s in back if s in failed and s in _BACK} if isinstance(back, list) else set(), True


_BACK: Final = ("env", "link")                           # чьё невернувшееся — дело расхождения


# чья причина называется: документ отвергнут целиком, иначе отказ транзакции env + link (он один на оба раздела)
WHY_FROM: Final = ("*", "env", "link")


def _why(failed: Mapping[str, object]) -> dict[str, object]:
    """Поля причины события (`reason`, `key`, `n`, `os`) из причины первого по `WHY_FROM` отвергнутого раздела;
    пустые части не называются."""
    got = next((failed[s] for s in WHY_FROM if s in failed), None)
    if not isinstance(got, dict) or not isinstance(got.get("c"), str) or not got["c"]:
        return {}
    out: dict[str, object] = {"reason": got["c"]}
    k, n, d = got.get("k"), got.get("n"), sys_text(str(got.get("d") or ""), OS_TEXT_MAX)
    if isinstance(k, str) and k:
        out["key"] = k
    if isinstance(n, int) and not isinstance(n, bool) and n > 0:
        out["n"] = n
    if d:
        out["os"] = d
    return out


def _link(back: Collection[str]) -> DriftItem:
    return DriftItem(kind="link_unreverted" if "link" in back else "contract", key="", mine="", theirs="", name="")


_ENV_BACK: Final = DriftItem(kind="env_unreverted", key="", mine="", theirs="", name="")


def items(ctx: Ctx, row: SlotRow, snap: Snapshot | None,
          limit: int) -> tuple[list[DriftItem], bool, list[tuple[str, str, str]]]:
    """(элементы, обрезаны ли значения, ключи обвязки целиком для подписи); снимка нет — пусто."""
    pairs = _pairs(ctx, row, snap)
    if not pairs:
        return [], False, []
    out: list[DriftItem] = []
    cut = False
    for key, dk, mine, theirs in pairs:
        cut = cut or (key != "ADMIN_IPS" and max(len(mine), len(theirs)) > limit)
        out.append(DriftItem(kind="env", key=dk, mine=Value(_cut(mine, limit)), theirs=Value(_cut(theirs, limit)),
                             name=""))
        if key == "ADMIN_IPS":
            out += _admin(ctx, mine, theirs)
    return out, cut, [(k, m, t) for k, _dk, m, t in pairs]


def read(ctx: Ctx, row: SlotRow) -> Drift:
    got, cut, _full = items(ctx, row, ctx.store.state.snap(row.id), VALUE_MAX)
    failed, back, _final = _failed(ctx, row.id)
    if "env" in back:
        got.insert(0, _ENV_BACK)
    if "link" in failed:
        got.append(_link(back))
    return Drift(slot=SlotId(row.id), items=got, cut=cut, told=bool(ctx.store.state.text("gw_drift_notified", row.id)))


def _wire(item: DriftItem) -> dict[str, object]:
    out: dict[str, object] = {"kind": item.kind, "mine": item.mine, "theirs": item.theirs}
    if item.key:
        out["key"] = item.key                             # элемент без ключа — поле не называется
    if item.name:
        out["name"] = item.name                           # имени нет или не узнать — тоже
    return out


def note(ctx: Ctx, row: SlotRow, live: bool) -> None:
    """Событие о расхождении, которое канал сам не закроет, — один раз на набор; сошлось после него — отбой. Отбой —
    только о шлюзе на связи с окончательным ответом на текущий документ без невернувшегося: ушёл со связи (в том
    числе из-за невернувшегося конфига линка) или ответил временным отказом — о том, что сошлось, ещё не знаем."""
    slot = row.id
    snap = ctx.store.state.snap(slot)
    if snap is None or snap.bundle is None:
        return                                            # снимка нет — судить не по чему
    got, cut, full = items(ctx, row, snap, EVENT_CUT)
    failed, back, final = _failed(ctx, slot) if live else ({}, (), False)
    left = list(got) if "env" in failed or "*" in failed else []
    sig_src = [f"{k}={m}|{t}" for k, m, t in full] if left else []
    if "env" in back:
        left.insert(0, _ENV_BACK)
        sig_src.append("env=unreverted")
    if "link" in failed:
        left.append(_link(back))
        sig_src.append("link=|unreverted" if "link" in back else "link=|")
    told = ctx.store.state.text("gw_drift_notified", slot) or ""
    ref = _slot.ref(slot, _slot.device_name(ctx, row.device))
    if not left:
        # документ, отвергнутый целиком, не принят — «актуализирована» было бы неправдой
        if not got and told and final and not back and "*" not in failed:
            with ctx.store.tx(immediate=True):
                if ctx.store.rows.get(slot) is not None:
                    ctx.store.state.drop("gw_drift_notified", slot)
                    ctx.events.emit(ev.evt_gateway_config_drift_cleared, "", {"slot": dict(ref)})
        return
    sig_src.append(str(cfg_doc.ack(ctx, slot).get("hash") or ""))
    sig = hashlib.sha256("\n".join(sig_src).encode()).hexdigest()
    if told == sig:
        return
    fields: dict[str, object] = {"slot": dict(ref), "items": [_wire(i) for i in left]}
    if cut:
        fields["cut"] = True
    fields.update(_why(failed))
    with ctx.store.tx(immediate=True):
        if ctx.store.rows.get(slot) is None:
            return
        ctx.store.state.put("gw_drift_notified", sig, slot)
        ctx.events.emit(ev.evt_gateway_config_drift, "", fields)


def tick(ctx: Ctx, live: Collection[int]) -> None:
    """Ход такта `slots.drift`: пригодные слоты (слоту чужой линии сверка не идёт — сессии у него нет). Пока
    условная маршрутизация не развёрнута или выключена администратором — молчит и о расхождении, и об отбое."""
    if _slot.base_link(ctx) is None:
        return
    try:
        if not ctx.traffic.get().on():
            return
    except ApiError as e:
        log.info("slots: расхождение — маршрутизация не ответила, такт пропущен: %s", e)
        return
    for row in ctx.store.rows.all():
        if not _slot.usable(ctx, row.id):
            continue
        try:
            note(ctx, row, row.id in live)
        except Exception as e:                            # noqa: BLE001 — один слот не роняет сверку прочих
            log.warning("slots: расхождение слота %s: %s", row.id, e)


__all__ = ["ADMIN_MAX", "EVENT_CUT", "KEYS", "VALUE_MAX", "items", "note", "read", "tick"]
