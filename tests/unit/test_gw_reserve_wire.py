"""Сторона резерва на шлюзе — модулями агента (`agent/gw/reserve`, выход в Telegram через
резерв — `agent/channels/telegram/gwvia`), прежние пути `domain/gateway/reserve/*` собирают
из их функций прежние классы-примеси и отдают тот же объект модуля.

Цена ошибки: прежний путь — копия модуля, а не он сам, — подмена `time`, `PIN_PATH`,
`_dns_probe` на прежнем пути в тестах и на стенде не доходит до тела; голосующий без
частей класса (раздел документа, диск, взгляд) — «нет атрибута» в первом такте
голосующего стенда; свойство-окно в память, поставленное методом, — `_gw_qvoters.clear()`
падает; два замка reserve.json вместо одного — гонка такта и слов резерва; отметка
«резерв на связи», которую пишет исполнитель гостевого канала прямо в память сервисов,
не видна панели; имя журнала перерезолва аплинка сменилось — фильтры журнала молчат.
"""
from __future__ import annotations

import ast
import importlib
import inspect
import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
LEGACY = ROOT / "awgbot" / "domain" / "gateway" / "reserve"
PARTS = ("notes", "quorum", "quorum_disk", "quorum_doc", "quorum_view", "record", "store", "uplink", "vote",
         "watch", "tgvia")


def _moved() -> list[tuple[str, str]]:
    """(прежний путь модуля, путь модуля агента) — по файлам сборки прежнего пути."""
    out = []
    for path in sorted(LEGACY.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "sys.modules[__name__] = _m" not in text:
            continue
        imp = next(n for n in ast.parse(text).body if isinstance(n, ast.ImportFrom) and n.names[0].asname == "_m")
        out.append((".".join(path.relative_to(ROOT).with_suffix("").parts), f"{imp.module}.{imp.names[0].name}"))
    return out


MOVED = _moved()


def test_every_part_of_the_gateway_reserve_is_moved():
    assert sorted(old.rsplit(".", 1)[1] for old, _new in MOVED) == sorted(PARTS)


@pytest.mark.parametrize("old,new", MOVED)
def test_the_previous_path_is_the_same_module_object(old, new):
    assert importlib.import_module(old) is importlib.import_module(new)


@pytest.mark.parametrize("old,new", MOVED)
def test_no_neighbour_name_is_left_a_stub(old, new):
    module = importlib.import_module(old)
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    stubs = [n.target.id for n in tree.body
             if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and isinstance(n.annotation, ast.Name)
             and n.annotation.id == "Any" and isinstance(n.value, ast.Constant) and n.value.value is None]
    assert [name for name in stubs if getattr(module, name) is None] == [], f"{new}: имена соседей остались заглушками"


def test_the_voter_class_keeps_its_parts_as_bases():
    from awgbot.domain.gateway.reserve import quorum, quorum_disk, quorum_doc, quorum_view
    cls = quorum.GatewayQuorumMixin
    assert cls.__bases__ == (quorum_doc.GatewayQuorumDocMixin, quorum_disk.GatewayQuorumDiskMixin,
                             quorum_view.GatewayQuorumViewMixin)
    assert vars(cls)["quorum_tick"] is quorum.quorum_tick, "метод — сама функция модуля, в словаре класса"
    assert isinstance(vars(cls)["_gw_qvoters"], property) and vars(cls)["_QUO_STORE"] == quorum.STORE_PATH
    assert "quorum_section" not in vars(cls) and cls.quorum_section is quorum_doc.quorum_section


def test_the_lab_voter_is_built_from_the_previous_path(tmp_path):
    from tests.lab import gwnode
    gw = gwnode.make_gateway(tmp_path, 1)
    assert gw.quorum_panel_view() == {} and gw.quorum_snapshot() is None, "раздела нет — голосующий молчит"
    assert gw._gw_qvoters is gw.__dict__["_gw_qvoters"]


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


def test_the_memory_windows_are_properties_over_the_services_dict(svc):
    from awgbot.domain.gateway import GatewayServices
    for name in ("_gw_qvoters", "_rsv_lv_reserve"):
        assert isinstance(inspect.getattr_static(GatewayServices, name), property), name
        assert getattr(svc, name) is svc.__dict__[name], f"{name}: память — в словаре объекта сервисов"


def test_the_reserve_online_mark_written_into_the_services_dict_reaches_the_panel(svc):
    svc._QUO_STORE.write_text(json.dumps({"l": "a"}), encoding="utf-8")
    assert svc.quorum_panel_view()["reserve_online"] is False
    svc.__dict__["_quo_reserve_online"] = True                     # так пишет исполнитель гостевого канала
    assert svc.quorum_panel_view()["reserve_online"] is True


def test_one_lock_guards_both_files_on_every_path():
    from awgbot.domain.gateway.reserve import notes, quorum, quorum_disk, quorum_doc, store, tgvia
    assert all(m.STORE_LOCK is store.STORE_LOCK for m in (notes, quorum, quorum_disk, quorum_doc, tgvia))
    assert tgvia._write is store._write


def test_the_names_from_the_previous_layer_are_the_same_objects():
    from awgbot.domain.gateway import base
    from awgbot.domain.gateway.reserve import notes, quorum, store, tgvia, uplink
    from awgbot.domain.services import Notification
    from awgbot.infra.nftguard import common
    assert notes.Notification is Notification
    assert store.TG_OUT4 is common.TG_OUT4, "кортеж сетей — значение, а не посредник"
    assert tgvia.uplink.reresolve_now is uplink.reresolve_now
    assert quorum.log is base.log and tgvia.log is base.log


def test_the_uplink_log_keeps_its_name():
    from awgbot.domain.gateway.reserve import uplink
    assert uplink.log.name == "awgbot.domain.gateway.reserve.uplink"
