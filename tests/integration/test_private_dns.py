"""
Свой DNS-резолвер пользователей (docs/ROADMAP.md §3): состояние, решение админа и
связка с переездом профилей. Скрипт резолвера подменён записью в журнал —
проверяем, ЧТО бот у него просит и в каком порядке относительно рождения
двойников.
"""
from __future__ import annotations

import socket
import threading

import pytest

from awgbot.common import config, settings
from awgbot.infra import resolver
from awgbot.proto import events as ev
from tests import eventto

pytestmark = pytest.mark.integration


@pytest.fixture()
def fake_resolver(monkeypatch, tmp_path):
    """Скрипт резолвера → журнал вызовов; список адресов ведётся как в конфиге."""
    conf = tmp_path / "resolver.conf"
    calls: list[tuple[str, str]] = []
    fail = {"mode": ""}

    def run(mode, addr=""):
        calls.append((mode, addr))
        if fail["mode"] == mode:
            raise resolver.ResolverError("подставной отказ")
        addrs = resolver.listen_addrs(conf)
        if mode in ("install", "add") and addr not in addrs:
            addrs.append(addr)
        if mode == "remove":
            addrs = [a for a in addrs if a != addr]
        conf.write_text("bind-interfaces\n" + "".join(f"listen-address={a}\n" for a in addrs),
                        encoding="utf-8")
        return ""

    monkeypatch.setattr(resolver, "CONF_PATH", conf)
    monkeypatch.setattr(resolver, "run", run)
    # default-аргумент listen_addrs связан с боевым путём при импорте
    monkeypatch.setattr(resolver, "listen_addrs", lambda path=None: _read(conf))
    return type("R", (), {"calls": calls, "conf": conf, "fail": fail,
                          "addrs": staticmethod(lambda: _read(conf))})


def _read(conf):
    if not conf.exists():
        return []
    return [ln.split("=", 1)[1] for ln in conf.read_text(encoding="utf-8").splitlines()
            if ln.startswith("listen-address=")]


def _set_dns(monkeypatch, dns1, dns2):
    real = settings.get
    over = {"app.client_config.dns1": dns1, "app.client_config.dns2": dns2}
    monkeypatch.setattr(settings, "get", lambda k, d=None: over.get(k, real(k, d)))


# ── состояние и решение ──────────────────────────────────────────────────────

def test_private_dns_modes(services, monkeypatch):
    _set_dns(monkeypatch, "1.1.1.1", "1.0.0.1")
    info = services.private_dns_info()
    assert info["mode"] == "public" and info["target"].endswith(".1")
    assert services.private_dns_offer_due(), "публичный адрес и решения нет — предлагать"

    _set_dns(monkeypatch, "10.8.1.1", "10.8.1.1")
    assert services.private_dns_info()["mode"] == "private"
    assert not services.private_dns_offer_due()

    _set_dns(monkeypatch, "10.8.1.1", "1.1.1.1")
    assert services.private_dns_info()["mode"] == "public", "один публичный — утечка есть"


def test_any_decision_silences_the_offer_and_only_pending_drives_migration(services, monkeypatch):
    _set_dns(monkeypatch, "1.1.1.1", "1.0.0.1")
    for decision, migrates in (("pending", True), ("dismissed", False)):
        services.set_private_dns_decision(decision)
        assert not services.private_dns_offer_due()
        assert services.private_dns_for_migration() is migrates
    with pytest.raises(ValueError):
        services.set_private_dns_decision("maybe")
    _set_dns(monkeypatch, "10.8.1.1", "10.8.1.1")
    services.set_private_dns_decision("")
    assert services.private_dns_for_migration(), "уже приватный: новый интерфейс обязан получить свой"


# ── переезд ──────────────────────────────────────────────────────────────────

def test_migration_start_brings_the_resolver_up_before_twins_are_born(
        services, mig, make_active_client, fake_resolver, monkeypatch):
    """Решение «pending»: резолвер слушает <новая подсеть>.1 ДО рождения
    двойников, адрес записан в migration_dns, и конфиг двойника несёт его в
    обоих полях, а конфиг старого пира — прежний DNS."""
    from awgbot.domain import configgen
    _set_dns(monkeypatch, "1.1.1.1", "1.0.0.1")
    written: dict = {}
    monkeypatch.setattr(settings, "set_value", lambda k, v: written.__setitem__(k, v) or [k])
    services.set_private_dns_decision("pending")
    c = make_active_client(name="c", tg_id=7201)
    dc = services.add_device(c.id, "Тел")
    res = services.migration_start()
    assert res.started and res.born == 1
    assert fake_resolver.calls == [("install", "10.9.1.1")]
    assert written["app.awg.migration_dns"] == "10.9.1.1"

    monkeypatch.setattr(config, "MIGRATION_DNS", "10.9.1.1")
    assert configgen.dns_for("awg1") == ("10.9.1.1", "10.9.1.1")
    assert configgen.dns_for("awg0") == ("1.1.1.1", "1.0.0.1")
    twin = services.db.get_device(services.db.twins_by_origin()[dc.device_id])
    assert "DNS = 10.9.1.1, 10.9.1.1" in services.generate_config(twin.id)["conf"]
    assert "DNS = 1.1.1.1, 1.0.0.1" in services.generate_config(dc.device_id)["conf"]


def test_migration_start_without_a_decision_leaves_dns_alone(
        services, mig, make_active_client, fake_resolver, monkeypatch):
    _set_dns(monkeypatch, "1.1.1.1", "1.0.0.1")
    make_active_client(name="c", tg_id=7202)
    services.add_device(services.db.list_clients()[0].id, "Тел")
    services.migration_start()
    assert fake_resolver.calls == []


def test_resolver_failure_stops_the_migration_before_any_twin(
        services, mig, make_active_client, fake_resolver, monkeypatch):
    """Родить двойника с мёртвым DNS нельзя: его конфиг уедет человеку."""
    from awgbot.domain.migration import ServiceErrorMigration
    _set_dns(monkeypatch, "10.8.1.1", "10.8.1.1")
    fake_resolver.fail["mode"] = "install"
    c = make_active_client(name="c", tg_id=7203)
    services.add_device(c.id, "Тел")
    with pytest.raises(ServiceErrorMigration, match="резолвер"):
        services.migration_start()
    assert services.db.twins_by_origin() == {} and not services.migration_running()


def test_finish_switches_dns_fields_and_drops_the_old_address(
        services, mig, make_active_client, fake_resolver, monkeypatch):
    """Финал: оба поля — адрес двойников, старый адрес снят с резолвера,
    решение стёрто (оно исполнено)."""
    _set_dns(monkeypatch, "10.8.1.1", "10.8.1.1")
    fake_resolver.conf.write_text("bind-interfaces\nlisten-address=10.8.1.1\n", encoding="utf-8")
    written: dict = {}

    def set_value(k, v):
        written[k] = v
        return [k]
    monkeypatch.setattr(settings, "set_value", set_value)
    real_get = settings.get
    monkeypatch.setattr(settings, "get", lambda k, d=None: written.get(k, real_get(k, d)))
    monkeypatch.setattr(services, "_retire_interface", lambda name: None)
    services.set_private_dns_decision("pending")
    c = make_active_client(name="c", tg_id=7204)
    dc = services.add_device(c.id, "Тел")
    services.migration_start()
    twin = services.db.get_device(services.db.twins_by_origin()[dc.device_id])
    services.db.update_device_fields(twin.id, last_handshake=10 ** 9)

    removed, dropped, failed = services.migration_finish()
    assert not failed
    assert written["app.client_config.dns1"] == "10.9.1.1"
    assert written["app.client_config.dns2"] == "10.9.1.1"
    assert written["app.awg.migration_dns"] == ""
    assert ("remove", "10.8.1.1") in fake_resolver.calls
    assert fake_resolver.addrs() == ["10.9.1.1"]
    assert services.private_dns_decision() == ""


def test_cancel_drops_the_new_address_but_keeps_the_decision(
        services, mig, make_active_client, fake_resolver, monkeypatch):
    _set_dns(monkeypatch, "1.1.1.1", "1.0.0.1")
    written: dict = {}
    monkeypatch.setattr(settings, "set_value", lambda k, v: written.__setitem__(k, v) or [k])
    real_get = settings.get
    monkeypatch.setattr(settings, "get", lambda k, d=None: written.get(k, real_get(k, d)))
    services.set_private_dns_decision("pending")
    c = make_active_client(name="c", tg_id=7205)
    services.add_device(c.id, "Тел")
    services.migration_start()
    assert fake_resolver.addrs() == ["10.9.1.1"]
    services.agent.migration._cancel()
    assert ("remove", "10.9.1.1") in fake_resolver.calls and fake_resolver.addrs() == []
    assert written["app.awg.migration_dns"] == ""
    assert services.private_dns_decision() == "pending", "решение ждёт следующего переезда"


# ── здоровье ─────────────────────────────────────────────────────────────────

@pytest.fixture()
def udp_dns():
    """Крошечный DNS-«сервер» на 127.0.0.1: отвечает эхом заголовка с флагом QR."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    stop = threading.Event()

    def serve():
        sock.settimeout(0.2)
        while not stop.is_set():
            try:
                data, peer = sock.recvfrom(512)
            except socket.timeout:
                continue
            sock.sendto(data[:2] + bytes([data[2] | 0x80]) + data[3:], peer)
    t = threading.Thread(target=serve, daemon=True); t.start()
    yield port
    stop.set(); t.join(timeout=1); sock.close()


def test_probe_talks_dns_and_times_out_on_silence(udp_dns):
    assert resolver.probe("127.0.0.1", timeout=1.0, port=udp_dns) is True
    dead = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); dead.bind(("127.0.0.1", 0))
    try:
        assert resolver.probe("127.0.0.1", timeout=0.3, port=dead.getsockname()[1]) is False
    finally:
        dead.close()
    assert resolver.probe("", timeout=0.1) is False


def test_probe_retries_a_lost_datagram():
    """Первый запрос резолвер «потерял» — повтор получает ответ; при
    tries=1 та же потеря — отказ."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); sock.bind(("127.0.0.1", 0))
    seen = {"n": 0}
    stop = threading.Event()

    def serve():
        sock.settimeout(0.1)
        while not stop.is_set():
            try:
                data, peer = sock.recvfrom(512)
            except socket.timeout:
                continue
            seen["n"] += 1
            if seen["n"] % 2:                            # каждый нечётный — молча теряем
                continue
            sock.sendto(data[:2] + bytes([data[2] | 0x80]) + data[3:], peer)
    t = threading.Thread(target=serve, daemon=True); t.start()
    try:
        port = sock.getsockname()[1]
        assert resolver.probe("127.0.0.1", timeout=0.3, port=port) is True
        assert resolver.probe("127.0.0.1", timeout=0.3, port=port, tries=1) is False
    finally:
        stop.set(); t.join(timeout=1); sock.close()


def test_health_tick_alerts_once_and_reports_recovery(services, monkeypatch):
    _set_dns(monkeypatch, "10.8.1.1", "10.8.1.1")
    alive = {"v": False}
    monkeypatch.setattr(resolver, "probe", lambda a, **k: alive["v"])
    monkeypatch.setattr(resolver, "service_active", lambda: False)
    assert _tick(services) == [], "первый тик отказа — ждём второго"
    notes = _tick(services)
    assert [n.name for n in notes] == [ev.name(ev.evt_dns_resolver_down, "unit_inactive")]
    assert notes[0].urgency == "critical"
    assert _tick(services) == [], "повторный отказ — не повторный алерт"
    alive["v"] = True
    notes = _tick(services)
    assert [n.name for n in notes] == [ev.evt_dns_resolver_restored] and notes[0].role == "admin"
    assert notes[0].fields == {"addresses": ["10.8.1.1"]}
    assert _tick(services) == []

    _set_dns(monkeypatch, "1.1.1.1", "1.0.0.1")
    alive["v"] = False
    assert _tick(services) == [], "публичный DNS — не наша зона"


def _tick(services) -> list:
    """События такта здоровья резолвера; сам такт уведомлений не возвращает."""
    def step() -> None:
        assert services.resolver_health_tick() == []
    return eventto.fresh(services, step)


def test_one_lost_probe_does_not_wake_the_admin(services, monkeypatch):
    """Молчание одного тика, сменившееся ответом, — без тревоги; два тика
    подряд — тревога (потерю датаграммы закрывает повтор в самой пробе)."""
    _set_dns(monkeypatch, "10.8.1.1", "10.8.1.2")
    state = {"v": False}
    monkeypatch.setattr(resolver, "probe", lambda a, **k: state["v"])
    monkeypatch.setattr(resolver, "service_active", lambda: True)
    assert _tick(services) == [], "тик молчания — ещё не тревога"
    state["v"] = True
    assert _tick(services) == [], "ответил на следующем тике — тревоги не было, и «снова» нет"
    state["v"] = False
    assert _tick(services) == []
    # DNS переключили с приватного и обратно — счёт молчания с нуля
    _set_dns(monkeypatch, "1.1.1.1", "1.0.0.1")
    assert _tick(services) == [] and services.db.get_state("resolver_failed_once") == "0"
    _set_dns(monkeypatch, "10.8.1.1", "10.8.1.2")
    assert _tick(services) == [], "первый отказ после возврата в private — не тревога"
    notes = _tick(services)
    assert [(n.name, n.fields) for n in notes] == [
        (ev.name(ev.evt_dns_resolver_down, "no_answer"), {"addresses": ["10.8.1.1", "10.8.1.2"]})], notes


def test_preflight_warns_when_the_private_address_is_silent(services, monkeypatch):
    from awgbot.runtime import preflight
    _set_dns(monkeypatch, "10.8.1.1", "10.8.1.1")
    monkeypatch.setattr(resolver, "probe", lambda a, **k: False)
    assert any("резолвер" in w for w in preflight._resolver_warnings(services))
    monkeypatch.setattr(resolver, "probe", lambda a, **k: True)
    assert preflight._resolver_warnings(services) == []


# ── вызывающие поверх службы хоста: скрипт запускает core ────────────────────
# Выше скрипт подменён на уровне `resolver.run`; здесь — весь путь до подставного
# хоста core (`core_inproc.setup`): что бот просит у службы хоста и что делает
# каждый вызывающий при её отказе, в том числе «занята» и «недоступна».

@pytest.fixture()
def core_resolver(monkeypatch, tmp_path, core_inproc):
    """Скрипт резолвера — у подставного хоста core: адреса ведёт как в конфиге."""
    from awgbot.infra import corejob
    conf = tmp_path / "resolver.conf"

    def script(mode, addr):
        addrs = _read(conf)
        if mode in ("install", "add") and addr not in addrs:
            addrs.append(addr)
        if mode == "remove":
            addrs = [a for a in addrs if a != addr]
        if mode != "dropin":
            conf.write_text("bind-interfaces\n" + "".join(f"listen-address={a}\n" for a in addrs), encoding="utf-8")
    core_inproc.setup.on_users = script
    monkeypatch.setattr(resolver, "CONF_PATH", conf)
    monkeypatch.setattr(resolver, "listen_addrs", lambda path=None: _read(conf))
    monkeypatch.setattr(corejob, "POLL_S", 0)
    core_inproc.conf = conf
    return core_inproc


def _refuse_users(monkeypatch, name, why):
    """Служба хоста отказывает резолверу пользователей (занята, недоступна); прочее — как было."""
    from awgbot.infra import coreclient
    from awgbot.proto.errors import RemoteError
    real = coreclient.dns

    class Refusing:
        def __getattr__(self, attr):
            return getattr(real(), attr)

        def users_resolver(self, mode, addr):
            raise RemoteError(name, {"why": why}, via="core")
    monkeypatch.setattr(coreclient, "dns", lambda: Refusing())


def _asked(core):
    return [(mode, addr) for mode, addr, _env in core.setup.users]


def test_migration_start_asks_the_host_service_before_twins_are_born(
        services, mig, make_active_client, core_resolver, monkeypatch):
    _set_dns(monkeypatch, "1.1.1.1", "1.0.0.1")
    written: dict = {}
    monkeypatch.setattr(settings, "set_value", lambda k, v: written.__setitem__(k, v) or [k])
    services.set_private_dns_decision("pending")
    c = make_active_client(name="c", tg_id=7211)
    services.add_device(c.id, "Тел")
    res = services.migration_start()
    assert res.started and res.born == 1
    assert _asked(core_resolver) == [("install", "10.9.1.1")] and written["app.awg.migration_dns"] == "10.9.1.1"


@pytest.mark.parametrize("how", ["script", "busy", "unreachable"])
def test_a_refusal_on_migration_start_goes_up_and_no_twin_is_born(
        services, mig, make_active_client, core_resolver, monkeypatch, how):
    """Родить двойника с мёртвым DNS нельзя — и когда отказал скрипт, и когда
    служба хоста занята или недоступна: отказ идёт наверх, словами причины."""
    from awgbot.core.os.host import Done
    from awgbot.domain.migration import ServiceErrorMigration
    _set_dns(monkeypatch, "10.8.1.1", "10.8.1.1")
    written: dict = {}
    monkeypatch.setattr(settings, "set_value", lambda k, v: written.__setitem__(k, v) or [k])
    if how == "script":
        core_resolver.setup.users_answer = Done(1, "", "[resolver:ОШИБКА] dnsmasq не поднялся\n")
        words = "dnsmasq не поднялся"
    elif how == "busy":
        monkeypatch.setattr(resolver, "BUSY_WAIT_S", 0)
        _refuse_users(monkeypatch, "busy", "job")
        words = r"резолвер пользователей: служба хоста занята \(job\)"
    else:
        _refuse_users(monkeypatch, "unavailable", "connect")
        words = r"резолвер пользователей: служба хоста отказала \(unavailable, connect\)"
    c = make_active_client(name="c", tg_id=7212)
    services.add_device(c.id, "Тел")
    with pytest.raises(ServiceErrorMigration, match="резолвер пользователей на новом интерфейсе не запущен: .*" + words):
        services.migration_start()
    assert services.db.twins_by_origin() == {} and not services.migration_running()
    assert "app.awg.migration_dns" not in written, "адрес двойников записан без резолвера на нём"


@pytest.mark.parametrize("how", ["script", "busy", "unreachable"])
def test_a_refusal_on_promote_and_cancel_is_a_warning_and_the_exit_goes_on(
        services, core_resolver, monkeypatch, caplog, how):
    """Финал и отмена переезда: адрес с резолвера не снят — строка в журнал,
    поля DNS переключены и ключ переезда очищен всё равно."""
    from awgbot.core.os.host import Done
    core_resolver.conf.write_text("listen-address=10.8.1.1\nlisten-address=10.9.1.1\n", encoding="utf-8")
    written: dict = {"app.awg.migration_dns": "10.9.1.1"}
    monkeypatch.setattr(settings, "set_value", lambda k, v: written.__setitem__(k, v) or [k])
    real_get = settings.get
    monkeypatch.setattr(settings, "get", lambda k, d=None: written.get(k, real_get(k, d)))
    monkeypatch.setattr(services, "admin_dns_ensure", lambda: None)
    if how == "script":
        core_resolver.setup.users_answer = Done(1, "", "последний адрес не снимаю\n")
        words = "последний адрес не снимаю"
    elif how == "busy":
        monkeypatch.setattr(resolver, "BUSY_WAIT_S", 0)
        _refuse_users(monkeypatch, "busy", "job")
        words = "резолвер пользователей: служба хоста занята (job)"
    else:
        _refuse_users(monkeypatch, "unavailable", "absent")
        words = "резолвер пользователей: служба хоста отказала (unavailable, absent)"
    with caplog.at_level("WARNING"):
        assert services.private_dns_on_promote("10.8.1") == "10.9.1.1"
    assert f"финал переезда: старый адрес резолвера 10.8.1.1 не снят: {words}" in caplog.text
    assert written["app.client_config.dns1"] == written["app.client_config.dns2"] == "10.9.1.1"
    assert written["app.awg.migration_dns"] == ""
    caplog.clear()
    written["app.awg.migration_dns"] = "10.9.1.1"
    with caplog.at_level("WARNING"):
        services.private_dns_on_cancel()
    assert f"отмена переезда: адрес резолвера 10.9.1.1 не снят: {words}" in caplog.text
    assert written["app.awg.migration_dns"] == ""


def test_promote_and_cancel_take_the_address_off_through_the_host_service(services, core_resolver, monkeypatch):
    core_resolver.conf.write_text("listen-address=10.8.1.1\nlisten-address=10.9.1.1\n", encoding="utf-8")
    written: dict = {"app.awg.migration_dns": "10.9.1.1"}
    monkeypatch.setattr(settings, "set_value", lambda k, v: written.__setitem__(k, v) or [k])
    real_get = settings.get
    monkeypatch.setattr(settings, "get", lambda k, d=None: written.get(k, real_get(k, d)))
    monkeypatch.setattr(services, "admin_dns_ensure", lambda: None)
    services.private_dns_on_promote("10.8.1")
    assert _asked(core_resolver) == [("remove", "10.8.1.1")] and _read(core_resolver.conf) == ["10.9.1.1"]
    written["app.awg.migration_dns"] = "10.9.1.1"
    services.private_dns_on_cancel()
    assert _asked(core_resolver)[-1] == ("remove", "10.9.1.1")
    services.private_dns_on_cancel()
    assert len(_asked(core_resolver)) == 2, "ключ переезда пуст — снимать нечего"


@pytest.mark.parametrize("how", ["ok", "script", "busy", "unreachable", "absent"])
def test_the_dropin_on_start_never_raises(services, core_resolver, monkeypatch, caplog, how):
    """Старт бота: override юнита — к версии из поставки. Отказ скрипта и службы
    хоста — предупреждение в журнал, старт идёт дальше; резолвера нет — не зовём."""
    from awgbot.core.os.host import Done
    if how != "absent":
        core_resolver.conf.write_text("listen-address=10.8.1.1\n", encoding="utf-8")
    if how == "ok":
        core_resolver.setup.users_answer = Done(0, "[resolver] override юнита обновлён\n", "")
    elif how == "script":
        core_resolver.setup.users_answer = Done(1, "", "[resolver:ОШИБКА] нет прав\n")
    elif how == "busy":
        monkeypatch.setattr(resolver, "BUSY_WAIT_S", 0)
        _refuse_users(monkeypatch, "busy", "job")
    elif how == "unreachable":
        _refuse_users(monkeypatch, "unavailable", "connect")
    with caplog.at_level("INFO"):
        services.resolver_ensure_dropin()
    want = {"ok": "резолвер: [resolver] override юнита обновлён", "absent": "",
            "script": "резолвер: override юнита не обновлён: [resolver:ОШИБКА] нет прав",
            "busy": "резолвер: override юнита не обновлён: резолвер пользователей: служба хоста занята (job)",
            "unreachable": "резолвер: override юнита не обновлён: резолвер пользователей: служба хоста отказала "
                           "(unavailable, connect)"}[how]
    assert want in caplog.text
    if how == "absent":
        assert _asked(core_resolver) == [] and "override" not in caplog.text
    elif how in ("ok", "script"):
        assert _asked(core_resolver) == [("dropin", "")]
