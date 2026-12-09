"""
install/awg-resolver-setup.sh — резолвер пользователей (dnsmasq на <подсеть>.1):
прогоном с подставными systemctl/apt-get, а не чтением исходника. Скрипт
переписывает конфиг демона, от которого у пользователей с приватным DNS зависит
весь резолв, — ошибка здесь оставляет людей без интернета.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from tests5.kit.shell import fake_cmd

ROOT =Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "install" / "awg-resolver-setup.sh"


@pytest.fixture()
def host(tmp_path):
    """Подставной хост: systemctl/apt-get пишут в журнал; sed понимает `-i` по-GNU."""
    bin_dir = tmp_path / "bin"; bin_dir.mkdir()
    journal = tmp_path / "journal"
    fake_cmd(bin_dir / "systemctl",
        '#!/bin/sh\necho "systemctl $*" >> "$JOURNAL"\n'
        'case "$1" in list-unit-files) cat "$UNITS" 2>/dev/null ;; is-active) [ -f "$ACTIVE" ] ;; esac\n')
    fake_cmd(bin_dir / "apt-get",
        '#!/bin/sh\necho "apt-get $*" >> "$JOURNAL"\necho "dnsmasq.service enabled" >> "$UNITS"\n')
    # verify зовёт dig @адрес: настоящий слал UDP в 10.8.1.1 с машины
    # разработчика и ждал 3 с на каждый тест
    fake_cmd(bin_dir / "dig", '#!/bin/sh\necho "dig $*" >> "$JOURNAL"\necho 198.51.100.34\n')
    fake_cmd(bin_dir / "sed",
        '#!/bin/sh\nif /usr/bin/sed --version >/dev/null 2>&1; then exec /usr/bin/sed "$@"; fi\n'
        'if [ "$1" = "-i" ]; then shift; exec /usr/bin/sed -i "" "$@"; fi\nexec /usr/bin/sed "$@"\n')
    confd = tmp_path / "dnsmasq.d"; confd.mkdir()
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "JOURNAL": str(journal),
           "UNITS": str(tmp_path / "units"), "ACTIVE": str(tmp_path / "active"),
           "RESOLVER_CONF": str(confd / "awgbot-resolver.conf"),
           "ROUTING_BASE_CONF": str(confd / "awgbot-base.conf"),
           "DNSMASQ_MAIN_CONF": str(tmp_path / "dnsmasq.conf"),
           "DNSMASQ_CONF_DIR": str(confd),
           "DROPIN_DIR": str(tmp_path / "dropin"),
           "DNSMASQ_MARK": str(tmp_path / "etc-awg-bot" / "dnsmasq.installed"),
           "EUID": "0"}
    (tmp_path / "active").write_text("")            # демон «жив»

    def run(*args):
        return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True,
                              text=True, env=env)

    def conf():
        p = confd / "awgbot-resolver.conf"
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def log():
        return journal.read_text(encoding="utf-8") if journal.exists() else ""

    return type("H", (), {"run": staticmethod(run), "conf": staticmethod(conf),
                          "log": staticmethod(log), "dir": tmp_path, "confd": confd})


def _listen(text):
    return [ln.split("=", 1)[1] for ln in text.splitlines() if ln.startswith("listen-address=")]


def test_install_writes_the_config_installs_the_package_and_restarts(host):
    r = host.run("install", "10.8.1.1")
    assert r.returncode == 0, r.stdout + r.stderr
    text = host.conf()
    assert _listen(text) == ["10.8.1.1"]
    assert "bind-interfaces" in text and "cache-size=10000" in text, \
        "других файлов нет — однократные ключи наши"
    assert "bind-dynamic" not in text, "несовместим с bind-interfaces дистрибутива"
    assert "no-resolv" in text and "server=1.1.1.1" in text and "server=1.0.0.1" in text
    assert "stop-dns-rebind" in text
    assert "address=/cloudflare-dns.com/" in text and "address=/use-application-dns.net/" in text
    log = host.log()
    assert "apt-get install -y -q -o DPkg::Lock::Timeout=120 dnsmasq" in log, "юнита не было — пакет ставится"
    assert log.index("apt-get") > 0
    assert "systemctl restart dnsmasq" in log and "systemctl daemon-reload" in log
    dropin = (host.dir / "dropin" / "awgbot-resolver.conf").read_text(encoding="utf-8")
    assert "Restart=on-failure" in dropin, "упавший резолвер = люди без DNS; поднимаем сами"
    assert "StartLimitIntervalSec=0" in dropin, "адрес .1 появляется позже старта — пробуем без лимита"


def test_one_time_keywords_are_not_repeated_across_dnsmasq_files(host):
    """dnsmasq принимает bind-interfaces и cache-size один раз на ВСЕ файлы:
    Ubuntu держит bind-interfaces в /etc/dnsmasq.d/ubuntu-fan (без .conf, но
    читается), а повтор — «illegal repeated keyword» и демон не стартует.
    Ровно так лёг боевой сервер."""
    (host.confd / "ubuntu-fan").write_text("# Ubuntu FAN\nbind-interfaces\n", encoding="utf-8")
    (host.dir / "dnsmasq.conf").write_text("#bind-interfaces\ncache-size=150\n", encoding="utf-8")
    assert host.run("install", "10.8.1.1").returncode == 0
    text = host.conf()
    assert "bind-interfaces" not in text and "cache-size" not in text
    assert _listen(text) == ["10.8.1.1"] and "stop-dns-rebind" in text


def test_install_is_idempotent_and_skips_apt_when_the_unit_exists(host):
    (host.dir / "units").write_text("dnsmasq.service enabled\n", encoding="utf-8")
    assert host.run("install", "10.8.1.1").returncode == 0
    assert host.run("install", "10.8.1.1").returncode == 0
    assert _listen(host.conf()) == ["10.8.1.1"], "повтор не дублирует адрес"
    assert "apt-get" not in host.log()


def test_add_and_remove_keep_the_list_and_refuse_to_empty_it(host):
    assert host.run("install", "10.8.1.1").returncode == 0
    assert host.run("add", "10.9.1.1").returncode == 0
    assert _listen(host.conf()) == ["10.8.1.1", "10.9.1.1"]
    r = host.run("add", "10.9.1.1")
    assert r.returncode == 0 and "уже слушаем" in r.stdout
    assert host.run("remove", "10.8.1.1").returncode == 0
    assert _listen(host.conf()) == ["10.9.1.1"]
    r = host.run("remove", "10.9.1.1")
    assert r.returncode == 1 and "последний адрес" in r.stderr, \
        "снять последний адрес значит оставить пользователей без DNS"
    assert _listen(host.conf()) == ["10.9.1.1"]
    r = host.run("remove", "10.7.7.7")
    assert r.returncode == 0 and "и так не слушали" in r.stdout


def test_add_without_a_config_installs(host):
    assert host.run("add", "10.8.1.1").returncode == 0
    assert _listen(host.conf()) == ["10.8.1.1"] and "apt-get" in host.log()


def test_status_reports_addresses_and_liveness(host):
    r = host.run("status")
    assert r.returncode == 1 and "ADDRS=\n" in r.stdout
    host.run("install", "10.8.1.1")
    r = host.run("status")
    assert r.returncode == 0 and "ADDRS=10.8.1.1\n" in r.stdout and "ACTIVE=1" in r.stdout
    (host.dir / "active").unlink()
    r = host.run("status")
    assert r.returncode == 1 and "ACTIVE=0" in r.stdout


def test_install_fails_loudly_and_rolls_back_when_the_daemon_does_not_come_up(host):
    """Битый конфиг с нашим именем нельзя оставлять: демон в рестарт-цикле —
    все пользователи без DNS. Первая установка — файл снимается."""
    (host.dir / "active").unlink()
    r = host.run("install", "10.8.1.1")
    assert r.returncode == 1 and "не активен" in r.stderr and "возвращён" in r.stderr
    assert host.conf() == "", "новый конфиг снят"


def test_add_rolls_back_to_the_previous_config_when_the_daemon_fails(host):
    assert host.run("install", "10.8.1.1").returncode == 0
    before = host.conf()
    (host.dir / "active").unlink()
    r = host.run("add", "10.9.1.1")
    assert r.returncode == 1 and host.conf() == before, "прежний конфиг возвращён"


def test_syntax_is_checked_before_restart_and_a_bad_config_is_rolled_back(host):
    """dnsmasq --test до рестарта: повтор однократного ключа между файлами
    (ровно так упал боевой сервер на cache-size) ловится без единого рестарта."""
    assert host.run("install", "10.8.1.1").returncode == 0
    before = host.conf()
    dnsmasq = host.dir / "bin" / "dnsmasq"
    fake_cmd(dnsmasq, '#!/bin/sh\necho "illegal repeated keyword at line 25" >&2; exit 1\n')
    r = host.run("add", "10.9.1.1")
    assert r.returncode == 1 and "illegal repeated keyword" in r.stdout + r.stderr
    assert host.conf() == before
    # рестартов два: установка и подъём на прежнем конфиге после отката; с
    # битым конфигом до daemon-reload/restart дело не дошло
    assert host.log().count("systemctl daemon-reload") == 1


def test_plan_changes_nothing_and_needs_no_root(host):
    r = subprocess.run(["bash", str(SCRIPT), "plan", "10.8.1.1"], capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin", "RESOLVER_CONF": str(host.dir / "r.conf"),
                            "DNSMASQ_MAIN_CONF": str(host.dir / "none.conf"),
                            "DNSMASQ_CONF_DIR": str(host.dir / "none.d")})
    assert r.returncode == 0 and "would:" in r.stdout
    assert not (host.dir / "r.conf").exists()


@pytest.mark.parametrize("argv", [["install"], ["install", "nope"], ["add", "10.8.1"], ["bogus"]])
def test_bad_calls_are_refused(host, argv):
    assert host.run(*argv).returncode == 2


def test_script_is_executable_in_the_index():
    out = subprocess.run(["git", "ls-files", "-s", "install/awg-resolver-setup.sh"],
                         cwd=ROOT, capture_output=True, text=True).stdout
    assert out.startswith("100755"), out


# ── override юнита: доезжает до хостов, поставленных прежними версиями ───────

def _dropin(host):
    p = host.dir / "dropin" / "awgbot-resolver.conf"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def test_dropin_is_refreshed_on_add_and_by_its_own_mode(host):
    """Режим install при обновлении бота не повторяется: правка override'а
    (снятый лимит попыток systemd) иначе не доехала бы до давних установок —
    и dnsmasq, падающий на загрузке до появления адреса, гас бы насовсем."""
    host.run("install", "10.8.1.1")
    assert "StartLimitIntervalSec=0" in _dropin(host)
    # хост со старым override'ом: add и dropin приводят его к версии поставки
    (host.dir / "dropin" / "awgbot-resolver.conf").write_text(
        "[Service]\nRestart=on-failure\nRestartSec=5\n", encoding="utf-8")
    host.run("add", "10.9.1.1")
    assert "StartLimitIntervalSec=0" in _dropin(host)
    (host.dir / "dropin" / "awgbot-resolver.conf").write_text("старьё\n", encoding="utf-8")
    out = host.run("dropin")
    assert out.returncode == 0 and "StartLimitIntervalSec=0" in _dropin(host)
    assert "daemon-reload" in host.log(), "после подмены override нужен daemon-reload"


def test_dropin_is_not_rewritten_when_it_already_matches(host):
    """Лишняя запись на флеш и daemon-reload каждый старт бота ни к чему."""
    host.run("install", "10.8.1.1")
    before = (host.dir / "dropin" / "awgbot-resolver.conf").stat().st_mtime_ns
    (host.dir / "journal").write_text("", encoding="utf-8")
    assert host.run("dropin").returncode == 0
    assert (host.dir / "dropin" / "awgbot-resolver.conf").stat().st_mtime_ns == before
    assert "daemon-reload" not in host.log()


def test_dropin_mode_does_nothing_without_a_resolver(host):
    out = host.run("dropin")
    assert out.returncode == 0 and _dropin(host) == ""


def test_doh_lists_are_the_same_in_all_three_scripts():
    """Три копии списка DoH расходились (nextdns только у шлюза): домен, не
    попавший в список резолвера ВПС, уходил бы мимо наборов."""
    import re as _re
    root = Path(__file__).resolve().parents[3] / "install"
    lists = {}
    for name in ("awg-resolver-setup.sh", "routing-host-setup.sh", "routing-gw-setup.sh"):
        text = (root / name).read_text(encoding="utf-8")
        lists[name] = sorted(set(_re.findall(r"^address=/([^/]+)/$", text, _re.M)))
    assert lists["awg-resolver-setup.sh"] == lists["routing-host-setup.sh"] == lists["routing-gw-setup.sh"], lists


def test_dnsmasq_test_reads_the_conf_dir_like_the_unit_does():
    """Голый --test не читает /etc/dnsmasq.d: повтор однократного ключа между
    файлами проходил проверку, а рестарт падал — DNS у пользователей лежал."""
    src = (Path(__file__).resolve().parents[3] / "install" / "awg-resolver-setup.sh").read_text(encoding="utf-8")
    assert 'dnsmasq --test --conf-dir="$DNSMASQ_CONF_DIR",.dpkg-dist,.dpkg-old,.dpkg-new' in src


def test_adopting_the_routing_config_drops_bind_interfaces(host):
    """Конфиг обвязки держал bind-interfaces и cache-size (маршрутизацию
    включили при публичном DNS) — однократные ключи переезжают в наш файл,
    адрес перехвата обвязки остаётся у неё, наши адреса из её файла уходят.
    Иначе после переезда на свой резолвер dnsmasq падал бы на «illegal
    repeated keyword» — без DNS у всех пользователей."""
    base = host.confd / "awgbot-base.conf"
    base.write_text("bind-interfaces\nlisten-address=10.255.53.1\nlisten-address=10.9.1.1\n"
                    "no-resolv\ncache-size=10000\n", encoding="utf-8")
    assert host.run("install", "10.9.1.1").returncode == 0
    text = base.read_text(encoding="utf-8")
    assert "bind-interfaces" not in text and "listen-address=10.255.53.1" in text
    assert "listen-address=10.9.1.1" not in text, "один адрес — в одном файле"
    assert "cache-size" not in text, "cache-size dnsmasq принимает один раз на все файлы"
    ours = host.conf()
    assert "bind-interfaces" in ours and "cache-size=10000" in ours, "ключи переехали к нам"
    assert host.run("add", "10.255.53.1").returncode == 0
    assert "listen-address=10.255.53.1" not in base.read_text(encoding="utf-8")


@pytest.mark.parametrize("how", ["inactive", "test-fails"])
def test_a_rollback_returns_the_routing_config_it_adopted(host, how):
    """Усыновление правит конфиг обвязки до рестарта (снимает bind-interfaces,
    cache-size и наши адреса). Отказ проверки или рестарта возвращал только
    наш файл — dnsmasq прежней схемы поднимался без bind-interfaces на
    0.0.0.0 и перекрывал systemd-resolved."""
    base = host.confd / "awgbot-base.conf"
    before = "bind-interfaces\nlisten-address=10.255.53.1\nlisten-address=10.9.1.1\nno-resolv\ncache-size=10000\n"
    base.write_text(before, encoding="utf-8")
    if how == "inactive":
        (host.dir / "active").unlink()
    else:
        fake_cmd(host.dir / "bin" / "dnsmasq", '#!/bin/sh\necho "illegal repeated keyword" >&2; exit 1\n')
    r = host.run("install", "10.9.1.1")
    assert r.returncode == 1, r.stdout + r.stderr
    assert base.read_text(encoding="utf-8") == before, "конфиг обвязки остался усыновлённым после отката"
    assert host.conf() == "", "новый конфиг снят"
    assert "конфиг обвязки" in r.stdout and "возвращён" in r.stdout, r.stdout


def test_a_successful_adoption_is_not_undone(host):
    base = host.confd / "awgbot-base.conf"
    base.write_text("bind-interfaces\nlisten-address=10.255.53.1\n", encoding="utf-8")
    assert host.run("install", "10.9.1.1").returncode == 0
    assert "bind-interfaces" not in base.read_text(encoding="utf-8")


def test_add_reports_the_listened_addresses_as_separate_words(host):
    assert host.run("install", "10.8.1.1").returncode == 0
    r = host.run("add", "10.9.1.1")
    assert r.returncode == 0, r.stderr
    assert "10.8.1.1 10.9.1.1" in r.stdout and "10.8.1.110.9.1.1" not in r.stdout, r.stdout
