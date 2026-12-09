"""Файл записей сервисов SMB соседних сетей: один рендер и один белый список строк на обе стороны —
резолвер администратора на сервере (`dns.records_put`) и помощник записей соседей на шлюзе
(`lan.services_put`, проверка — `tests5/core/lan/test_core5_lan_services_render.py`).

Цена ошибки: правка правила уникальности меток в одной из двух копий — файлы записей на сервере и
на шлюзе расходятся, две записи с одной меткой сливаются в один сервер с двумя целями SRV; белый
список шире шаблонов помощника — строка `server=/`, `address=/` или `conf-file=` из канала доходит
до конфига резолвера, который работает от root.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from awgbot.core.dns.model import LINE_RES, SmbService, lines_ok, render_records
from tests5.core.dns._make import ADMIN_CONF
from tests5.core.route._make import changed_files
from tests5.kit.core import outcome

# одна метка хоста и одно имя без учёта регистра у двух записей
TWINS = (SmbService("NAS", "nas", "192.0.2.10", 445), SmbService("nas", "nas", "192.0.2.11", 445))
HOSTS = ["nas", "nas-2"]
INSTANCES = ["NAS._smb._tcp.awg.internal", "nas 2._smb._tcp.awg.internal"]
NETS = ("192.0.2.0/24",)
DG = "0123456789abcdef"
HELPER = Path(__file__).resolve().parents[3] / "install" / "routing-gw-setup.sh"


@pytest.fixture()
def admin(core_system):
    core_system.file(ADMIN_CONF, "listen-address=10.255.53.53\nserver=10.8.1.1\n")
    core_system.program("dnsmasq", out="dnsmasq: syntax check OK.\n")
    core_system.program("systemctl", out="active\n")
    return core_system


def unique_records(text: str) -> tuple[list[str], list[str]]:
    """Метки хостов (`host-record`) и инстансы (`srv-host`) файла записей — по порядку."""
    lines = text.splitlines()
    hosts = [ln.split("=", 1)[1].split(".", 1)[0] for ln in lines if ln.startswith("host-record=")]
    inst = [ln.split('"')[1] for ln in lines if ln.startswith("srv-host=")]
    return hosts, inst


def test_two_records_with_one_label_are_made_unique_in_the_admin_resolver_file(core_system, core_as, admin):
    before = core_system.tree("/etc")
    assert core_as("agent").call("dns.records_put", services=TWINS, nets=NETS, digest=DG) is True
    texts = [d.decode() for d in changed_files(before, core_system.tree("/etc")).values() if d is not None]
    assert len(texts) == 1, texts
    assert unique_records(texts[0]) == (HOSTS, INSTANCES), texts[0]
    assert lines_ok(texts[0])


@pytest.mark.parametrize("line", ["server=/awg.internal/192.0.2.53", "address=/awg.internal/192.0.2.53",
                                  "conf-file=/etc/dnsmasq.conf", "host-record=nas.awg.internal,192.0.2.10\nserver=/x/"])
def test_the_whitelist_refuses_a_line_that_steers_the_resolver(line):
    good = render_records([{"n": "NAS", "h": "nas", "a": "192.0.2.10", "p": 445}], ["0.2.0.192.in-addr.arpa"],
                          "# owner", DG)
    assert lines_ok(good)
    assert not lines_ok(good + line + "\n")


def _helper_patterns() -> list[str]:
    """Шаблоны `grep -Ev` помощника записей соседей на шлюзе — как их видит grep после оболочки."""
    text = HELPER.read_text(encoding="utf-8")
    domain = re.search(r"^DOMAIN='([^']*)'$", text, re.M)
    assert domain, "нет DOMAIN у помощника"
    start = text.index("grep -Ev -e '^#.*$'")
    block = text[start:text.index('"$SRC" >/dev/null', start)]
    out = []
    for single, double in re.findall(r"""-e '([^']*)'|-e "((?:[^"\\]|\\.)*)\"""", block):
        if single:
            out.append(single)
            continue
        word = re.sub(r'\\([\\$"`])', r"\1", double.replace("$DOMAIN", "\0"))
        out.append(word.replace("\0", domain.group(1)))
    return out


def test_the_whitelist_is_the_helper_whitelist_on_the_gateway():
    helper = _helper_patterns()
    assert "^$" in helper, "помощник пропускает пустые строки, белый список — тоже (`lines_ok`)"
    assert sorted(p for p in helper if p != "^$") == sorted(p.pattern for p in LINE_RES)


@pytest.mark.parametrize("out, err, said", [("noise from stdout\n", "dnsmasq: bad option at line 3\n", "bad option"),
                                            ("dnsmasq: bad option at line 3\n", "", "bad option")],
                         ids=["errors", "only-stdout"])
def test_a_refused_check_names_the_step_the_program_and_its_errors(core_system, core_as, admin, out, err, said):
    core_system.program("dnsmasq", code=1, out=out, err=err, has=["--test"])
    got = core_as("agent").refused("dns.records_put", services=TWINS[:1], nets=NETS, digest=DG)
    outcome.assert_refusal(got, "failed", "test", program="dnsmasq", code=1)
    assert said in got.data["detail"], got.data
    if err:
        assert "noise" not in got.data["detail"], "вывод ошибок есть — обычный вывод в отказ не идёт"
