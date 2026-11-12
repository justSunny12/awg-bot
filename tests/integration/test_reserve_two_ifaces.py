"""Оба интерфейса основы в зоне резерва (основа в окне переезда профилей):
процесс открытия (tools/rsvopen.py) отдаёт второй интерфейс core параметрами
(`take(extras=[clone_of(…)])`), core кладёт его конфиг в хранилище гостя до
прогона `--take` и называет его скрипту (GUEST_EXTRA — только имя и адрес);
процесс пишет список клонов в шаг `clone_up` и делает второй интерфейс
интерфейсом переезда в app.yaml гостя; счётчики трафика гостя — сумма по
всем клонам.

Окружение процесса открытия — `Box` из test_rsvopen (скрипт зоны и DNS
подменены); где важно, что кладёт core, — настоящий `rsvzone.take` поверх
core прежнего процесса (`core_inproc`, подставной хост); счётчики — у него же,
в подставном пространстве зоны (`ZoneNet`).

Цена ошибки: второго конфига нет в хранилище — скрипт не поднимет клон, и
устройства, уже переведённые на новый интерфейс, без VPN всё время переезда;
без интерфейса переезда в app.yaml гость не ведёт устройства второго
интерфейса (не создаёт, не удаляет их пиры); ключи переезда в app.yaml при
одном интерфейсе — гость ищет несуществующий интерфейс; счётчики только
первого клона — трафик переехавших устройств пропадает из учёта.
"""
from __future__ import annotations

import types

import pytest
import yaml

from awgbot.common import config
from awgbot.core.os.host import Done
from awgbot.core.zone import ops as Z
from awgbot.infra import rsvzone
from awgbot.proto.errors import ApiError
from awgbot.util.rsvpkg import seal, vpn as pkgvpn
from tests.integration.test_rsvopen import LIVE, TOKEN, Box, _b64
from tests.unit.test_rsvzone import IFACE, ZONE_SCRIPT, take, zone_runs

pytestmark = pytest.mark.integration

_REAL_TAKE = rsvzone.take

LIVE2 = (LIVE.replace(f"PrivateKey = {_b64(1)}", f"PrivateKey = {_b64(3)}").replace("10.8.1.1/24", "10.8.7.1/24")
         .replace("ListenPort = 51820", "ListenPort = 51821").replace("10.8.1.2/32", "10.8.7.2/32")
         .replace(f"PublicKey = {_b64(2)}", f"PublicKey = {_b64(4)}"))


def _package(box: Box, ifaces) -> None:
    """Пакет с интерфейсами `ifaces` — как Box.write_package, но с выбором частей VPN."""
    vpn = pkgvpn.build(ifaces, admin=["10.8.1.2"], dns=["10.8.1.1"], upstreams=["198.51.100.53"], tz="Asia/Yekaterinburg")
    bot_part = {"conf": {"app": {"client_config": {"server_name": "Альфа"}}},
                "app_guest": {"network": {"server_host": "203.0.113.7", "server_port": 51820}},
                "env": {"BOT_TOKEN": TOKEN, "ADMIN_ID": 77}}
    blob = seal.seal({"vpn": vpn, "bot": bot_part}, k=box.k, m=box.m, pkg_gen=5, m_gen=box.m_gen, dns=None,
                     blobs={seal.DB_PART: box.replica})
    path = config.DATA_DIR / "reserve" / "guest.pkg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)


@pytest.fixture()
def box(tmp_path, monkeypatch, capsys):
    return Box(tmp_path, monkeypatch, capsys)


@pytest.fixture()
def real_take(box, core_inproc, monkeypatch):
    """Настоящий `rsvzone.take` поверх core (хранилище и скрипт — на подставном
    хосте core) вместо подмены Box; `calls` — аргументы вызовов процесса открытия."""
    calls = []

    def take(clone, **kw):
        calls.append((clone, kw))
        return _REAL_TAKE(clone, **kw)
    monkeypatch.setattr(rsvzone, "take", take)
    core_inproc.take_calls = calls
    return core_inproc


def _awg_writes(core) -> list:
    # в хранилище гостя служба хоста кладёт закладкой (`place`); общий ключ сервера рядом — не конфиг клона
    return [e for e in core.host.events if e.kind == "place" and e.path.startswith(f"{Z.RUN_DIR}/awg/")
            and e.path.endswith(".conf")]


def _take_run(core):
    runs = [e for e in zone_runs(core) if e.argv[1] == "--take"]
    assert len(runs) == 1, [e.argv for e in zone_runs(core)]
    return runs[0]


def test_two_interfaces_give_two_configs_in_the_store_before_the_take(box, real_take):
    _package(box, [("awg0", LIVE), ("awg1", LIVE2)])
    assert box.open(k=box.k.hex()) == 0, box.out
    ((clone, kw),) = real_take.take_calls
    assert (clone.name, clone.addr) == ("awg0", "10.8.1.1/24"), "первым должен идти основной интерфейс AWG"
    assert [(x.name, x.addr) for x in kw["extras"]] == [("awg1", "10.8.7.1/24")], kw
    path = f"{Z.RUN_DIR}/awg/awg1.conf"
    order = [(e.kind, e.path or e.argv[1]) for e in real_take.host.events if e.kind in ("place", "run")
             and (e.path == path or e.argv[:1] == (ZONE_SCRIPT,))]
    assert order == [("place", path), ("run", "--take")], f"конфига второго интерфейса не было к вызову скрипта: {order}"
    conf = real_take.host.files[path].data.decode()
    assert f"PrivateKey = {_b64(3)}" in conf and "ListenPort = 51821" in conf and "AllowedIPs = 10.8.7.2/32" in conf, conf
    assert f"PrivateKey = {_b64(1)}" not in conf, "в конфиг второго интерфейса попал ключ первого"
    assert real_take.host.files[path].mode == 0o600, "конфиг с ключом основы не 0600"
    assert _take_run(real_take).env["GUEST_EXTRA"] == "awg1=10.8.7.1/24"


def test_the_clone_up_step_names_both_clones(box):
    _package(box, [("awg0", LIVE), ("awg1", LIVE2)])
    seen = []
    real = rsvzone.open_status_write
    box.mp.setattr(rsvzone, "open_status_write", lambda step, **f: (seen.append((step, dict(f))), real(step, **f)))
    assert box.open(k=box.k.hex()) == 0, box.out
    up = [f for s, f in seen if s == "clone_up"]
    assert up and up[0].get("ifaces") == "awg0,awg1" and up[0].get("iface") == "awg0", seen


def test_the_guest_app_yaml_makes_the_second_interface_the_migration_one(box):
    _package(box, [("awg0", LIVE), ("awg1", LIVE2)])
    assert box.open(k=box.k.hex()) == 0, box.out
    app = yaml.safe_load((box.run_dir / "conf" / "app.yaml").read_text())
    assert app["awg"]["interface"] == "awg0"
    assert (app["awg"].get("migration_interface"), app["awg"].get("migration_subnet_prefix")) == ("awg1", "10.8.7"), app["awg"]


def test_one_interface_gives_no_extra_and_no_migration_keys(box, real_take):
    _package(box, [("awg0", LIVE)])
    assert box.open(k=box.k.hex()) == 0, box.out
    ((_clone, kw),) = real_take.take_calls
    assert list(kw["extras"]) == [] and _awg_writes(real_take) == [], kw
    assert _take_run(real_take).env["GUEST_EXTRA"] == ""
    app = yaml.safe_load((box.run_dir / "conf" / "app.yaml").read_text())
    assert "migration_interface" not in app["awg"] and "migration_subnet_prefix" not in app["awg"], app["awg"]


def test_a_second_config_that_cannot_be_written_fails_the_opening_with_the_reason(box, real_take, monkeypatch):
    """Конфиг второго клона не лёг в хранилище (нет места в tmpfs) — открытие
    срывается с этой причиной, скрипт зоны не запускается: иначе клон окна
    переезда не поднят, а процесс докладывает «готово»."""
    _package(box, [("awg0", LIVE), ("awg1", LIVE2)])
    real = real_take.host.place

    def place(folder, name, source, *, mode, owner, limit=1 << 20):
        if name == "awg1.conf":
            raise OSError(28, "нет места")
        return real(folder, name, source, mode=mode, owner=owner, limit=limit)
    monkeypatch.setattr(real_take.host, "place", place)
    assert box.open(k=box.k.hex()) == 1, box.out
    st = rsvzone.open_status()
    assert st["step"] == "fail" and "нет места" in st["reason"], st
    assert [e for e in zone_runs(real_take) if e.argv[1] == "--take"] == [], \
        "скрипт зоны вызван, хотя конфиг второго клона не лёг"


# ── обёртка скрипта зоны ────────────────────────────────────────────────────

def test_take_passes_the_extra_interfaces_by_name_and_address_only(core_inproc):
    a1 = dict(IFACE, name="awg1", addr="10.8.7.1/24", port=51821, priv="B" * 43 + "=")
    a2 = dict(IFACE, name="awg2", addr="10.8.8.1/24", port=51822, priv="D" * 43 + "=")
    take(extras=[rsvzone.clone_of(a1), rsvzone.clone_of(a2)])
    env = _take_run(core_inproc).env
    assert env["GUEST_EXTRA"] == "awg1=10.8.7.1/24 awg2=10.8.8.1/24", env.get("GUEST_EXTRA")
    keys = (IFACE["priv"], a1["priv"], a2["priv"])
    assert not any(k in v for k in keys for v in env.values()), "ключ клона в окружении скрипта"
    assert sorted(e.path for e in _awg_writes(core_inproc)) == [f"{Z.RUN_DIR}/awg/awg1.conf", f"{Z.RUN_DIR}/awg/awg2.conf"]


def test_take_without_extra_clears_the_variable(core_inproc, monkeypatch):
    """Пустое GUEST_EXTRA — явно: значение, унаследованное окружением бота, не
    должно поднять лишний клон."""
    monkeypatch.setenv("GUEST_EXTRA", "awg9=10.9.9.1/24")
    take()
    assert _take_run(core_inproc).env["GUEST_EXTRA"] == ""


# ── счётчики трафика гостя ──────────────────────────────────────────────────

@pytest.fixture()
def counters(services, monkeypatch, core_inproc):
    """Состояние зоны глазами агента (`rsvzone.state`) и службы хоста (файл
    состояния у подставного хоста) — одно; клоны с пирами — в подставном
    пространстве зоны, счётчики читает служба хоста."""
    net = core_inproc.zonenet
    box = types.SimpleNamespace(svc=services, net=net, state={})
    monkeypatch.setattr(rsvzone, "state", lambda *a: dict(box.state))

    def zone(state, **peers):
        box.state = state
        net.clones(*str(state.get("ifaces") or state.get("iface") or "").split())
        for iface, rows in peers.items():
            net.put(iface, *rows)
    box.zone = zone
    return box


def test_the_counters_are_the_sum_over_all_clones(counters):
    counters.zone({"phase": "serving", "iface": "awg0", "ifaces": "awg0 awg1"},
                  awg0=[("pubA", "10.8.1.2/32", 100, 200), ("pubB", "10.8.1.3/32", 50, 60)],
                  awg1=[("pubC", "10.8.2.2/32", 7, 8)])
    assert counters.svc._clone_counters() == (157, 268), "трафик второго клона не учтён"
    assert counters.net.asked == ["awg0", "awg1"]


def test_an_old_state_with_one_clone_reads_only_it(counters):
    counters.zone({"phase": "serving", "iface": "awg0"}, awg0=[("pubA", "10.8.1.2/32", 100, 200)])
    assert counters.svc._clone_counters() == (100, 200) and counters.net.asked == ["awg0"]


@pytest.mark.parametrize("fail", ["code", "oserror", "timeout", "host_service", "state_apart"])
def test_one_unreadable_clone_gives_no_counters_rather_than_a_half(counters, fail, monkeypatch):
    """Половина суммы в накопителе — следующий полный замер посчитался бы
    приростом и удвоил трафик первого клона. Не прочитан — «не узнать», а не
    ноль: и когда программа отказала, и когда служба хоста не ответила, и
    когда она клона в зоне не знает (состояние у неё уже другое)."""
    counters.zone({"phase": "serving", "iface": "awg0", "ifaces": "awg0 awg1"},
                  awg0=[("pubA", "10.8.1.2/32", 100, 200)], awg1=[("pubC", "10.8.2.2/32", 7, 8)])
    if fail == "code":
        counters.net.drop("awg1")                              # второго клона в зоне нет: `awg` — код 1
    elif fail == "oserror":
        counters.net.fail = ApiError("unavailable", {"cmd": "ip"})
    elif fail == "timeout":
        counters.net.fail = ApiError("failed", {"cmd": "ip", "why": "timeout", "tail": ""})
    elif fail == "host_service":
        from awgbot.infra import coreclient
        from awgbot.proto.errors import RemoteError

        def busy():
            raise RemoteError("busy", {"why": "executor"}, via="core")
        monkeypatch.setattr(coreclient, "zone", busy)
    else:
        counters.net.clones("awg0")                            # у службы хоста в состоянии зоны второго клона нет
    assert counters.svc._clone_counters() == (None, None)


def test_a_program_that_answers_nonsense_is_not_a_zero(counters):
    """Код 1 с пустым выводом (клон ещё не поднят) — не «0 байт»."""
    counters.zone({"phase": "taking", "iface": "awg0"})
    counters.net.fail = Done(1, "", "")
    assert counters.svc._clone_counters() == (None, None)


def test_without_clones_nothing_is_asked(counters, core_inproc):
    counters.zone({"phase": "serving"})
    assert counters.svc._clone_counters() == (None, None) and counters.net.asked == []
    assert "zone.iface_show" not in core_inproc.calls


def test_the_guest_instance_does_not_ask_the_host_service(counters, core_inproc, monkeypatch):
    counters.zone({"phase": "serving", "iface": "awg0"}, awg0=[("pubA", "10.8.1.2/32", 100, 200)])
    monkeypatch.setattr(config, "GUEST", True)
    assert counters.svc._clone_counters() == (None, None)
    assert "zone.iface_show" not in core_inproc.calls and counters.net.asked == []
