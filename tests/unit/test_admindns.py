"""
infra/admindns.py — обёртка бота над скриптом резолвера админа: адрес из
настроек, «поставлен ли», подтягивание к резолверу пользователей на старте,
файл записей. Скрипт подменён (subprocess.run), хост не трогается.

Цена ошибки: кривой адрес из app.yaml в DNS конфига админа — устройство без
DNS; install на каждом старте без нужды — рестарт экземпляра и окно без
имён; временный файл записей, оставленный в /tmp, — мусор на каждый тик.
"""
from __future__ import annotations

import subprocess

import pytest

from awgbot.common import settings
from awgbot.infra import admindns

pytestmark = pytest.mark.unit


class _Script:
    """Подставной скрипт: что ему передали (режим, аргумент, окружение,
    содержимое файла записей на момент вызова) и что он ответит."""

    def __init__(self, monkeypatch, rc=0, out=b""):
        self.calls: list[tuple] = []
        self.rc, self.out = rc, out
        self.paths: list[str] = []
        monkeypatch.setattr(subprocess, "run", self._run)

    def _run(self, args, **kw):
        mode = args[2]
        arg = args[3] if len(args) > 3 else ""
        body = ""
        if mode == "records" and arg != "-":
            self.paths.append(arg)
            with open(arg, encoding="utf-8") as f:
                body = f.read()
        self.calls.append((mode, arg if mode != "records" or arg == "-" else body, kw["env"]))
        return subprocess.CompletedProcess(args, self.rc, self.out, b"")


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
def test_ensure_always_runs_the_idempotent_install(conf, monkeypatch, state):
    if state != "absent":
        conf.write_text("server=" + ("10.8.1.1" if state == "moved" else "10.9.1.1") + "\n", encoding="utf-8")
    monkeypatch.setattr(admindns, "service_active", lambda: state != "dead")
    s = _Script(monkeypatch)
    assert admindns.ensure("10.9.1.1") is True
    # скрипт идемпотентен — зовётся всегда: подтягивает и адрес из настройки, и юнит поставки
    assert [(m, a) for m, a, _ in s.calls] == [("install", "10.9.1.1")]
    env = s.calls[0][2]
    assert env["ADMIN_ADDR"] == admindns.addr() and env["ADMIN_DIR"] == str(admindns.ADMIN_DIR)


def test_ensure_without_a_client_resolver_does_nothing(conf, monkeypatch):
    s = _Script(monkeypatch)
    assert admindns.ensure("") is False and s.calls == []


def test_a_failing_script_raises_with_its_last_lines_but_status_does_not(monkeypatch):
    _Script(monkeypatch, rc=1, out=b"one\ntwo\nthree\n[admin-dns:ERR] no dnsmasq\n")
    with pytest.raises(admindns.AdminDnsError, match="no dnsmasq") as e:
        admindns.run("install", "10.9.1.1")
    assert "one" not in str(e.value), "в ошибку — хвост, а не весь вывод"
    assert admindns.run("status").endswith("no dnsmasq"), "код status — состояние, не отказ"


def test_a_script_that_does_not_start_is_an_admin_dns_error(monkeypatch):
    def boom(*a, **k):
        raise FileNotFoundError("bash")
    monkeypatch.setattr(subprocess, "run", boom)
    with pytest.raises(admindns.AdminDnsError, match="не запустился"):
        admindns.run("status")


def test_records_go_through_a_temp_file_that_is_removed_afterwards(monkeypatch):
    import os
    s = _Script(monkeypatch)
    admindns.apply_records("local=/awg.internal/\n")
    assert [(m, a) for m, a, _ in s.calls] == [("records", "local=/awg.internal/\n")]
    assert s.paths and not os.path.exists(s.paths[0]), "временный файл записей остался"


def test_records_temp_file_is_removed_even_when_the_script_refuses(monkeypatch):
    import os
    s = _Script(monkeypatch, rc=1, out=b"refused")
    with pytest.raises(admindns.AdminDnsError):
        admindns.apply_records("local=/awg.internal/\n")
    assert s.paths and not os.path.exists(s.paths[0])


def test_empty_records_ask_the_script_to_take_the_file_down(monkeypatch):
    s = _Script(monkeypatch)
    admindns.apply_records("")
    assert [(m, a) for m, a, _ in s.calls] == [("records", "-")]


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
    ("rejected", "core отказал (failed)"),
    ("timeout", "core отказал (failed, timeout)"),
    ("no-script", "core отказал (unavailable)"),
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
