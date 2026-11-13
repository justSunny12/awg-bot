"""Сторона резерва на шлюзе — объект агента шлюза (`agent/gw/reserve/ops.GwReserve`): части
лежат функциями над своим классом, хост и соседи — порты конструктора, память процесса — поля
объекта; экземпляр создаёт сборка агента шлюза. Прежний слой держит две таблицы: прежние пути
модулей (тот же объект модуля) и имена, на которые объект сервисов по-прежнему отвечает.

Цена ошибки: функция части, не собранная в класс, — «нет атрибута» в первом такте у людей;
имя соседа, оставшееся пустым именем модуля, — отказ на первом вызове без прежнего слоя;
прежний путь — копия модуля, а не он сам, — подмена `time`, `PIN_PATH` в тестах и на стенде не
доходит до тела; память, оставшаяся в словаре объекта сервисов, — отметка «резерв на связи»
исполнителя гостевого канала не видна панели и такту голосующего; порт хоста, взятый значением
при сборке вместо обращения, — подмена обвязки на стенде мимо тела; два замка reserve.json
вместо одного — гонка такта и слов резерва; имя журнала перерезолва аплинка сменилось — фильтры
журнала молчат.
"""
from __future__ import annotations

import ast
import importlib
import json
from pathlib import Path

import pytest

from awgbot.agent.gw.reserve import (notes, quorum, quorum_disk, quorum_doc, quorum_view, record, section, uplink,
                                     vote, watch)
from awgbot.agent.gw.reserve.ops import GwReserve
from tests import gwrsvkit

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "awgbot" / "agent" / "gw" / "reserve"
PARTS = (notes, quorum, quorum_disk, quorum_doc, quorum_view, record, section, uplink, vote, watch)


def _trees() -> dict[str, ast.Module]:
    return {p.name: ast.parse(p.read_text(encoding="utf-8")) for p in sorted(PACKAGE.glob("*.py"))}


def _over_self(tree: ast.Module) -> list[ast.FunctionDef]:
    return [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.args.args and n.args.args[0].arg == "self"]


# ── класс собран из функций частей ──────────────────────────────────────────

def test_every_function_over_self_is_a_method_of_the_side():
    bound = {id(v) for v in vars(GwReserve).values()}
    lost = [f"{name}: {fn.name}" for name, tree in _trees().items() for fn in _over_self(tree)
            if id(getattr(importlib.import_module(f"awgbot.agent.gw.reserve.{name[:-3]}"), fn.name)) not in bound]
    assert lost == [], "функция части не собрана в класс стороны резерва — строка в ops.py"


def test_every_function_over_self_names_the_side_as_its_self():
    foreign = [f"{name}: {fn.name}" for name, tree in _trees().items() for fn in _over_self(tree)
               if not (isinstance(fn.args.args[0].annotation, ast.Constant)
                       and fn.args.args[0].annotation.value == "GwReserve")]
    assert foreign == [], "функция над `self` без класса стороны резерва исполняется на чужом объекте"


def test_no_name_is_put_into_the_parts_from_outside_and_no_memory_lives_in_a_dict():
    for name, tree in _trees().items():
        stubs = [n.target.id for n in tree.body
                 if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)
                 and isinstance(n.value, ast.Constant) and n.value.value is None
                 and isinstance(n.annotation, ast.Name) and n.annotation.id == "Any"]
        assert stubs == [], f"{name}: имена, вписываемые снаружи"
        assert not [n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == "__dict__"], \
            f"{name}: память в словаре объекта"


def test_a_method_is_the_function_of_its_part():
    assert vars(GwReserve)["quorum_tick"] is quorum.quorum_tick
    assert vars(GwReserve)["reserve_apply"] is section.reserve_apply
    assert vars(GwReserve)["uplink_reresolve"] is uplink.reresolve and vars(GwReserve)["record_points_to"] is record.points_to
    assert GwReserve._RSV_STORE == section.STORE_PATH and GwReserve._QUO_STORE == quorum_doc.STORE_PATH


def test_the_side_stands_without_the_previous_layer_object(tmp_path):
    side = gwrsvkit.side(rsv_store=tmp_path / "reserve.json", quo_store=tmp_path / "quorum.json")
    assert side.reserve_section() == {} and side.reserve_snapshot() is None and side.reserve_panel_view() == {}
    assert side.quorum_panel_view() == {} and side.quorum_snapshot() is None and side.quorum_tick() == []
    assert side.reserve_watch_tick() == [], "раздела нет — наблюдатель молчит"


def test_two_sides_do_not_share_memory(tmp_path):
    a, b = gwrsvkit.side(), gwrsvkit.side()
    a.reserve_guest_online(True)
    a.reserve_guest_session_opened()
    a._gw_qvoters["awgqah"] = object()
    assert (b._quo_reserve_online, b._quo_guest_session, b._gw_qvoters) == (False, None, {})


def test_the_lab_voter_is_the_side(tmp_path):
    from tests.lab import gwnode
    gw = gwnode.make_gateway(tmp_path, 1)
    assert isinstance(gw, GwReserve)
    assert gw.quorum_panel_view() == {} and gw.quorum_snapshot() is None, "раздела нет — голосующий молчит"
    assert gw.reserve_section()["slot"] == 1 and gw.quorum_my_node() == "", "раздел reserve стенда — из документа основы"


# ── сборка агента шлюза и прежний объект ────────────────────────────────────

@pytest.fixture()
def svc(tmp_path):
    from awgbot.domain.gateway import GatewayServices
    from awgbot.infra.db import Database
    d = Database(tmp_path / "gw.db")
    d.init_schema()
    s = GatewayServices(d)
    s._RSV_STORE = tmp_path / "reserve.json"
    s._QUO_STORE = tmp_path / "quorum.json"
    return s


def test_the_gateway_agent_builds_the_side_over_its_event_queue(svc):
    side = svc.agent.reserve
    assert isinstance(side, GwReserve) and side.events is svc.agent.events
    assert side._RSV_STORE.name == "reserve.json", "путь файла, названный объекту сервисов, — у стороны"


def test_the_forwarded_names_are_exactly_what_the_side_has(svc):
    from awgbot.domain.gateway import reserve as legacy
    side = svc.agent.reserve
    own = {n for n in vars(GwReserve) if not n.startswith("__")} | {n for n in vars(side) if n not in ("p", "events")}
    assert set(legacy.FORWARDED) == own, "перечень переадресаций разошёлся с классом стороны резерва"
    assert len(legacy.FORWARDED) == len(set(legacy.FORWARDED))


def test_a_forwarded_name_reads_and_writes_the_side(svc):
    side = svc.agent.reserve
    assert svc._gw_qvoters is side._gw_qvoters and svc._rsv_lv_reserve is side._rsv_lv_reserve
    assert svc.quorum_tick.__self__ is side and svc.reserve_apply.__func__ is section.reserve_apply
    svc._quo_guest_session = 5
    assert side._quo_guest_session == 5
    assert not [k for k in vars(svc) if k.startswith(("_quo_", "_rsv_", "_gw_q"))], "память стороны — в словаре сервисов"


def test_a_step_replaced_on_the_services_object_reaches_the_body(svc, monkeypatch):
    svc._RSV_STORE.write_text(json.dumps({"conf": "DUMMY", "state": "idle", "reserve_state": "serving",
                                          "record": "vpn.example.org", "peer_host": "198.51.100.7"}), encoding="utf-8")
    asked = []
    monkeypatch.setattr(svc, "reserve_record_fact", lambda: asked.append(1) or None)
    from awgbot.infra.gwguard import rsv
    monkeypatch.setattr(rsv, "is_open", lambda: False)
    assert svc.reserve_forward_decide() == [] and asked == [1], "подмена шага на объекте сервисов не дошла до тела"


def test_the_guest_channel_marks_reach_the_panel_and_the_voter(svc):
    svc._QUO_STORE.write_text(json.dumps({"l": "a"}), encoding="utf-8")
    assert svc.quorum_panel_view()["reserve_online"] is False
    svc.reserve_guest_online(True)                                 # так говорит исполнитель гостевого канала
    svc.reserve_guest_session_opened()
    svc.reserve_guest_session_opened()
    assert svc.quorum_panel_view()["reserve_online"] is True
    assert svc.agent.reserve._quo_guest_session == 2


def test_the_neighbour_tick_is_taken_from_the_services_object_at_the_call(svc, monkeypatch):
    svc._RSV_STORE.write_text(json.dumps({"conf": "DUMMY"}), encoding="utf-8")
    from awgbot.infra.gwguard import rsv
    monkeypatch.setattr(rsv, "present", lambda: True)
    monkeypatch.setattr(rsv, "is_open", lambda: False)
    monkeypatch.setattr(rsv, "counters", lambda: (1, 1))
    monkeypatch.setattr(svc, "reserve_tgvia_tick", lambda now=None: [("tg", "on")])
    assert ("tg", "on") in svc.reserve_watch_tick(now=1000.0), "такт обхода Telegram, подменённый на экземпляре, не позван"


def test_a_failing_neighbour_tick_is_logged_by_its_name_and_does_not_stop_the_tick(svc, monkeypatch, caplog):
    svc._RSV_STORE.write_text(json.dumps({"conf": "DUMMY"}), encoding="utf-8")
    from awgbot.infra.gwguard import rsv
    monkeypatch.setattr(rsv, "present", lambda: True)
    monkeypatch.setattr(rsv, "is_open", lambda: False)
    monkeypatch.setattr(rsv, "counters", lambda: (1, 1))

    def broken(cur, now):
        raise RuntimeError("DUMMY: обход не посчитался")
    monkeypatch.setattr(svc, "_reresolve_tick", broken)            # первый шаг настоящего такта соседа
    with caplog.at_level("INFO", logger="awgbot.gateway"):
        assert svc.reserve_watch_tick(now=1000.0) == []
    said = [r.getMessage() for r in caplog.records if "обход не посчитался" in r.getMessage()]
    assert said == ["reserve: reserve_tgvia_tick: DUMMY: обход не посчитался"], said


def test_the_host_ports_are_taken_at_the_call(svc, monkeypatch):
    import types

    from awgbot import infra
    from awgbot.infra import quoprobe  # noqa: F401 — модуль загружен: подменяется он целиком
    fake = types.SimpleNamespace(port=lambda: 4321)
    monkeypatch.setattr(infra, "quoprobe", fake)
    assert svc.agent.reserve._conf_addrs("", {})["port"] == 4321, "зонды — значением при сборке, а не при обращении"


def test_the_ports_of_the_previous_layer_are_its_own_objects(svc):
    from awgbot.infra.gwguard import rsv
    from awgbot.infra.nftguard import common
    from awgbot.util import jsonfile, nets
    p = svc.agent.reserve.p
    assert p.link is rsv and p.files is jsonfile and p.names is nets
    assert p.tg_nets is common.TG_OUT4, "кортеж сетей — значение, а не посредник"
    assert p.tgvia is svc


# ── прежние пути модулей ────────────────────────────────────────────────────

def test_every_previous_path_is_the_same_module_object():
    from awgbot.domain.gateway import reserve as legacy
    assert sorted(legacy.SAME) == sorted(["notes", "quorum", "quorum_disk", "quorum_doc", "quorum_view", "record",
                                          "store", "uplink", "vote", "watch"])
    for old, module in legacy.SAME.items():
        assert importlib.import_module(f"awgbot.domain.gateway.reserve.{old}") is module, old
        assert getattr(legacy, old) is module, old
    assert legacy.SAME["store"] is section and set(legacy.SAME.values()) == set(PARTS)


def test_the_bypass_part_is_still_wired_by_the_previous_path():
    from awgbot.agent.channels.telegram.gwvia import tgvia as body
    from awgbot.domain.gateway import GatewayServices
    from awgbot.domain.gateway.reserve import tgvia
    assert tgvia is body and GatewayServices.reserve_tgvia_tick is body.reserve_tgvia_tick
    assert tgvia._thread_of is section._thread_of
    assert tgvia.uplink.HANDSHAKE_STALE == uplink.HANDSHAKE_STALE


def test_the_bypass_part_writes_the_section_the_same_way(tmp_path):
    from awgbot.domain.gateway.reserve import tgvia
    p = tmp_path / "reserve.json"
    tgvia._write({"tg_via": True}, p)
    assert gwrsvkit.side()._read(p) == {"tg_via": True} and (p.stat().st_mode & 0o777) == 0o600


def test_one_lock_guards_both_files_on_every_path():
    from awgbot.domain.gateway.reserve import tgvia
    assert all(m.STORE_LOCK is section.STORE_LOCK for m in (notes, quorum, quorum_disk, quorum_doc, tgvia))


def test_the_logs_keep_their_names():
    from awgbot.domain.gateway import base
    from awgbot.domain.gateway.reserve import tgvia
    assert quorum.log is base.log and tgvia.log is base.log and notes.log is base.log and section.log is base.log
    assert uplink.log.name == "awgbot.domain.gateway.reserve.uplink"
