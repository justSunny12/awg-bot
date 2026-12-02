"""_merge.py — шаги слияния восстанавливаемой копии у слотов.

Шаг фазы `first` (до шагов всех модулей): на другой линии основа — копия, и строки её слотов, которые не встают
из копии, уходят раньше записей устройств. Запись копии, которую снимает перенос устройств текущего
слота или которая не встаёт из-за адреса, уходит через `Lifecycle.device_leaving`, и под живой строкой
слота это было бы снятием слота — журнал снятых, ключи слота прочь, вызов службы хоста. Слот этот не
снимается человеком: строка копии просто заменяется живой или уходит вслед за живой базой.

Какие строки: слоты, снятые после копии (`gone`), — всегда; текущие (`live`, `added`) — когда живая
читается и их устройства переносятся (не читается — переноса нет, строки копии остаются). Без журнала
снятых и без снятия ключей слота: ключи ведёт читатель правил ядра. Устройство снятого слота остаётся
устройством своего владельца без признака шлюза (признак — и на второй записи пары). На той же линии
основа — живая, строк копии в ней нет — шага нет.

Шаг фазы `main` (после переноса записей устройств):
- другая линия, живая читается: записи копии на местах текущих слотов, которые перенос не занял, уходят
  по одной без пира (их ключи — у прежнего шлюза, такой пир только мешал бы; конфиг основного интерфейса
  строится в фазе `last` по таблице устройств, где их уже нет); строки текущих слотов —
  живые всеми колонками, устройство — номером перенесённой записи. Строка, которая не встаёт (линк,
  порт или /30 занят строкой копии), — отказ слияния, а не порча;
- копия настроек шлюза (`gwkeep_N`) — правило реестра её не выражает: текущему слоту, который был в
  копии, — значение копии с пометкой предложения (`offer`, `offer_from` — момент копии) и счётом
  расхода живой (живого ключа нет — и счёта нет); копии нет — живое. Слоту, встающему из копии, и
  любому неснятому, когда живая не читается, — значение копии с пометкой, счёт — копии;
- токены ботов шлюзов (файл секретов части агента) — на той же линии живой файл как есть; на другой —
  файл копии, у текущих слотов — живые токены, у снятых — прочь; ни один не поставлен и не снят —
  файл копии байт в байт; живой токен не по форме — отказ слияния;
- файлы линков слотов, встающих из копии, — из копии; у прочих остаются живые.
"""
from __future__ import annotations

import json
from typing import Final

from awgbot.agent.access.model import DeviceId
from awgbot.agent.kernel.merging import MergeError, Merging
from awgbot.agent.kernel.secretfile import PATH_IN_PART, EnvBytes
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import BOT_TOKENS
from awgbot.agent.slots.store import Store

MOVED = ("live", "added")                     # судьбы слотов, чьи устройства переносятся из живой
KEEP: Final = "gwkeep"


def early(ctx: Ctx, m: Merging) -> None:
    if m.same:
        return
    moved = m.other is not None
    with ctx.store.tx():
        for n, fate in sorted(m.fates.items()):
            if fate != "gone" and not (moved and fate in MOVED):
                continue
            row = ctx.store.rows.get(n)
            if row is None:
                continue
            ctx.store.rows.delete(n)
            if fate == "gone":
                ctx.devices.gateway_put(DeviceId(row.device), False)


def offer(copy_raw: str | None, live_raw: str | None, created_at: str, *, live: bool) -> str | None:
    """Копия настроек шлюза из копии с пометкой предложения; не объект — `None`. Счёт расхода (`traffic`) —
    живого ключа, если он его несёт; живой ключ без счёта или текущий слот без живого ключа — без счёта
    (расход живого шлюза — его); иначе — как в копии."""
    try:
        keep = json.loads(copy_raw) if copy_raw else None
    except ValueError:
        keep = None
    if not isinstance(keep, dict):
        return None
    keep.pop("asked", None)
    keep["offer"] = "restore"
    keep["offer_from"] = str(created_at or "")
    try:
        cur = json.loads(live_raw) if live_raw else None
    except ValueError:
        cur = None
    if isinstance(cur, dict) and "traffic" in cur:
        keep["traffic"] = cur["traffic"]
    elif cur is not None or live:
        keep.pop("traffic", None)
    return json.dumps(keep, ensure_ascii=False)


def _keep(ctx: Ctx, m: Merging, n: int, copy_raw: str | None, live_raw: str | None, *, live: bool) -> None:
    got = offer(copy_raw, live_raw, m.created_at, live=live)
    value = got if got is not None else live_raw
    ctx.store.state.put(KEEP, value or "", n)


def _keeps(ctx: Ctx, m: Merging) -> None:
    here = ctx.store.state
    for n, fate in sorted(m.fates.items()):
        if fate == "gone":
            continue
        if m.other is None:                               # живая не читается: неснятым — копии
            _keep(ctx, m, n, here.text(KEEP, n), None, live=False)
        elif fate == "live":
            copied = Store.other_text(m.copy_db, f"{KEEP}_{n}")
            _keep(ctx, m, n, copied, here.text(KEEP, n), live=True)
        elif fate == "copy" and not m.same:
            _keep(ctx, m, n, here.text(KEEP, n), None, live=False)


def _rows(ctx: Ctx, m: Merging) -> None:
    assert m.other is not None
    taken = {new for _old, new in m.ids.pairs("device", "live")}
    for device in sorted(m.replaced - taken):
        ctx.devices.forget(DeviceId(device))
    for row in Store.other_rows(m.other):
        n = int(row["id"])
        if m.fates.get(n) not in MOVED:
            continue
        moved = m.ids.get("device", "live", int(row["device_id"]))
        if moved is None:
            raise MergeError(f"слот {n}: перенесённой записи его устройства в результате нет")
        cols = {k: row[k] for k in row.keys()}
        cols["device_id"] = moved
        if cols["preferred"]:
            # живая строка — всеми колонками: её ⭐ снимает ⭐ остающейся строки копии, предпочтительный — один
            ctx.store.rows.preferred_put(None)
        if not ctx.store.rows.copy_put(cols):
            raise MergeError(f"слот {n} не встал: линк, порт или /30 занят строкой копии")


def _tokens(ctx: Ctx, m: Merging) -> None:
    if m.same:
        return
    names = [t.key for t in BOT_TOKENS]
    src = m.copy.get(PATH_IN_PART)
    env = EnvBytes(src or b"", names)
    touched = False
    for n, fate in sorted(m.fates.items()):
        if not 1 <= n <= len(names):
            continue
        name = names[n - 1]
        if fate in MOVED:
            value = ctx.secrets.get(name)
            if value:
                try:
                    env.put(name, value)
                except ValueError:
                    raise MergeError(f"токен бота шлюза слота {n} не по форме") from None
                touched = True
            else:
                touched = env.drop(name) or touched
        elif fate == "gone":
            touched = env.drop(name) or touched
    # ничего не поставлено и не снято — файл копии как есть, байт в байт: пересборка изменила бы
    # то, чего слияние не трогало
    if touched:
        m.put(PATH_IN_PART, env.data())
    elif src is not None:
        m.put(PATH_IN_PART, src)


def _links(ctx: Ctx, m: Merging) -> None:
    if m.same:
        return
    for n, fate in sorted(m.fates.items()):
        row = ctx.store.rows.get(n) if fate == "copy" else None
        if row is None:
            continue
        for name in (f"awg/{row.link_if}.conf", f"root/gw-{row.link_if}.conf"):
            if name in m.copy:
                m.put(name, m.copy[name])


def step(ctx: Ctx, m: Merging) -> None:
    with ctx.store.tx():
        if not m.same and m.other is not None:
            _rows(ctx, m)
        _keeps(ctx, m)
    _tokens(ctx, m)
    _links(ctx, m)


__all__ = ["MOVED", "early", "offer", "step"]
