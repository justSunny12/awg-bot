"""awg-bot.sh: свой резолвер VPN-транзита шлюза (`awg-gw-dns.service`, каталог
/etc/awg-gw/dns) в снимке данных и при возврате на прежнюю версию (prev_host_files,
ph_dns_back и prev_host_apply в install/lib/prevetc.sh).

Юнит резолвера — свой раздел снимка (gw-dns-unit), каталог — внутри каталога обвязки.
Вернулись другими — резолвер включается и перезапускается, только когда вернувшийся
conf.d называет ему адреса (`listen-address=`); иначе — остановка и снятие с
автозагрузки, без перезапуска: экземпляр без адреса сел бы на все адреса хоста, где
может слушать DNS другого хозяина. Ни один вызов не идёт к системной службе dnsmasq.

Перед подъёмом — порт 53 адресов экземпляра и всех адресов по правилу скрипта обвязки: держит
чужой (свой MainPID не в счёт) — остановка и снятие с автозагрузки без перезапуска; «перезапущен» —
только после факта привязки, иначе предупреждение с командой журнала. Вернувшийся юнит резолвера
systemd перечитывает до юнитов интерфейсов.

Цена ошибки: после возврата на версию, где транзит был выключен, свой экземпляр
продолжал бы жить на автозагрузке с файлами, которых прежняя версия не знает; без
юнита в снимке — резолвер нового вида под прежней обвязкой.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from tests5.scripts.update.test_rollback_gw_files import _GwFiles
from tests5.scripts.update.test_update_boot_iface_starting import GW
from tests5.scripts.update.test_update_prev_data import _files

pytestmark = pytest.mark.unit

DNS = "awg-gw-dns.service"
DNS_UNIT = "[Unit]\nAfter=awg-quick@awgup.service\n[Service]\nExecStart=/usr/sbin/dnsmasq -k\n"
LISTEN = "listen-address=127.0.0.1,192.0.2.10\nserver=198.51.100.53@awgup\n"
OWN = ('127.0.0.1:53 0.0.0.0:* users:(("dnsmasq",pid=4242,fd=4))',
       '192.0.2.10:53 0.0.0.0:* users:(("dnsmasq",pid=4242,fd=6))')


class _Res(_GwFiles):
    """Шлюз со своим резолвером: юнит рядом с юнитом обвязки, conf.d внутри каталога обвязки."""

    def __init__(self, tmp: Path):
        super().__init__(tmp)
        # Свой экземпляр держит адреса своего conf.d (LISTEN), как живой после рестарта: без этого
        # каждый подъём ждал факта привязки до срока и кончался предупреждением. Строки ss про sshd
        # остаются; чужого слушателя и незанятый адрес тест задаёт сам (`listeners`).
        ss = self.sd / "ss.out"
        ss.write_text(ss.read_text(encoding="utf-8") + "".join(f"UNCONN 0 0 {ln}\n" for ln in OWN), encoding="utf-8")
        (self.sd / "mainpid").write_text("4242", encoding="utf-8")

    def res_put(self, conf: str | None = LISTEN, unit: str | None = DNS_UNIT) -> None:
        f = self.unit_file.parent / DNS
        if unit is None:
            f.unlink(missing_ok=True)
        else:
            f.write_text(unit, encoding="utf-8")
        confd = self.gwetc / "dns" / "conf.d"
        confd.mkdir(parents=True, exist_ok=True)
        (confd / "awg-gw-base.conf").write_text(conf if conf is not None else "server=198.51.100.53\n",
                                                encoding="utf-8")

    def res_calls(self) -> list[str]:
        """Что меняло юнит резолвера (вопросы о MainPID — чтения, не в счёт)."""
        return [c for c in self.did() if DNS in c and not c.startswith("systemctl show")]

    def listeners(self, *lines: str, mine: str = "") -> None:
        """Слушатели :53 по `ss -Hlnup` и MainPID своего юнита."""
        (self.sd / "ss.out").write_text("".join(f"UNCONN 0 0 {ln}\n" for ln in lines), encoding="utf-8")
        (self.sd / "mainpid").write_text(mine, encoding="utf-8")

    def system_dnsmasq(self) -> list[str]:
        return [c for c in self.log() if c.split() and c.split()[-1] in ("dnsmasq", "dnsmasq.service")]


def test_the_snapshot_takes_the_resolver_unit_and_its_dir_with_the_plumbing(tmp_path):
    host = _Res(tmp_path)
    host.res_put()
    host.post_update()
    h = host.snap / "host"
    assert _files(h / "gw-dns-unit") == {DNS: DNS_UNIT.encode()}
    assert _files(h / "awg-gw")["dns/conf.d/awg-gw-base.conf"] == LISTEN.encode()
    meta = host.meta()
    assert meta["SHA"][f"host/gw-dns-unit/{DNS}"] == hashlib.sha256(DNS_UNIT.encode()).hexdigest()


def test_a_resolver_with_addresses_comes_back_enabled_and_restarted_before_the_plumbing(tmp_path):
    host = _Res(tmp_path)
    host.res_put()
    host.updated()
    host.res_put(conf=LISTEN.replace("192.0.2.10", "192.0.2.20"), unit=DNS_UNIT + "RestartSec=1\n")
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (host.unit_file.parent / DNS).read_text(encoding="utf-8") == DNS_UNIT
    did = host.did()
    assert host.res_calls() == [f"systemctl enable {DNS}", f"systemctl restart {DNS}"], did
    assert did.index("systemctl daemon-reload") < did.index(f"systemctl restart {DNS}") \
        < did.index(f"systemctl restart {GW}"), did
    assert host.system_dnsmasq() == [], host.log()
    assert "journalctl -u awg-gw-dns" not in r.stdout + r.stderr, "занятые адреса не узнаны привязкой"


def test_a_resolver_absent_at_the_snapshot_is_stopped_disabled_and_its_unit_dropped(tmp_path):
    """Транзит включили после снимка: юнит, появившийся после, уходит, экземпляр останавливается."""
    host = _Res(tmp_path)
    host.updated()
    host.res_put()
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (host.unit_file.parent / DNS).exists() and not (host.gwetc / "dns").exists()
    assert host.res_calls() == [f"systemctl stop {DNS}", f"systemctl disable {DNS}"], host.did()
    assert host.system_dnsmasq() == [], host.log()


def test_a_resolver_without_addresses_in_the_returned_conf_is_stopped_and_not_restarted(tmp_path):
    host = _Res(tmp_path)
    host.res_put(conf=None)
    host.updated()
    host.res_put()
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (host.unit_file.parent / DNS).exists()
    assert host.res_calls() == [f"systemctl stop {DNS}", f"systemctl disable {DNS}"], host.did()


def test_an_unchanged_resolver_is_left_alone(tmp_path):
    host = _Res(tmp_path)
    host.res_put()
    host.updated()
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.res_calls() == [], host.did()


def test_a_plumbing_dir_back_without_any_resolver_does_not_touch_the_resolver(tmp_path):
    """Каталог обвязки вернулся другим, а резолвера не было ни в снимке, ни после — трогать нечего."""
    host = _Res(tmp_path)
    host.updated()
    host.etc_put(state="DUMMY run result of the new version\n")
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.res_calls() == [] and host.system_dnsmasq() == [], host.did()


def _changed(tmp_path) -> _Res:
    host = _Res(tmp_path)
    host.res_put()
    host.updated()
    host.res_put(unit=DNS_UNIT + "RestartSec=1\n")
    return host


@pytest.mark.parametrize("taken", ['192.0.2.10:53 0.0.0.0:* users:(("pihole-FTL",pid=777,fd=5))',
                                   '*:53 *:* users:(("named",pid=778,fd=5))'], ids=["lan-addr", "all-addrs"])
def test_a_foreign_listener_on_the_resolver_port_keeps_it_down_and_untouched(tmp_path, taken):
    host = _changed(tmp_path)
    host.listeners(taken)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.res_calls() == [f"systemctl stop {DNS}", f"systemctl disable {DNS}"], host.did()
    assert not [c for c in host.did() if "77" in c or "pihole" in c or "named" in c], host.did()
    assert host.system_dnsmasq() == [], host.log()


def test_its_own_listener_is_not_foreign_and_the_restart_is_told_after_the_bind(tmp_path):
    host = _changed(tmp_path)
    host.listeners(*OWN, mine="4242")
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.res_calls() == [f"systemctl enable {DNS}", f"systemctl restart {DNS}"], host.did()
    assert "journalctl -u awg-gw-dns" not in r.stdout + r.stderr


def test_a_restart_without_the_bind_is_not_told_as_done(tmp_path):
    host = _changed(tmp_path)
    host.listeners(OWN[0], mine="4242")          # адрес локальной сети не занят
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.res_calls() == [f"systemctl enable {DNS}", f"systemctl restart {DNS}"], host.did()
    assert "journalctl -u awg-gw-dns" in r.stdout + r.stderr


def test_a_returned_resolver_unit_is_reloaded_before_the_link_return_starts_the_plumbing(tmp_path):
    host = _Res(tmp_path)
    host.res_put()
    host.updated()
    host.rekeyed()
    host.res_put(unit=DNS_UNIT + "RestartSec=1\n")
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    did = host.did()
    assert did.index("systemctl daemon-reload") < did.index(f"systemctl start {GW}"), did
    assert "journalctl -u awg-gw-dns" not in r.stdout + r.stderr, "занятые адреса не узнаны привязкой"
