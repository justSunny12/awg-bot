"""
install/routing-host-setup.sh копией из /usr/local/sbin (так её зовёт юнит awg-bot-routing на загрузке) при лежащем
журнале возврата на прежнюю версию: скрипт резолвера из каталога установки не исполняется и не ищется, адрес
перехвата, таблица и разрешения входа :53 ставятся как всегда. Копия из каталога поставки (её зовёт служба хоста) и
явный RESOLVER_SETUP журналом не останавливаются. Прогоном целиком (tests5/kit/shkit.py, поле случая `place`).

Цена ошибки: обновление, оборванное питанием между переносом кода и его возвратом, оставляет в каталоге установки
смесь двух версий. Юнит обвязки стартует на загрузке в ту же секунду, что служба хоста, и шёл бы за скриптом
резолвера в эту смесь: нет файла — отказ и повтор каждые 10 с без предела, и всё это время перехвата DNS нет; файл
есть — исполняется код версии, которая не встала, и переписывает файлы резолвера её видом.
"""
from __future__ import annotations

import dataclasses
import re

import pytest

from tests5.kit.shcases import host as H
from tests5.kit.shkit import INSTALL, ROOT, run_case

pytestmark = pytest.mark.unit

HELD_WORDS = "скрипт резолвера не зову"
PLAN_WORDS = "лежит план возврата на прежнюю версию"


def _case(name):
    [c] = [c for c in H.CASES if c.name == name]
    return c


def _resolver_runs(snap):
    return [ln for ln in snap["stdout"] if "awg-resolver-setup.sh" in ln and ln.lstrip().startswith("$ bash")]


def _cmds(snap):
    return [c["cmd"] for c in snap["calls"]]


def _intercept_set_up(cmds):
    return ("nft -f -" in cmds and "ip link add awgdns0 type dummy" in cmds
            and [c for c in cmds if c.startswith("iptables -t filter -I INPUT") and "-p udp --dport 53" in c]
            and [c for c in cmds if c.startswith("iptables -t filter -I INPUT") and "-p tcp --dport 53" in c])


def test_the_unit_copy_takes_the_resolver_script_from_the_install_dir(tmp_path):
    """Опора: путь юнита как он есть — без журнала копия из /usr/local/sbin зовёт скрипт резолвера каталога установки."""
    snap = run_case(_case("apply.sbin"), tmp_path)
    assert snap["rc"] == 0, snap["stderr"]
    assert [ln for ln in _resolver_runs(snap) if "<R>/opt/awg-bot/install/awg-resolver-setup.sh intercept" in ln], \
        snap["stdout"]
    assert "systemctl restart awgbot-dns" in _cmds(snap)


def test_the_unit_copy_without_a_resolver_script_and_without_a_journal_still_fails(tmp_path):
    base = _case("apply.sbin-held.no-install")
    seed = {k: v for k, v in base.seed.items() if k != H.PREV_RETURN}
    snap = run_case(dataclasses.replace(base, name="apply.sbin-alone", seed=seed), tmp_path)
    assert snap["rc"] == 1 and "ОШИБКА[no_dnsmasq]" in "\n".join(snap["stdout"]), snap


def test_with_the_journal_the_unit_copy_does_not_run_the_resolver_script_of_the_install_dir(tmp_path):
    snap = run_case(_case("apply.sbin-held"), tmp_path)
    assert snap["rc"] == 0, snap
    assert "<R>" + H.RESOLVER_MARK not in snap["tree"], "скрипт резолвера из каталога установки исполнен"
    assert _resolver_runs(snap) == [], _resolver_runs(snap)
    out = "\n".join(snap["stdout"])
    assert PLAN_WORDS in out and HELD_WORDS in out, out
    assert _intercept_set_up(_cmds(snap)), _cmds(snap)


def test_with_the_journal_and_no_install_dir_the_unit_copy_does_not_fail(tmp_path):
    """Смесь без install/ (обрыв до его копирования): не отказ и не повтор каждые 10 с — перехват ставится."""
    snap = run_case(_case("apply.sbin-held.no-install"), tmp_path)
    assert snap["rc"] == 0, snap
    assert "ОШИБКА[" not in "\n".join(snap["stdout"] + snap["stderr"]), snap["stdout"]
    assert HELD_WORDS in "\n".join(snap["stdout"])
    assert _intercept_set_up(_cmds(snap)), _cmds(snap)


def test_the_copy_of_the_kit_ignores_the_journal(tmp_path):
    """Копию из каталога поставки зовёт служба хоста: развёртывание, заставшее журнал, идёт целиком."""
    base = _case("apply.dummy")
    held = dataclasses.replace(base, name="apply.dummy-held",
                               seed={**base.seed, H.PREV_RETURN: H.HELD[H.PREV_RETURN]})
    want = run_case(base, tmp_path / "plain")
    got = run_case(held, tmp_path / "held")
    assert got["tree"].pop("<R>" + H.PREV_RETURN) == {"mode": "0644", "text": "seed"}
    assert got == want


def test_an_explicit_resolver_script_is_run_even_with_the_journal(tmp_path):
    base = _case("apply.sbin-held")
    case = dataclasses.replace(base, name="apply.sbin-held.explicit",
                               env={**base.env, "RESOLVER_SETUP": "<R>" + H.RESOLVER_COPY})
    snap = run_case(case, tmp_path)
    assert snap["rc"] == 7, snap
    assert "<R>" + H.RESOLVER_MARK in snap["tree"], "явный RESOLVER_SETUP не исполнен"
    assert HELD_WORDS not in "\n".join(snap["stdout"])


def test_the_rollback_with_the_journal_drops_the_intercept_by_hand(tmp_path):
    """Путь сноса установщиком при лежащем плане: откат обвязки зовётся до сноса каталога состояния с журналом
    (test_wipe_routing_units) — скрипт резолвера из каталога установки не исполняется, файл перехвата снят руками."""
    snap = run_case(_case("rollback.sbin-held"), tmp_path)
    assert snap["rc"] == 0, snap
    assert "<R>" + H.RESOLVER_MARK not in snap["tree"] and _resolver_runs(snap) == [], snap["stdout"]
    assert "<R>" + H.INTERCEPT in snap["gone"], snap["gone"]
    assert "systemctl disable --now awgbot-dns" in _cmds(snap)


def test_the_plan_with_the_journal_names_it_and_changes_nothing(tmp_path):
    snap = run_case(_case("plan.sbin-held"), tmp_path)
    out = "\n".join(snap["stdout"])
    assert snap["rc"] == 0 and PLAN_WORDS in out and HELD_WORDS in out, out
    assert "<R>" + H.RESOLVER_MARK not in snap["tree"]
    changing = [c for c in _cmds(snap) if not c.startswith(("ip link show", "ip addr show", "ip route show",
                                                            "iptables -t filter -C", "iptables -t nat -C",
                                                            "iptables -t nat -S", "nft list", "nft -j list", "id -u"))]
    assert changing == [], changing


def _sh_value(text: str, name: str) -> str:
    [m] = re.findall(rf'^{name}="([^"]*)"', text, flags=re.M)
    return m


def test_the_journal_path_of_the_script_is_the_one_of_the_host_service():
    script = (INSTALL / H.S).read_text(encoding="utf-8")
    main = (ROOT / "awg-bot.sh").read_text(encoding="utf-8")
    core = _sh_value(main, "CORE_STATE_DIR")
    root = _sh_value(main, "UPDATE_ROOT_DIR").replace("$CORE_STATE_DIR", core)
    journal = _sh_value(main, "PREV_RETURN").replace("$UPDATE_ROOT_DIR", root)
    assert _sh_value(script, "PREV_RETURN") == journal == H.PREV_RETURN


def _sbin_copies() -> list[str]:
    text = (INSTALL / "lib" / "updpost.sh").read_text(encoding="utf-8")
    body = text.split("sbin_copies() {", 1)[1].split("\n}\n", 1)[0]
    names = re.findall(r"[\w.-]+\.sh", body)
    assert names, "перечень копий в /usr/local/sbin (sbin_copies, updpost.sh) не найден"
    return sorted(set(names))


def test_unit_copies_name_the_install_dir_only_in_the_known_places():
    """Копии в /usr/local/sbin исполняют юниты на загрузке, когда в каталоге установки может лежать смесь версий:
    каталог установки они называют в двух местах, и у обвязки сервера сразу за ним проверка журнала возврата."""
    copies = _sbin_copies()
    assert set(copies) == {"routing-host-setup.sh", "routing-link-setup.sh", "routing-gw-setup.sh"}, copies
    found: dict[str, list[tuple[int, str]]] = {}
    for name in copies:
        lines = (INSTALL / name).read_text(encoding="utf-8").splitlines()
        found[name] = [(i, ln) for i, ln in enumerate(lines)
                       if not ln.lstrip().startswith("#") and ("/opt/awg-bot" in ln or "../install" in ln)]
    hint = "юнит на загрузке каталог установки не читает: при лежащем журнале возврата там может быть смесь версий"
    assert [ln.strip() for _, ln in found["routing-link-setup.sh"]] == [], hint
    gw = found["routing-gw-setup.sh"]
    assert len(gw) == 1 and "gw-wg-allow.list" in gw[0][1], (hint, gw)
    host = found["routing-host-setup.sh"]
    assert len(host) == 1 and 'RESOLVER_SETUP="/opt/awg-bot/install/awg-resolver-setup.sh"' in host[0][1], (hint, host)
    after = (INSTALL / "routing-host-setup.sh").read_text(encoding="utf-8").splitlines()[host[0][0] + 1]
    assert '"$PREV_RETURN"' in after and "RESOLVER_HELD=1" in after, (hint, after)
