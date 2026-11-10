"""
infra/admindns.py — обёртка бота над скриптом резолвера админа: адрес из
настроек, «поставлен ли», подтягивание к резолверу пользователей на старте,
записи резолвера (их файл пишет core) и перехват DNS пользователей (таблица
у core). Скрипт запускает core (`dns.admin_ensure`); core — в том же процессе
над подставным хостом (`core_inproc.setup` — что скрипту передали и что он
ответит); настоящий хост не трогается.

Цена ошибки: кривой адрес из app.yaml в DNS конфига админа — устройство без
DNS; install на каждом старте без нужды — рестарт экземпляра и окно без
имён; отказ core, ушедший наверх исключением транспорта, — сорванный такт, а
без слов кода — непонятно, что чинить.
"""
from __future__ import annotations

import pytest

from awgbot.common import settings
from awgbot.core.os.host import Done
from awgbot.infra import admindns
from awgbot.proto.errors import ApiError

pytestmark = pytest.mark.unit


@pytest.fixture()
def conf(monkeypatch, tmp_path):
    p = tmp_path / "dnsmasq.conf"
    monkeypatch.setattr(admindns, "CONF_PATH", p)
    return p


def _addr_setting(monkeypatch, value):
    real = settings.get
    monkeypatch.setattr(settings, "get", lambda k, d=None: value if k == "app.client_config.admin_dns" else real(k, d))


@pytest.mark.parametrize("raw,want", [("10.255.53.53", "10.255.53.53"), (" 10.255.9.9 ", "10.255.9.9"),
                                      ("172.31.53.53", "172.31.53.53"),
                                      ("", "10.255.53.53"), (None, "10.255.53.53"),
                                      ("10.255.53", "10.255.53.53"), ("resolver.example.org", "10.255.53.53"),
                                      ("1.1.1.1", "10.255.53.53"), ("127.0.0.53", "10.255.53.53"),
                                      ("10.8.1.1", "10.255.53.53"), ("10.8.1.200", "10.255.53.53")])
def test_the_address_falls_back_to_the_default_unless_private_and_outside_client_nets(monkeypatch, raw, want):
    """Опечатка в app.yaml не должна уехать в DNS конфига админа и в правило
    nft. Адрес из подсети пользователей (например, резолвер пользователей 10.8.1.1)
    правило «:53 — только админу» отрезало бы от DNS всех пользователей; публичный
    увёл бы DNS админа в интернет; loopback из туннеля недостижим."""
    from awgbot.infra import nftguard
    monkeypatch.setattr(nftguard, "tunnel_nets", lambda: ["10.8.1.0/24"])
    _addr_setting(monkeypatch, raw)
    assert admindns.addr() == want


@pytest.mark.parametrize("conf_exists,active,want", [(True, True, True), (True, False, False),
                                                    (True, None, False), (False, True, False)])
def test_serving_means_installed_and_running(conf, monkeypatch, conf_exists, active, want):
    """Только поставленный и живой отдаёт адрес в конфиги админа: лежащий
    оставил бы новые устройства админа без DNS; «не знаю» (None) — не «жив»."""
    if conf_exists:
        conf.write_text("server=10.9.1.1\n", encoding="utf-8")
    monkeypatch.setattr(admindns, "service_active", lambda: active)
    assert admindns.serving() is want


def test_installed_and_upstream_follow_the_config_file(conf):
    assert admindns.installed() is False and admindns.upstream() == ""
    conf.write_text("listen-address=10.255.53.53\nserver=10.9.1.1\nconf-dir=/x,*.conf\n", encoding="utf-8")
    assert admindns.installed() is True and admindns.upstream() == "10.9.1.1"


@pytest.mark.parametrize("state", ["absent", "moved", "dead", "in_place"])
def test_ensure_always_runs_the_idempotent_install(conf, monkeypatch, core_inproc, state):
    if state != "absent":
        conf.write_text("server=" + ("10.8.1.1" if state == "moved" else "10.9.1.1") + "\n", encoding="utf-8")
    monkeypatch.setattr(admindns, "service_active", lambda: state != "dead")
    _addr_setting(monkeypatch, "10.255.9.9")
    assert admindns.ensure("10.9.1.1") is True
    # скрипт идемпотентен — зовётся всегда: подтягивает и адрес из настройки, и юнит поставки
    assert [up for up, _env in core_inproc.setup.admin] == ["10.9.1.1"]
    env = core_inproc.setup.admin[0][1]
    # адрес экземпляра — из настройки агента, каталог — константа службы хоста (та же, что у агента)
    assert env == {"ADMIN_ADDR": "10.255.9.9", "ADMIN_DIR": str(admindns.ADMIN_DIR)}
    assert core_inproc.calls == ["dns.admin_ensure"]


def test_ensure_without_a_client_resolver_does_nothing(conf, core_inproc):
    assert admindns.ensure("") is False and core_inproc.calls == [] and core_inproc.setup.admin == []


def test_a_failing_script_raises_with_its_three_last_lines(core_inproc):
    core_inproc.setup.admin_answer = Done(1, "one\ntwo\nthree\n", "[admin-dns:ERR] no dnsmasq\n")
    with pytest.raises(admindns.AdminDnsError, match="no dnsmasq") as e:
        admindns.run("install", "10.9.1.1")
    assert str(e.value).splitlines() == ["two", "three", "[admin-dns:ERR] no dnsmasq"], "в ошибку — хвост, а не весь вывод"
    core_inproc.setup.admin_answer = Done(7, "", "")
    with pytest.raises(admindns.AdminDnsError, match="^код 7$"):
        admindns.run("install", "10.9.1.1")


def test_a_script_that_does_not_start_or_hangs_is_an_admin_dns_error(core_inproc):
    """Скрипта нет на хосте, не уложился в срок — ошибка владельца словами, а не
    исключение транспорта: старт бота пишет её предупреждением и идёт дальше."""
    core_inproc.setup.admin_answer = ApiError("unavailable", {"cmd": "awg-admin-dns-setup.sh"})
    with pytest.raises(admindns.AdminDnsError, match=r"^резолвер администратора: служба хоста отказала \(unavailable\)$"):
        admindns.run("install", "10.9.1.1")
    core_inproc.setup.admin_answer = ApiError("failed", {"cmd": "awg-admin-dns-setup.sh", "why": "timeout", "tail": ""})
    with pytest.raises(admindns.AdminDnsError, match="^скрипт awg-admin-dns-setup.sh не отработал за 110 с$"):
        admindns.run("install", "10.9.1.1")


@pytest.mark.parametrize("mode, arg", [("status", ""), ("remove", ""), ("records", "/tmp/x"), ("install", ""),
                                       ("install", "не адрес")])
def test_only_install_with_an_address_reaches_the_script(core_inproc, mode, arg):
    """Из бота зовётся только `install`: иной режим и адрес не по форме до
    скрипта не доходят — отказ словами владельца."""
    with pytest.raises(admindns.AdminDnsError, match="^резолвер администратора: "):
        admindns.run(mode, arg)
    assert core_inproc.setup.admin == []


def test_a_busy_host_service_is_named_and_nothing_runs(core_inproc, monkeypatch):
    from awgbot.infra import coreclient
    from awgbot.proto.errors import RemoteError

    def refuse(*a, **k):
        raise RemoteError("busy", {"why": "lock", "what": "dns.admin", "seconds": 5}, via="core")
    monkeypatch.setattr(coreclient, "dns", lambda: type("X", (), {"admin_ensure": refuse})())
    with pytest.raises(admindns.AdminDnsError, match=r"^резолвер администратора: служба хоста занята \(lock\)$"):
        admindns.ensure("10.9.1.1")


# ── записи резолвера администратора: файл пишет core ─────────────────────────
# core — в том же процессе (фикстура `core_inproc`) над подставным хостом:
# экземпляр резолвера администратора «стоит», когда его конфиг лежит на хосте;
# что встало — видно по файлу записей хоста, а не по вызовам.

def _admin_core(core_inproc):
    """Экземпляр резолвера администратора на подставном хосте core."""
    from awgbot.core.dns.records import ADMIN_CONF
    from tests.corekit import File
    core_inproc.host.files[ADMIN_CONF] = File(b"listen-address=10.255.53.53\n", 0o644)


def _records_file(core_inproc):
    from awgbot.core.dns.records import RECORDS
    f = core_inproc.host.files.get(RECORDS)
    return None if f is None else f.data.decode()


ITEMS = [{"t": "_smb._tcp", "n": "NASPi5", "h": "naspi5", "p": 445, "a": "10.240.1.10"},
         {"t": "_smb._tcp", "n": "Backup", "h": "backup", "p": 445, "a": "10.241.68.20"}]
NETS = ["10.8.1.0/24", "10.8.1.7/32"]
DG = "0123456789abcdef"


def test_records_reach_core_as_records_and_land_in_the_file(core_inproc):
    """Записи уходят в core структурно (имя, метка, адрес, порт) вместе с
    подсетями обзора и отпечатком — текст файла собирает core; лишнее поле
    записи (`t`) до него не доходит. Повтор тех же записей — `False`:
    резолвер не перезапускается."""
    _admin_core(core_inproc)
    assert admindns.apply_records(ITEMS, NETS, DG) is True
    text = _records_file(core_inproc)
    assert text and "host-record=naspi5.awg.internal,10.240.1.10" in text, text
    assert "host-record=backup.awg.internal,10.241.68.20" in text and f"# hash={DG}" in text, text
    assert "ptr-record=b._dns-sd._udp.7.1.8.10.in-addr.arpa,awg.internal" in text, "подсети обзора не дошли"
    assert admindns.apply_records(ITEMS, NETS, DG) is False
    assert core_inproc.calls == ["dns.records_put"] * 2, core_inproc.calls
    restarts = [c for c in core_inproc.host.commands() if c[:2] == ("systemctl", "restart")]
    assert len(restarts) == 1, f"те же записи перезапустили резолвер: {restarts}"


def test_empty_records_take_the_file_down(core_inproc):
    _admin_core(core_inproc)
    admindns.apply_records(ITEMS, NETS, DG)
    assert admindns.apply_records([], [], "") is True
    assert _records_file(core_inproc) is None, "записи сняты, а файл на месте"


@pytest.mark.parametrize("fail, words", [
    ("test", "служба хоста отказала (failed, test) — dnsmasq: dnsmasq: bad option"),
    ("restart", "служба хоста отказала (failed, restart) — systemctl: Job for awgbot-admin-dns.service failed"),
    ("absent", "служба хоста отказала (unavailable, admin_dns)"),
])
def test_a_core_refusal_is_admin_dns_error_in_words(core_inproc, fail, words):
    """Отказ core — `AdminDnsError` словами кода с причиной и хвостом
    программы: вызывающий пишет это в журнал один раз на текст, и по нему
    видно, что чинить (конфиг резолвера, сама служба, резолвера нет)."""
    from awgbot.core.os.host import Done
    if fail != "absent":
        _admin_core(core_inproc)
    if fail == "test":
        core_inproc.host.on(("dnsmasq", "--test"), Done(1, "", "dnsmasq: bad option at line 3"))
    if fail == "restart":
        core_inproc.host.on(("systemctl", "restart"), Done(1, "", "Job for awgbot-admin-dns.service failed"))
    with pytest.raises(admindns.AdminDnsError) as ei:
        admindns.apply_records(ITEMS, NETS, DG)
    assert words in str(ei.value), str(ei.value)
    assert _records_file(core_inproc) is None, "непринятый файл записей остался"


def test_records_beyond_the_contract_are_admin_dns_error_before_core(core_inproc):
    """Аргумент не по договору (отпечаток длиннее предела) — `AdminDnsError`,
    а не исключение кодека, роняющее такт; до core вызов не доходит."""
    _admin_core(core_inproc)
    with pytest.raises(admindns.AdminDnsError, match="above_max"):
        admindns.apply_records(ITEMS, NETS, "a" * 17)
    assert _records_file(core_inproc) is None
    assert not [c for c in core_inproc.host.commands() if c[0] in ("dnsmasq", "systemctl")]


def test_records_in_guest_mode_never_reach_core(monkeypatch, core_inproc):
    """Гостевой экземпляр резолвера администратора не держит — отказ без
    обращения к core хоста (клиента core он даже не берёт)."""
    from awgbot.common import config
    from awgbot.infra import coreclient
    _admin_core(core_inproc)
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(coreclient, "dns", lambda: pytest.fail("гость взял клиента core"))
    with pytest.raises(admindns.AdminDnsError, match="гостев"):
        admindns.apply_records(ITEMS, NETS, DG)
    assert core_inproc.calls == [] and _records_file(core_inproc) is None


# ── перехват DNS пользователей: таблица у core ───────────────────────────────
# core — в том же процессе (фикстура `core_inproc`), таблица и её генератор —
# `DnsKernel` подставного хоста: что поставлено, видно по ядру, а не по вызовам.
# Закреплена ли обвязка маршрутизации — файл её юнита на подставном хосте.

@pytest.mark.parametrize("present", [False, True], ids=["no-table", "table-standing"])
def test_intercept_refresh_puts_the_table_where_routing_is_deployed(core_inproc, present):
    """Обвязка закреплена — таблица ставится заново по текущим настройкам на
    каждом старте бота, и когда она уже стоит: адрес резолвера пользователей
    мог смениться, а прежняя таблица называет прежний адрес. Ответ — True."""
    core_inproc.dns.deploy()
    core_inproc.dns.present = present
    assert admindns.intercept_refresh() is True
    assert core_inproc.dns.present and core_inproc.dns.runs == 1, core_inproc.calls
    assert admindns.intercept_refresh() is True and core_inproc.dns.runs == 2, "повтор не поставил таблицу"
    assert core_inproc.calls == ["dns.intercept_apply"] * 2, core_inproc.calls


@pytest.mark.parametrize("present", [False, True], ids=["no-table", "table-standing"])
def test_intercept_refresh_where_routing_is_not_deployed_is_a_quiet_false(core_inproc, present):
    """Обвязку не разворачивали или откатили — False без исключения: перехвата
    там и не должно быть, а предупреждение на каждом старте такого хоста
    было бы ложной тревогой. Таблица не ставится и не трогается."""
    core_inproc.dns.present = present
    assert admindns.intercept_refresh() is False
    assert core_inproc.dns.runs == 0 and core_inproc.dns.present is present
    assert core_inproc.calls == ["dns.intercept_apply"], core_inproc.calls


@pytest.mark.parametrize("fail, words", [
    ("rejected", "служба хоста отказала (failed)"),
    ("timeout", "служба хоста отказала (failed, timeout)"),
    ("no-script", "служба хоста отказала (unavailable)"),
])
def test_intercept_refresh_turns_a_generator_failure_into_admin_dns_error(core_inproc, fail, words):
    """Отказ генератора (nft отверг, срок вышел, скрипта нет на хосте) —
    `AdminDnsError` с именем отказа и причиной, если она названа: вызывающий
    пишет это в журнал и продолжает старт. `unavailable` без причины
    `not_deployed` за «обвязки нет» не принимается."""
    from awgbot.core.os.host import Done
    from awgbot.proto.errors import ApiError
    core_inproc.dns.deploy()
    core_inproc.dns.fail = {
        "rejected": Done(1, "", "nft отверг таблицу inet awg_bot_dns"),
        "timeout": ApiError("failed", {"cmd": "routing-host-setup.sh", "why": "timeout", "tail": ""}),
        "no-script": ApiError("unavailable", {"cmd": "routing-host-setup.sh"}),
    }[fail]
    with pytest.raises(admindns.AdminDnsError) as ei:
        admindns.intercept_refresh()
    assert words in str(ei.value), str(ei.value)
    assert not core_inproc.dns.present


def test_intercept_refresh_without_a_scripts_folder_at_core_is_admin_dns_error(monkeypatch):
    """Core собран без каталога скриптов, обвязка закреплена — отказ
    `unavailable{why: scripts}` у бота становится `AdminDnsError`, а не тихим
    False: таблице положено стоять, а поставить её некому."""
    from awgbot.infra import coreclient
    from awgbot.proto.transport.inproc import InProc
    from tests.corekit import DnsKernel, FakeHost, core_over
    host = FakeHost()
    kernel = DnsKernel(host, deployed=True)
    ip = InProc(core_over(host).dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    coreclient.use(ip)
    with pytest.raises(admindns.AdminDnsError, match=r"unavailable, scripts"):
        admindns.intercept_refresh()
    assert kernel.runs == 0


def test_intercept_refresh_without_core_is_admin_dns_error(monkeypatch):
    """core не отвечает (перезапуск затянулся, сокета нет) — `unavailable` с
    иной причиной, чем `not_deployed`: это `AdminDnsError`, а не тихое
    «обвязки нет» и не исключение транспорта, роняющее старт бота."""
    from awgbot.infra import coreclient
    from awgbot.proto.errors import RemoteError

    class _Down:
        def intercept_apply(self):
            raise RemoteError("unavailable", {"why": "down"}, via="core")
    monkeypatch.setattr(coreclient, "dns", lambda: _Down())
    with pytest.raises(admindns.AdminDnsError, match="unavailable, down"):
        admindns.intercept_refresh()


def test_intercept_refresh_in_guest_mode_never_reaches_core(monkeypatch, core_inproc):
    """Гостевой экземпляр к core хоста не ходит: его DNS ведёт скрипт зоны, а
    таблица хоста — не его. Клиента core он даже не берёт; ответ — False."""
    from awgbot.common import config
    from awgbot.infra import coreclient
    core_inproc.dns.deploy()
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(coreclient, "dns", lambda: pytest.fail("гость взял клиента core"))
    assert admindns.intercept_refresh() is False
    assert core_inproc.calls == [] and core_inproc.dns.runs == 0


# ── живость юнитов резолверов: `unit.state` у core ───────────────────────────
def _show(core_inproc, unit, answer):
    core_inproc.host.on(("systemctl", "show", unit), answer)


@pytest.mark.parametrize("active,want", [("active", True), ("reloading", True), ("inactive", False),
                                         ("failed", False), ("activating", False), ("", None)])
def test_unit_liveness_is_asked_from_core(core_inproc, active, want):
    """Жив — то, что считал живым `systemctl is-active` (active, reloading);
    systemd промолчал (поле пусто) — не узнать, а не «лежит»."""
    from awgbot.core.os.host import Done
    from awgbot.infra import resolver
    for unit in ("awgbot-admin-dns.service", "dnsmasq.service"):
        _show(core_inproc, unit, Done(0, f"ActiveState={active}\nUnitFileState=enabled\nResult=success\n", ""))
    assert admindns.service_active() is want
    assert resolver.service_active() is want
    assert core_inproc.calls == ["unit.state"] * 2, core_inproc.calls
    asked = [c[2] for c in core_inproc.host.commands() if c[:2] == ("systemctl", "show")]
    assert asked == ["awgbot-admin-dns.service", "dnsmasq.service"], asked


@pytest.mark.parametrize("refusal", ["unavailable", "busy", "timeout"])
def test_a_core_refusal_about_a_unit_is_unknown_not_dead(core_inproc, conf, refusal):
    """Отказ core (службы нет, занята, срок) — «не узнать»: None, как прежде
    при недоступном systemctl. Адрес резолвера администратора при этом в
    конфиги не идёт (жив — только по факту), но и «лежит» никто не слышит."""
    from awgbot.infra import coreclient, resolver
    from awgbot.proto.errors import RemoteError

    class Refusing:
        via = "core"

        def call(self, method, params=None, **kw):
            raise RemoteError(refusal, {"why": "test"}, via="core")
    coreclient.use(Refusing())
    conf.write_text("server=10.9.1.1\n", encoding="utf-8")
    assert admindns.service_active() is None and resolver.service_active() is None
    assert admindns.serving() is False


def test_a_unit_outside_the_core_registry_is_unknown(core_inproc):
    from awgbot.infra import resolver
    assert resolver.service_active("чужой-юнит") is None
    assert not [c for c in core_inproc.host.commands() if c[:1] == ("systemctl",)], core_inproc.host.commands()


def test_the_guest_instance_does_not_ask_core_about_units(monkeypatch, core_inproc, conf):
    """Гостевой экземпляр к core хоста не ходит: юниты хоста — не его, DNS
    зоны ведёт её скрипт. «Не узнать» — и адрес резолвера администратора
    хоста резерва в конфиги гостя не идёт."""
    from awgbot.common import config
    from awgbot.infra import coreclient, resolver
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(coreclient, "_stub", lambda module, api: pytest.fail(f"гость взял клиента core «{module}»"))
    conf.write_text("server=10.9.1.1\n", encoding="utf-8")
    assert admindns.service_active() is None and resolver.service_active() is None
    assert admindns.serving() is False
    assert core_inproc.calls == []
