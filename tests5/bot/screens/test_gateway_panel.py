"""Панель шлюза: слова панели — текстом эталонов 4.2.0 по тем же фактам; бот шлюза на собранной роли шлюза отвечает
панелью на `/start`, «⬅️ В меню» и прежнюю «🔄 Обновить».

Цена ошибки: администратор шлюза не видит, что линк лежит, канал конфигурации молчит, SSH открыт без фильтра или
обвязка разошлась, — либо видит позавчерашний замер как свежий.
"""
from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from awgbot.render.clock import Clock
from awgbot.render.panel import gateway as words
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world_gw as GW
from tests5.bot.screens.kit.checks import BOT_USERNAME
from tests5.bot.screens.kit.shots import Shot, press, start, take
from tests5.bot.screens.kit.world import ADMIN

YEKT = ZoneInfo("Asia/Yekaterinburg")
NOW = datetime(2026, 9, 15, 12, 0, tzinfo=YEKT)          # «сейчас» эталонов 4.2.0
G, T, M = 1024 ** 3, 1024 ** 4, 1024 ** 2
TICK = (NOW - timedelta(minutes=2)).isoformat()          # снимок такта 2 мин назад

BASE = words.Panel(
    host="pi", role="", uptime=12 * 86400 + 3 * 3600, link_up=True, link_alive=True, age=40, server="awg-srv",
    channel=False, mark="confirmed", updating="",
    ssh=words.Ssh(port=22, owner="none", sshd_down=False, current=True, filter=False, allow=0),
    cpu=12.0, temp_c=48.0, ram_used=1630 * M, ram_total=3975 * M,
    disks=[(26 * G, 114 * G), (int(1.08 * T), int(1.68 * T)), (0, 932 * G)], at=TICK)
LAN = dataclasses.replace(BASE, transit=True)

# эталон → (факты панели, пояс показа)
CASES: dict[str, tuple[words.Panel, str]] = {
    "gw.panel.start": (dataclasses.replace(BASE, month_rx=3 * G, month_tx=G // 2, at=NOW.isoformat()), ""),
    "gw.panel": (LAN, ""),
    "gw.panel.zone": (LAN, "Asia/Kolkata"),
    "gw.panel.refresh": (dataclasses.replace(LAN, month_rx=3 * G, month_tx=G // 2, at=NOW.isoformat()), ""),
    "gw.panel.channel.offline": (dataclasses.replace(BASE, mark="unmarked"), ""),
    "gw.panel.unmarked.online": (dataclasses.replace(BASE, mark="unmarked", channel=True), ""),
    "gw.panel.unconfirmed": (dataclasses.replace(
        BASE, mark="unconfirmed", ssh=dataclasses.replace(BASE.ssh, owner="omv", current=False)), ""),  # type: ignore[arg-type]
    "gw.panel.broken": (dataclasses.replace(
        BASE, link_up=False, mark="foreign", ssh=dataclasses.replace(BASE.ssh, sshd_down=True),  # type: ignore[arg-type]
        cpu=97.0, temp_c=81.0, ram_used=None, ram_total=None, ram_pct=88.0, throttled=("under_voltage",),
        problems=("link", "guard", "tg_route", "egress", "smb_own"), smart_fail=True), ""),
    "gw.panel.waiting": (dataclasses.replace(LAN, problems=("module",)), ""),
    "gw.panel.own_pending": (dataclasses.replace(LAN, transit_faults=("resolver",), problems=("resolver",)), ""),
    "gw.panel.whole_days": (dataclasses.replace(BASE, uptime=12 * 86400), ""),
    "gw.panel.down": (dataclasses.replace(BASE, link_up=False, uptime=None), ""),
    "gw.panel.no_ssh": (dataclasses.replace(BASE, ssh=None), ""),
    "gw.panel.link_late": (dataclasses.replace(
        BASE, link_alive=False, age=720, at=(NOW - timedelta(seconds=40)).isoformat()), ""),
    "gw.panel.link_late.raised": (dataclasses.replace(BASE, age=720), ""),
    "gw.panel.link_hours": (dataclasses.replace(BASE, link_alive=False, age=3 * 3600), ""),
    "gw.panel.channel.active": (dataclasses.replace(LAN, channel=True, role="active"), ""),
    "gw.panel.channel.standby": (dataclasses.replace(
        BASE, channel=True, role="standby", ssh=dataclasses.replace(BASE.ssh, filter=True, allow=2)), ""),  # type: ignore[arg-type]
    "gw.panel.upd": (dataclasses.replace(BASE, updating="1.3.0"), ""),
}


def _body(block: str) -> str:
    """Текст сообщения ленты эталона: от строки отправки или правки до клавиатуры."""
    lines = block.rstrip("\n").split("\n")
    first = next(i for i, ln in enumerate(lines) if ln.startswith(("= edit #", "+ send #"))) + 1
    last = next((i for i in range(first, len(lines)) if lines[i].startswith("  [")), len(lines))
    return "\n".join(lines[first:last])


@pytest.mark.parametrize("sid", sorted(CASES))
def test_the_panel_words_are_what_the_admin_saw_in_the_previous_version(sid):
    panel, zone = CASES[sid]
    tz = ZoneInfo(zone) if zone else YEKT
    text = words.panel_text(Clock(tz=tz, now=NOW), BOT_USERNAME, panel)
    assert text == _body(catalog.load("gateway")[sid][1])


def test_without_a_bot_name_the_refresh_line_is_plain_text():
    text = words.panel_text(Clock(tz=YEKT, now=NOW), "", BASE)
    assert "href" not in text and text.splitlines()[-1].startswith("<i>")


async def _admin(w) -> None:
    await GW.admin(w)


async def test_start_brings_the_panel_of_the_gateway_role(tmp_path, monkeypatch, sockdir):
    """Бот шлюза на собранной роли шлюза: `/start` администратора — панель новым сообщением; хост ничего не
    ответил — линк лежит, строки SSH нет, имя сервера — из настройки, кнопки «🩺» и «⚙️»."""
    async with GW.stand(tmp_path, monkeypatch, sockdir) as s:
        text = await take(Shot("gw.panel.start", "gateway", (start(""),), _admin, me=ADMIN), s)
    assert "+ send #2\n🛰 <b>pi</b> 🔴" in text
    assert f"📡 Линк до {GW.SERVER} 🔴" in text
    assert "🛡 SSH" not in text
    assert "| gw:health:]" in text and "| gw:settings:]" in text


async def test_to_menu_and_the_old_refresh_button_edit_the_panel_in_place(tmp_path, monkeypatch, sockdir):
    """«⬅️ В меню» бота шлюза и прежняя «🔄 Обновить»: панель правкой сообщения под кнопкой; у прежней —
    всплывашка замера; ни одно нажатие не ушло в «кнопка устарела» (проверка стенда)."""
    async with GW.stand(tmp_path, monkeypatch, sockdir) as s:
        to_menu = await take(Shot("gw.panel", "gateway", (press("gw:panel:"),), _admin, me=ADMIN,
                                  ready=(start(""),)), s)
        again = await take(Shot("gw.panel.refresh", "gateway", (press("gw:refresh:"),), me=ADMIN), s)
    assert "> press gw:panel:\n~ (пустой ответ)\n= edit #1\n🛰" in to_menu
    assert f"> press gw:refresh:\n~ {words.REFRESHING}\n= edit #1\n🛰" in again


async def test_refresh_link_measures_and_shows_the_panel(tmp_path, monkeypatch, sockdir):
    """Ссылка «обновлено … 🔄» (`/start refresh`): команда убрана из чата, замер монитора, панель."""
    async with GW.stand(tmp_path, monkeypatch, sockdir) as s:
        text = await take(Shot("gw.panel.refresh.link", "gateway", (start("refresh"),), _admin, me=ADMIN), s)
        ticks = [c for c in s.agent.log.acts if c[1] == "gw.mon.refresh"]
    assert "> /start refresh\n- delete #1\n+ send #2\n🛰" in text
    assert ticks, "замера монитора по ссылке не было"
