"""
Сторож строк `run "…"` в генераторах обвязки: routing-host-setup.sh,
routing-link-setup.sh, routing-gw-setup.sh.

Помощник `run` исполняет строку через `sh -c "$*"`: всё, что подставлено в неё
переменной, разбирает оболочка, и значение с «;», кавычкой, `$(…)` или
пробелом становится командой от root. Поэтому в эти строки идут только
переменные, которые скрипт проверил по форме или вычислил сам (константы, то,
что прочитал из ядра, имена из своих же списков). Перечень разрешённых — ниже,
у каждого — почему. Новая переменная в строке `run` роняет тест: прежде чем
дописать её в перечень, проверь её форму в скрипте.

Чего сторож не видит: аргументы функций (`$1`, `$*` и их копии вроде `_t`) —
их форма на совести вызывающих; переменные, собранные в строку заранее и
переданные `run "$x"` одной подстановкой (такой подстановки в скриптах нет —
тест упадёт, если она появится, на имени этой переменной).
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

INSTALL = Path(__file__).resolve().parents[2] / "install"

# Аргументы функций (не отслеживаются) — копии `$1`, `$2` внутри помощников.
ARGS = {"_t"}

ALLOWED: dict[str, dict[str, str]] = {
    "routing-host-setup.sh": {
        "DNS_IF": "is_ifname до действий",
        "DNSMASQ_SERVICE": "is_unit до действий",
        "DNS_ADDR": "is_ip4 до действий",
        "CLIENT_SUBNET": "is_net4 до действий",
        "CLIENT_DNS_ADDR": "is_ip4, когда фасад (только тогда он в командах)",
        "DNS_TABLE": "константа",
        "DNSMASQ_CONF": "константа",
        "_p": "цикл по константам all/default",
    },
    "routing-link-setup.sh": {
        "LINK_IF": "tr -cd + отказ на пустое и «-» в начале",
        "CONF": "CONF_DIR (is_path) + LINK_IF",
        "UNIT_INSTANCE": "из LINK_IF",
        "GW_CONF_OUT": "is_path",
        "GW_BUNDLE_OUT": "is_path",
        "UNIT_TEMPLATE": "is_path",
        "LEGACY_UNIT": "константа",
        "CLIENT_SUBNET": "is_net4",
    },
    "routing-gw-setup.sh": {
        "LINK_IF": "tr -cd 'A-Za-z0-9_.-' | cut -c1-15",
        "UPLINK_IF": "отказ кодом 2, если не имя интерфейса",
        "UPLINK_TABLE": "отказ кодом 2, если не число",
        "TG_MARK": "отказ кодом 2, если не метка",
        "WAN_IF": "отказ кодом 2, если не имя интерфейса (из окружения и из таблицы маршрутов)",
        "HOST_CONF_DIR": "отказ кодом 2, если не полный путь по форме",
        "CLIENT_SUBNET": "tr -cd '0-9./' и шаблон подсети",
        "SRC_CONF": "копия в $GW_ETC (mktemp); в плане run не исполняет",
        "AWG_QUICK": "command -v",
        "LINK_CIDR": "link_cidr_of: /30 из конфига линка, разобранный awk",
        "LAN_IF": "из вывода ip (lan_iface_for)",
        "GW_ETC": "константа", "GUARD_FILE": "константа", "GUARD_TABLE": "константа", "JOIN_TABLE": "константа",
        "FWD_TAG": "константа", "FWD_CHAIN": "константа", "UNIT": "константа", "SYSCTL_CONF": "константа",
        "NETWORKD_UNMANAGED": "константа", "NETWORKD_DROPIN": "константа", "DNSMASQ_D": "константа",
        "DNSMASQ_OVR": "константа", "DNSMASQ_MARK": "константа", "LAN_DUMP": "константа", "LAN_FILE": "константа",
        "LAN_SYSCTL": "константа", "LAN_TABLE": "константа", "LAN_LISTS": "константа", "LAN_DOMAIN": "константа",
        "LAN_SERVICES": "константа", "PEER_SVC_CONF": "константа", "GW_STATUS_FILE": "константа",
        "FW_ENV": "константа",
        "_jt": "$GW_ETC/join.nft", "_ovr": "из UPLINK_IF", "_ovr_want": "mktemp", "_tmp": "константа или mktemp",
        "_f": "циклы по своим именам файлов", "_s": "цикл по lan_vpn4/lan_vpn_nets4",
        "_i": "имена интерфейсов из вывода iptables -S / свои", "_d": "-i/-o",
        "_n": "сети из AllowedIPs проверенного конфига", "n": "цикл по TG_NETS (константа)",
    },
}

# Производные: разрешены, только если разрешён их источник.
DERIVED: dict[str, dict[str, str]] = {
    "routing-gw-setup.sh": {"_dst": "HOST_CONF_DIR", "_before": "HOST_CONF_DIR", "_bak": "HOST_CONF_DIR"},
}


def _paren(s: str, i: int) -> int:
    """Конец `$( … )`, начатого перед `i`; вложенные кавычки и скобки учтены."""
    depth = 1
    while depth:
        ch = s[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "'":
            i = s.index("'", i + 1) + 1
            continue
        if ch == '"':
            _, i = _dq(s, i + 1)
            continue
        depth += (ch == "(") - (ch == ")")
        i += 1
    return i


def _dq(s: str, i: int) -> tuple[str, int]:
    """Строка в двойных кавычках с позиции `i` (после открывающей) — (текст, позиция за закрывающей)."""
    out = []
    while True:
        ch = s[i]
        if ch == "\\":
            out.append(s[i:i + 2]); i += 2
        elif ch == '"':
            return "".join(out), i + 1
        elif s.startswith("$(", i):
            j = _paren(s, i + 2); out.append(s[i:j]); i = j
        elif ch == "`":
            j = s.index("`", i + 1) + 1; out.append(s[i:j]); i = j
        else:
            out.append(ch); i += 1


def run_strings(text: str) -> list[tuple[int, str]]:
    out = []
    for m in re.finditer(r'(?<![\w-])run "', text):
        body, _ = _dq(text, m.end())
        out.append((text.count("\n", 0, m.start()) + 1, body))
    return out


def names(body: str) -> set[str]:
    return set(re.findall(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)", re.sub(r"\\.", "", body)))


def test_the_parser_sees_nested_substitutions_and_skips_escapes():
    text = 'x; run "a $(printf \'%s\' "$LAN_IF" | tr . /) \\$NOT ${B:-c} $1"\nfoo run "z"\n'
    got = run_strings(text)
    assert [b for _, b in got] == ['a $(printf \'%s\' "$LAN_IF" | tr . /) \\$NOT ${B:-c} $1', "z"], got
    assert names(got[0][1]) == {"LAN_IF", "B"}


@pytest.mark.parametrize("name", sorted(ALLOWED))
def test_run_strings_take_only_checked_or_computed_variables(name):
    text = (INSTALL / name).read_text(encoding="utf-8")
    found: dict[str, list[int]] = {}
    strings = run_strings(text)
    assert len(strings) > 10, f"в {name} строк run подозрительно мало — разбор сломался"
    for line, body in strings:
        for var in names(body) - ARGS:
            found.setdefault(var, []).append(line)
    allowed = set(ALLOWED[name]) | {v for v, src in DERIVED.get(name, {}).items() if src in ALLOWED[name]}
    unknown = {v: lines for v, lines in found.items() if v not in allowed}
    assert unknown == {}, (f"{name}: в строках run переменные без проверки формы (строки скрипта): {unknown}")
