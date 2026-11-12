"""_plan.py — выпуск набора, версии ролей в выпуске, цель кнопки, участники и
план для экрана и диалога.

Выпуск набора — версия сервера AWG: шлюзы следуют за ней вверх и вниз
в линии совместимости. Одно уточнение: выпуск только для шлюзов не двигает
версию сервера, и после зафиксированного хода к нему выпуском набора
остаётся его тег — пока версия сервера в нём та же, что стоит.

Версия роли в выпуске T — новейший выпуск ≤ T, адресованный роли
(`applies_to`); выпуск только для сервера шлюзы не трогает и наоборот. Цель
кнопки — новейший рассматриваемый выпуск для любой роли выше выпуска набора
(барьер пропущенных и потолок поколения — как у выбора цели роли).

Доступный шлюз — с живой сессией канала сейчас. Участник хода —
доступный, с устройством, умеющий команду (`upd1`) и на сборке из выпуска;
прочие (агент 3.3.x, своя сборка) никого не держат, их строки — в плане.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from awgbot.agent.updates.fleet._common import ACTIVE_RUN, RELEASE_KEY, Rec
from awgbot.agent.updates.github.pick import _is_release_build, pick_target
from awgbot.agent.updates.github.release import parse_version

if TYPE_CHECKING:
    from awgbot.agent.updates.fleet.ops import Fleet


def role_target(releases: list[Any], role: str, upto: tuple[int, ...]) -> Any:
    """Версия роли в выпуске: новейший выпуск ≤ upto, адресованный роли; None —
    такого нет. Снятые и предварительные выпуски ниже upto — не версия роли:
    набор их не ставит; сам выпуск upto годится и снятым (сервер на нём)."""
    best = None
    for r in releases:
        if r.not_target and r.version != upto:
            continue
        if r.version <= upto and r.applies_to(role) and (best is None or r.version > best.version):
            best = r
    return best


def tag_of(ver: str) -> str:
    v = str(ver or "").strip()
    return v if not v or v.startswith("v") else f"v{v}"


# ── выпуски ──────────────────────────────────────────────────────────────────

def releases(f: Fleet) -> Optional[list[Any]]:
    """Сохранённый список выпусков (без сети) или None — проверки не было."""
    return f.p.hooks.releases()


def release_of(f: Fleet, tag: str) -> Any:
    return next((r for r in releases(f) or [] if r.tag == tag), None)


def server_release_build(f: Fleet) -> bool:
    inst = parse_version(f.p.setup.installed())
    got = releases(f)
    return inst is not None and got is not None and _is_release_build(inst, got)


def release(f: Fleet) -> str:
    """Выпуск набора — тег («v3.4.0»); пусто — сервер не на сборке из
    выпуска или выпуски ещё не проверялись (набора нет)."""
    inst = parse_version(f.p.setup.installed())
    got = releases(f)
    if inst is None or got is None or not _is_release_build(inst, got):
        return ""
    # выпуск только для шлюзов поверх сервера — его пишет только фиксация
    # хода (неудачный следующий ход его не трогает); сервер сменил версию
    # сам — ключ не про него и не в счёт
    kept = str(f.store.get(RELEASE_KEY) or "")
    want = parse_version(kept)
    if want is not None and want > inst:
        main = role_target(got, "main", want)
        if main is not None and main.version == inst:
            return tag_of(kept)
    return tag_of(f.p.setup.installed())


def gw_target(f: Fleet, rel: str = "") -> Any:
    """Версия агента в выпуске (выпуск) или None — шлюзы выпуск не трогает."""
    rel = rel or release(f)
    ver = parse_version(rel)
    got = releases(f)
    if ver is None or got is None:
        return None
    return role_target(got, "gateway", ver)


def pick(f: Fleet, installed: tuple[int, ...], got: list[Any], ceiling: Optional[int]) -> Any:
    """Цель кнопки по списку (зовёт выбор цели своей установки под её замком):
    новейший рассматриваемый выпуск для любой роли выше выпуска набора."""
    base = parse_version(release(f) or "") or installed
    barrier = next((r.version for r in got if r.version > installed and not r.usable()), None)
    best = None
    for r in got:
        if r.version <= base or (barrier is not None and r.version >= barrier):
            continue
        if r.not_target or not (r.applies_to("main") or r.applies_to("gateway")):
            continue                                  # снятый и предварительный выпуск — не цель кнопки
        if ceiling is not None and r.awg_generation() > ceiling:
            continue
        if best is None or r.version > best.version:
            best = r
    return best


def target(f: Fleet) -> Any:
    """Цель кнопки без сети — по сохранённому списку; None — обновлять не на что."""
    inst = parse_version(f.p.setup.installed())
    got = releases(f)
    if inst is None or got is None or not _is_release_build(inst, got):
        return None
    return pick(f, inst, got, f.p.selfupdate.ceiling())


# ── шлюзы ────────────────────────────────────────────────────────────────────

def _agent_version(f: Fleet, slot: int) -> str:
    """Версия агента слота: из живой сессии, иначе из снимка; нечитаемая — пусто."""
    sess = f.p.slots.session(slot)
    ver = str(sess.get("agent") or "") if sess else ""
    if parse_version(ver) is None:
        ver = str(f.p.slots.snapshot(slot).get("agent_version") or "")
    return ver if parse_version(ver) is not None else ""


def gateway_versions(f: Fleet) -> set[tuple[int, ...]]:
    """Версии агентов всех слотов (кортежи) — кэш выпусков хранит и их
    выпуски, даже ниже линии совместимости сервера: иначе шлюз на прежнем
    выпуске перестал бы считаться «сборкой из выпуска» и выпал из набора."""
    out = set()
    for gw in f.p.slots.rows():
        parsed = parse_version(_agent_version(f, gw.id))
        if parsed is not None:
            out.add(parsed)
    return out


def gateways(f: Fleet) -> list[Rec]:
    """Слоты для набора, по порядку хода: резервные (по номеру), активный
    последним. Поля: slot, name, label, version, online, seen, caps,
    active, device, upd (умеет команду), release (сборка из выпуска),
    participant."""
    got = releases(f) or []
    active = f.p.slots.active()
    out = []
    for gw in f.p.slots.rows():
        sess = f.p.slots.session(gw.id)
        ver = _agent_version(f, gw.id)
        parsed = parse_version(ver)
        device = f.p.slots.device(gw.device_id) is not None
        caps = f.p.slots.caps(gw.id)
        is_release = parsed is not None and bool(got) and _is_release_build(parsed, got)
        online = bool(sess) and device
        row = {"slot": gw.id, "name": f.p.slots.name(gw), "label": gw.label or "", "version": ver,
               "online": online, "seen": f.p.slots.seen(gw.id) or "",
               "caps": caps, "active": active is not None and active.id == gw.id, "device": device,
               "upd": "upd1" in caps, "release": is_release, "agent_bot": f.p.slots.bot(gw.id)}
        row["participant"] = online and row["upd"] and is_release
        out.append(row)
    out.sort(key=lambda r: (r["active"], r["slot"]))
    return out


def server_step(f: Fleet, tgt: Any) -> tuple[Any, bool]:
    """(ступень сервера, нужны ли сначала шлюзы) к его версии в выпуске
    tgt. Ступень — тем же выбором цели роли, что и раньше, под потолком
    «≤ tgt»; условие `needs_gw` держат только участники хода.
    (None, False) — сервер уже на своей версии в выпуске."""
    inst = parse_version(f.p.setup.installed())
    got = releases(f) or []
    if inst is None or tgt is None:
        return None, False
    want = role_target(got, "main", tgt.version)
    if want is None or want.version <= inst:
        return None, False
    capped = [r for r in got if r.version <= tgt.version]
    peers = [(g["slot"], g["name"], g["version"]) for g in gateways(f) if g["participant"]]
    ceiling = f.p.selfupdate.ceiling()
    step = pick_target(inst, capped, "main", ceiling, f.p.selfupdate.gate(peers))
    if step is not None:
        return step, False
    return None, pick_target(inst, capped, "main", ceiling) is not None


# ── план для экрана и диалога ────────────────────────────────────────────────

def main_target(f: Fleet, tgt: Any) -> Any:
    """Версия сервера AWG в выпуске цели, если она выше установленной; иначе None."""
    if tgt is None:
        return None
    mt = role_target(releases(f) or [], "main", tgt.version)
    inst = parse_version(f.p.setup.installed())
    return mt if mt is not None and inst is not None and mt.version > inst else None


def plan(f: Fleet, tgt: Any = None) -> Rec:
    """Что покажут раздел и диалог: выпуск набора, цель, строки хостов.
    tgt — выпуск цели или None (раздел «актуально»). Причины хода и шлюзов,
    «что перестанет работать в паре» (`pair_after`) — данными, а не словами."""
    rel = release(f)
    gw_now = gw_target(f, rel)
    gw_want = gw_target(f, tgt.tag) if tgt is not None else None
    main_want = None
    needs_gw = False
    needs_ver = ""
    pair_after: Rec = {}
    if tgt is not None:
        got = releases(f) or []
        mt = role_target(got, "main", tgt.version)
        inst = parse_version(f.p.setup.installed())
        if mt is not None and inst is not None and mt.version > inst:
            main_want = mt.tag
            _step, needs_gw = server_step(f, tgt)
            need = mt.needs("main") if needs_gw else None
            needs_ver = "v" + ".".join(str(x) for x in need) if need else ""
            # пара серверов после обновления останется, а направления могут выключиться —
            # данными (слова строит тот, кто показывает); пусто — ничего или пары нет
            pair_after = f.p.reserve.after(mt.tag, mt.compat_floor()) or {}
    rows = []
    for g in sorted(gateways(f), key=lambda r: r["slot"]):      # на экране — по номеру слота
        st = f.slot(g["slot"])
        want = gw_want.tag if gw_want is not None else (gw_now.tag if gw_now is not None else "")
        rows.append({**g, "want": want, "upd_state": st})
    return {"release": rel, "tag": tgt.tag if tgt is not None else "",
            "body": getattr(tgt, "body", "") if tgt is not None else "",
            "server": tag_of(f.p.setup.installed()), "server_want": main_want,
            "gw_changes": gw_want is not None and (gw_now is None or gw_want.tag != gw_now.tag),
            "needs_gw": needs_gw, "needs_gw_ver": needs_ver, "gateways": rows, "run": f.p.hooks.run(),
            "pair_after": pair_after}


def run_plan(f: Fleet) -> Rec:
    """План для живого сообщения хода: цель — тег хода."""
    from awgbot.agent.updates.fleet import _order
    run = f.p.hooks.run()
    out = plan(f, release_of(f, str(run.get("tag") or "")))
    out["server_settled"] = f.p.hooks.server_settled()
    out["wait"] = f.p.memory.wait_noted().get(str(run.get("id") or "")) or {}   # почему ход стоит — кодом
    # после перезапуска сервера ход ждёт переподключения шлюзов — кого и до какого момента
    out["expect"] = _order.expect_view(f, run, gateways(f)) if run.get("state") == "running" else {}
    return out


def progress(f: Fleet) -> Optional[Rec]:
    """{"tag", "n", "total"} — строка главной, пока идёт ход; иначе None."""
    # Гостевой экземпляр набор не ведёт (ход — дело основы на её хосте), а база у него — основы:
    # строка хода на его главной была бы чужой и неживой. Чтение хода гостю к тому же закрыто
    # (перечень отказов гостя) — без этой ветки главная администратора на резерве не
    # открывалась вовсе: отказ чтения ронял сбор всего экрана.
    if f.p.setup.guest():
        return None
    run = f.p.hooks.run()
    if run.get("state") not in ACTIVE_RUN:
        return None
    tgt = release_of(f, str(run.get("tag") or ""))
    steps = run.get("steps") or []
    gw_done = {int(s[1]) for s in steps if s[0] == "gw"}
    main = any(s[0] == "main" for s in steps)
    want = gw_target(f, tgt.tag) if tgt is not None else None
    left = 0
    if want is not None:
        left = sum(1 for g in gateways(f) if g["participant"] and g["slot"] not in gw_done
                   and parse_version(g["version"]) != want.version)
    server_left = 0
    if not main and tgt is not None:
        step, _ = server_step(f, tgt)
        server_left = 1 if step is not None else 0
    done = len(gw_done) + (1 if main else 0)
    total = max(1, done + left + server_left)
    return {"tag": run.get("tag") or "", "n": min(done + 1, total), "total": total}


def card(f: Fleet, slot: int) -> Rec:
    """Шлюз в наборе для карточки слота: строка плана, выпуск набора, ход."""
    rel = release(f)
    want = gw_target(f, rel)
    row = next((g for g in gateways(f) if g["slot"] == int(slot)), None)
    if row is None:
        return {}
    return {"row": {**row, "want": want.tag if want is not None else "", "upd_state": f.slot(slot)},
            "release": rel, "run": f.p.hooks.run()}
