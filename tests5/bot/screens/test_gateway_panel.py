"""Панель шлюза — эталоны 4.2.0 на стенде над собранной ролью шлюза: хост, линк до сервера, канал, пометка, SSH,
железо, VPN-транзит, сводка здоровья, трафик месяца и свежесть замера. Каждая строка — из фактов модели хоста
шлюза через такт монитора (`gw.mon.refresh` от администратора) и замер ресурсов; эталоны, которым нужен сеанс
канала или команда сервера, — на стенде двух ролей (`test_pair_gateway.py`).

Цена ошибки: администратор шлюза не видит, что линк лежит, канал конфигурации молчит, SSH открыт без фильтра или
обвязка разошлась, — либо видит позавчерашний замер как свежий.
"""
from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta
from typing import Any, Awaitable, Callable, get_args
from zoneinfo import ZoneInfo

import pytest
from aiogram.types import BotFullInfo

from awgbot.agent.gw.mon import api as mon_api
from awgbot.agent.gw.upd.model import Upd
from awgbot.agent.wire.gwchan.reasons import UpdWhy
from awgbot.bot.agent import Link
from awgbot.render.clock import Clock
from awgbot.render.panel import gateway as words
from tests5.bot._chat import BOT_ID, Tg
from tests5.kit.tg import ME
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_gw as GW
from tests5.bot.screens.kit import world_updates as U
from tests5.bot.screens import test_pair_gateway as PG
from tests5.bot.screens.kit.checks import BOT_USERNAME
from tests5.bot.screens.kit.host_gw import GatewayHost
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit import bot as stand_bot
from tests5.bot.screens.kit.shots import Shot, press, start, take, text
from tests5.bot.screens.kit.world import ADMIN, World

YEKT = ZoneInfo("Asia/Yekaterinburg")
NOW = datetime(2026, 9, 15, 12, 0, tzinfo=YEKT)          # «сейчас» эталонов 4.2.0
G, T, M = 1024 ** 3, 1024 ** 4, 1024 ** 2
TICK = NOW - timedelta(minutes=2)                        # такт монитора 2 мин назад

Facts = Callable[[GatewayHost], None]


class _Named(Tg):
    """Подставной Telegram, который знает себя: фильтр `/start@имя` спрашивает имя бота у `getMe`."""

    def _getMe(self, m: Any) -> BotFullInfo:
        return BotFullInfo.model_validate({**ME, "id": BOT_ID, "first_name": "Test", "username": BOT_USERNAME})


def gateway(model: GatewayHost, *, tick: datetime = TICK, age: int = 40, traffic: bool = False,
            live: bool = False, max_age: int | None = None,
            facts: Facts | None = None) -> Callable[[World], Awaitable[None]]:
    """Мир панели: администратор шлюза; к такту `tick` линк с рукопожатием `age` с назад, замер ресурсов и такт
    монитора. `traffic` — за месяц по линку прошло 3 ГБ ↑ и 0,5 ГБ ↓; `live` — после такта линк снова
    рукопожатился и трафик прошёл (замер «сейчас» делает сам шаг человека); `max_age` — порог свежести
    рукопожатия (правка файла настроек шлюза)."""
    async def build(w: World) -> None:
        await GW.admin(w)
        if facts is not None:
            facts(model)
        if max_age is not None:
            # порог «линк жив» операцией не пишется — правкой файла, своей записью таблицы настроек процесса
            from awgbot.agent.gw.host.model import HANDSHAKE_MAX_AGE
            w.agent.rig.conf.put(HANDSHAKE_MAX_AGE, max_age)
        model.link_handshake = int(tick.timestamp()) - age
        model.uplink_handshake = int(tick.timestamp()) - 30
        if traffic and not live:
            model.link_rx, model.link_tx = 3 * G, G // 2
        W.at(w, tick)
        await W.measure(w)
        await w.wire(w.admin, mon_api.Api, "gw.mon", "refresh")
        if live:
            model.link_handshake = int(NOW.timestamp()) - age
            model.link_rx, model.link_tx = 3 * G, G // 2
        W.at(w, NOW)
    return build


def _set(**kw: Any) -> Facts:
    def put(m: GatewayHost) -> None:
        for k, v in kw.items():
            setattr(m, k, v)
    return put


MENU = (press("gw:panel:"),)
READY = (start(""),)
# эталон → (шаги, факты хоста, мир, пояс показа)
CASES: dict[str, tuple[tuple[Any, ...], dict[str, Any], dict[str, Any], str]] = {
    "gw.panel.start": ((start(""),), {}, {"tick": NOW, "traffic": True}, ""),
    "gw.panel": (MENU, {"lan_mode": True}, {}, ""),
    "gw.panel.zone": (MENU, {"lan_mode": True}, {}, "Asia/Kolkata"),
    "gw.panel.refresh": ((press("gw:refresh:"),), {"lan_mode": True}, {"live": True}, ""),
    "gw.panel.refresh.link": ((start("refresh"),), {"lan_mode": True}, {"live": True}, ""),
    "gw.panel.channel.offline": (MENU, {"mark": "unmarked"}, {}, ""),
    "gw.panel.unconfirmed": (MENU, {"mark": "unconfirmed", "sshd_kind": "omv", "ssh_chain": False}, {}, ""),
    "gw.panel.waiting": (MENU, {"lan_mode": True, "kernels_missing": ("6.6.31+rpt-rpi-2712",)}, {}, ""),
    "gw.panel.whole_days": (MENU, {"uptime": 12 * 86400}, {}, ""),
    "gw.panel.no_ssh": (MENU, {"silent": {"host.sshd_listening"}}, {}, ""),
    "gw.panel.link_late": (MENU, {}, {"tick": NOW - timedelta(seconds=40), "age": 720}, ""),
    "gw.panel.link_late.raised": (MENU, {}, {"age": 720, "max_age": 900}, ""),
    "gw.panel.link_hours": (MENU, {}, {"age": 3 * 3600}, ""),
    "gw.panel.down": (MENU, {"link_up": False, "uptime": None}, {}, ""),
    "gw.panel.broken": (MENU, {"mark": "foreign", "link_up": False, "sshd_up": False, "cpu_step": (97, 100),
                               "temp_mc": 81_000, "ram_available": 477 * M, "throttle_word": 0x1,
                               "silent": {"fw.gw_table"}, "egress": False, "root_dev": "/dev/sda",
                               "smart_verdict": "FAIL"}, {}, ""),
    "gw.panel.own_pending": (MENU, {"lan_mode": True, "resolver_up": False}, {}, ""),
}


def _shot(sid: str) -> tuple[Shot, GatewayHost]:
    steps, facts, world, zone = CASES[sid]
    model = GatewayHost()
    title = catalog.load("gateway")[sid][0]
    ready = () if steps[0][0] == "start" else READY
    shot = Shot(sid, "gateway", steps, gateway(model, facts=_set(**facts), **world), title, me=ADMIN, ready=ready,
                zone=zone or GW.ZONE)
    return shot, model


SHOTS = tuple(_shot(sid)[0] for sid in sorted(CASES))      # для потолка «эталон без сценария»


@pytest.mark.parametrize("sid", sorted(CASES))
async def test_the_gateway_panel_is_what_the_admin_saw_in_the_previous_version(sid, tmp_path, monkeypatch, sockdir):
    shot, model = _shot(sid)
    async with GW.stand(tmp_path, monkeypatch, sockdir, model=model, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


async def test_refresh_link_measures_the_gateway_now(tmp_path, monkeypatch, sockdir):
    """Ссылка «обновлено … 🔄» — замер монитора от администратора, а не показ прошлого такта."""
    shot, model = _shot("gw.panel.refresh.link")
    async with GW.stand(tmp_path, monkeypatch, sockdir, model=model) as s:
        await take(shot, s)
        ticks = [c for c in s.agent.log.acts if c[1] == "gw.mon.refresh"]
    assert len(ticks) == 2, "замера монитора по ссылке не было"


# ── слова панели по фактам: строки, которых эталоны не различают ─────────────────────────────────────────────
BASE = words.Panel(
    host="pi", role="", uptime=12 * 86400 + 3 * 3600, link_up=True, link_alive=True, age=40, server="awg-srv",
    channel=False, mark="confirmed", updating="",
    ssh=words.Ssh(port=22, owner="none", sshd_down=False, plumbing="new", filter=False, allow=0),
    cpu=12.0, temp_c=48.0, ram_used=1630 * M, ram_total=3975 * M,
    disks=[(26 * G, 114 * G), (int(1.08 * T), int(1.68 * T)), (0, 932 * G)], throttled=(), at=TICK.isoformat())


async def test_start_with_the_bot_name_opens_the_panel_like_plain_start(tmp_path, monkeypatch, sockdir):
    """`/start@имя` в чате бота шлюза — та же панель, что `/start`: упоминание сверяется с ответом `getMe`."""
    monkeypatch.setattr(stand_bot, "Tg", _Named)
    shot, model = _shot("gw.panel.start")
    named = dataclasses.replace(shot, steps=(text(f"/start@{BOT_USERNAME}"),))
    async with GW.stand(tmp_path, monkeypatch, sockdir, model=model, zone=shot.zone) as s:
        block = await take(named, s)
    seen = catalog.load("gateway")["gw.panel.start"][1]
    assert block == seen.replace("> /start\n", f"> text «/start@{BOT_USERNAME}»\n")


async def _commanded(p: Pair, state: str, releases: U.Releases) -> int:
    """Шлюз пары с командой сервера в состоянии `state`; сессии закрыты до снимка. `checking` — такт набора отдал
    команду, шлюз её проверяет (долгая задача обновления не идёт); `applying` — шлюз прошёл проверки и отдал
    ступень установщику. Ответ — номер шлюза с командой."""
    with p.sessions(U.RUN if state == "applying" else ("slots.channel", "gw.channel.session")):
        await PG._panel(p)
        await U.fleet(p, releases, gateway=None if state == "applying" else 0)
        if state == "applying":
            await U.staged(p)
    return 0


@pytest.mark.parametrize("state", ["checking", "applying"])
async def test_a_command_going_to_its_target_gives_the_update_line(state, tmp_path, monkeypatch, sockdir):
    """Строку хода на панели даёт команда сервера, которая идёт к цели: проверки, установка. Команда — от
    сервера пары словом канала, состояние — то, до которого шлюз её довёл сам."""
    releases = U.Releases()
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": releases},
                    gateway_nets={"updates": releases}) as p:
        at = await _commanded(p, state, releases)
        await PG._seen(p, at)
        block = await take(PG._shot("gw.panel.upd"), p.gateways[at])
        got = p.gateways[at].agent.api("gw.upd").state()
    updating = catalog.load("gateway")["gw.panel.upd"][1].splitlines()
    line = [ln for ln in updating if ln.startswith("⬆️")]
    assert len(line) == 1 and (got.state, got.target) == (state, U.TARGET)
    assert block.splitlines() == updating


async def test_an_accepted_command_gives_the_update_line(tmp_path, monkeypatch, sockdir):
    """Приём команды (между проверками и установкой) тоже даёт строку хода. Агент отвечает о команде шлюза этим
    состоянием подменой ответа, прочие чтения панели — настоящие: миром «принята» не застать — шлюз держит её не
    дольше паузы между проверками и ступенью (`PAUSE_CAP_S`) и в той же сессии уходит в установку."""
    state = "accepted"
    real = Link.batch
    swapped: list[int] = []

    async def batch(self: Link, *calls: Any) -> list[Any]:
        got = list(await real(self, *calls))
        swapped.extend(i for i, one in enumerate(got) if isinstance(one, Upd))
        return [Upd(state=state, target="1.3.0", prev="1.2.3") if isinstance(one, Upd) else one for one in got]
    monkeypatch.setattr(Link, "batch", batch)
    shot, model = _shot("gw.panel")
    async with GW.stand(tmp_path, monkeypatch, sockdir, model=model, zone=shot.zone) as s:
        block = await take(shot, s)
    seen = catalog.load("gateway")["gw.panel"][1].splitlines()
    updating = catalog.load("gateway")["gw.panel.upd"][1].splitlines()
    added = [ln for ln in block.splitlines() if ln not in seen]
    assert swapped, "панель не спросила агента о команде обновления"
    assert len(added) == 1 and added[0] in updating and added[0] not in seen


async def test_a_fleet_rollback_gives_no_update_line(tmp_path, monkeypatch, sockdir):
    """Откат набора (возврат на прежнюю версию по команде сервера) строки хода не даёт — панель как без команды.
    Мир: шлюз сделал шаг и перезапущен на поставленном выпуске, шаг сервера не удался (юнит установщика сервера
    не запускается), сервер начал откат набора, шлюз отдал откат установщику своего хоста; к такту панели монитор
    нового процесса замерил хост (факты таблицы и SSH-доступа — его обхода: до первого такта их не узнать)."""
    releases = U.Releases()
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": releases},
                    gateway_nets={"updates": releases}) as p:
        with p.sessions(U.RUN):
            await PG._joined(p)
            await U.fleet(p, releases, gateway=None)
            await U.staged(p)
        await U.installed(p)
        assert p.server_installer is not None
        p.server_installer.spawn = False
        with p.sessions(U.RUN):
            await U.answered(p, 0, "done")
            await U.reverting(p)
        await PG._ticked(p)
        await PG._seen(p)
        block = await take(PG._shot("gw.panel.upd"), p.gateway)
        got = p.gateway.agent.api("gw.upd").state()
    updating = catalog.load("gateway")["gw.panel.upd"][1].splitlines()
    assert (got.state, p.installers[0].reverts) == ("reverting", 1)
    assert block.splitlines() == [ln for ln in updating if not ln.startswith("⬆️")]


def _power_lines(p: words.Panel) -> list[str]:
    return [ln for ln in words.hardware_lines(p) if ln.startswith("🔌")]


def test_no_power_word_gives_no_power_line_and_a_clean_word_does():
    """Слова питания нет — о питании ни слова (как 4.2.0); чистое слово и взведённые биты — строки разные."""
    assert _power_lines(dataclasses.replace(BASE, throttled=None)) == []
    default = {f.name: f.default for f in dataclasses.fields(words.Panel)}["throttled"]
    assert default is None, "умолчание панели — «питание в порядке», а не «слова нет»"
    clean = _power_lines(dataclasses.replace(BASE, throttled=()))
    low = _power_lines(dataclasses.replace(BASE, throttled=("under_voltage",)))
    assert len(clean) == len(low) == 1 and clean != low
    assert "⚠️" not in clean[0] and "⚠️" in low[0]


async def test_a_gateway_off_a_board_shows_no_power_line(tmp_path, monkeypatch, sockdir):
    """Хост шлюза не одноплатник: слова питания нет, и панель о питании молчит; прочие строки — как у платы."""
    shot, model = _shot("gw.panel")
    model.board = False
    async with GW.stand(tmp_path, monkeypatch, sockdir, model=model, zone=shot.zone) as s:
        block = await take(shot, s)
    seen = catalog.load("gateway")["gw.panel"][1]
    assert "🔌" not in block and "🔌" in seen
    assert [ln for ln in block.splitlines() if "🔌" not in ln] == [ln for ln in seen.splitlines() if "🔌" not in ln]


def test_without_a_bot_name_the_refresh_line_is_plain_text():
    text = words.panel_text(Clock(tz=YEKT, now=NOW), "", BASE)
    assert "href" not in text and text.splitlines()[-1].startswith("<i>")


# ── неудача обновления: у каждого кода причины — слова, данные кода — в разметке экранированы ─────────────────
FAILED = words.UpdFailed(target="1.3.0", prev="1.2.3", state="rolled_back", why="silent")


@pytest.mark.parametrize("code", [c for c in get_args(UpdWhy) if c != "unknown"])
def test_every_update_failure_code_has_words(code):
    f = dataclasses.replace(FAILED, why=code, need="1.2.9", detail="x")
    assert words.upd_reason(f), f"у кода {code} нет слов"


def test_an_unknown_reason_leaves_the_line_without_a_reason():
    line = words.upd_failed_line(dataclasses.replace(FAILED, why="unknown"))
    assert words.upd_reason(dataclasses.replace(FAILED, why="unknown")) == ""
    assert ": " not in line.split(" — ", 1)[1].split(". ", 1)[0]


def test_system_text_of_the_reason_is_escaped():
    f = dataclasses.replace(FAILED, why="install", detail="<b>&")
    assert "&lt;b&gt;&amp;" in words.upd_failed_line(f)


def test_a_command_stopped_before_restart_reads_differently_from_a_rollback():
    rolled = words.upd_failed_line(FAILED)
    refused = words.upd_failed_line(dataclasses.replace(FAILED, state="refused"))
    assert rolled != refused and rolled.split(":")[1:] == refused.split(":")[1:]


def test_the_server_bot_chat_is_a_link_when_the_bot_is_known():
    assert 'href="https://t.me/srv_bot"' in words.upd_failed_line(dataclasses.replace(FAILED, bot="srv_bot"))
    assert "href" not in words.upd_failed_line(FAILED)


def test_catch_up_commands_say_whether_the_server_retries():
    fleet = words.upd_failed_line(FAILED)
    retry = words.upd_failed_line(dataclasses.replace(FAILED, cause="retry", tries=1))
    final = words.upd_failed_line(dataclasses.replace(FAILED, cause="final", tries=3))
    assert len({fleet, retry, final}) == 3


def test_the_panel_names_both_generations_of_a_failed_update():
    from types import SimpleNamespace

    from awgbot.bot.handlers.gateway import panel as handler

    upd = Upd(state="refused", target="1.3.0", prev="1.2.3", why="generation", generation=1, release_generation=2)
    f = handler._failed(upd, SimpleNamespace(bot=""))  # type: ignore[arg-type]
    assert f is not None and (f.generation, f.release_generation) == (1, 2)
    assert "поколения 2, у шлюза — 1" in words.upd_failed_line(f)
