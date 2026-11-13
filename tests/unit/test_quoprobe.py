"""Фасад зондов кворума (infra/quoprobe.py) поверх core: текст конфига зонда —
параметрами `zone.quo_up`, снятие и стирание, разбор состояния, каталог
конфигов по роли, порт ответчика из настроек.

Зонды ведёт core подставного хоста (`core_inproc`) с программами голосующего
(`tests/quokit.py`): видно, какие файлы с какими правами легли в каталог
конфигов, что ушло программам и в таблицу пространства.

Цена ошибки: закрытый ключ зонда в аргументах программы или в файле с правами по
умолчанию — читаем всем на хосте; конфиг, оставшийся после неподнятого зонда, —
ключ лежит на диске; ненулевой код, принятый за успех, — бот считает зонд
поднятым, а голоса нет; разбор `--status`, падающий на мусоре, — такт кворума
стоит; каталог конфигов сервера на шлюзе (или наоборот) — `--wipe` при
удалении пары не находит конфигов, ключи остаются на диске; конфиг сервера,
который фасад не разобрал, — зонд второй стороны не поднимается вовсе.
"""
from __future__ import annotations

import types

import pytest

from awgbot.common import config, settings
from awgbot.domain.services.reserve.quorum.probes import ReserveQuorumProbesMixin
from awgbot.infra import coreclient, quoprobe
from awgbot.proto.errors import ApiError
from tests.corekit import File
from tests.quokit import QuoWorld

pytestmark = pytest.mark.unit

PRIV = "P" * 43 + "="                           # ключи — DUMMY по форме
PUB = "U" * 43 + "="
PSK = "K" * 43 + "="
OBF = {"Jc": "4", "Jmin": "10", "Jmax": "50", "H1": "100-200", "I1": "<b 0xc70000000108ce1bc7e1d8a3b4a9><r 16><t><rc 8>"}


def _server_conf(*, target="h", obf=None) -> str:
    """Конфиг зонда ровно тем кодом, которым его собирает сервер
    (`reserve_probe_conf`), над состоянием-заглушкой."""
    stub = types.SimpleNamespace(
        reserve_quorum_proposed=lambda: types.SimpleNamespace(l="a"),
        reserve_probes=lambda: {"a": {"nodes": {"n1": {"addr": "169.254.88.5", "priv": PRIV, "psk": PSK}},
                                      "resp": "169.254.88.1", "resp_clone": "169.254.88.2"}},
        _quorum_server_pubkey=lambda: PUB, _quorum_server_port=lambda: 51820,
        _quorum_server_obf=lambda: dict(OBF if obf is None else obf),
        reserve_own_ip=lambda: "203.0.113.5", reserve_peer_ip=lambda: "198.51.100.7")
    text = ReserveQuorumProbesMixin.reserve_probe_conf(stub, "n1", target)
    assert text, "заглушка не дала конфига"
    return text


CONF = _server_conf()


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    monkeypatch.delenv("QUO_CONF_DIR", raising=False)


@pytest.fixture()
def core(core_inproc):
    """Core прежнего процесса над хостом голосующего; `world` — его программы,
    `dir` — каталог конфигов зондов роли у core."""
    from awgbot.core.zone import ops as Z
    core_inproc.world = QuoWorld(core_inproc.host)
    core_inproc.dir = Z.QUO_DIRS["gateway" if config.ROLE == "gateway" else "server"]
    core_inproc.nsp = f"/run/netns/{Z.QUO_NS}"
    return core_inproc


def _runs(core):
    return [e for e in core.host.events if e.kind == "run"]


def _conf(core, name="awgqah"):
    f = core.host.files.get(f"{core.dir}/{name}.conf")
    return (f.data.decode(), f.mode) if f else None


# ── разбор конфига сервера ───────────────────────────────────────────────────

@pytest.mark.parametrize("target", ["h", "r"])
def test_the_server_conf_becomes_the_same_text_at_core(target):
    """Конфиг, собранный сервером, после разбора фасадом и сборки core — тот же
    текст: ни ключ, ни параметр протокола, ни Endpoint не потерялись."""
    from awgbot.core.zone.ops import render_probe
    text = _server_conf(target=target)
    assert render_probe(quoprobe.probe_of(text)) == text, text


def test_probe_of_takes_the_fields_and_every_protocol_option():
    p = quoprobe.probe_of(CONF)
    assert (p.addr, p.priv, p.peer_pub, p.psk, p.allowed, p.endpoint) == \
        ("169.254.88.5", PRIV, PUB, PSK, "169.254.88.1", "203.0.113.5:51820"), p
    assert [(o.key, o.value) for o in p.opts] == list(OBF.items()), p.opts


def test_probe_of_without_a_preshared_key_has_none():
    text = CONF.replace(f"PresharedKey = {PSK}\n", "")
    assert quoprobe.probe_of(text).psk is None


@pytest.mark.parametrize("key", ["Address", "PrivateKey", "PublicKey", "AllowedIPs", "Endpoint"])
def test_probe_of_without_a_required_line_is_a_quo_error_naming_it(key):
    text = "\n".join(ln for ln in CONF.splitlines() if not ln.startswith(key + " "))
    with pytest.raises(quoprobe.QuoError, match=f"без {key}"):
        quoprobe.probe_of(text)


def test_probe_of_garbage_is_a_quo_error_without_the_key_in_the_text():
    with pytest.raises(quoprobe.QuoError) as e:
        quoprobe.probe_of(f"[Interface]\n{PRIV}\n")
    assert PRIV not in str(e.value), "закрытый ключ зонда в тексте отказа"


# ── up / down / wipe ─────────────────────────────────────────────────────────

def test_raised_tells_a_fresh_probe_from_a_standing_one_by_the_outcome_word(core, monkeypatch):
    """«Поднят заново» или «стоял с тем же конфигом» — по слову итога службы хоста:
    вывод с тем же словом посреди строк решения не меняет."""
    assert quoprobe.raised("awgqah", CONF) is True
    assert quoprobe.up("awgqah", CONF) == quoprobe.UP_SAME, "слово итога службы хоста изменилось"
    assert quoprobe.raised("awgqah", CONF) is False
    from awgbot.core.link.model import Script
    monkeypatch.setattr(quoprobe, "_call", lambda what, call: Script(True, "up: ok", "the same as before\nup: ok"))
    assert quoprobe.raised("awgqar", CONF) is True, "решение принято по слову в выводе"


def test_up_keeps_the_conf_private_and_the_key_off_the_programs(core):
    assert quoprobe.up("awgqah", CONF) == "up: ok"
    assert _conf(core) == (CONF, 0o600), "конфиг зонда с ключом лёг не целиком или не 0600"
    assert not any(p.endswith(".setconf") for p in core.host.files), "временный файл с закрытым ключом зонда остался"
    assert not any(PRIV in " ".join(r.argv) for r in _runs(core)), "закрытый ключ зонда в аргументах программы"
    assert not any(PRIV in str(v) for r in _runs(core) for v in r.env.values()), "ключ зонда в окружении программы"
    assert core.world.links() == ["awgqah"], "интерфейс зонда не под своим именем"
    assert core.calls == ["zone.quo_up"], core.calls


def test_up_adds_the_final_newline_the_last_line_needs(core):
    quoprobe.up("awgqah", CONF.rstrip("\n"))
    assert _conf(core)[0].endswith("Endpoint = 203.0.113.5:51820\n"), "последняя строка конфига без перевода строки"


def test_up_with_the_line_port_overrides_the_own_port(core):
    """Порт ответчика той линии — в правило выхода таблицы зондов; без него —
    свой порт роли."""
    quoprobe.up("awgqah", CONF, port=9911)
    quoprobe.up("awgqar", CONF)
    ports = {n: core.host.files[f"{core.dir}/{n}.port"].data for n in ("awgqah", "awgqar")}
    assert ports == {"awgqah": b"9911\n", "awgqar": f"{quoprobe.port()}\n".encode()}, ports


def test_a_failing_up_raises_and_leaves_no_conf(core):
    from tests.shkit import rule
    core.world.rules.append(rule("ip link add *", rc=2, err="строка 1\nстрока 2\nстрока 3\n"))
    with pytest.raises(quoprobe.QuoError) as e:
        quoprobe.up("awgqah", CONF)
    assert "не поднялся" in str(e.value) and "строка 1" not in str(e.value), "в причине не хвост вывода"
    assert _conf(core) is None, "после отказа конфиг с ключом остался"


def test_a_conf_out_of_shape_does_not_reach_the_host(core):
    """Параметр протокола с чужим ключом — отказ core словами, программы не
    позваны, файла с ключом нет."""
    with pytest.raises(quoprobe.QuoError, match="служба хоста отказала \\(invalid"):
        quoprobe.up("awgqah", CONF.replace("Jc = 4", "PostUp = 4"))
    assert _runs(core) == [] and not any(e.kind == "write" for e in core.host.events)


@pytest.mark.parametrize("answer, words", [
    (ApiError("failed", {"cmd": "ip", "why": "spawn", "os": "EACCES"}), "служба хоста отказала \\(failed, spawn, EACCES"),
    (ApiError("failed", {"cmd": "ip", "why": "timeout", "tail": ""}), "скрипт зондов --down не отработал"),
], ids=["cannot-start", "hangs"])
def test_a_program_that_cannot_start_or_hangs_is_a_quo_error(core, answer, words):
    core.host.files[core.nsp] = File(b"", 0o644)
    core.host.on(("ip", "netns", "exec"), answer)
    with pytest.raises(quoprobe.QuoError, match=words):
        quoprobe.down("awgqah")


def test_down_and_wipe_take_the_probe_away(core):
    quoprobe.up("awgqar", CONF)
    assert quoprobe.down("awgqar") == "down: ok"
    assert _conf(core, "awgqar") is None and core.world.links() == []
    quoprobe.up("awgqah", CONF)
    assert quoprobe.wipe() == "wipe: ok"
    assert core.world.links() == [] and core.world.namespaces() == [] and core.dir not in core.host.dirs


def test_the_guest_instance_never_reaches_core(core, monkeypatch):
    """Гостевой экземпляр (бот второй стороны в зоне резерва) зондами хоста не
    управляет: ни одной операции core, отказ словами, статус пуст."""
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(coreclient, "zone", lambda: (_ for _ in ()).throw(AssertionError("гость дошёл до core")))
    for call in (lambda: quoprobe.up("awgqah", CONF), lambda: quoprobe.down("awgqah"), quoprobe.wipe):
        with pytest.raises(quoprobe.QuoError, match="гостевой"):
            call()
    assert quoprobe.status() == {}
    assert core.calls == [] and core.host.events == [], "гость дошёл до core"


# ── status ───────────────────────────────────────────────────────────────────

def test_status_parses_key_values_and_handshakes(core):
    import time
    from tests.shkit import rule
    core.world.rules.append(rule("awg show awgqah latest-handshakes", out=f"{PUB}\t{int(time.time()) - 37}\n"))
    quoprobe.up("awgqah", CONF)
    quoprobe.up("awgqar", CONF)
    got = quoprobe.status()
    assert got["ns"] == "present" and got["ifaces"] == ["awgqah", "awgqar"] and got["hs"]["awgqar"] is None, got
    assert got["hs"]["awgqah"] in (37, 38, 39), got


def test_status_of_a_failing_read_is_empty_not_an_exception(core):
    core.host.files[core.nsp] = File(b"", 0o644)
    core.host.on(("ip", "netns", "exec"), ApiError("failed", {"cmd": "ip", "why": "timeout", "tail": ""}))
    assert quoprobe.status() == {}


def test_status_without_the_namespace(core):
    assert quoprobe.status() == {"ns": "absent", "ifaces": [], "hs": {}}


def test_status_tolerates_a_handshake_that_is_not_a_number(core):
    from tests.shkit import rule
    core.world.rules.append(rule("awg show awgqah latest-handshakes", out=f"{PUB}\tabc\n"))
    quoprobe.up("awgqah", CONF)
    assert quoprobe.status() == {"ns": "present", "ifaces": ["awgqah"], "hs": {"awgqah": None}}


# ── окружение, каталог, порт ─────────────────────────────────────────────────

@pytest.mark.parametrize("role, side", [("main", "server"), ("gateway", "gateway")])
def test_the_environment_names_the_side_and_core_picks_the_directory(core, monkeypatch, role, side):
    """Агент называет только сторону (роль) и порт; пространство и каталог
    конфигов — константы core по роли (запись в произвольный каталог агенту не
    положена; `QUO_CONF_DIR` окружения — переопределение стенда для обеих)."""
    from awgbot.core.zone import ops as Z
    monkeypatch.setattr(config, "ROLE", role)
    quoprobe.up("awgqah", CONF)
    assert f"{Z.QUO_DIRS[side]}/awgqah.conf" in core.host.files, sorted(core.host.files)
    assert core.world.namespaces() == [Z.QUO_NS]


@pytest.mark.parametrize("role, want", [("gateway", "/var/lib/awg-gw/quorum"), ("main", "DATA/quorum")])
def test_the_conf_dir_follows_the_role(monkeypatch, tmp_path, role, want):
    monkeypatch.setattr(config, "ROLE", role)
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    assert str(quoprobe.conf_dir()) == want.replace("DATA", str(tmp_path))


def test_the_conf_dir_from_the_environment_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("QUO_CONF_DIR", str(tmp_path / "x"))
    assert quoprobe.conf_dir() == tmp_path / "x"


def test_the_port_follows_the_setting_and_falls_back_on_garbage(monkeypatch):
    vals = {"reserve.quorum": {"port": 9911}}
    monkeypatch.setattr(settings, "get", lambda k, d=None: vals.get(k, d))
    assert quoprobe.port() == 9911
    vals["reserve.quorum"] = {"port": "мусор"}
    assert quoprobe.port() == 8789, "мусор в настройке уронил порт, а не дал умолчание"
    vals["reserve.quorum"] = None
    assert quoprobe.port() == 8789


def test_standing_lists_only_probe_confs(monkeypatch, tmp_path):
    monkeypatch.setenv("QUO_CONF_DIR", str(tmp_path))
    for n in ("awgqah.conf", "awgqbr.conf", "awg0.conf", ".awgqah.setconf", "awgqah.conf.bak"):
        (tmp_path / n).write_text("x")
    assert quoprobe.standing() == ["awgqah", "awgqbr"]
    assert quoprobe.present("awgqah") and not quoprobe.present("awgqar")
    assert quoprobe.conf_text("awgqah") == "x" and quoprobe.conf_text("awgqar") == ""


def test_standing_without_the_dir_is_empty(monkeypatch, tmp_path):
    monkeypatch.setenv("QUO_CONF_DIR", str(tmp_path / "нет"))
    assert quoprobe.standing() == []
