"""doc.py — состояние документа слота: поколение и отпечаток, ответ шлюза, что расходится и уедет, чтение `Cfg`.

Поколение растёт только при смене отпечатка документа: его пересчитывают действия, сменившие вход документа, и
такт (`settle`); само по себе оно ничего не решает — шлюз применяет по отпечаткам. Что уедет, решает расхождение
отпечатков снимка с желаемым, а не событие на сервере: раздел, который шлюз в последнем ответе держит ждущим
человека или отклонённым с тем же отпечатком, повторно не шлётся (у почты и аккаунтов это и есть «оставить своё»);
не временный отказ на тот же документ держится до смены отпечатка — повтор дал бы тот же отказ. Снимка с
отпечатками нет — документ не уходит: сверять не с чем.

Ключи слота: `gwcfg_gen_N`, `gwcfg_hash_N` — поколение и отпечаток; `gwcfg_ack_N` — ответ шлюза `{gen, hash,
applied, wait, declined, failed, retry, unreverted, at}` (`failed` — раздел → причина провода `{c, k, n, d}`;
`unreverted` — разделы из `failed`, чьё прежнее значение шлюз не вернул);
`gwcfg_{env,link,uplink}_err_N` — код `Unbuilt`. Чтение ничего не пишет.
"""
from __future__ import annotations

import logging
from typing import Final, Mapping, cast

from awgbot.agent.access.model import DeviceId
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots import _awaited as awaited
from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.cfg import desired
from awgbot.agent.slots.model import Cfg, CfgFailed, GwReason, OldUplink, SlotId, Unbuilt
from awgbot.agent.slots.store import SlotRow
from awgbot.agent.slots.store.state import SlotKey
from awgbot.agent.wire.gwchan import doc
from awgbot.agent.wire.gwchan.doc import SectionName, UplinkConf
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.snapshot import CfgPrints
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName, Moment, sys_text

log = logging.getLogger("awgbot.agent.slots")

_ERR_KEYS: Final[Mapping[str, SlotKey]] = {"env": "gwcfg_env_err", "link": "gwcfg_link_err",
                                           "uplink": "gwcfg_uplink_err"}
_UNBUILT: Final = frozenset({"no_device", "conf", "wide_net", "admin", "host"})


# ── хранимое ─────────────────────────────────────────────────────────────────
def ack(ctx: Ctx, slot: int) -> dict[str, Json]:
    return ctx.store.state.obj("gwcfg_ack", int(slot))


def gen(ctx: Ctx, slot: int) -> tuple[int, str]:
    raw = ctx.store.state.text("gwcfg_gen", int(slot)) or ""
    return (int(raw) if raw.isdigit() else 0), ctx.store.state.text("gwcfg_hash", int(slot)) or ""


def err(ctx: Ctx, slot: int, name: str) -> Unbuilt | None:
    got = ctx.store.state.text(_ERR_KEYS[name], int(slot))
    return cast(Unbuilt, got) if got in _UNBUILT else None


def _prints_of(raw: Json) -> dict[str, str]:
    return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}


# ── пересчёт ─────────────────────────────────────────────────────────────────
def settle(ctx: Ctx, row: SlotRow) -> tuple[desired.Want, int]:
    """Пересчитать желаемое слота и записать поколение, отпечаток и причины «не собрано». Ответ — желаемое и
    поколение."""
    want = desired.want(ctx, row)
    with ctx.store.tx(immediate=True):
        if ctx.store.rows.get(row.id) is None:
            return want, 0
        n, digest = gen(ctx, row.id)
        if digest != want.digest or not n:
            n += 1
            ctx.store.state.put("gwcfg_gen", str(n), row.id)
            ctx.store.state.put("gwcfg_hash", want.digest, row.id)
            log.info("slots: документ слота %s — поколение %s", row.id, n)
        for name, code in want.errs.items():
            ctx.store.state.put(_ERR_KEYS[name], code or "", row.id)
    return want, n


def diff(was: Mapping[str, Json], prints: Mapping[SectionName, str], digest: str,
         have: Mapping[str, str]) -> list[SectionName]:
    """Разделы, в которых желаемое расходится с отпечатками снимка и которые шлюз не держит ждущими, отклонёнными
    или отвергнутыми на тот же документ. Раздела у сервера нет — своё на шлюзе не трогается."""
    held = {**_prints_of(was.get("wait")), **_prints_of(was.get("declined"))}
    failed_raw = was.get("failed")
    failed = set(failed_raw) if isinstance(failed_raw, dict) and was.get("hash") == digest \
        and not was.get("retry") else set()
    if "*" in failed:
        return []
    out: list[SectionName] = []
    for name in doc.SECTIONS:
        mine, theirs = prints.get(name, ""), str(have.get(name) or "")
        if not mine:
            continue
        if mine == theirs or held.get(name) == mine or name in failed:
            continue
        out.append(name)
    return out


def followed(was: dict[str, Json], digest: str, gen_now: int) -> dict[str, Json] | None:
    """Документ сменился без расхождения со стоящим (раздел ушёл из документа на сервере): новый отпечаток шлюзу не
    уходит, и ответ остался бы «на другой документ» — пропала бы дата применения. Такой ответ переписывается на
    новый отпечаток; отказы прежнего документа ни о чём уже не говорят. `None` — переписывать нечего."""
    if not was or was.get("hash") == digest or was.get("retry"):
        return None
    out = dict(was)
    old_gen = out.get("gen")
    out["hash"] = digest
    out["gen"] = max(old_gen if isinstance(old_gen, int) else 0, int(gen_now))
    out["failed"] = {}
    out["unreverted"] = []
    return out


def due(ctx: Ctx, row: SlotRow, settled: tuple[desired.Want, int] | None = None) -> dict[str, Json] | None:
    """Что отправить слоту сейчас (тело слова `cfg`), или `None`. `settled` — желаемое и поколение, уже
    пересчитанные в этом ходе (`settle`): второй раз шлюзовая сторона линка не читается."""
    snap = ctx.store.state.snap(row.id)
    if snap is None or snap.cfg is None:
        return None
    want, n = settled if settled is not None else settle(ctx, row)
    have = dict(snap.cfg.prints)
    was = ack(ctx, row.id)
    if not diff(was, want.prints, want.digest, have):
        moved = followed(was, want.digest, n)
        if moved is not None and have:
            with ctx.store.tx(immediate=True):
                if ctx.store.rows.get(row.id) is not None:
                    ctx.store.state.put_json("gwcfg_ack", moved, row.id)
        return None
    return desired.body(n, want.digest, want.sections)


# ── чтение ───────────────────────────────────────────────────────────────────
def reason(raw: Json) -> GwReason:
    src = raw if isinstance(raw, dict) else {}
    c, k, n, d = src.get("c"), src.get("k"), src.get("n"), src.get("d")
    return GwReason(family="cfg", code=str(c or "unknown")[:24], key=str(k or "")[:64],
                    n=n if isinstance(n, int) and not isinstance(n, bool) else 0, detail=sys_text(str(d or "")))


def _moment(raw: Json) -> Moment | None:
    return Moment(raw) if isinstance(raw, str) and raw else None


def _sections(names: object) -> list[SectionName]:
    got = set(names) if isinstance(names, (list, dict)) else set()
    return [s for s in doc.SECTIONS if s in got]


def read(ctx: Ctx, row: SlotRow) -> Cfg:
    """`Cfg` слота. Слот пригоден и снимок с отпечатками есть — по свежему желаемому (только чтения); иначе — по
    записанному (слоту чужой линии документ не собирается)."""
    slot = row.id
    n, stored = gen(ctx, slot)
    snap = ctx.store.state.snap(slot)
    have: CfgPrints | None = snap.cfg if snap is not None else None
    was = ack(ctx, slot)
    errs: dict[str, Unbuilt | None] = {name: err(ctx, slot, name) for name in _ERR_KEYS}
    prints: Mapping[SectionName, str] | None = None
    digest, due_now = stored, list[SectionName]()
    up: UplinkConf | None = None
    if have is not None and _slot.usable(ctx, slot):
        want = desired.want(ctx, row)
        prints, digest = want.prints, want.digest
        errs.update(want.errs)
        due_now = diff(was, want.prints, want.digest, dict(have.prints))
        if not due_now:
            was = followed(was, digest, n) or was
        got = want.sections.get("uplink")
        up = got if isinstance(got, UplinkConf) else None
    current = bool(was) and was.get("hash") == digest and not was.get("retry")
    failed_raw = was.get("failed") if current else None
    back_raw = was.get("unreverted")
    back = {str(x) for x in back_raw} if isinstance(back_raw, list) else set()
    failed = [CfgFailed(section=cast(SectionName, s), why=reason(r), unreverted=s in back)
              for s, r in (failed_raw.items() if isinstance(failed_raw, dict) else ())
              if s in doc.SECTIONS or s == "*"]
    wait_raw, declined_raw = _prints_of(was.get("wait")), _prints_of(was.get("declined"))

    def same(name: str, p: str) -> bool:
        return prints is None or p == prints.get(cast(SectionName, name), "")
    wait = _sections([s for s, p in wait_raw.items() if same(s, p)]) if current else []
    declined = _sections([s for s, p in declined_raw.items() if same(s, p)])
    gw_gen = have.gen if have is not None else None
    return Cfg(slot=SlotId(slot), gen=n, gen_gateway=gw_gen, due=due_now, failed=failed, wait=wait,
               declined=declined, applied_at=_moment(was.get("at")) if current and not failed else None,
               retry=bool(was.get("retry")) and was.get("hash") == digest, env_err=errs.get("env"),
               link_err=None if errs.get("env") else errs.get("link"), uplink_err=errs.get("uplink"),
               uplink_print=desired.uplink_fp(up) if "uplink" in wait or "uplink" in declined else "")


def old_uplink(ctx: Ctx) -> list[OldUplink]:
    """Слоты, чей шлюз ещё не поднимал аплинк двойника окна переезда (новый конфиг ждёт применения на шлюзе): после
    финала прежний пир снимется. Рукопожатие двойника не узнать — слот не называется (не узнать ≠ не поднимал)."""
    pubs = {int(w.device): (str(w.public_key), str(w.iface)) for w in ctx.devices.wire()}
    out: list[OldUplink] = []
    for row in ctx.store.rows.all():
        twin = next((d for d in ctx.devices.pair(DeviceId(row.device))
                     if d.twin_of is not None and int(d.twin_of) == row.device), None)
        if twin is None or int(twin.id) not in pubs:
            continue
        pub, iface = pubs[int(twin.id)]
        try:
            live = ctx.peers.show(IfName(iface))
        except (HostRefused, ApiError):
            continue
        if any(str(p.pub) == pub and p.handshake for p in live):
            continue
        out.append(OldUplink(slot=SlotId(row.id), no_bot=awaited.no_bot(ctx.store.state.snap(row.id))))
    return out


__all__ = ["ack", "diff", "due", "err", "followed", "gen", "old_uplink", "read", "reason", "settle"]
