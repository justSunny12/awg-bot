"""
Проверки routing-host-setup.sh — обвяза ВПС под условную маршрутизацию.

Скрипт правит iptables и /etc, гонять его в CI негде. Но самые дорогие ошибки в
нём текстовые: правило встаёт не в том порядке, откат не снимает то, что ставил
apply, подсказка оператору называет несуществующий набор. Всё это ловится
чтением исходника, а цена — выезд на боевой сервер.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
from tests.conftest import SH, fake_cmd

SCRIPT = Path(__file__).resolve().parents[2] / "install" / "routing-host-setup.sh"


def _render_unit(script: str, tmp_path) -> str:
    """Прогоняет ветку --install-unit НАСТОЯЩИМ кодом скрипта и возвращает
    юнит: проверять надо то, что доедет до systemd, вместе с подстановками."""
    block = script[script.index('if [ "$MODE" = "unit" ]'):]
    block = block[:block.index("\nfi\n") + 4]
    unit = tmp_path / "awg-bot-routing.service"
    block = block.replace("UNIT=/etc/systemd/system/awg-bot-routing.service", f'UNIT="{unit}"')
    prog = "\n".join([
        "set -e", 'say(){ :; }', 'step(){ :; }', 'systemctl(){ :; }',
        'install_self(){ printf "/usr/local/sbin/routing-host-setup.sh"; }',
        "MODE=unit", block,
    ])
    r = subprocess.run([SH, "-c", prog], capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    return unit.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def script() -> str:
    return SCRIPT.read_text(encoding="utf-8")


# ── обход перехвата DNS ──────────────────────────────────────────────────────

# Имена, которые клиент обязан отрезолвить обычным DNS, прежде чем уйти в DoH.
# Ловить DoH по адресам бесполезно: эндпоинты живут на CDN, а не на анкасте
# резолвера, — поэтому единственная точка перехвата именно здесь.
DOH_ENDPOINTS = [
    "cloudflare-dns.com",
    "chrome.cloudflare-dns.com",
    "dns.google",
    "dns.quad9.net",
]


@pytest.mark.parametrize("host", DOH_ENDPOINTS)
def test_doh_endpoint_is_nxdomained(script, host):
    """DoH-эндпоинты гасятся в dnsmasq.

    Набор наполняет ТОЛЬКО наш резолвер: готовых списков российских подсетей
    не существует, всё держится на директивах ipset= в dnsmasq. Клиент, ушедший
    в DoH, спрашивает мимо нас и не добавляет в набор ничего — режим у него
    просто не работает. Отказ заметен (российские сервисы ругаются на адрес),
    но со стороны пользователя необъясним, поэтому закрываем его на входе.
    """
    assert f"address=/{host}/" in script


def test_dot_is_rejected_not_dropped(script):
    """DoT (853) режем REJECT'ом.

    DROP заставил бы клиента ждать таймаута на каждом запросе — резолв подвисал
    бы вместо того, чтобы откатиться на :53.
    """
    assert "--dport 853" in script
    assert "-j REJECT --reject-with tcp-reset" in script
    assert re.search(r"--dport 853[^\n]*\n?[^\n]*-j DROP", script) is None


# Шаги 3–4 гоняются настоящим кодом скрипта (ensure_rule/drop_rule,
# dns_table_apply, run по аргументам) с подставным iptables: цепочка — файл,
# строка — правило в том виде, как его передал скрипт; -C/-I [n]/-A/-D честно.
# Подставной nft принимает `nft -f -` и кладёт текст операции файлом. Проверяется
# ИТОГ в цепочке и в тексте таблицы, а не порядок строк в файле: на хосте с
# правилами прежнего выпуска порядок вызовов ничего не гарантирует.

SUBNET = "10.8.1.0/24"
REJECT = f"-s {SUBNET} -p tcp --dport 853 -j REJECT --reject-with tcp-reset"
TAGGED = [f"-s {SUBNET} -m comment --comment awg-bot -j ACCEPT",
          f"-d {SUBNET} -m comment --comment awg-bot -j ACCEPT"]
# прежний выпуск ставил те же разрешения без метки и тем же порядком вызовов,
# то есть REJECT над ними
OLD_RELEASE = [REJECT, f"-d {SUBNET} -j ACCEPT", f"-s {SUBNET} -j ACCEPT"]


def _fake_iptables(tmp_path):
    bin_dir = tmp_path / "bin"; bin_dir.mkdir(exist_ok=True)
    chains = tmp_path / "chains"; chains.mkdir(exist_ok=True)
    fake_cmd(bin_dir / "iptables",
             f'C={chains}\n'
             't=filter; [ "$1" = -w ] && shift\n'
             '[ "$1" = -t ] && { t="$2"; shift 2; }\n'
             'op="$1"; ch="$2"; shift 2; R="$C/$t.$ch"; touch "$R"\n'
             'case "$op" in\n'
             '  -C) grep -qxF -- "$*" "$R"; exit $? ;;\n'
             '  -D) grep -qxF -- "$*" "$R" || exit 1\n'
             '      awk -v r="$*" \'!d && $0 == r {d = 1; next} {print}\' "$R" > "$R.t" && mv "$R.t" "$R"; exit 0 ;;\n'
             '  -A) printf "%s\\n" "$*" >> "$R"; exit 0 ;;\n'
             '  -I) n=1; case "$1" in [0-9]*) n="$1"; shift ;; esac\n'
             '      awk -v r="$*" -v n="$n" \'NR == n {print r; done = 1} {print} END {if (!done) print r}\' "$R" > "$R.t"\n'
             '      mv "$R.t" "$R"; exit 0 ;;\n'
             '  -S) sed "s/^/-A $ch /" "$R"; exit 0 ;;\n'
             'esac\nexit 2\n')
    # таблицы бота нет — прежняя схема, MASQUERADE ставит скрипт; `nft -f -`
    # принимается, текст операции — следующим файлом в loads/
    loads = tmp_path / "loads"; loads.mkdir(exist_ok=True)
    fake_cmd(bin_dir / "nft",
             f'L={loads}\n'
             'if [ "$1" = -f ]; then n=$(ls "$L" | wc -l | tr -d " "); cat > "$L/$n.nft"; exit 0; fi\n'
             'exit 1\n')
    return bin_dir, chains


def _nft_loads(tmp_path) -> list[str]:
    """Тексты операций `nft -f -` по порядку."""
    found = sorted((tmp_path / "loads").glob("*.nft"), key=lambda p: int(p.stem))
    return [p.read_text(encoding="utf-8") for p in found]


def _apply_forward(script: str, tmp_path, start: list[str], *, mode: str = "apply") -> list[str]:
    bin_dir, chains = _fake_iptables(tmp_path)
    (chains / "filter.FORWARD").write_text("".join(r + "\n" for r in start), encoding="utf-8")
    helpers = script[script.index("\nsay()  {") + 1:script.index("\n# Юнит обязан ссылаться")]
    fns = script[script.index("\nensure_rule() {") + 1:script.index("\n# Имя awg-интерфейса нужно")]
    block = script[script.index("# 3) перехват :53"):script.index("# 5) чужой маршрут")]
    prog = "\n".join(["set -e", f"MODE={mode}", f"CLIENT_SUBNET={SUBNET}", "AWG_IF=awg0",
                      "LINK_IF=awglink", "MIGRATION_IF=", "DNS_ADDR=10.8.1.1", "ADMIN_DNS=10.255.53.53",
                      "CLIENT_DNS_FACADE=", helpers, fns, block])
    r = subprocess.run([SH, "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": f"{bin_dir}:/usr/bin:/bin"})
    assert r.returncode == 0, r.stdout + r.stderr
    return [ln for ln in (chains / "filter.FORWARD").read_text(encoding="utf-8").splitlines() if ln]


def _chain_body(text: str, name: str) -> list[str]:
    """Строки цепочки `name` в тексте таблицы (без объявления и скобок)."""
    lines = [ln.strip() for ln in text.splitlines()]
    start = lines.index(f"chain {name} {{")
    end = lines.index("}", start)
    return lines[start + 1:end]


@pytest.mark.parametrize("start", [
    pytest.param([], id="clean-host"),
    pytest.param(OLD_RELEASE, id="old-release-untagged"),
    pytest.param(OLD_RELEASE[1:] + [REJECT], id="old-accepts-above-reject"),
])
def test_dot_reject_ends_up_above_every_accept_in_the_chain(script, tmp_path, start):
    """Отказ DoT (853) после --apply действует на любом исходном состоянии.
    Прежде это был REJECT в FORWARD, и на хосте с правилами прежнего выпуска
    помеченные ACCEPT вставали через -I над ним: DoT проходил, Android Private
    DNS обходил резолвер бота, маршрутизация по DNS-наборам у таких устройств
    молча не работала. Теперь отказ — в своей таблице: отдельная базовая
    цепочка на forward, где reject — окончательный вердикт, какие бы ACCEPT ни
    стояли в чужих. Правило iptables прежнего выпуска снято, своих разрешений —
    по одному, прежние без метки остаются (отличить их от правил AmneziaWG нечем)."""
    chain = _apply_forward(script, tmp_path, start)
    loads = _nft_loads(tmp_path)
    assert len(loads) == 1, f"таблица перехвата ставится не одной операцией: {loads}"
    body = _chain_body(loads[0], "dot_reject")
    assert body[0] == "type filter hook forward priority filter - 5; policy accept;", body
    assert body[1:] == [f"ip saddr {SUBNET} tcp dport 853 reject with tcp reset"], \
        f"в цепочке отказа DoT что-то кроме отказа: {body}"
    assert REJECT not in chain, f"прежний REJECT 853 в FORWARD остался или поставлен заново: {chain}"
    for r in TAGGED:
        assert chain.count(r) == 1, chain
    for r in start:
        if r != REJECT:
            assert r in chain, chain


def test_repeated_apply_over_its_own_rules_keeps_the_order_and_duplicates_nothing(script, tmp_path):
    """Повторный --apply (юнит после ребута, ручной прогон) ничего не дублирует:
    цепочка та же, таблица ставится заново тем же текстом."""
    first = _apply_forward(script, tmp_path, OLD_RELEASE)
    again = _apply_forward(script, tmp_path, first)
    assert again == first, (first, again)
    loads = _nft_loads(tmp_path)
    assert len(loads) == 2 and loads[0] == loads[1], loads
    assert loads[0].startswith("add table inet awg_bot_dns\ndelete table inet awg_bot_dns\n"), \
        "таблица не заменяется целиком: повтор дописал бы правила к стоящим"


def test_the_plan_changes_nothing_and_terminates(script, tmp_path):
    """План (без --apply) на хосте с правилами: run ничего не снимает, и цикл
    снятия обязан выйти, а не крутиться вечно."""
    start = OLD_RELEASE[1:] + [REJECT] + TAGGED
    assert _apply_forward(script, tmp_path, start, mode="plan") == start
    assert _nft_loads(tmp_path) == [], "план поставил таблицу перехвата"


def test_drop_rule_in_the_plan_does_not_spin_on_an_existing_rule(script, tmp_path):
    """drop_rule снимает правило, пока -C его находит. В плане run не исполняет
    ничего, и на хосте с правилом (RETURN резолвера админа, шаг 3) план
    крутился вечно, печатая одно и то же «would: … -D …»."""
    bin_dir, chains = _fake_iptables(tmp_path)
    rule = f"-s {SUBNET} -d 10.255.53.53 -p udp --dport 53 -j RETURN"
    (chains / "nat.PREROUTING").write_text(rule + "\n", encoding="utf-8")
    helpers = script[script.index("\nsay()  {") + 1:script.index("\n# Юнит обязан ссылаться")]
    fns = script[script.index("\nensure_rule() {") + 1:script.index("\n# Имя awg-интерфейса нужно")]
    prog = "\n".join(["set -e", "MODE=plan", helpers, fns, f"drop_rule nat PREROUTING {rule}"])
    r = subprocess.run([SH, "-c", prog], capture_output=True, text=True, timeout=10,
                       env={"PATH": f"{bin_dir}:/usr/bin:/bin"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.count("would: iptables -t nat -D PREROUTING") == 1, r.stdout
    assert (chains / "nat.PREROUTING").read_text(encoding="utf-8") == rule + "\n"


def test_rollback_removes_what_apply_installs(script):
    """Откат снимает правило DoT.

    Забытое в откате правило переживает rollback и продолжает резать 853 уже
    после того, как фичу сняли, — отказ, который никто не свяжет с ботом.
    """
    rollback = script.split('if [ "$MODE" = "rollback" ]', 1)[1]
    assert "--dport 853" in rollback


# ── подсказки оператору ──────────────────────────────────────────────────────

def test_hint_does_not_name_a_set_nobody_creates(script):
    """Подсказки называют только то, что существует: набор общего списка
    (`vpn_base`) и таблицу транзита `inet awg_bot_route` — те же имена, что у
    бота и core. Наборов `ru_base` и `vpn_u<N>` (прежняя раскладка) и ipset
    больше нет: подсказка с несуществующим именем давала ноль на исправном
    хосте и отправляла чинить CAP_NET_ADMIN, который в порядке."""
    from awgbot.core.route import table
    from awgbot.infra.routing import base
    hints = script[script.index('step "Проверка"'):]
    assert "ru_base" not in script and "vpn_u<N>" not in hints and "ipset" not in hints, hints
    assert f"nft list set {table.FAMILY} {table.TABLE} {base.BASE_SET} " in hints, hints
    assert f"nft list table {table.FAMILY} {table.TABLE} " in hints, hints
    assert "iptables -t nat -C POSTROUTING" not in hints, "проверка NAT по правилу, которого скрипт больше не ставит"


def test_fill_hint_uses_a_domain_that_will_be_in_the_set(script):
    """Домен в проверке наполнения обязан быть тем, что реально попадёт в набор.

    Набор перечисляет РОССИЙСКИЕ сервисы — то, что уходит на шлюз. Подсказка с
    заграничным доменом показывала бы ноль на здоровой системе и толкала чинить
    исправное. Раньше здесь стоял huggingface.co: он был верен для упразднённой
    обратной модели, где набор означал «за границу».

    Сверять со списком нельзя — он скачивается, а не зашит. Проверяем то, что
    проверяемо: домен в российской зоне.
    """
    hints = re.findall(r"""dig \+short @\$DNS_ADDR ([^\s"']+)""", script)
    assert hints, "в скрипте нет подсказки с dig — проверка наполнения потерялась"
    # example.com — проверка живости резолвера, она вне списков
    checked = [h for h in hints if h != "example.com"]
    assert checked, "нет ни одной проверки наполнения набора"
    for host in checked:
        assert host.endswith((".ru", ".рф", ".su")), (
            f"{host} не в российской зоне — в набор он не попадёт, "
            f"и подсказка будет врать")


# ── юнит автоприменения ──────────────────────────────────────────────────────

def test_unit_depends_only_on_the_network(script, tmp_path):
    """Юнит обвяза не требует чужих сервисов: иначе после ребута он не поднялся
    бы без них, а фича молча не завелась."""
    unit = _render_unit(script, tmp_path)
    directives = [ln for ln in unit.splitlines() if ln and not ln.startswith("#")]
    assert not any(ln.startswith(("Requires=", "BindsTo=")) for ln in directives), directives
    assert "After=network-online.target" in directives


def test_unit_execstart_points_at_the_installed_script(script, tmp_path):
    """Юнит пишется один раз, а срабатывает после каждого ребута — ExecStart
    обязан звать постоянный путь скрипта."""
    unit = _render_unit(script, tmp_path)
    exec_line = next(ln for ln in unit.splitlines() if ln.startswith("ExecStart="))
    assert "/usr/local/sbin/routing-host-setup.sh --apply" in exec_line


# ── маршрут и DNS: два отказа переезда ───────────────────────────────────────

def test_stale_route_is_removed(script):
    """Мало НЕ ставить свой маршрут — надо снять чужой.

    Чужой via-маршрут перекрывает connected: наружу всё уходит, а ответы
    пользователям отправляются в мёртвую сеть. Диагностика при этом зелёная —
    маршрут ведь есть.
    """
    body = script.split('step "5.', 1)[1].split("step ", 1)[0]
    assert "ip route del" in body
    assert "AWG_IF" in body, "чужой маршрут отличается от connected по интерфейсу"


def test_dnatted_dns_is_allowed_into_input(script):
    """После DNAT назначение — НАШ адрес, и пакет идёт в INPUT, а не в FORWARD.

    При политике DROP он там умирает: пользователь подключается, ходит по голым
    адресам (телеграм работает), а всё, что требует резолва, мертво. В
    """
    assert 'ensure_rule filter INPUT -s "$CLIENT_SUBNET" -d "$DNS_ADDR" -p udp --dport 53 -j ACCEPT' in script
    dnat = script.index("3. Перехват DNS")
    allow = script.index('step "3a.')
    forward = script.index("# 4) выход наружу")
    assert dnat < allow < forward, "разрешение в INPUT должно идти сразу за DNAT"


def test_input_allow_is_rolled_back(script):
    """Откат снимает и разрешения INPUT для DNS пользователей — иначе после отката
    на хосте остаётся дыра к резолверу, которую никто не помнит."""
    rollback = script.split('if [ "$MODE" = "rollback" ]', 1)[1].split("exit 0", 1)[0]
    drops = [ln.strip() for ln in rollback.splitlines() if ln.strip().startswith("drop_rule filter INPUT")]
    assert any("--dport 53" in ln and "-p udp" in ln for ln in drops)
    assert any("--dport 53" in ln and "-p tcp" in ln for ln in drops)


MASQ = f"-s {SUBNET} -j MASQUERADE"
EXEMPT = [f"-s {SUBNET} -o {i} -j ACCEPT" for i in ("awg0", "awglink", "awgmig")]
FOREIGN_NAT = "-s 172.17.0.0/16 ! -o docker0 -j MASQUERADE"
NAT_ENV = {"AWG_IF": "awg0", "LINK_IF": "awglink", "MIGRATION_IF": "awgmig"}


def _guarded(box) -> None:
    """Таблица бота `awg_bot_guard` стоит и маскарадит (её поставил core)."""
    fake_cmd(box.bin / "nft",
             f'printf "nft %s\\n" "$*" >> "{box.log}"\nL={box.loads_dir}\n'
             'if [ "$1" = -f ]; then n=$(ls "$L" | wc -l | tr -d " "); cat > "$L/$n.nft"; exit 0; fi\n'
             'if [ "$1" = -j ]; then echo \'{"nftables": [{"rule": {"expr": [{"masquerade": null}]}}]}\'; exit 0; fi\n'
             'exit 0\n')


@pytest.mark.parametrize("guarded", [False, True], ids=["no-bot-table", "bot-table"])
def test_apply_never_puts_a_masquerade_or_its_exemptions(tmp_path, guarded):
    """NAT пользователей и исключения из него ведёт только таблица бота
    `awg_bot_guard` (её ставит core): «единственная точка» обязана быть
    единственной. Скрипт своих правил NAT не ставит ни при таблице, ни без
    неё — без неё он говорит, что таблицу поставит бот."""
    box = _Box(tmp_path)
    if guarded:
        _guarded(box)
    r = box.run("--apply", env=NAT_ENV)
    assert r.returncode == 0, r.stdout + r.stderr
    nat_puts = [c for c in box.journal() if c.startswith("iptables") and "POSTROUTING" in c
                and (" -I " in c or " -A " in c)]
    assert nat_puts == [], f"скрипт ставит свои правила NAT: {nat_puts}"
    assert box.chain("nat.POSTROUTING") == []
    if guarded:
        assert "MASQUERADE ведёт бот (таблица awg_bot_guard)" in r.stdout, r.stdout
    else:
        assert "MASQUERADE поставит бот таблицей awg_bot_guard" in r.stdout, r.stdout


@pytest.mark.parametrize("guarded", [False, True], ids=["no-bot-table", "bot-table"])
def test_the_former_masquerade_and_exemptions_are_dropped_with_every_copy(tmp_path, guarded):
    """Правила прежней схемы: маскарад подсети стоял ВЫШЕ исключения для линка,
    и пользователи уходили к шлюзу с адресом ВПС (файервол шлюза не узнавал
    устройства администратора). Снимаются все копии — и маскарад, и
    исключения для AWG, линка и переезда, — независимо от того, стоит ли уже
    таблица бота; чужое правило NAT (Docker) остаётся."""
    box = _Box(tmp_path)
    if guarded:
        _guarded(box)
    box.put({"nat.POSTROUTING": [EXEMPT[1], MASQ, FOREIGN_NAT, MASQ, *EXEMPT, EXEMPT[2]]})
    r = box.run("--apply", env=NAT_ENV)
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.chain("nat.POSTROUTING") == [FOREIGN_NAT], box.chain("nat.POSTROUTING")


def test_the_plan_drops_no_nat_rule_and_terminates(tmp_path):
    box = _Box(tmp_path)
    box.put({"nat.POSTROUTING": [MASQ, *EXEMPT]})
    r = box.run(env=NAT_ENV)
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.chain("nat.POSTROUTING") == [MASQ, *EXEMPT], "план снял правила"


def test_rollback_still_drops_the_former_masquerade(script):
    """Откат по-прежнему снимает правило прежней схемы — иначе она не убирается."""
    rollback = script.split('if [ "$MODE" = "rollback" ]', 1)[1]
    assert 'drop_rule nat POSTROUTING -s "$CLIENT_SUBNET" -j MASQUERADE' in rollback


# ── резолвер бота и адрес перехвата ──────────────────────────────────────────
# Блок параметров прогоняется настоящим кодом скрипта с подставным app.yaml
# и конфигом резолвера: важны ВЫЧИСЛЕННЫЕ значения, а не текст.

def _params(script: str, tmp_path, *, dns1: str, dns2: str, resolver_addrs=()) -> dict:
    app = tmp_path / "app.yaml"
    app.write_text("network:\n  subnet_cidr: \"10.8.1.0/24\"\nclient_config:\n"
                   f'  dns1: "{dns1}"\n  dns2: "{dns2}"\n', encoding="utf-8")
    rconf = tmp_path / "resolver.conf"
    if resolver_addrs:
        rconf.write_text("bind-interfaces\n" + "".join(f"listen-address={a}\n" for a in resolver_addrs),
                         encoding="utf-8")
    block = script[script.index("# ── параметры"):script.index("MODE=\"plan\"")]
    prog = (f'_APP_YAML="{app}"\nRESOLVER_CONF="{rconf}"\n' + block
            + '\nprintf "USE_DUMMY=%s\\nDNS_ADDR=%s\\nFACADE=%s\\nREFERENCED=%s\\n" '
              '"$USE_DUMMY" "$DNS_ADDR" "$CLIENT_DNS_FACADE" "$DUMMY_REFERENCED"')
    r = subprocess.run([SH, "-c", prog], capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    return dict(line.split("=", 1) for line in r.stdout.strip().splitlines())


def test_with_the_bot_resolver_the_interception_targets_it_and_needs_no_dummy(script, tmp_path):
    """Свежая установка: dnsmasq бота слушает <подсеть>.1, DNAT :53 старых
    профилей ведёт туда же, dummy-интерфейс не поднимается вовсе."""
    p = _params(script, tmp_path, dns1="10.8.1.1", dns2="10.8.1.1", resolver_addrs=["10.8.1.1"])
    assert p["USE_DUMMY"] == "" and p["DNS_ADDR"] == "10.8.1.1" and p["FACADE"] == ""


def test_without_the_bot_resolver_the_old_scheme_stays(script, tmp_path):
    p = _params(script, tmp_path, dns1="1.1.1.1", dns2="1.0.0.1")
    assert p["USE_DUMMY"] == "1" and p["DNS_ADDR"] == "10.255.53.1" and p["REFERENCED"] == ""


def test_dummy_address_in_client_configs_keeps_the_dummy_alive(script, tmp_path):
    """Адрес dummy вшит в конфиги пользователей (dns2) — dummy обязан жить даже при
    резолвере бота, и перехват остаётся на нём: снять значит оставить людей с
    мёртвым вторым DNS до перевыпуска."""
    p = _params(script, tmp_path, dns1="10.9.1.1", dns2="10.255.53.1", resolver_addrs=["10.9.1.1"])
    assert p["REFERENCED"] == "1" and p["USE_DUMMY"] == "1" and p["DNS_ADDR"] == "10.255.53.1"
    assert p["FACADE"] == "1", "фасадный адрес на dummy тоже оставлен"


def test_facade_address_alone_also_counts_as_referenced(script, tmp_path):
    """Приватный dns1 на dummy без резолвера бота (хост до v2.19) — тоже
    ссылка на dummy."""
    p = _params(script, tmp_path, dns1="10.9.1.1", dns2="10.9.1.1")
    assert p["REFERENCED"] == "1" and p["USE_DUMMY"] == "1" and p["FACADE"] == "1"


def _rollback(script: str, tmp_path, *, referenced: bool) -> str:
    """Ветка --rollback с подставными командами: что она снимет, а что оставит."""
    block = script[script.index('if [ "$MODE" = "rollback" ]'):]
    block = block[:block.index("\n    exit 0\nfi\n") + len("\n    exit 0\nfi\n")]
    block = block.replace("exit 0", "true")
    prelude = "\n".join([
        'say(){ printf "%s\\n" "$*"; }', 'step(){ :; }',
        'run(){ printf "RUN %s\\n" "$*"; }', 'run_quiet(){ printf "RUN %s\\n" "$*"; }',
        'drop_rule(){ printf "DROP %s\\n" "$*"; }',
        # прежний перехват :53 снимает общая с постановкой таблицы функция — здесь её след
        'drop_old_intercept(){ printf "DROP nat PREROUTING (прежний перехват :53)\\n"; }',
        'DNS_TABLE="inet awg_bot_dns"',
        'CLIENT_SUBNET=10.8.1.0/24', 'DNS_ADDR=10.255.53.1', 'CLIENT_DNS_ADDR=10.9.1.1',
        'CLIENT_DNS_FACADE=1', 'CONT_IP=""', 'DNSMASQ_CONF=/etc/dnsmasq.d/awgbot-base.conf',
        'DNSMASQ_SERVICE=dnsmasq', 'DNS_IF=awgdns0',
        f'DUMMY_REFERENCED={"1" if referenced else ""}', 'MODE=rollback',
    ])
    r = subprocess.run([SH, "-c", prelude + "\n" + block], capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_rollback_removes_the_dummy_when_nothing_references_it(script, tmp_path):
    out = _rollback(script, tmp_path, referenced=False)
    assert "RUN ip link del awgdns0" in out and "RUN rm -f /etc/dnsmasq.d/awgbot-base.conf" in out


def test_rollback_keeps_the_dummy_and_its_dnsmasq_while_client_configs_point_at_it(script, tmp_path):
    """Снятие обвязки не имеет права уронить второй DNS у людей: адрес вшит в
    выданные конфиги, перепишет их только переезд — он же и уронит dummy."""
    out = _rollback(script, tmp_path, referenced=True)
    assert "ip link del" not in out and "rm -f /etc/dnsmasq.d/awgbot-base.conf" not in out
    assert "оставлены" in out
    # остальное снимается как прежде
    assert "DROP nat PREROUTING" in out and "DROP filter FORWARD" in out
    assert "RUN rm -f /etc/systemd/system/awg-bot-routing.service" in out


def test_rollback_drops_only_its_own_tagged_forward_accepts(script, tmp_path):
    """Те же разрешения FORWARD для подсети пользователей часто ставит сам
    AmneziaWG (PostUp конфига интерфейса). Откат снимал их по совпадению
    правила — и пользователи на остающемся VPN оставались без пересылки при
    политике DROP. Свои ставятся с меткой awg-bot, и откат снимает только их."""
    out = _rollback(script, tmp_path, referenced=False)
    fwd = [ln for ln in out.splitlines() if ln.startswith("DROP filter FORWARD") and "ACCEPT" in ln]
    assert sorted(fwd) == sorted([
        "DROP filter FORWARD -s 10.8.1.0/24 -m comment --comment awg-bot -j ACCEPT",
        "DROP filter FORWARD -d 10.8.1.0/24 -m comment --comment awg-bot -j ACCEPT",
    ]), fwd
    apply = script[script.index("# 4) выход наружу"):]
    for d in ("-s", "-d"):
        assert f'ensure_rule filter FORWARD {d} "$CLIENT_SUBNET" -m comment --comment awg-bot -j ACCEPT' in apply
        assert f'FORWARD {d} "$CLIENT_SUBNET" -j ACCEPT' not in script, "правило без метки — откат его не снимет"


# ── резолвер админа мимо перехвата :53 ───────────────────────────────────────

def test_the_admin_resolver_is_inserted_above_the_dns_interception(script, tmp_path):
    """Перехват всего :53 пользователей увёл бы запросы устройств админа к
    резолверу админа на резолвер пользователей — без записей awg.internal, то
    есть «SMB в туннеле» молча не работал бы. Исключение — первым правилом
    цепочки перехвата, выше dnat; цепочка — своя и ставится целиком, так что
    порядок не зависит ни от прогонов, ни от чужих правил. Шаг 3 --apply ставит
    именно эту таблицу."""
    _apply_forward(script, tmp_path, [])
    loads = _nft_loads(tmp_path)
    assert len(loads) == 1, loads
    body = _chain_body(loads[0], "dns_intercept")
    assert body == ["type nat hook prerouting priority dstnat; policy accept;",
                    f"ip saddr {SUBNET} ip daddr 10.255.53.53 return",
                    f"ip saddr {SUBNET} meta l4proto {{ tcp, udp }} th dport 53 dnat ip to 10.8.1.1:53"], \
        f"исключение резолвера админа не первым правилом перехвата: {body}"
    step3 = script[script.index('step "3. Перехват DNS'):script.index('step "3a.')]
    assert "dns_table_apply || exit 1" in step3, "шаг 3 не ставит таблицу перехвата (или проглатывает отказ)"


def test_the_admin_resolver_exception_is_rolled_back(script):
    """Откат снимает прежнее исключение резолвера админа (RETURN udp и tcp) — той
    же функцией, что и постановка таблицы: она же снимает прежний перехват на
    любой адрес."""
    rollback = script.split('if [ "$MODE" = "rollback" ]', 1)[1].split("exit 0", 1)[0]
    assert "drop_old_intercept" in rollback, "откат не зовёт снятие прежнего перехвата"
    body = script.split("drop_old_intercept() {", 1)[1].split("\n}\n", 1)[0]
    assert "for _p in udp tcp; do" in body, body
    assert 'drop_rule nat PREROUTING -s "$CLIENT_SUBNET" -d "$ADMIN_DNS" -p "$_p" --dport 53 -j RETURN' in body, \
        "снятие прежнего перехвата оставляет RETURN резолвера админа"


def test_the_admin_resolver_address_comes_from_the_bot_setting(script):
    """Обвязка и бот обязаны говорить об одном адресе: ключ client_config.admin_dns."""
    assert "/^  admin_dns:/" in script and 'ADMIN_DNS="${ADMIN_DNS:-10.255.53.53}"' in script


# ── таблица перехвата DNS и отказа DoT: скрипт целиком ───────────────────────
# Скрипт идёт целиком, как его зовут core (--dns-table), юнит (--apply) и
# человек (план, --rollback): программы хоста подменены в PATH и пишут общий
# журнал, цепочки iptables — файлами, текст `nft -f -` — файлом на операцию.
# Пути /etc скрипта (конфиг dnsmasq, юниты systemd, app.yaml) — во временный
# каталог: машина набора не трогается.

ADMIN_DNS = "10.255.53.53"


def _legacy_rules(dns_addr: str) -> dict[str, list[str]]:
    """Прежние правила перехвата и отказа DoT так, как их ставил прежний выпуск."""
    nat = []
    for p in ("udp", "tcp"):
        nat.append(f"-s {SUBNET} -d {ADMIN_DNS} -p {p} --dport 53 -j RETURN")
        nat.append(f"-s {SUBNET} -p {p} --dport 53 -j DNAT --to-destination {dns_addr}:53")
    return {"nat.PREROUTING": nat, "filter.FORWARD": [REJECT]}


class _Box:
    """Хост для прогона скрипта целиком. `journal()` — вызовы подставных
    программ по порядку (`iptables -t nat -C …`, `nft -f -`, `systemctl …`);
    `chain(имя)` — правила цепочки; `loads()` — тексты операций nft;
    `nft_rc` — код, с которым nft отвечает на `-f -` (1 — отверг);
    `shown_like_iptables` — `-S` печатает правила так, как настоящий iptables
    (`-p udp -m udp --dport …`), а `-C`/`-D` по-прежнему принимают их без
    `-m`, как он же."""

    def __init__(self, tmp_path, *, dns1="1.1.1.1", dns2="1.0.0.1", resolver_addrs=(), app=True, nft_rc=0,
                 shown_like_iptables=False, pinned=False):
        self.root = tmp_path
        self.bin = tmp_path / "bin"; self.bin.mkdir()
        self.chains = tmp_path / "chains"; self.chains.mkdir()
        self.loads_dir = tmp_path / "loads"; self.loads_dir.mkdir()
        self.log = tmp_path / "journal"; self.log.write_text("", encoding="utf-8")
        self.app = tmp_path / "app.yaml"
        if app:
            self.app.write_text(f'network:\n  subnet_cidr: "{SUBNET}"\nclient_config:\n'
                                f'  dns1: "{dns1}"\n  dns2: "{dns2}"\n', encoding="utf-8")
        self.resolver = tmp_path / "resolver.conf"
        if resolver_addrs:
            self.resolver.write_text("bind-interfaces\n" + "".join(f"listen-address={a}\n" for a in resolver_addrs),
                                     encoding="utf-8")
        self.dnsmasq_conf = tmp_path / "awgbot-base.conf"
        self.units = tmp_path / "systemd"
        self.lock = tmp_path / "routing.lock"           # замок обвязки — не в /run машины набора
        if pinned:
            self.pin()
        J = self.log
        fake_cmd(self.bin / "id", 'echo 0\n')
        fake_cmd(self.bin / "iptables",
                 f'printf "iptables %s\\n" "$*" >> "{J}"\nC={self.chains}\n'
                 't=filter; [ "$1" = -w ] && shift 2\n'
                 '[ "$1" = -t ] && { t="$2"; shift 2; }\n'
                 'op="$1"; ch="$2"; shift 2; R="$C/$t.$ch"; touch "$R"\n'
                 'case "$op" in\n'
                 '  -C) grep -qxF -- "$*" "$R"; exit $? ;;\n'
                 '  -D) grep -qxF -- "$*" "$R" || exit 1\n'
                 '      awk -v r="$*" \'!d && $0 == r {d = 1; next} {print}\' "$R" > "$R.t" && mv "$R.t" "$R"; exit 0 ;;\n'
                 '  -A) printf "%s\\n" "$*" >> "$R"; exit 0 ;;\n'
                 '  -I) n=1; case "$1" in [0-9]*) n="$1"; shift ;; esac\n'
                 '      awk -v r="$*" -v n="$n" \'NR == n {print r; done = 1} {print} END {if (!done) print r}\' "$R" > "$R.t"\n'
                 '      mv "$R.t" "$R"; exit 0 ;;\n'
                 + ('  -S) sed -E "s/^/-A $ch /; s/ -p (udp|tcp) / -p \\1 -m \\1 /" "$R"; exit 0 ;;\n'
                    if shown_like_iptables else
                    '  -S) sed "s/^/-A $ch /" "$R"; exit 0 ;;\n')
                 + 'esac\nexit 2\n')
        fake_cmd(self.bin / "nft",
                 f'printf "nft %s\\n" "$*" >> "{J}"\nL={self.loads_dir}\n'
                 'if [ "$1" = -f ]; then n=$(ls "$L" | wc -l | tr -d " "); cat > "$L/$n.nft"; '
                 f'exit {nft_rc}; fi\n'
                 '[ "$1" = -j ] && exit 1\n'            # таблицы awg_bot_guard нет: прежняя схема NAT
                 'exit 0\n')
        fake_cmd(self.bin / "systemctl",
                 f'printf "systemctl %s\\n" "$*" >> "{J}"\n'
                 '[ "$1" = list-unit-files ] && echo "dnsmasq.service enabled enabled"\nexit 0\n')
        fake_cmd(self.bin / "ip", f'printf "ip %s\\n" "$*" >> "{J}"\n'
                                  'case "$1 $2" in "link show") exit 1 ;; esac\nexit 0\n')
        for name in ("sysctl", "dnsmasq"):
            fake_cmd(self.bin / name, f'printf "{name} %s\\n" "$*" >> "{J}"\nexit 0\n')

    UNIT_TEXT = "[Unit]\nDescription=awg-bot routing\n"

    def pin(self) -> Path:
        """Обвязка закреплена своим юнитом (развёртывание `--install-unit`): без
        него `--dns-table` таблицу не ставит."""
        self.units.mkdir(exist_ok=True)
        unit = self.units / "awg-bot-routing.service"
        unit.write_text(self.UNIT_TEXT, encoding="utf-8")
        return unit

    def put(self, rules: dict[str, list[str]]) -> None:
        for name, lines in rules.items():
            (self.chains / name).write_text("".join(r + "\n" for r in lines), encoding="utf-8")

    def chain(self, name: str) -> list[str]:
        f = self.chains / name
        return [ln for ln in f.read_text(encoding="utf-8").splitlines() if ln] if f.exists() else []

    def journal(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines()

    def loads(self) -> list[str]:
        return [p.read_text(encoding="utf-8")
                for p in sorted(self.loads_dir.glob("*.nft"), key=lambda p: int(p.stem))]

    def flock(self, rc: int = 0, *, unpin: bool = False) -> None:
        """Подставной `flock` (на машине набора его может не быть): пишет вызов
        в журнал и отвечает кодом `rc`; `unpin` — пока «ждали замка», откат
        обвязки успел снять её юнит."""
        unit = self.units / "awg-bot-routing.service"
        fake_cmd(self.bin / "flock", f'printf "flock %s\\n" "$*" >> "{self.log}"\n'
                                     + (f'rm -f "{unit}"\n' if unpin else "") + f"exit {rc}\n")

    def run(self, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
        text = SCRIPT.read_text(encoding="utf-8")
        text = (text.replace('DNSMASQ_CONF="/etc/dnsmasq.d/awgbot-base.conf"', f'DNSMASQ_CONF="{self.dnsmasq_conf}"')
                    .replace("/etc/systemd/system", str(self.units))
                    .replace("/run/awg-bot-routing.lock", str(self.lock))
                    .replace("/etc/awg-bot/conf/app.yaml", str(self.app)))
        copy = self.root / "routing-host-setup.sh"
        copy.write_text(text, encoding="utf-8")
        return subprocess.run([SH, str(copy), *args], capture_output=True, text=True, timeout=60,
                              env={"PATH": f"{self.bin}:/usr/bin:/bin", "RESOLVER_CONF": str(self.resolver),
                                   **(env or {})})


def _table(dns_addr: str) -> str:
    return ("add table inet awg_bot_dns\n"
            "delete table inet awg_bot_dns\n"
            "table inet awg_bot_dns {\n"
            "    chain dns_intercept {\n"
            "        type nat hook prerouting priority dstnat; policy accept;\n"
            f"        ip saddr {SUBNET} ip daddr {ADMIN_DNS} return\n"
            f"        ip saddr {SUBNET} meta l4proto {{ tcp, udp }} th dport 53 dnat ip to {dns_addr}:53\n"
            "    }\n"
            "    chain dot_reject {\n"
            "        type filter hook forward priority filter - 5; policy accept;\n"
            f"        ip saddr {SUBNET} tcp dport 853 reject with tcp reset\n"
            "    }\n"
            "}\n")


_CHANGES = re.compile(r"^(iptables .*-[IAD] |nft (?!-j )|systemctl (?!list-unit-files)|ip (link (add|set|del)"
                      r"|addr add|route del)|sysctl -w)")


def test_dns_table_text_is_exact_for_the_bot_resolver(tmp_path):
    """Таблица — дословно: семейство, имена цепочек, хуки и приоритеты, порядок
    правил. Опечатка в любом месте — nft отвергает таблицу целиком, и DNS
    пользователей не перехвачен вовсе (конфиги с 1.1.1.1 уходят мимо резолвера,
    наборы маршрутизации не наполняются), либо таблица встаёт, но с исключением
    резолвера админа ниже перехвата."""
    box = _Box(tmp_path, dns1="10.8.1.1", dns2="10.8.1.1", resolver_addrs=["10.8.1.1"], pinned=True)
    r = box.run("--dns-table")
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.loads() == [_table("10.8.1.1")], box.loads()


@pytest.mark.parametrize("dns1, dns2, resolver, want", [
    pytest.param("10.8.1.1", "10.8.1.1", ["10.8.1.1"], "10.8.1.1", id="bot-resolver"),
    pytest.param("1.1.1.1", "1.0.0.1", [], "10.255.53.1", id="no-resolver-dummy"),
    pytest.param("10.9.1.1", "10.255.53.1", ["10.9.1.1"], "10.255.53.1", id="dummy-named-in-dns2"),
])
def test_interception_target_is_the_bot_resolver_unless_the_dummy_is_named(tmp_path, dns1, dns2, resolver, want):
    """Адрес перехвата — резолвер бота, если он есть и адрес dummy не вшит в
    dns1/dns2 конфигов; иначе — dummy. Не тот адрес — DNS всех пользователей
    уходит туда, где никто не слушает."""
    box = _Box(tmp_path, dns1=dns1, dns2=dns2, resolver_addrs=resolver, pinned=True)
    r = box.run("--dns-table")
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.loads() == [_table(want)], box.loads()


def test_dns_table_mode_runs_only_nft_and_the_legacy_cleanup(tmp_path):
    """--dns-table зовёт core на живом хосте — после обновления и тактом, если
    таблицу снесли. dnsmasq, юниты, интерфейсы и sysctl он не трогает: иначе
    каждый возврат таблицы перезапускал бы резолвер и рвал DNS всем."""
    box = _Box(tmp_path, dns1="10.8.1.1", dns2="10.8.1.1", resolver_addrs=["10.8.1.1"], pinned=True)
    box.put(_legacy_rules("10.8.1.1"))
    r = box.run("--dns-table")
    assert r.returncode == 0, r.stdout + r.stderr
    calls = box.journal()
    assert [c for c in calls if c.startswith("nft")] == ["nft -f -"], calls
    other = [c for c in calls if c != "iptables -t nat -S PREROUTING"          # чтение: прежний перехват на любой адрес
             and not c.startswith(("nft ", "iptables -t nat -C PREROUTING ",
                                   "iptables -t nat -D PREROUTING ",
                                   "iptables -t filter -C FORWARD ",
                                   "iptables -t filter -D FORWARD "))]
    assert other == [], f"--dns-table тронул лишнее: {other}"
    assert not box.dnsmasq_conf.exists(), "--dns-table писал конфиг dnsmasq"
    assert [p.name for p in box.units.iterdir()] == ["awg-bot-routing.service"] and \
        (box.units / "awg-bot-routing.service").read_text(encoding="utf-8") == box.UNIT_TEXT, \
        "--dns-table писал юниты"


def test_legacy_rules_are_dropped_after_the_table_and_all_of_their_copies(tmp_path):
    """Прежние правила iptables — после таблицы: снять их раньше значило бы
    окно, когда DNS пользователей не перехвачен, а DoT открыт. Дубли (прогоны
    прежних выпусков) снимаются все: оставшийся DNAT перебивал бы таблицу.
    Чужие правила иной формы (другая подсеть, DROP вместо REJECT) — на месте."""
    box = _Box(tmp_path, dns1="10.8.1.1", dns2="10.8.1.1", resolver_addrs=["10.8.1.1"], pinned=True)
    rules = _legacy_rules("10.8.1.1")
    foreign_nat = "-s 10.8.2.0/24 -p udp --dport 53 -j DNAT --to-destination 10.8.2.1:53"
    foreign_fwd = ["-s 10.8.2.0/24 -p tcp --dport 853 -j REJECT --reject-with tcp-reset",
                   f"-s {SUBNET} -p tcp --dport 853 -j DROP"]
    box.put({"nat.PREROUTING": rules["nat.PREROUTING"] * 2 + [foreign_nat],
             "filter.FORWARD": [REJECT, foreign_fwd[0], REJECT, foreign_fwd[1]]})
    r = box.run("--dns-table")
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.chain("nat.PREROUTING") == [foreign_nat], box.chain("nat.PREROUTING")
    assert box.chain("filter.FORWARD") == foreign_fwd, box.chain("filter.FORWARD")
    calls = box.journal()
    load = calls.index("nft -f -")
    drops = [i for i, c in enumerate(calls) if " -D " in c]
    assert len(drops) == 10, calls
    assert all(i > load for i in drops), f"прежнее правило снято раньше таблицы: {calls}"


def test_rejected_table_exits_1_and_keeps_the_legacy_rules(tmp_path):
    """nft отверг таблицу — код 1 (core отдаёт отказ, бот пишет его в журнал),
    прежние правила целы: снять их значило бы оставить пользователей без
    перехвата и DoT открытым."""
    box = _Box(tmp_path, dns1="10.8.1.1", dns2="10.8.1.1", resolver_addrs=["10.8.1.1"], nft_rc=1, pinned=True)
    rules = _legacy_rules("10.8.1.1")
    box.put(rules)
    r = box.run("--dns-table")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "nft отверг таблицу inet awg_bot_dns" in r.stderr, r.stderr
    for name, lines in rules.items():
        assert box.chain(name) == lines, f"{name} тронут после отказа nft: {box.chain(name)}"
    assert not any(" -D " in c for c in box.journal()), box.journal()


def test_rejected_table_fails_the_full_apply_too(tmp_path):
    """--apply с отвергнутой таблицей — тоже код 1: бот и юнит не рапортуют
    «обвязка развёрнута» при неразвёрнутом перехвате."""
    box = _Box(tmp_path, nft_rc=1)
    box.put(_legacy_rules("10.255.53.1"))
    r = box.run("--apply")
    assert r.returncode == 1, r.stdout + r.stderr
    assert box.chain("nat.PREROUTING") == _legacy_rules("10.255.53.1")["nat.PREROUTING"]


def test_the_plan_changes_nothing_and_names_the_table(tmp_path):
    """План — ни одной меняющей команды (ни nft, ни iptables -I/-D, ни
    systemctl, ни ip, ни sysctl) и строка о таблице: человек видит, что
    поставится, на хосте, где прежние правила стоят."""
    box = _Box(tmp_path)
    rules = _legacy_rules("10.255.53.1")
    box.put(rules)
    r = box.run()
    assert r.returncode == 0, r.stdout + r.stderr
    changing = [c for c in box.journal() if _CHANGES.match(c)]
    assert changing == [], f"план меняет хост: {changing}"
    assert box.loads() == []
    assert "would: nft -f - (таблица inet awg_bot_dns: перехват :53 на 10.255.53.1, мимо 10.255.53.53; отказ DoT)" \
        in r.stdout, r.stdout
    for name, lines in rules.items():
        assert box.chain(name) == lines


def test_rollback_deletes_the_table_and_the_legacy_rules(tmp_path):
    """Откат снимает таблицу: забытая, она продолжала бы уводить DNS
    пользователей на резолвер, который откат же и снял."""
    box = _Box(tmp_path)
    box.put(_legacy_rules("10.255.53.1"))
    r = box.run("--rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "nft delete table inet awg_bot_dns" in box.journal(), box.journal()
    assert box.chain("nat.PREROUTING") == [] and box.chain("filter.FORWARD") == []


def test_apply_installs_the_table_and_no_iptables_dot_reject(tmp_path):
    """--apply ставит таблицу и не ставит REJECT 853 правилом iptables: два
    отказа в разных местах — второй правился бы порядком чужих ACCEPT, как
    прежде. Разрешения INPUT :53 и FORWARD — по-прежнему iptables (уживание с
    чужой политикой DROP)."""
    box = _Box(tmp_path)
    box.put({"filter.FORWARD": [REJECT]})
    r = box.run("--apply")
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.loads() == [_table("10.255.53.1")], box.loads()
    assert not any("853" in c and (" -I " in c or " -A " in c) for c in box.journal()), box.journal()
    assert REJECT not in box.chain("filter.FORWARD"), box.chain("filter.FORWARD")
    assert f"-s {SUBNET} -d 10.255.53.1 -p udp --dport 53 -j ACCEPT" in box.chain("filter.INPUT")
    assert not any("DNAT" in rule or "RETURN" in rule for rule in box.chain("nat.PREROUTING"))


@pytest.mark.parametrize("args", [("--dns-table",), ()], ids=["dns-table", "plan"])
def test_without_the_bot_settings_file_the_script_does_not_exit_2(tmp_path, args):
    """Конфига бота на машине нет (до установки, после снятия): чтения
    app.yaml не роняют скрипт под set -e кодом 2 — иначе core получал бы отказ
    без причины, а план не печатался бы вовсе."""
    box = _Box(tmp_path, app=False, pinned=True)
    r = box.run(*args)
    assert r.returncode == 0, f"код {r.returncode}: {r.stdout}{r.stderr}"
    if args:
        assert box.loads() == [_table("10.255.53.1")], box.loads()


def _dnat(addr: str, proto: str, *, subnet: str = SUBNET, dport: str = "53") -> str:
    return f"-s {subnet} -p {proto} --dport {dport} -j DNAT --to-destination {addr}"


@pytest.mark.parametrize("shown_like_iptables", [False, True], ids=["plain", "iptables-S"])
def test_dns_table_drops_the_legacy_interception_to_any_former_address(tmp_path, shown_like_iptables):
    """Адрес перехвата с прежнего прогона мог смениться (dummy 10.255.53.1 →
    резолвер бота 10.8.1.1): прежний DNAT на прежний адрес снимается так же,
    как на текущий, — оба протокола, все копии, после того как таблица встала.
    Оставшийся, он стоял бы в nat PREROUTING рядом с таблицей и уводил бы :53
    туда, где после переезда никто не слушает. DNAT :53 чужой подсети и DNAT
    на другой порт (или с другого порта) — не перехват обвязки, они на месте.
    Вариант `iptables-S` — `-S` печатает `-p udp -m udp`, как настоящий."""
    box = _Box(tmp_path, dns1="10.8.1.1", dns2="10.8.1.1", resolver_addrs=["10.8.1.1"],
               shown_like_iptables=shown_like_iptables, pinned=True)
    legacy = [_dnat(f"{a}:53", p) for a in ("10.255.53.1", "10.8.1.1", "10.255.53.1") for p in ("udp", "tcp")]
    foreign = [_dnat("10.8.2.1:53", "udp", subnet="10.8.2.0/24"),
               _dnat("10.8.1.1:5353", "udp"),
               _dnat("10.8.1.1:53", "tcp", dport="5353")]
    box.put({"nat.PREROUTING": [legacy[0], foreign[0], *legacy[1:3], foreign[1], *legacy[3:], foreign[2]]})
    r = box.run("--dns-table")
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.chain("nat.PREROUTING") == foreign, box.chain("nat.PREROUTING")
    calls = box.journal()
    load = calls.index("nft -f -")
    drops = [c for c in calls if c.startswith("iptables -t nat -D PREROUTING")]
    assert sorted(drops) == sorted(f"iptables -t nat -D PREROUTING {rule}" for rule in legacy), drops
    assert all(i > load for i, c in enumerate(calls) if " -D " in c), f"прежнее правило снято раньше таблицы: {calls}"


def test_rejected_table_keeps_the_legacy_interception_to_a_former_address(tmp_path):
    """nft отверг таблицу — прежний DNAT на прежний адрес тоже цел: другого
    перехвата у пользователей нет."""
    box = _Box(tmp_path, dns1="10.8.1.1", dns2="10.8.1.1", resolver_addrs=["10.8.1.1"], nft_rc=1, pinned=True)
    legacy = [_dnat("10.255.53.1:53", p) for p in ("udp", "tcp")]
    box.put({"nat.PREROUTING": legacy})
    r = box.run("--dns-table")
    assert r.returncode == 1, r.stdout + r.stderr
    assert box.chain("nat.PREROUTING") == legacy, box.chain("nat.PREROUTING")


def test_rollback_deletes_the_dns_table_only_after_the_routing_unit_is_gone(tmp_path):
    """Откат снимает таблицу перехвата последним шагом — после того как файл
    юнита обвязки удалён и systemd перечитал юниты. Пока юнит лежит, core
    считает, что таблице положено стоять, и такт посреди отката вернул бы её
    на адрес, где откат уже снял резолвер: DNS пропал бы у всех. Подставной
    nft на `delete table` записывает, лежал ли в этот миг юнит."""
    box = _Box(tmp_path)
    box.units.mkdir()
    unit = box.units / "awg-bot-routing.service"
    unit.write_text("[Unit]\n", encoding="utf-8")
    fake_cmd(box.bin / "nft",
             f'printf "nft %s\\n" "$*" >> "{box.log}"\n'
             f'[ "$1" = delete ] && {{ [ -e "{unit}" ] && echo "unit: на месте" || echo "unit: снят"; }} >> "{box.log}"\n'
             '[ "$1" = -j ] && exit 1\n'
             'exit 0\n')
    r = box.run("--rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not unit.exists(), "откат не снял юнит обвязки"
    calls = box.journal()
    delete = calls.index("nft delete table inet awg_bot_dns")
    assert calls[delete + 1] == "unit: снят", f"таблица снята, пока юнит обвязки лежал: {calls}"
    reloads = [i for i, c in enumerate(calls) if c == "systemctl daemon-reload"]
    assert reloads and reloads[-1] < delete, f"таблица снята раньше, чем systemd перечитал юниты: {calls}"
    assert not [c for c in calls[delete + 2:] if _CHANGES.match(c)], f"после снятия таблицы откат ещё что-то менял: {calls}"


# ── форма значений: до любых действий ────────────────────────────────────────
# Скрипт запускает core от root (`--dns-table`, тактом и по команде бота) и юнит
# при загрузке, а значения он берёт из настроек, которые пишет бот. Значение с
# «;», «}», «|», кавычкой или пробелом в тексте nft — свои команды в той же
# операции ядра (`flush ruleset`, снятие таблиц блокировок), в программе sed —
# команда оболочки. Не по форме — код 2 и ни одного изменения.
def _app(**over) -> str:
    vals = {"subnet_cidr": SUBNET, "dns1": "10.8.1.1", "dns2": "10.8.1.1", "admin_dns": ADMIN_DNS,
            "interface": "awg0", "gw_interface": "awglink", "migration_interface": "awgmig0", **over}
    return (f'network:\n  subnet_cidr: "{vals["subnet_cidr"]}"\n'
            f'awg:\n  interface: "{vals["interface"]}"\n  migration_interface: "{vals["migration_interface"]}"\n'
            f'routing:\n  gw_interface: "{vals["gw_interface"]}"\n'
            f'client_config:\n  dns1: "{vals["dns1"]}"\n  dns2: "{vals["dns2"]}"\n  admin_dns: "{vals["admin_dns"]}"\n')


def _changes(box) -> list[str]:
    return [c for c in box.journal() if _CHANGES.match(c) or c.startswith("nft -f")]


BAD_FROM_SETTINGS = [
    ("subnet_cidr", "10.8.1.0/24; flush ruleset; add table inet x"),
    ("subnet_cidr", "10.8.1.0/24 } table inet awg_gw_guard { "),
    ("subnet_cidr", "10.8.1.0/24|e id"),
    ("subnet_cidr", "$(id)/24"),
    ("subnet_cidr", "10.8.1.0/33"),
    ("subnet_cidr", "10.8.1.256/24"),
    ("subnet_cidr", "10.8.1.0"),
    ("subnet_cidr", "10.8.1.0/24 "),
    ("subnet_cidr", "10.8.1.0/024"),
    ("admin_dns", "10.255.53.53; flush ruleset"),
    ("admin_dns", "10.255.53.53 return; ip saddr 0.0.0.0/0 accept"),
    ("admin_dns", "1.2.3"),
    ("dns1", "10.9.1.1 }"),
    ("dns1", "10.9.1.1'"),
    ("interface", "awg0; id"),
    ("interface", "awg0 x"),
    ("interface", "-awg0"),
    ("gw_interface", "awglink\\x22"),
    ("gw_interface", "a" * 16),
    ("migration_interface", "awgmig0{"),
]


@pytest.mark.parametrize("mode", ["--dns-table", "--apply", "--rollback"])
@pytest.mark.parametrize("key, value", BAD_FROM_SETTINGS, ids=[f"{k}:{v[:24]}" for k, v in BAD_FROM_SETTINGS])
def test_a_setting_out_of_shape_is_exit_2_before_any_change(tmp_path, mode, key, value):
    """Значение из настроек бота не по форме — код 2, причина с именем ключа,
    ни одной меняющей команды: таблица перехвата не ставится, прежняя не
    снимается, правила iptables не трогаются, юнит и dnsmasq — тоже."""
    box = _Box(tmp_path, pinned=True)
    box.app.write_text(_app(**{key: value}), encoding="utf-8")
    rules = _legacy_rules("10.255.53.1")
    box.put(rules)
    r = box.run(mode)
    assert r.returncode == 2, f"{key}={value!r} принят: код {r.returncode}\n{r.stdout}{r.stderr}"
    assert "не по форме" in r.stderr and "ничего не меняю" in r.stderr, r.stderr
    assert _changes(box) == [] and box.loads() == [], f"с негодным значением хост тронут: {_changes(box)}"
    for name, lines in rules.items():
        assert box.chain(name) == lines, f"{name} тронут: {box.chain(name)}"
    assert (box.units / "awg-bot-routing.service").read_text(encoding="utf-8") == box.UNIT_TEXT


ENV_BAD = [
    ("CLIENT_SUBNET", "10.8.1.0/24\n10.8.2.0/24"),
    ("ADMIN_DNS", "10.255.53.53\n1.1.1.1"),
    ("DNS_ADDR", "10.255.53.1\n10.255.53.2"),
    ("CLIENT_SUBNET", "10.8.1.0/24\n}"),
    ("UPSTREAM1", "1.1.1.1; flush ruleset"),
    ("UPSTREAM2", "9.9.9.9\nserver=6.6.6.6"),
    ("DNS_IF", "awgdns0\nawgdns1"),
    ("DNSMASQ_SERVICE", "dnsmasq; id"),
    ("AWG_IF", "awg0\nawg1"),
    ("LINK_IF", "awglink\nx"),
]


@pytest.mark.parametrize("key, value", ENV_BAD, ids=[f"{k}:{i}" for i, (k, _) in enumerate(ENV_BAD)])
def test_a_value_spread_over_lines_is_refused_even_when_each_line_is_in_shape(tmp_path, key, value):
    """Перевод строки внутри значения: каждая строка по отдельности может быть
    по форме (две подсети, два адреса) — а в тексте правила это две записи.
    Значение — ровно одна строка, иначе отказ кодом 2."""
    box = _Box(tmp_path, pinned=True)
    box.put(_legacy_rules("10.255.53.1"))
    r = box.run("--dns-table", env={key: value})
    assert r.returncode == 2, f"{key}={value!r} принят: код {r.returncode}\n{r.stdout}{r.stderr}"
    assert _changes(box) == [] and box.loads() == [], _changes(box)


@pytest.mark.parametrize("key, value", [("subnet_cidr", "10.0.0.0/8"), ("subnet_cidr", "192.168.77.0/24"),
                                        ("admin_dns", "10.255.53.53"), ("dns1", ""), ("dns2", ""),
                                        ("gw_interface", ""), ("migration_interface", ""),
                                        ("interface", "awg-1.x_y"), ("gw_interface", "a" * 15)])
def test_values_in_shape_still_go_through(tmp_path, key, value):
    box = _Box(tmp_path, pinned=True)
    box.app.write_text(_app(**{key: value}), encoding="utf-8")
    r = box.run("--dns-table")
    assert r.returncode == 0, f"{key}={value!r} отвергнут: {r.stdout}{r.stderr}"
    assert len(box.loads()) == 1


@pytest.mark.parametrize("dns", ["2606:4700:4700::1111", "fd00::1", "1.1.1.1, 1.0.0.1"])
def test_an_ipv6_client_dns_allowed_by_the_bot_does_not_break_the_wiring(tmp_path, dns):
    """Бот принимает DNS для конфигов устройств любым адресом IP — и IPv6
    (`ipaddress.ip_address`, ввод в настройках сервера). Сам скрипт такой адрес
    ни в правила, ни в конфиг резолвера не подставляет (фасад — только для
    10.*), а лишь сравнивает со своими: отвергнуть его — оставить без перехвата
    DNS и без обвязки всех пользователей, и при загрузке, и в такте core."""
    box = _Box(tmp_path, pinned=True)
    box.app.write_text(_app(dns1=dns, dns2=dns), encoding="utf-8")
    r = box.run("--dns-table")
    assert r.returncode == 0, f"DNS {dns} из настроек бота уронил обвязку: код {r.returncode}\n{r.stderr}"
    assert len(box.loads()) == 1


# ── таблица перехвата — только там, где обвязка закреплена ───────────────────
def test_dns_table_without_the_routing_unit_is_a_quiet_exit_0_touching_nothing(tmp_path):
    """Юнита обвязки нет (не разворачивали или откатили) — таблице здесь
    стоять не положено: код 0 (core не пишет отказ раз в минуту), ни nft, ни
    iptables, прежние правила на месте."""
    box = _Box(tmp_path, dns1="10.8.1.1", dns2="10.8.1.1", resolver_addrs=["10.8.1.1"])
    rules = _legacy_rules("10.8.1.1")
    box.put(rules)
    r = box.run("--dns-table")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "не закреплена" in r.stdout, r.stdout
    assert [c for c in box.journal() if c.startswith(("nft", "iptables"))] == [], box.journal()
    for name, lines in rules.items():
        assert box.chain(name) == lines


# ── замок: откат обвязки и постановка таблицы не идут разом ──────────────────
@pytest.mark.parametrize("mode", ["--dns-table", "--rollback"])
def test_dns_table_and_rollback_take_the_routing_lock_before_anything(tmp_path, mode):
    """`--dns-table` (core) и `--rollback` (человек) — под общим замком на файле
    в /run, взятым до первой меняющей команды: иначе такт core мог увидеть юнит
    обвязки за миг до его снятия и поставить таблицу уже после отката — на
    адрес, где резолвера больше нет. Ждать замка — не дольше срока."""
    box = _Box(tmp_path, pinned=True)
    box.flock()
    box.put(_legacy_rules("10.255.53.1"))
    r = box.run(mode)
    assert r.returncode == 0, r.stdout + r.stderr
    calls = box.journal()
    locks = [i for i, c in enumerate(calls) if c.startswith("flock ")]
    assert [calls[i] for i in locks] == ["flock -w 120 9"], calls
    changes = [i for i, c in enumerate(calls) if _CHANGES.match(c) or c.startswith("nft -f")]
    assert changes and locks[0] < min(changes), f"меняющая команда раньше замка: {calls}"
    assert box.lock.exists(), "файл замка не тот"


@pytest.mark.parametrize("wait, want", [("20", "20"), ("0", "0"), ("", "120"), ("20s", "120"), ("-5", "120"),
                                        ("1;reboot", "120")],
                         ids=["core", "zero", "empty", "suffix", "negative", "injection"])
def test_the_caller_names_how_long_to_wait_for_the_lock(tmp_path, wait, want):
    """`AWG_ROUTING_LOCK_WAIT` — срок ожидания замка от вызывающего: core даёт
    генератору меньше двух минут и ждёт его ответа сам; ждать 120 с значило бы,
    что core снимет генератор посреди ожидания и чистый отказ «замок занят» не
    дойдёт. Не число — прежние 120 с, а не пустой или чужой аргумент `flock`."""
    box = _Box(tmp_path, pinned=True)
    box.flock()
    r = box.run("--dns-table", env={"AWG_ROUTING_LOCK_WAIT": wait})
    assert r.returncode == 0, r.stdout + r.stderr
    assert [c for c in box.journal() if c.startswith("flock ")] == [f"flock -w {want} 9"], box.journal()


def test_core_gives_the_generator_a_lock_wait_shorter_than_its_run():
    """Срок ожидания замка, что core называет генератору, — целое число секунд
    меньше срока самого прогона: иначе генератор ждал бы замок дольше, чем core
    ждёт генератор."""
    from awgbot.core.dns import ops as dns_ops
    assert 0 < int(dns_ops.LOCK_WAIT_S) < dns_ops.SCRIPT_S, (dns_ops.LOCK_WAIT_S, dns_ops.SCRIPT_S)


@pytest.mark.parametrize("mode", ["--apply", ""])
def test_apply_and_the_plan_do_not_wait_for_the_lock(tmp_path, mode):
    box = _Box(tmp_path, pinned=True)
    box.flock()
    r = box.run(*([mode] if mode else []))
    assert r.returncode == 0, r.stdout + r.stderr
    assert not [c for c in box.journal() if c.startswith("flock")], box.journal()


@pytest.mark.parametrize("mode", ["--dns-table", "--rollback"])
def test_a_busy_lock_is_exit_1_and_nothing_changes(tmp_path, mode):
    """Замок не дался за срок — код 1 (core пишет отказ, такт повторит), ни
    одной меняющей команды."""
    box = _Box(tmp_path, pinned=True)
    box.flock(rc=1)
    rules = _legacy_rules("10.255.53.1")
    box.put(rules)
    r = box.run(mode)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "замок обвязки занят" in r.stderr, r.stderr
    assert _changes(box) == [] and box.loads() == [], _changes(box)
    for name, lines in rules.items():
        assert box.chain(name) == lines


def test_the_routing_unit_is_checked_under_the_lock(tmp_path):
    """Пока `--dns-table` ждал замка, откат дошёл до конца и снял юнит
    обвязки: проверка юнита — уже под замком, таблица не ставится."""
    box = _Box(tmp_path, pinned=True)
    box.flock(unpin=True)
    r = box.run("--dns-table")
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.loads() == [], "таблица поставлена после отката обвязки"
    assert not [c for c in box.journal() if c.startswith(("nft", "iptables"))], box.journal()


# ── снятие прежнего перехвата: подсеть сравнивается полем ────────────────────
def test_a_foreign_subnet_that_matches_ours_as_a_pattern_is_left_alone(tmp_path):
    """Подсеть пользователей прежде шла в шаблон sed, где точка — любой знак:
    чужое правило с `10.8.100/24` совпадало с шаблоном `10.8.1.0/24`, и адрес
    его перехвата уходил в снятие. Теперь подсеть сравнивается полем: чужое
    правило не трогается и в снятие не попадает; свои прежние — снимаются."""
    box = _Box(tmp_path, dns1="10.8.1.1", dns2="10.8.1.1", resolver_addrs=["10.8.1.1"], pinned=True)
    foreign = _dnat("10.77.0.9:53", "udp", subnet="10.8.100/24")
    own = _dnat("10.255.53.1:53", "udp")
    box.put({"nat.PREROUTING": [foreign, own]})
    r = box.run("--dns-table")
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.chain("nat.PREROUTING") == [foreign], box.chain("nat.PREROUTING")
    touched = [c for c in box.journal() if "10.77.0.9" in c]
    assert touched == [], f"адрес чужого перехвата пошёл в снятие: {touched}"


def test_a_facade_dns_with_a_command_is_exit_2_and_runs_nothing(tmp_path):
    """`dns1: "10.0.0.1;touch …;"` — фасад включается по началу `10.`, а
    адрес уходит в `run "ip addr add …"`: отказ кодом 2, команда не исполнена."""
    box = _Box(tmp_path, dns1=f"10.0.0.1;touch {tmp_path}/pwn;", dns2="1.1.1.1", pinned=True)
    r = box.run("--apply")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "client_config.dns1" in r.stderr and not (tmp_path / "pwn").exists(), r.stderr
    assert _changes(box) == [], _changes(box)


@pytest.mark.parametrize("dns", ["8.8.8.8;x", "1.1.1.1 }", "dns.example"])
def test_a_non_facade_dns_is_only_compared_and_not_judged(tmp_path, dns):
    """Не `10.*` — фасада нет, значение скрипт лишь сравнивает со своими и в
    команды не подставляет: форма его не судится (бот принимает и IPv6)."""
    box = _Box(tmp_path, pinned=True)
    box.app.write_text(_app(dns1=dns, dns2="1.1.1.1"), encoding="utf-8")
    r = box.run("--dns-table")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not any(dns in c for c in box.journal()), box.journal()
