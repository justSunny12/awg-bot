"""Помощники показа в `render/` (`timeutil`, `textfmt`) и адреса в туннеле в `common/lanspace`.

Что стережём: прежние пути `awgbot/util/{timeutil,textfmt,lanspace}` отдают ТЕ ЖЕ объекты, что
новые (пакет часов и его части, части `atoms` и `tail`, модуль адресов — те же модули), а вывод
форматтеров по прежнему и новому пути на образцах один; подмена `timeutil.now` / `timeutil.TZ`
по прежнему имени видна по новому и текстам бота; пояс показа и порог онлайна — настройки
установки — ставит прежний путь при импорте, а `render` при загрузке их не читает; три помощника,
которым нужны настройки и модули агента, остались только на прежнем пути; журнал адресов пишет
под прежним именем.

Цена ошибки: копия на прежнем месте разъезжается с новой (бот и прежний слой пишут разное),
заморозка часов в эталонах перестаёт доходить до текстов бота, пояс показа тихо становится поясом
хоста, а `render` с настройками установки внутри не годится шаблонам событий.
"""
from __future__ import annotations

import ast
import importlib
import logging
import pathlib
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest

from awgbot.common import lanspace as new_lanspace
from awgbot.common import listlink as new_listlink
from awgbot.common import settings
from awgbot.render import moment
from awgbot.render import textfmt as new_textfmt
from awgbot.render import timeutil as new_timeutil
from awgbot.render.textfmt import atoms as new_atoms, base as new_base, tail as new_tail
from awgbot.util import lanspace as old_lanspace
from awgbot.util import listlink as old_listlink
from awgbot.util import textfmt as old_textfmt
from awgbot.util import timeutil as old_timeutil
from awgbot.util.textfmt import atoms as old_atoms, base as old_base, tail as old_tail

pytestmark = pytest.mark.unit

ROOT = pathlib.Path(__file__).resolve().parents[2] / "awgbot"
TZ5 = timezone(timedelta(hours=5))
REF = datetime(2026, 10, 12, 18, 0, 7, tzinfo=TZ5)
STAYED = ("profile_link", "access_status_line", "device_state")


def _defined(path: pathlib.Path) -> set[str]:
    """Имена верхнего уровня, определённые в файле (функции, классы, присваивания)."""
    out: set[str] = set()
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            out.add(node.name)
        elif isinstance(node, ast.Assign):
            out |= {t.id for t in node.targets if isinstance(t, ast.Name) and not t.id.startswith("__")}
    return out


# ── те же объекты ───────────────────────────────────────────────────────────

def test_the_old_clock_package_is_the_new_one_with_every_part():
    assert old_timeutil is new_timeutil
    for part in ("awg", "clock", "fmt", "zone"):
        old = importlib.import_module(f"awgbot.util.timeutil.{part}")
        assert old is importlib.import_module(f"awgbot.render.timeutil.{part}"), part
    for name in new_timeutil.__all__:
        assert getattr(old_timeutil, name) is getattr(new_timeutil, name), name


def test_the_old_text_helpers_are_the_new_objects():
    assert old_atoms is new_atoms and old_tail is new_tail
    assert old_textfmt.atoms is new_atoms and old_textfmt.tail is new_tail
    for name in new_textfmt.__all__:
        assert getattr(old_textfmt, name) is getattr(new_textfmt, name), name
    names = _defined(ROOT / "render" / "textfmt" / "base.py")
    assert names, "разбор не нашёл имён"
    for name in sorted(names):
        assert getattr(old_base, name) is getattr(new_base, name), name
    assert set(old_textfmt.__all__) - set(new_textfmt.__all__) == set(STAYED)


def test_the_helpers_that_read_the_installation_stayed_on_the_old_path_only():
    for name in STAYED:
        assert callable(getattr(old_base, name)) and getattr(old_textfmt, name) is getattr(old_base, name)
        assert not hasattr(new_base, name) and not hasattr(new_textfmt, name), name


def test_the_old_address_and_list_link_paths_are_the_new_modules():
    assert old_lanspace is new_lanspace
    assert old_lanspace._space_from is new_lanspace._space_from, "кэш пространства — один"
    for name in old_listlink.__all__:
        assert getattr(old_listlink, name) is getattr(new_listlink, name), name


# ── подмена и вывод ─────────────────────────────────────────────────────────

def test_a_patch_by_the_old_name_reaches_the_new_name_and_the_bot_texts(monkeypatch):
    from awgbot.bot.texts.admin import common as admin_texts
    from awgbot.bot.texts.routing import slots as slot_texts
    assert admin_texts.timeutil is old_timeutil, "тексты бота берут тот же пакет часов"
    assert slot_texts.more_count is old_textfmt.more_count
    at = datetime(2027, 3, 1, 9, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(old_timeutil, "TZ", TZ5)
    monkeypatch.setattr(old_timeutil, "now", lambda: REF)
    assert new_timeutil.TZ is TZ5 and new_timeutil.now() == REF
    assert new_timeutil.fmt_date_ui(at) == moment.fmt_date_ui(at, TZ5, REF)
    monkeypatch.setattr(new_timeutil, "now", lambda: at)
    assert old_timeutil.fmt_date_ui(at) == moment.fmt_date_ui(at, TZ5, at)
    assert old_timeutil.fmt_date_ui(at) != moment.fmt_date_ui(at, TZ5, REF), "год показан по подменённому «сейчас»"


def _samples():
    dev = NS(id=9, name="dev & co", owner_tg_name="", owner_name="own", owner_tg_id=7101, owner_tg_username="",
             holder_tg_name="hold", holder_name="h", holder_tg_id=0, holder_tg_username="")
    at = datetime(2026, 10, 12, 8, 8, 14, tzinfo=timezone.utc)
    return [
        ("fmt_dt_ui", (at,), {"seconds": True}), ("fmt_clock_ui", (at,), {}), ("fmt_refreshed", (at,), {}),
        ("fmt_end_ui", (at + timedelta(days=40),), {}), ("fmt_date_yy", (at,), {}), ("fmt_dt_input", (at,), {}),
        ("iso_dt", ("2026-11-15T01:00:00", "?"), {}), ("iso_date_ui", ("x", "?"), {}),
        ("age_ago", (5400,), {}), ("fmt_remaining", (at + timedelta(days=3, hours=2),), {}),
        ("fmt_ago", (int(REF.timestamp()) - 4000,), {"online": False}), ("fmt_hour_ui", (20,), {}),
        ("to_iso", (at,), {}), ("tz_tail", (at,), {}),
    ], [
        ("deep_link", ("example_bot", "cl-5", "a<b"), {}), ("tree", ([("a", ["b"]), ("c", [])],), {}),
        ("used_of_limit", (3 * 1024 ** 3, 50 * 1024 ** 3), {}), ("addr_codes", ("198.51.100.0/24 & x",), {}),
        ("owner_link", (dev,), {}), ("holder_link", (dev,), {}), ("num", (1234567,), {}),
        ("more", ([f"a{i}" for i in range(15)], 12, True, ("example_bot", "list-x")), {}),
        ("more_link", (3, "example_bot", "p"), {}), ("toast", ("<b>x</b> &amp; " + "y" * 300,), {"html": True}),
        ("screen", ("x y", "s"), {"meta": ("m", None, 0), "lines": ("a", None, ""), "details": "d", "note": "n"}),
    ]


def test_the_old_and_new_paths_give_the_same_output_on_samples(monkeypatch):
    monkeypatch.setattr(new_timeutil, "TZ", TZ5)
    monkeypatch.setattr(new_timeutil, "now", lambda: REF)
    clock_calls, text_calls = _samples()
    for name, args, kw in clock_calls:
        assert getattr(old_timeutil, name)(*args, **kw) == getattr(new_timeutil, name)(*args, **kw), name
    for name, args, kw in text_calls:
        assert getattr(old_textfmt, name)(*args, **kw) == getattr(new_textfmt, name)(*args, **kw), name
    assert old_base.refreshed_link("example_bot", "p", REF) == new_base.refreshed_link("example_bot", "p", REF)
    assert old_base.frac2(1.368) == new_base.frac2(1.368)


def test_the_online_threshold_is_read_from_the_settings_at_call_time(monkeypatch):
    """Правило прежнего слоя (для устройств прямо из базы) читает порог в момент вызова; в общих
    форматтерах ни правила, ни настроек нет."""
    from awgbot.util import handshake
    assert not hasattr(new_timeutil.awg, "settings") and not hasattr(new_timeutil, "handshake_is_online")
    ts = int(REF.timestamp()) - 60
    monkeypatch.setattr(settings, "get_int", lambda key, default: 30)
    assert handshake.is_online(ts, REF) is False
    monkeypatch.setattr(settings, "get_int", lambda key, default: 120)
    assert handshake.is_online(ts, REF) is True


def test_the_address_journal_keeps_its_name(monkeypatch, caplog):
    from awgbot.common import config
    assert new_lanspace.log.name == "awgbot.util.lanspace"
    monkeypatch.setattr(config, "ROUTING_LAN_SPACE", "10.16.0.0/16")
    new_lanspace._space_from.cache_clear()
    with caplog.at_level(logging.WARNING, logger="awgbot.util.lanspace"):
        new_lanspace.space()
    assert [r.name for r in caplog.records] == ["awgbot.util.lanspace"]
    new_lanspace._space_from.cache_clear()


# ── загрузка ────────────────────────────────────────────────────────────────

def _fresh(code: str) -> str:
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT.parent, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_the_render_helpers_load_without_the_installation_or_the_old_layer():
    out = _fresh(
        "import sys, awgbot.render.timeutil as t, awgbot.render.textfmt, awgbot.common.lanspace\n"
        "from awgbot.common import clock\n"
        "print(sorted(m for m in sys.modules if m.startswith(('awgbot.util', 'awgbot.infra', 'awgbot.domain',"
        " 'awgbot.bot', 'awgbot.agent', 'awgbot.common.config', 'awgbot.common.settings', 'aiogram'))))\n"
        "print(hasattr(t.awg, 'settings'), t.TZ == clock.host_zone()[0])\n")
    assert out.splitlines() == ["[]", "False True"], out


def test_the_old_path_binds_the_display_zone_on_import_and_puts_no_settings_in():
    out = _fresh(
        "import awgbot.render.timeutil as t\n"
        "import awgbot.util.timeutil as old\n"
        "from awgbot.common import config\n"
        "print(old is t, t.TZ is config.TZ, hasattr(t.awg, 'settings'))\n")
    assert out == "True True False", out
