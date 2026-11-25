"""Служба AWG сервера: живость по такту `peers.alive`, «🔄 Обновить», перезапуск; замечания при запуске; правила
операций и перечень `SERVED`.

Цена ошибки: молчание службы хоста показывается как «AWG лежит» на главной у всех пользователей; простой
сказан каждый такт или не сказан вовсе; после финала переезда погашенный прежний интерфейс даёт ложную тревогу;
перезапуск интерфейса из чата открыт пользователю; гость регистрирует операции, которых служба хоста зоны не
даёт.
"""
from __future__ import annotations

from awgbot.agent.access.model import ADMINS, HANDS, ON_HOST
from awgbot.agent.peers import api as peers_api
from tests5.kit import refused
from tests5.net._rules import Want, problems

from . import _make
from ._make import MAIN

TICK = "peers.alive"
DOWN, UP, STAYED = "evt_interface_service_down", "evt_interface_service_up", "evt_interface_service_stayed_down"


def test_alive_before_any_measurement_is_not_known(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    got = st.api.alive()
    assert got.ok is None and got.at is None, "живость выдумана до замера"


def test_the_tick_measures_and_alive_answers_from_it_without_the_host(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    st.tick(TICK)
    before = len(ports.scene.journal)
    got = st.api.alive()
    assert got.ok is True and got.at is not None
    assert len(ports.scene.journal) == before, "строка главной ходит к службе хоста"


def test_a_fall_and_a_rise_are_one_event_each(tmp_path):
    box = _make.main_box()
    st, ports = _make.peers_stand(tmp_path, box)
    st.tick(TICK)
    box.up = False
    st.tick(TICK)
    st.tick(TICK)
    box.up = True
    st.tick(TICK)
    kinds = [k for k, _ in st.events.kinds()]
    assert kinds == [DOWN, UP], "падение и подъём сказаны не по разу"


def test_a_silent_host_service_is_not_awg_down(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    st.tick(TICK)
    for op in ("iface.names", "iface.show", "iface.live_addrs", "iface.handshake", "unit.iface_state"):
        ports.scene.refuse(op, "unavailable", "absent")
    st.tick(TICK)
    assert st.events.kinds() == [], "молчание службы хоста названо падением AWG"
    assert st.api.alive().ok is True, "молчание службы хоста стёрло прежний замер"


def test_a_long_downtime_is_told_once_loud_by_default(tmp_path):
    box = _make.main_box()
    st, ports = _make.peers_stand(tmp_path, box, settings={"app.monitoring.service_failure_alert_minutes": 5})
    st.tick(TICK)
    box.up = False
    st.tick(TICK)
    st.clock.shift(minutes=6)
    st.tick(TICK)
    st.clock.shift(minutes=6)
    st.tick(TICK)
    stayed = st.events.of(STAYED)
    assert [e.variant for e in stayed] == ["loud"], "простой сказан не один раз или не со звуком"
    assert stayed[0].fields["minutes"] >= 5


def test_the_downtime_alarm_is_calm_when_the_setting_says_so(tmp_path):
    box = _make.main_box()
    st, ports = _make.peers_stand(tmp_path, box, settings={"app.monitoring.service_failure_alert_loud": False})
    st.tick(TICK)
    box.up = False
    st.tick(TICK)
    st.clock.shift(minutes=6)
    st.tick(TICK)
    assert [e.variant for e in st.events.of(STAYED)] == ["calm"]


def test_while_a_restart_is_pending_the_server_is_alive_without_a_measurement(tmp_path):
    box = _make.main_box(up=False)
    st, ports = _make.peers_stand(tmp_path, box)
    ports.window.reset("restart_pending").answer("restart_pending", True)
    st.tick(TICK)
    assert st.api.alive().ok is True and st.events.kinds() == [], "погашенный прежний интерфейс дал ложную тревогу"
    assert ports.scene.journal == [], "замер шёл, хотя переезд ждёт перезапуска"


def test_refresh_writes_the_measurement_without_the_jump_words(tmp_path):
    box = _make.main_box()
    st, ports = _make.peers_stand(tmp_path, box)
    st.tick(TICK)
    box.up = False
    got = st.api.alive_refresh()
    assert got.ok is False and st.api.alive().ok is False, "«🔄 Обновить» не записал замер"
    assert st.events.kinds() == [], "«🔄 Обновить» сказал «упала»: скачок — дело такта"


def test_restart_restarts_the_main_interface(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    ports.scene.host.answer("iface.restart", None)
    st.api.restart()
    assert ports.scene.host.calls_of("iface.restart") == [{"iface": MAIN}]


def test_a_refused_restart_is_the_common_form(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    ports.scene.host.refuse("iface.restart", "failed", why="exit", detail="DUMMY")
    e = refused(st.api.restart)
    assert e.name == "unavailable" and e.data.get("op") == "iface.restart"


# ── замечания при запуске ────────────────────────────────────────────────────

def test_remarks_name_autostart_off_silence_and_an_unreadable_conf(tmp_path):
    st, ports = _make.peers_stand(tmp_path, _make.main_box(enabled=False, up=False, unreadable=True))
    codes = {r.code for r in st.remarks()}
    assert {"autostart_off", "silent", "conf_unreadable"} <= codes, f"замечания не названы: {codes}"
    assert all(r.data.get("iface") == MAIN for r in st.remarks() if r.code in ("autostart_off", "silent"))


def test_a_healthy_interface_has_no_remarks(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    assert list(st.remarks()) == [], "замечание при исправном интерфейсе"


def test_the_order_of_remarks_is_fixed_by_rank(tmp_path):
    st, _ = _make.peers_stand(tmp_path, _make.main_box(enabled=False, up=False, unreadable=True))
    rank = {r.code: r.rank for r in st.remarks()}
    assert rank["autostart_off"] < rank["silent"] < rank["conf_unreadable"], \
        "порядок строк замечаний сервера сменился"


# ── правила ──────────────────────────────────────────────────────────────────

WANT = {
    "alive": Want("read", HANDS),
    "alive_refresh": Want("act", ADMINS, ON_HOST),
    "restart": Want("act", ADMINS, ON_HOST),
    **{op: Want("read") for op in ("ifaces", "occupied", "addrs", "heads", "show", "live_addrs", "link_live")},
    "params": Want("read", secret=True),
    "package_image": Want("read", secret=True),
    **{op: Want("act") for op in ("addr_put", "addr_drop", "iface_define", "iface_promote", "iface_retire", "put",
                                  "drop", "sweep", "probe_put", "link_allowed_put")},
}


def test_every_operation_has_the_rule_named_by_the_contract():
    assert problems("peers", peers_api.Api, WANT) == []


def test_each_role_serves_exactly_its_operations():
    service = frozenset({"alive", "alive_refresh", "restart"})
    ifaces = frozenset(WANT) - service
    assert peers_api.SERVED == {
        "server": ifaces | service,
        "gateway": service,
        "guest": (ifaces - {"iface_define", "iface_promote", "iface_retire", "package_image", "probe_put"})
                 | {"alive", "alive_refresh"},
    }, "роль исполняет не то: гостю — без перезапуска, без заведения интерфейсов и без кладки пиров-зондов"


def test_probe_peers_are_put_by_the_server_only():
    """Цена ошибки: гость кладёт пир-зонд своей кладкой поверх того, что приехал ему пакетом резерва."""
    assert "probe_put" in peers_api.SERVED["server"]
    assert "probe_put" not in peers_api.SERVED["guest"] and "probe_put" not in peers_api.SERVED["gateway"]
    assert {"put", "drop", "sweep"} <= peers_api.SERVED["guest"], "вместе с кладкой зондов ушла кладка устройств"
