"""Меню чатов в паре серверов: гостю, обратно основе и в снимках (часть `ui` пакета, поле `ui`
снимка `rep.bin` и финальной реплики, файл приёма хранилища бота).

Пока следы интерфейса лежали в общей базе, гостю ехали строки меню в реплике (без истории
и снимков списков), снимок гостя нёс всю его базу, а слияние возврата брало таблицу меню
у реплики целиком. Здесь проверяется то же поведение на хранилище бота.

Цена ошибки: на гостевом экземпляре меню рисуется заново — лишнее сообщение каждому
пользователю на каждый переезд, а прежнее меню основы висит с живыми кнопками; после
возврата основа правит меню, которых в чатах давно нет (гость их убрал), и рисует новые.
"""
from __future__ import annotations

import contextlib
import json
import os

import pytest

from awgbot.bot import store as ui_store
from awgbot.common import config, uihand
from awgbot.infra import rsvzone
from awgbot.util import timeutil
from awgbot.util.rsvpkg import bot as pkgbot, seal, vpn as pkgvpn
from tests import pkg4kit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration.test_reserve_guest_adopt import K, _db_bytes, store          # noqa: F401 — приспособление
from tests.integration.test_reserve_package import _tick, clock, paired                # noqa: F401 — приспособления
from tests.integration.test_reserve_return import away, merge_world                      # noqa: F401 — приспособления
from tests.integration.test_rsvopen import LIVE, box                                     # noqa: F401 — приспособление

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["away", "box", "clock", "merge_world", "paired", "store"]

CHAT, OTHER, NEW = 5550001, 5550002, 5550003


def _menu_of(ui: dict, chat: int) -> dict | None:
    return next((r for r in ui["ui_state"] if r["chat_id"] == chat), None)


# ── гостю: часть пакета и процесс открытия ──────────────────────────────────

def test_the_package_carries_the_live_menus_of_the_base_and_no_history(paired, clock):
    paired.db.nav_touch(CHAT, 4241)
    paired.db.nav_touch(CHAT, 4242)
    paired.db.add_content_msg_id(CHAT, 4243)
    paired.db.list_snap_keep(CHAT, "admin", "t", ["a"])
    built = _tick(paired, clock)
    parts = seal.open_parts(bytes.fromhex(built["blob"]), paired.reserve_k())
    assert _menu_of(parts["ui"], CHAT) == {"chat_id": CHAT, "nav_message_id": 4242, "content_msg_ids": "[4243]"}
    assert parts["ui"]["state"] == {}, "история меню и снимки списков гостю прежде не ехали"


def test_without_the_journal_a_menu_change_is_a_new_package_by_the_timer(paired, clock):
    """Без журнала строки меню были в реплике — и в отпечатке пакета: правка меню без других
    правок собирала пакет и по таймеру."""
    assert not paired._pkg_journal(), "контроль: путь без журнала"
    paired.db.nav_touch(CHAT, 1)
    assert paired.reserve_pkg_build(force=False) is not None
    assert paired.reserve_pkg_build(force=False) is None, "без изменений пакет собран снова"
    paired.db.nav_touch(CHAT, 2)
    assert paired.reserve_pkg_build(force=False) is not None, "правка меню не дала нового пакета"


def _write_package(box, ui):
    iface = pkgvpn.build([("awg0", LIVE)], admin=["10.8.1.2"], dns=["10.8.1.1"], upstreams=["198.51.100.53"], tz="")
    parts = pkg4kit.parts(iface, app_guest={"network": {"server_host": "203.0.113.7", "server_port": 51820}})
    if ui is not None:
        parts["ui"] = ui
    box.write_package(parts=parts)


def _guest_store(box) -> ui_store.Store:
    return ui_store.for_base(str(box.run_dir / "data" / "bot.db"))


def _base_ui(tmp_path) -> dict:
    base = ui_store.Store(str(tmp_path / "base-ui.db"))
    base.nav_touch(CHAT, 4242)
    base.add_content_msg_id(CHAT, 4243)
    base.nav_touch(OTHER, 7)
    return base.export()


def test_the_guest_continues_the_menu_of_the_base_instead_of_drawing_a_new_one(box, tmp_path):
    _write_package(box, _base_ui(tmp_path))
    assert box.open(**box.points(1), set_record=False) == 0, box.out
    st = _guest_store(box)
    assert st.nav_touch(CHAT, 4250) == 4242, "гость не знает меню основы — нарисует новое рядом с прежним"
    assert st.pop_content_msg_ids(CHAT) == [4243], "служебные сообщения основы не убрать при возврате в меню"
    assert st.get_nav_message_id(OTHER) == 7
    assert not (box.run_dir / "data" / "ui-in.json").exists(), "файл приёма гостя не забран"


def test_a_snapshot_newer_than_the_package_brings_the_traces_of_the_guest(box, tmp_path):
    _write_package(box, _base_ui(tmp_path))
    guest = ui_store.Store(str(tmp_path / "guest-ui.db"))
    guest.nav_touch(CHAT, 5000)
    guest.list_snap_keep(CHAT, "admin", "t", ["a"])
    snap = seal.snapshot_seal(box.k, {"pkg_gen": 5, "at": "x", "ui": guest.export(full=True)}, box.replica)
    box.var_dir.mkdir(parents=True, exist_ok=True)
    rsvzone.REP_PATH.write_bytes(snap)
    assert box.open(**box.points(1), set_record=False) == 0, box.out
    st = _guest_store(box)
    assert st.get_nav_message_id(CHAT) == 5000 and st.get_nav_message_id(OTHER) is None, \
        "после перезагрузки резерва меню гостя откатились к пакету"
    assert st.export(full=True)["state"] == guest.export(full=True)["state"], "снимки и история гостя потеряны"


def test_a_package_without_the_menu_part_opens_and_the_guest_draws_menus_anew(box):
    _write_package(box, None)
    assert box.open(**box.points(1), set_record=False) == 0, box.out
    assert not (box.run_dir / "data" / "ui-in.json").exists()
    assert _guest_store(box).get_nav_message_id(CHAT) is None


# ── финальная реплика и снимки гостя ────────────────────────────────────────

def test_the_final_replica_carries_the_live_menus_like_the_replica_did(mv):
    svc = mv.svc
    svc.db.nav_touch(CHAT, 4242)
    svc.db.list_snap_keep(CHAT, "admin", "t", ["a"])
    rm.to_step(svc, "release", gen=9)
    snap, _db = seal.snapshot_open(svc.reserve_k(), bytes.fromhex(svc.reserve_release_build()["blob"]))
    assert _menu_of(snap["ui"], CHAT)["nav_message_id"] == 4242 and snap["ui"]["state"] == {}


def test_the_snapshot_of_the_guest_carries_all_its_traces(store):
    st = ui_store.for_base(str(config.DB_PATH))
    st.nav_touch(CHAT, 10)
    st.nav_touch(CHAT, 11)
    st.list_snap_keep(CHAT, "admin", "t", ["a"])
    snap, _db = seal.snapshot_open(K, store.svc.guest_snapshot_bytes())
    assert snap["ui"] == st.export(full=True), "снимок гостя прежде нёс всю его базу — и следы целиком"


def test_adopting_a_snapshot_makes_the_traces_of_the_guest_those_of_the_snapshot(store):
    st = ui_store.for_base(str(config.DB_PATH))
    st.nav_touch(OTHER, 1)                                 # меню из пакета, с которым гость стартовал
    final = ui_store.Store(str(store.tmp / "final-ui.db"))
    final.nav_touch(CHAT, 4242)
    blob = seal.snapshot_seal(K, {"pkg_gen": 3, "at": "2026-10-21T11:00:00+00:00", "ui": final.export()},
                              _db_bytes(store.tmp, "replica"))
    rsvzone.write_private(rsvzone.REP_PATH, blob)
    assert store.svc.guest_adopt_snapshot() is True
    assert st.get_nav_message_id(CHAT) == 4242 and st.get_nav_message_id(OTHER) is None, \
        "база подменена снимком, а меню остались прежними"


def test_a_snapshot_without_traces_leaves_the_store_of_the_guest_alone(store):
    st = ui_store.for_base(str(config.DB_PATH))
    st.nav_touch(OTHER, 1)
    blob = seal.snapshot_seal(K, {"pkg_gen": 3, "at": "2026-10-21T11:00:00+00:00"}, _db_bytes(store.tmp, "replica"))
    rsvzone.write_private(rsvzone.REP_PATH, blob)
    assert store.svc.guest_adopt_snapshot() is True
    assert not (store.run / "data" / "ui-in.json").exists() and st.get_nav_message_id(OTHER) == 1


# ── обратно основе: слияние возврата ────────────────────────────────────────

def _guest_snapshot(svc, ui: dict | None, gen: int = 7) -> bytes:
    meta = {"pkg_gen": gen, "at": timeutil.now_iso(), **({"ui": ui} if ui is not None else {})}
    return seal.snapshot_seal(svc.reserve_k(), meta, pkgbot.replica(svc.db.path))


def _guest_ui(tmp_path) -> dict:
    guest = ui_store.Store(str(tmp_path / "guest-ui.db"))
    guest.nav_touch(CHAT, 77)
    guest.add_content_msg_id(CHAT, 78)
    guest.nav_touch(NEW, 88)
    guest.list_snap_keep(CHAT, "admin", "t", ["a"])
    return guest.export(full=True)


@pytest.mark.jrn_raw("слияние при возврате прежним путём пишет живую базу сырым соединением")
def test_the_return_takes_the_menus_of_the_guest_whole_and_keeps_the_history_of_the_base(merge_world, tmp_path):
    svc = merge_world.svc
    base = ui_store.for_base(svc._db_path())
    base.nav_touch(CHAT, 10)
    base.nav_touch(OTHER, 20)
    base.add_content_msg_id(OTHER, 21)
    before = base.export(full=True)["state"]
    assert svc.reserve_released_in(_guest_snapshot(svc, _guest_ui(tmp_path))) == [("restart",)]
    assert base.get_nav_message_id(CHAT) == 77 and base.get_nav_message_id(NEW) == 88
    assert base.get_nav_message_id(OTHER) is None and base.pop_content_msg_ids(OTHER) == [], \
        "меню чата, которого у гостя уже нет, осталось основе"
    assert base.pop_content_msg_ids(CHAT) == [78]
    assert base.export(full=True)["state"] == before, "история меню и снимки основы сменились гостевыми"


@pytest.mark.jrn_raw("слияние при возврате прежним путём пишет живую базу сырым соединением")
def test_a_snapshot_without_traces_leaves_the_menus_of_the_base(merge_world):
    svc = merge_world.svc
    base = ui_store.for_base(svc._db_path())
    base.nav_touch(CHAT, 10)
    assert svc.reserve_released_in(_guest_snapshot(svc, None)) == [("restart",)]
    assert not os.path.exists(base.intake_path) and base.get_nav_message_id(CHAT) == 10


@pytest.mark.jrn_raw("слияние при возврате прежним путём пишет живую базу сырым соединением")
def test_a_repeated_back_after_the_merge_hands_the_same_menus_again(merge_world, tmp_path):
    """Слияние легло, а приём меню мог не успеть до краха: повтор того же эпизода (реплика уже
    слита) передаёт меню снова — тот же приём даёт то же меню."""
    svc = merge_world.svc
    ui = _guest_ui(tmp_path)
    assert svc.reserve_released_in(_guest_snapshot(svc, ui)) == [("restart",)]
    with contextlib.suppress(FileNotFoundError):
        os.unlink(ui_store.for_base(svc._db_path()).intake_path)   # крах до приёма: файл не забран
    svc._out_step("back_req", 300)
    assert svc.reserve_released_in(_guest_snapshot(svc, ui)) == [("restart",)]
    intake = json.loads(open(ui_store.for_base(svc._db_path()).intake_path, encoding="utf-8").read())
    assert intake["scope"] == uihand.MENUS and intake["ui_state"] == ui["ui_state"] and intake["state"] == {}
    assert ui_store.for_base(svc._db_path()).get_nav_message_id(CHAT) == 77
