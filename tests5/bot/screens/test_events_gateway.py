"""Уведомления о шлюзе — эталоны на стенде: расхождение конфигурации с обрезанными значениями и его отбой; РФ-доступ не
работает из-за шлюза (трафик не проходит; интернета за ним нет, слот снят до показа); шлюз молчит (линк, агент, слот
снят до показа) и снова на связи; шлюз настроен; шлюз перезагрузился; настройки шлюза с сервера AWG (применены и нет).

Событие сервера, у которого вид — только слова, выпускает очередь стенда одной роли прямо: его источник проверяют
тесты агента. Событие самого шлюза первой строкой называет, какой шлюз сказал, — для этого слот должен быть у сервера,
поэтому такие снимки идут на стенде двух ролей. Перезагрузка шлюза приходит настоящим путём: служба хоста
перезапустила роль шлюза на новой загрузке, шаг старта выпустил событие в очередь шлюза, сессия канала отвезла его
серверу, очередь сервера приняла его строкой слота, бот показал. Настройки с сервера AWG ложатся в очередь сервера
строкой слота, как их принимает сессия канала. «Шлюз настроен» — настоящим путём: запись подключения сняли сутки
без итога, а агент шлюза потом всё же довёл подключение.

Цена ошибки: администратор не понимает, о каком шлюзе речь (имя без ссылки, пустые кавычки, нет строки источника);
не может открыть весь список расхождений; видит код причины вместо слов; шлюз доведён, а сервер молчит.
"""
from __future__ import annotations

import json
import socket
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from awgbot.proto import events as ev
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.host_gw import HOST as GW_HOST
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, WorldFn, call, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.kit.world_updates import Releases
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура

PairWorld = Callable[[Pair], Awaitable[None]]
PI4 = {"id": 2, "name": "Pi4"}
GONE = {"id": 2, "name": ""}                 # слот сняли до показа: имени в событии нет
KEPT_AT = "2026-09-14T10:00:00+05:00"        # момент копии настроек шлюза на сервере
_P: list[Pair] = []                          # стенд двух ролей снимка: шаги зовут его роли
NASPI = 1                                    # первое своё устройство администратора по порядку заведения


async def _admin(w: World) -> None:
    await A.base(w)
    await A.finish(w)
    await W.seen(w, w.admin, "Admin")


def _said(kind: str, variant: str = "", **fields: Any) -> WorldFn:
    """Событие сервера прямо из очереди стенда: его вид — только слова."""
    async def run(w: World) -> None:
        w.agent.rig.queue.emit(kind, variant, fields)
    return run


# как их собирает сверка сервера: строки устройств администратора — следом за его строкой обвязки
DRIFT = [{"kind": "env", "key": "lan_subnets", "mine": "192.0.2.0/24", "theirs": "198.51.100.0/24"},
         {"kind": "env", "key": "admin_ips", "mine": "10.8.1.2/32 10.8.1.3/32", "theirs": "10.8.1.3/32"},
         {"kind": "admin_missing", "mine": "10.8.1.2/32", "theirs": "", "name": "iPhone"}]


def _one(sid: str, title: str, run: WorldFn) -> Shot:
    return Shot(sid, "admin", (call(title, run),), _admin, title, me=ADMIN, ready=(start(""),))


ADDED = {"adm.ev.gw_drift", "adm.ev.gw_drift.fixed", "adm.ev.gw_rf_down", "adm.ev.gw_rf_down.nopath",
         "adm.ev.gw_silent", "adm.ev.gw_silent.agent", "adm.ev.gw_silent.gone", "adm.ev.gw_heard",
         "adm.ev.gw_rebooted", "adm.ev.gw_keep", "adm.ev.gw_keep.failed"}
# бота шлюза в 5.0.0 нет: ни строки бота, ни его имени; «одно уведомление при живом меню» — правило показа всех
# событий, а не этого
REMOVED = {"adm.ev.gw_installed.label", "adm.ev.gw_installed.nobot", "adm.ev.gw_installed.nofile"}

ONE = (
    _one("adm.ev.gw_drift", "расхождение конфигурации: значения обрезаны — ссылка на весь список",
         _said(ev.evt_gateway_config_drift, slot=PI4, items=DRIFT, cut=True)),
    _one("adm.ev.gw_drift.fixed", "расхождение конфигурации сошлось",
         _said(ev.evt_gateway_config_drift_cleared, slot=PI4)),
    _one("adm.ev.gw_rf_down", "РФ-доступ: шлюз не пропускает трафик наружу, резервный тоже лежит",
         _said(ev.evt_regionalRouting_unavailable, "gateway_down", slot=PI4, also=[{"id": 3, "name": "Pi3"}])),
    _one("adm.ev.gw_rf_down.nopath", "РФ-доступ: шлюз отвечает, интернета за ним нет — слот снят до показа",
         _said(ev.evt_regionalRouting_unavailable, "no_path", slot=GONE)),
    _one("adm.ev.gw_silent", "шлюз молчит: линк", _said(ev.evt_gateway_silent, "link", slot=PI4)),
    _one("adm.ev.gw_silent.agent", "шлюз молчит: линк жив, агент не отвечает",
         _said(ev.evt_gateway_silent, "agent", slot=PI4)),
    _one("adm.ev.gw_silent.gone", "шлюз молчит: слот снят до показа — без пустых кавычек",
         _said(ev.evt_gateway_silent, "link", slot=GONE)),
    _one("adm.ev.gw_heard", "шлюз снова на связи", _said(ev.evt_gateway_heard, slot=PI4)),
)


@pytest.mark.parametrize("shot", ONE, ids=[s.id for s in ONE])
async def test_a_gateway_notice_of_the_server_is_what_the_admin_sees(shot, named_host, tmp_path,  # noqa: F811
                                                                     monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


# ── стенд двух ролей ─────────────────────────────────────────────────────────

def _pair() -> Pair:
    assert _P, "шаг снимка вне стенда двух ролей"
    return _P[-1]


async def _joined(p: Pair) -> None:
    """Администратор, доступ развёрнут, шлюз подключён сопряжением своим устройством администратора."""
    w = await _named(p)
    await WP.join(p, 0, NASPI)
    await W.seen(w, w.admin, "Admin")


async def _named(p: Pair) -> World:
    """Администратор с устройством, которым назовётся шлюз; доступ через шлюзы развёрнут."""
    w = p.server.world
    await A.base(w)
    await A.routing(w)
    await P.device(w, w.admin, A.ADM, A.GATEWAY)
    return w


def _phase(p: Pair) -> str:
    got = p.gateways[0].agent.terminal().progress()
    return "" if got is None else str(got.phase)


async def _stale(p: Pair) -> None:
    """Код верный, ключи линка сменились с обеих сторон, а итога агента шлюза нет сутки: такт сроков сервера снял
    запись подключения. Сам шлюз до полной обвязки ещё не дошёл."""
    w = await _named(p)
    slot = await WP.code(p, 0, NASPI)
    slots = p.server.agent.api("slots")
    await WP.until("сервер отдал шлюзу команду переключения ключей", lambda: slots.rekey_state(slot).stage == "going")
    await WP.commit_keys(p)
    await WP.until("шлюз закрепил новые ключи", lambda: _phase(p) in ("keyed", "linked"))
    p.clock.shift(seconds=86401)
    await WP.tick(p.server, "slots.terms")
    await WP.until("запись подключения снята сроком", lambda: not slots.joins())
    await W.seen(w, w.admin, "Admin")


def _arrived(p: Pair, kind: str) -> bool:
    """Строка события `kind` легла в очередь сервера (ещё не доставлена ботом)."""
    return any(e.kind == kind for e in p.server.agent.api("notify.eventq").forward())


async def _finished(w: World) -> None:
    """Агент шлюза довёл подключение после суток без итога: полная обвязка, обычная сессия, конец сопряжения."""
    p = _pair()
    gw = p.gateways[0]
    for job in ("gw.mon.tick", "gw.mon.push", "gw.join.finish"):
        await WP.tick(gw, job)
    await WP.until("сопряжение на шлюзе дошло до конца", lambda: _phase(p) == "done")
    await WP.until("сервер сказал, что шлюз настроен", lambda: _arrived(p, ev.evt_gateway_installed))
    # документ сервера шлюз применяет в той же сессии позже конца сопряжения, и его итог едет следом: без ожидания
    # он попадал бы в ленту то в этот шаг, то мимо
    await WP.until("шлюз сказал, что документ применён", lambda: _arrived(p, ev.evt_gateway_cfg_applied))


async def _rebooted(w: World) -> None:
    """Хост шлюза загрузился заново, служба хоста подняла роль: новая загрузка — событие шага старта, сессия канала
    везёт его серверу."""
    p = _pair()
    model = p.gateways[0].agent.model
    await p.restart(0, stopped=lambda: setattr(model, "boot_id", "boot-2"))
    with p.gateways[0].agent.tasks(("gw.channel.session",)):
        await WP.until("перезагрузка шлюза в очереди сервера", lambda: _arrived(p, ev.evt_health_host_rebooted))


def _adopted(kind: str, **fields: Any) -> WorldFn:
    """Событие шлюза слота 1 — строкой очереди сервера, как её кладёт сессия канала по слову шлюза."""
    async def run(w: World) -> None:
        got = _pair().server.agent.api("notify.eventq").adopt(1, f"1@{KEPT_AT}", kind, "",
                                                             json.dumps(fields, ensure_ascii=False, sort_keys=True))
        assert got == "put", got
    return run


def _two(sid: str, title: str, run: WorldFn, times: frozenset[str] = frozenset()) -> Shot:
    return Shot(sid, "admin", (call(title, run),), None, title, me=ADMIN, ready=(start(""),), times=times)


# (снимок, мир, сессии шлюза во время снимка)
PAIRED: tuple[tuple[Shot, PairWorld, bool], ...] = (
    (_two("adm.ev.gw_installed", "запись подключения сняли сутки без итога, агент шлюза довёл подключение",
          _finished), _stale, True),
    (_two("adm.ev.gw_rebooted", "шлюз перезагрузился", _rebooted), _joined, False),
    # момент копии — без метки пояса, как у прочих уведомлений
    (_two("adm.ev.gw_keep", "шлюз поставлен заново: настройки с сервера AWG применены",
          _adopted(ev.evt_backup_gateway_settings_returned, groups=["ssh_tunnel", "ssh_allow"], at=KEPT_AT),
          frozenset({"как на "})), _joined, False),
    (_two("adm.ev.gw_keep.failed", "шлюз поставлен заново: настройки с сервера AWG не применились",
          _adopted(ev.evt_backup_gateway_settings_not_returned, reason="ssh", os="EACCES")), _joined, False),
)
SHOTS = ONE + tuple(c[0] for c in PAIRED)


@pytest.mark.parametrize("case", PAIRED, ids=[c[0].id for c in PAIRED])
async def test_a_gateway_notice_needing_the_slot_is_what_the_admin_sees(case, tmp_path, monkeypatch, sockdir):
    shot, built, linked = case
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone,
                    nets={"updates": Releases()}) as p:
        _P.append(p)
        try:
            with p.sessions():
                await built(p)
                if linked:
                    block = await take(shot, p.server)
            if not linked:
                with p.sessions(("slots.channel",), gateways=()):
                    block = await take(shot, p.server)
        finally:
            _P.pop()
    # имя хоста в «перезагрузился» шаг старта берёт у системы, а не у имени роли стенда: на месте имени машины
    # прогона в эталоне — имя хоста шлюза стенда
    here = socket.gethostname()
    if shot.id == "adm.ev.gw_rebooted":
        assert here in block, "перезагрузка шлюза не назвала хост"
        block = block.replace(here, GW_HOST)
    catalog.check(shot.role, {shot.id: block})

