"""install/reserve-zone-setup.sh: форма значений, которые идут в арифметику,
в текст таблицы зоны и в пути.

Источники — окружение (бот: настройки резерва, часть VPN второго сервера),
конфиги сторон линков в каталоге данных бота и состояние зоны `state.json`.
Окружение не по форме — отказ до любых действий в любом режиме (и в
`--status`); элемент списка не по форме — пропуск; в таблицу зоны из
состояния идут только значения по форме.

Цена ошибки: bash вычисляет значение в `$(( … ))` как выражение —
`169.254.77.x[$(cmd)]/30` в `zone_cidr` исполнял команду от root при любом
вызове скрипта, даже `--status`; «;» или «}» в тексте таблицы зоны — своё
правило в пространстве гостя; имя клона — часть пути и имя интерфейса.

Прогон — настоящими функциями скрипта под bash с подставными программами (как
в соседних тестах зоны); следы исполнения — во временном каталоге теста.
"""
from __future__ import annotations

import pytest

from tests.unit.test_reserve_zone_netmap import _Zone as _NmZone
from tests.unit.test_reserve_zone_script import _Box, _unit_text
from tests.unit.test_reserve_zone_two_clones import _Zone as _TakeZone, _conf

pytestmark = pytest.mark.unit


# ── окружение: отказ до любых действий ───────────────────────────────────────
def _bad_env(tmp_path):
    p = tmp_path / "pwn"
    return [
        ("ZONE_CIDR", f"169.254.77.x[$(touch {p})]/30", "подсеть зоны не по форме"),
        ("ZONE_RF_CIDR", f"169.254.77.4/30$(touch {p})", "подсеть зоны не по форме"),
        ("ZONE_TG_CIDR", "169.254.77.8", "подсеть зоны не по форме"),
        ("ZONE_CIDR", "169.254.77.0/30 ; x", "подсеть зоны не по форме"),
        ("TG_TABLE", f"x[$(touch {p})]", "номер таблицы маршрутов не число"),
        ("RF_TABLE", "154;x", "номер таблицы маршрутов не число"),
        ("RSV_ZONE", "awg guest", "имя зоны не по форме"),
        ("RSV_ZONE", "awg;x", "имя зоны не по форме"),
        ("RSV_ZONE", "-awg", "имя зоны не по форме"),
        ("RSV_ZONE", "awgtst-нет-такой", "имя зоны не по форме"),
        ("RSV_RUN", "/run/a b", "каталог не по форме"),
        ("RSV_RUN", "/run/../etc", "каталог не по форме"),
        ("RSV_VAR", "relative/dir", "каталог не по форме"),
        ("RSV_VAR", "/single", "каталог не по форме"),
        ("RSV_STATE_DIR", f"/run/$(touch {p})", "каталог не по форме"),
        ("RSV_LINKS_DIR", "/var/lib/x'y", "каталог не по форме"),
        ("INSTALL_DIR", "/opt/awg-bot;x", "каталог не по форме"),
    ]


@pytest.mark.parametrize("mode", ["--status", "--plan", "--wipe", "--teardown"])
@pytest.mark.parametrize("case", range(17))
def test_environment_out_of_shape_is_refused_in_every_mode(tmp_path, mode, case):
    key, value, why = _bad_env(tmp_path)[case]
    box = _Box(tmp_path)
    r = box.run(mode, **{key: value})
    assert r.returncode != 0, f"{key}={value!r} принят в {mode}:\n{r.stdout}{r.stderr}"
    assert why in r.stderr, r.stderr
    assert not (tmp_path / "pwn").exists(), f"{key}: значение исполнилось командой"
    assert r.stdout == "", f"{mode} начал работу с негодным окружением: {r.stdout!r}"


def test_the_defaults_and_lawful_values_still_give_the_status(tmp_path):
    box = _Box(tmp_path)
    r = box.run("--status", ZONE_CIDR="10.200.0.0/30", TG_TABLE="4242", RSV_ZONE="awg-guest.2_x")
    assert r.returncode == 0 and "zone=" in r.stdout, r.stdout + r.stderr


# ── конфиги сторон линков ────────────────────────────────────────────────────
def test_a_link_address_out_of_shape_is_skipped_without_arithmetic(tmp_path):
    """`Address` стороны линка не адрес IPv4 — сторона пропущена, арифметика
    над ним не считается; соседние стороны на месте."""
    zone = _NmZone(tmp_path)
    links = tmp_path / "links"; links.mkdir()
    (links / "awglink.conf").write_text(f"[Interface]\nAddress = 1.2.3.a[$(touch {tmp_path}/pwn)]/30\n",
                                        encoding="utf-8")
    (links / "awglink2.conf").write_text("[Interface]\nAddress = 10.99.97.5/30\n", encoding="utf-8")
    (links / "awglink3.conf").write_text("[Interface]\nAddress = 10.99.97.9;x/30\n", encoding="utf-8")
    r = zone.sh("link_nets")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["10.99.97.6/32"], r.stdout
    assert not (tmp_path / "pwn").exists(), "адрес из конфига стороны линка исполнился командой"


# ── --take: значения клона ───────────────────────────────────────────────────
@pytest.mark.parametrize("key, value, why", [
    ("GUEST_IF", "awg0;touch pwn", "имя интерфейса клона не по форме"),
    ("GUEST_IF", "../awg0", "имя интерфейса клона не по форме"),
    ("GUEST_IF", "a" * 16, "имя интерфейса клона не по форме"),
    ("GUEST_ADDR", "10.8.1.1/24;x", "адрес клона не по форме"),
    ("GUEST_ADDR", "10.8.1.1", "адрес клона не по форме"),
    ("GUEST_PROBE_ADDR", "10.8.1.130/26 }", "адрес ответчика не по форме"),
    ("GUEST_PROBE_NET", "10.8.1.128", "подсеть зондов не по форме"),
    ("GUEST_PROBE_NET", "10.8.1.128/26; flush ruleset", "подсеть зондов не по форме"),
])
def test_take_with_clone_values_out_of_shape_is_refused_before_the_store(tmp_path, key, value, why):
    zone = _TakeZone(tmp_path)
    env = {"GUEST_IF": "awg0", "GUEST_ADDR": "10.8.1.1/24", key: value}
    r = zone.run("cmd_take", stdin=_conf(45877, 1), **env)
    assert r.returncode != 0 and why in r.stderr, r.stdout + r.stderr
    assert zone.calls("") == [], f"до отказа — вызовы: {zone.calls('')}"
    assert not (tmp_path / "run").exists(), "до отказа тронуто хранилище"


@pytest.mark.parametrize("pair", ["awg1;x=10.8.2.1/24", "awg1=10.8.2.1/24;x", "../x=10.8.2.1/24", "awg1=10.8.2.1"])
def test_an_extra_interface_out_of_shape_is_skipped_with_a_warning(tmp_path, pair):
    zone = _TakeZone(tmp_path)
    r = zone.take(extra=pair, extra_confs={"awg1": _conf(45878, 2)})
    assert "дополнительный интерфейс не по форме — пропущен" in r.stdout, r.stdout + r.stderr
    assert not [c for c in zone.calls("awg setconf") if "awg1" in c], zone.calls("awg setconf")


def test_the_admin_addresses_go_into_the_state_only_as_addresses(tmp_path):
    zone = _TakeZone(tmp_path)
    r = zone.take(GUEST_ADMIN="10.8.1.2 1.2.3.4}; flush ruleset; x 10.8.1.0/24 $(id)")
    assert r.returncode == 0, r.stdout + r.stderr
    assert zone.state().get("admin") == "10.8.1.2 10.8.1.0/24", zone.state()


# ── состояние → таблица зоны ─────────────────────────────────────────────────
def test_values_from_the_state_go_into_the_zone_table_only_in_shape(tmp_path):
    """Состояние зоны — файл в каталоге бота: адрес ответчика, подсеть зондов,
    NETMAP, адреса админа, имена клонов и порт канала не по форме в текст
    таблицы не попадают; годные — попадают."""
    zone = _NmZone(tmp_path)
    zone.put_state(probe_addr="10.8.1.130/26; flush ruleset", probe_net="x }",
                   netmap="10.8.1.0/24=169.254.96.0/24 10.8.2.0/24=1.2.3.4}",
                   admin="10.8.1.2 1.2.3.4}; flush ruleset 10.8.1.3")
    r = zone.sh('zone_nft "awg0 awg1;x"', GUEST_CHANNEL_PORT="8787; flush ruleset")
    assert r.returncode == 0, r.stdout + r.stderr
    text = zone.tables()[-1][0]
    for bad in ("flush", "1.2.3.4", "awg1;x", "x }", "8787;"):
        assert bad not in text, f"в таблице зоны значение не по форме ({bad!r}):\n{text}"
    assert '"awg0"' in text and "8787" in text and "169.254.96.0/24" in text, text
    admin = [c for c in zone.calls() if "admin4" in c]
    assert admin and not [c for c in admin if "1.2.3.4" in c or "flush" in c], admin
    assert any("{ 10.8.1.2 }" in c for c in admin) and any("{ 10.8.1.3 }" in c for c in admin), admin


# ── юниты зоны ───────────────────────────────────────────────────────────────
def _units(tmp_path) -> tuple[str, str]:
    guest = _unit_text(tmp_path)
    return guest, (tmp_path / "dns.service").read_text(encoding="utf-8")


def test_both_zone_units_protect_control_groups(tmp_path):
    """Гость и его резолвер работают от root: без `ProtectControlGroups` они
    могли бы завести себе вложенную группу и выйти из-под ограничений юнита."""
    for name, text in zip(("гость", "резолвер"), _units(tmp_path)):
        assert "ProtectControlGroups=yes" in text.splitlines(), f"{name}: группы не защищены\n{text}"


def test_the_guest_resolver_cannot_reach_the_core_socket(tmp_path):
    _guest, dns = _units(tmp_path)
    hidden = [ln.split("=", 1)[1].split() for ln in dns.splitlines() if ln.startswith("InaccessiblePaths=")]
    assert hidden and "-/run/awg-core" in hidden[0], f"каталог сокета core открыт резолверу гостя: {hidden}"


def test_both_zone_units_cannot_reach_the_agent_socket(tmp_path):
    """Гость и его резолвер — root: каталог сокета агента хоста правами от них не закрыт, только юнитом.
    Через него терминал получает права администратора этого сервера — гостю они не положены."""
    for name, text in zip(("гость", "резолвер"), _units(tmp_path)):
        hidden = [ln.split("=", 1)[1].split() for ln in text.splitlines() if ln.startswith("InaccessiblePaths=")]
        assert hidden and "-/run/awg-agent" in hidden[0], f"{name}: каталог сокета агента открыт: {hidden}"


def test_the_opening_process_protects_control_groups(tmp_path):
    from awgbot.core.zone import opener as O
    from awgbot.core.zone import ops as Z
    props = O.sandbox_props(base=str(tmp_path), data_dir=O.APP_DATA_DIR, env_file=O.APP_ENV_FILE, run_dir=Z.RUN_DIR,
                            var_dir=Z.VAR_DIR, state_dir=Z.STATE_DIR, open_dir=O.OPEN_DIR, memory_mb=192)
    assert "ProtectControlGroups=yes" in props, props
