"""_merge.py — шаги слияния восстанавливаемой копии у слотов.

Шаг фазы `first` (до шагов всех модулей): на другой линии основа — копия, и строки её слотов, которые не встают
из копии, уходят раньше записей устройств. Запись копии, которую снимает перенос устройств текущего
слота или которая не встаёт из-за адреса, уходит через `Lifecycle.device_leaving`, и под живой строкой
слота это было бы снятием слота — журнал снятых, ключи слота прочь, вызов службы хоста. Слот этот не
снимается человеком: строка копии просто заменяется живой или уходит вслед за живой базой.

Какие строки: слоты, снятые после копии (`gone`), — всегда; текущие (`live`) — когда живая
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
- копия настроек шлюза (`gwkeep_N`): источник правды о своих настройках — сам шлюз, восстановление сервера
  его не спрашивает «вернуть ли из копии». Текущему слоту — живое значение (его ставит правило реестра).
  Слоту, встающему из копии, и любому неснятому, когда живая не читается, — значение копии со счётом копии,
  без отметки заданного тогда вопроса (`asked`: о вопросе, ответа на который никто больше не ждёт); на
  приветствие шлюз получит `keep_ok` с её отпечатком и, раз его настройки другие, пришлёт свои;
- токены ботов шлюзов (файл секретов части агента) — на той же линии живой файл как есть; на другой —
  файл копии, у текущих слотов — живые токены, у снятых — прочь; токены, введённые к заявкам сопряжения, —
  живые у всех номеров, как и записи заявок `gw_join_N` (живой файл не читается — прочь: токен заявки из копии
  к живой заявке не относится); ни один не поставлен и не снят — файл копии байт в байт; живой токен не по
  форме — отказ слияния;
- файлы линков слотов, встающих из копии, — из копии; у прочих остаются живые.
"""
from __future__ import annotations

import json
from typing import Final

from awgbot.agent.access.model import DeviceId
from awgbot.agent.kernel.merging import MergeError, Merging
from awgbot.agent.kernel.secretfile import PATH_IN_PART, EnvBytes
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import BOT_TOKENS, JOIN_BOT_TOKENS
from awgbot.agent.slots.store import Store
from awgbot.agent.wire.gwchan import keep as wkeep

KEEP: Final = "gwkeep"


def early(ctx: Ctx, m: Merging) -> None:
    if m.same:
        return
    moved = m.other is not None
    with ctx.store.tx():
        for n, fate in sorted(m.fates.items()):
            if fate != "gone" and not (moved and fate == "live"):
                continue
            row = ctx.store.rows.get(n)
            if row is None:
                continue
            ctx.store.rows.delete(n)
            if fate == "gone":
                ctx.devices.gateway_put(DeviceId(row.device), False)


def copied(raw: str | None) -> str:
    """Копия настроек шлюза из копии сервера: как есть, но без отметки заданного тогда вопроса — сервер его этому
    шлюзу больше не задавал; блок прежней формы (настройки и ящик с паролем рядом с SSH-доступом) — только SSH-доступ
    с отпечатком по нему: пароль ящика шлюза в базе и следующих копиях сервера не лежит; не объект — пусто (ключа
    нет)."""
    try:
        keep = json.loads(raw) if raw else None
    except ValueError:
        keep = None
    if not isinstance(keep, dict):
        return ""
    items = keep.get("items")
    old_form = isinstance(items, dict) and bool(set(items) - {"fw"})
    if "asked" not in keep and not old_form:
        return raw or ""
    keep.pop("asked", None)
    if old_form:
        clean = wkeep.clean(items)
        keep["items"], keep["hash"] = {"fw": dict(clean.fw)}, wkeep.print_(clean)
    return json.dumps(keep, ensure_ascii=False)


def _keeps(ctx: Ctx, m: Merging) -> None:
    here = ctx.store.state
    for n, fate in sorted(m.fates.items()):
        if fate == "gone":
            continue
        # текущий слот на читаемой живой — его значение уже стоит (правило реестра): шлюз остаётся на своём
        if m.other is None or fate == "copy":
            here.put(KEEP, copied(here.text(KEEP, n)), n)


def _rows(ctx: Ctx, m: Merging) -> None:
    assert m.other is not None
    taken = {new for _old, new in m.ids.pairs("device", "live")}
    for device in sorted(m.replaced - taken):
        ctx.devices.forget(DeviceId(device))
    for row in Store.other_rows(m.other):
        n = int(row["id"])
        if m.fates.get(n) != "live":
            continue
        moved = m.ids.get("device", "live", int(row["device_id"]))
        if moved is None:
            raise MergeError(f"слот {n}: перенесённой записи его устройства в результате нет")
        cols = {k: row[k] for k in row.keys()}
        cols["device_id"] = moved
        if not ctx.store.rows.copy_put(cols):
            raise MergeError(f"слот {n} не встал: линк, порт или /30 занят строкой копии")


def _live(env: EnvBytes, name: str, value: str | None, n: int) -> bool:
    """Значение живого файла — в результат (нет — прочь); ответ — результат изменился."""
    if not value:
        return env.drop(name)
    try:
        env.put(name, value)
    except ValueError:
        raise MergeError(f"токен бота шлюза слота {n} не по форме") from None
    return True


def _tokens(ctx: Ctx, m: Merging) -> None:
    if m.same:
        return
    names = [t.key for t in BOT_TOKENS]
    joins = [t.key for t in JOIN_BOT_TOKENS]
    src = m.copy.get(PATH_IN_PART)
    env = EnvBytes(src or b"", [*names, *joins])
    try:
        live: dict[str, str] | None = dict(ctx.secrets.items())     # одно чтение живого файла на шаг
    except OSError:
        if "live" in m.fates.values():
            raise
        live = None
    touched = False
    for n, fate in sorted(m.fates.items()):
        if not 1 <= n <= len(names):
            continue
        name = names[n - 1]
        if fate == "live":
            assert live is not None
            touched = _live(env, name, live.get(name), n) or touched
        elif fate == "gone":
            touched = env.drop(name) or touched
    for n, name in enumerate(joins, start=1):
        touched = _live(env, name, live.get(name) if live is not None else None, n) or touched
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


__all__ = ["copied", "early", "step"]
