"""РФ-доступ через второй сервер на хосте (infra/routing/rfpeer): файл согласия
для обвязки файервола, адреса линка пары из его конфига, правило 151 у
транзитного, `AllowedIPs` пира линка пары у просящего, рукопожатие линка пары.

Пир линка пары читает и правит core (`iface.show`, `iface.peer_allowed_live`):
его интерфейсы — `core_inproc.awg()` (`tests/corekit.py`: `Awg`, пиры ядра и
`awg set`); правило 151 ставит core (политика маршрутизации), его ядро —
`core_inproc.route` (`ip_rules` в форме `ip -j rule`). Сам процесс бота
программ не зовёт: `_Kernel` на месте запуска программ исполнителя зоны
только ловит такие вызовы. Ни одного настоящего вызова.

Цена ошибки: правило 151 дважды — `ip rule add` каждый такт копит дубли, а
снятие одной копии оставляет транзит открытым после отзыва согласия; правило
не снимается целиком — пакеты второй стороны идут в таблицу РФ-доступа без
согласия; `awg set` на каждом такте без изменений — тысячи вызовов в сутки и
дрожание пира; широкие `AllowedIPs` не сужаются — после пропажи слота
вторая сторона по-прежнему может прислать пакет с любым адресом; рукопожатие
«0» сочтено живым — слот на мёртвом линке, РФ-трафик в никуда; файл согласия
не атомарно — CLI читает половину и рисует таблицу без транзита.
"""
from __future__ import annotations

import json
import os
import stat
import types

import pytest

from awgbot.common import config
from awgbot.infra import zonexec
from awgbot.infra.routing import base
from awgbot.infra.routing import rfpeer as rfp
from awgbot.proto.errors import ApiError
from tests.corekit import wgkey

pytestmark = pytest.mark.unit

PUB = wgkey("DUMMYPEERPUB")
PAIR_IF = rfp.PAIR_IF
PEER4 = "10.99.98.1"
CONF = (f"[Interface]\nAddress = 10.99.98.2/30\nListenPort = 47101\nPrivateKey = DUMMY-PRIV=\n\n"
        f"[Peer]\nPublicKey = {PUB}\nPresharedKey = DUMMY-PSK=\nAllowedIPs = {PEER4}/32\n"
        "PersistentKeepalive = 25-35\n")


class _Kernel:
    """Ядро хоста за core и сторож процесса бота. `pair` — интерфейсы AWG у
    core (`Awg`); `calls` — программы, которые бот позвал сам (их быть не
    должно: `ip` и `awg` — у core)."""

    def __init__(self):
        self.calls: list[list[str]] = []

    def run(self, args, input=None, stdout=None, stderr=None, timeout=None):
        args = list(args)
        self.calls.append(args)
        raise AssertionError(f"бот зовёт {args[0]} мимо core: {args}")

    @property
    def allowed(self) -> list[str]:
        """`AllowedIPs` пира линка пары в ядре."""
        return self.pair.kernel[PAIR_IF][PUB]

    @allowed.setter
    def allowed(self, nets: list[str]) -> None:
        self.pair.kernel[PAIR_IF][PUB] = list(nets)

    def handshake(self, ts: int) -> None:
        """Рукопожатие пира линка пары в момент `ts` (0 — не было)."""
        self.pair.live[PUB] = ("203.0.113.7:47101", ts, 100, 200)

    def down(self) -> None:
        """Интерфейса линка пары нет (конфиг остался)."""
        self.pair.kernel.pop(PAIR_IF, None)

    def sets(self) -> list[tuple[str, ...]]:
        return [c for c in self.core.host.commands() if c[:2] == ("awg", "set")]


@pytest.fixture()
def k(tmp_path, monkeypatch, core_inproc):
    kern = _Kernel()
    monkeypatch.setattr(config, "GUEST", False)
    kern.core = core_inproc
    kern.ip = core_inproc.route
    monkeypatch.setattr(zonexec, "_spawn", kern.run)          # запуск программ зоны из бота хоста — провал
    awg = tmp_path / "awg"
    awg.mkdir()
    (awg / "awgpair.conf").write_text(CONF, encoding="utf-8")
    monkeypatch.setattr(config, "AWG_DIR", str(awg))
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    kern.awg = awg
    kern.pair = core_inproc.awg().put(PAIR_IF, CONF)     # тот же конфиг у core, интерфейс поднят
    kern.handshake(0)
    return kern


# ── файл согласия ───────────────────────────────────────────────────────────

def test_the_consent_file_round_trips_and_is_private(k):
    rfp.write(True, False, "2026-11-02T14:05:00")
    assert rfp.read() == {"offer": True, "slot": False, "at": "2026-11-02T14:05:00"}
    p = rfp.rfpeer_path()
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600, "файл согласия читается всеми"
    assert stat.S_IMODE(os.stat(p.parent).st_mode) == 0o700
    assert not os.path.exists(str(p) + ".tmp"), "временный файл остался — запись не атомарна"
    rfp.write(False, True)
    assert rfp.read() == {"offer": False, "slot": True, "at": ""}, "перезапись не заменила файл"


def test_no_file_broken_file_or_a_list_read_as_no_consent(k):
    assert rfp.read() == {}
    rfp.rfpeer_path().parent.mkdir(parents=True)
    rfp.rfpeer_path().write_text("{оборвано", encoding="utf-8")
    assert rfp.read() == {}
    rfp.rfpeer_path().write_text(json.dumps([1, 2]), encoding="utf-8")
    assert rfp.read() == {}


def test_remove_is_quiet_when_there_is_nothing(k):
    rfp.remove()
    rfp.write(True, True)
    rfp.remove()
    rfp.remove()
    assert rfp.read() == {}


# ── адреса линка пары ───────────────────────────────────────────────────────

def test_pair_conf_gives_own_address_peer_address_and_key(k):
    assert rfp.pair_conf() == {"self4": "10.99.98.2", "peer4": PEER4, "pub": PUB}


def test_without_the_pair_config_there_is_nothing(k):
    (k.awg / "awgpair.conf").unlink()
    k.core.host.files.pop(k.pair.path(PAIR_IF))           # конфиг читает служба хоста: нет его и у неё
    assert rfp.pair_conf() == {}


# ── правило 151 (транзитный) ────────────────────────────────────────────────

TABLE = str(config.ROUTING_TABLE)
ZONE = {"priority": 150, "src": "169.254.77.6", "iif": "awggr-h", "table": TABLE}


def _pair(src=PEER4):
    return {"priority": rfp.RULE_PREF, "src": src, "iif": rfp.PAIR_IF, "table": TABLE}


def _adds(k):
    return [c for c in k.core.host.commands() if c[:3] == ("ip", "rule", "add")]


def test_the_rule_is_added_once_however_often_it_is_ensured(k):
    for _ in range(3):
        rfp.ensure_rule(PEER4)
    assert k.ip.ip_rules == [_pair()], k.ip.ip_rules
    assert _adds(k) == [("ip", "rule", "add", "from", PEER4, "iif", "awgpair", "lookup", TABLE, "pref", "151")], \
        "правило добавляется на каждом вызове — дубли в ядре"
    assert rfp.rule_present(PEER4)


def test_drop_removes_every_copy_and_is_quiet_without_any(k):
    k.ip.ip_rules[:] = [_pair(), _pair(), ZONE]
    rfp.drop_rule(PEER4)
    assert k.ip.ip_rules == [ZONE], "снята одна копия — транзит остался открыт (или задето правило зоны)"
    rfp.drop_rule(PEER4)
    assert k.ip.ip_rules == [ZONE]
    assert not rfp.rule_present(PEER4)


def test_the_rule_of_another_address_is_not_taken_for_ours(k):
    """Правило линка пары с прежним адресом второй стороны — не «наше стоит»:
    ставится правило нынешнего адреса, прежнее снимается (согласие давалось
    нынешней второй стороне, а не адресу, который мог перейти другой)."""
    k.ip.ip_rules[:] = [_pair("10.99.98.9")]
    assert not rfp.rule_present(PEER4)
    rfp.ensure_rule(PEER4)
    assert k.ip.ip_rules == [_pair()], k.ip.ip_rules


def test_rule_present_answers_for_the_address_it_is_asked_about(k):
    """`rule_present(peer4)` — про правило ЭТОГО адреса: стоит правило другого
    адреса — ответ «нет», иначе вызывающий счёл бы правило нового адреса
    стоящим и не поставил бы его."""
    rfp.ensure_rule(PEER4)
    assert rfp.rule_present(PEER4) is True
    assert rfp.rule_present("10.99.98.9") is False, "правило другого адреса принято за правило этого"


@pytest.mark.parametrize("answer", [
    ApiError("unavailable", {"why": "program"}),
    ApiError("timeout", {"why": "program"}),
], ids=["no-ip", "hang"])
def test_no_ip_or_a_hang_at_core_is_an_error_and_the_tick_puts_the_rule(k, answer):
    """`ip` у core нет или он не ответил — это ошибка правки, а не «поставлено»;
    образ при этом принят, и правило ставит такт core, когда `ip` ожил."""
    k.core.host.on(("ip", "rule", "add"), answer)
    with pytest.raises(base.RoutingError):
        rfp.ensure_rule(PEER4)
    assert k.ip.ip_rules == []
    k.core.host.on(("ip", "rule", "add"), k.ip.ip)
    k.core.core.check()
    assert k.ip.ip_rules == [_pair()], "такт не поставил правило, принятое в образ"


# ── AllowedIPs (просящий) ───────────────────────────────────────────────────

def test_widening_adds_the_default_route_once(k):
    assert rfp.allowed_ips_wide(True) is True
    assert k.allowed == [f"{PEER4}/32", "0.0.0.0/0"]
    assert k.sets()[-1] == ("awg", "set", "awgpair", "peer", PUB, "allowed-ips", f"{PEER4}/32,0.0.0.0/0")
    n = len(k.sets())
    assert rfp.allowed_ips_wide(True) is False
    assert len(k.sets()) == n, "без изменений — снова awg set"
    assert k.pair.text(PAIR_IF) == CONF, "широкие AllowedIPs записаны в конфиг линка пары"
    assert k.calls == [], f"бот сам звал программы: {k.calls}"


def test_narrowing_goes_back_to_the_peer_address_only(k):
    k.allowed = ["0.0.0.0/0", f"{PEER4}/32"]
    assert rfp.allowed_ips_wide(True) is False and k.sets() == [], "порядок адресов в выводе — не изменение"
    assert rfp.allowed_ips_wide(False) is True
    assert k.allowed == [f"{PEER4}/32"]
    assert rfp.allowed_ips_wide(False) is False and len(k.sets()) == 1


def test_a_link_raised_from_its_config_is_widened_again(k):
    """`--reassert` поднял линк из конфига — снова /32; следующий вызов расширяет."""
    rfp.allowed_ips_wide(True)
    k.allowed = [f"{PEER4}/32"]
    assert rfp.allowed_ips_wide(True) is True and "0.0.0.0/0" in k.allowed


def test_without_the_pair_config_nothing_is_touched(k):
    (k.awg / "awgpair.conf").unlink()
    k.core.host.files.pop(k.pair.path(PAIR_IF))           # конфиг читает служба хоста: нет его и у неё
    assert rfp.allowed_ips_wide(True) is False and rfp.allowed_ips_wide(False) is False
    touched = [c for c in k.core.calls if c != "iface.open_text"]     # чтение конфига у службы хоста — не правка
    assert k.calls == [] and touched == [], f"без конфига пары — вызовы awg: {k.calls} {k.core.calls}"


def test_a_missing_interface_is_an_error_not_a_change(k):
    """Линка нет — `awg set` не проходит, и об этом говорит ошибка, а не «расширено»."""
    k.down()
    with pytest.raises(base.RoutingError):
        rfp.allowed_ips_wide(True)


# ── рукопожатие ─────────────────────────────────────────────────────────────

@pytest.fixture()
def clock(monkeypatch):
    now = types.SimpleNamespace(t=1_800_000_000.0)
    monkeypatch.setattr(rfp, "time", types.SimpleNamespace(time=lambda: now.t))
    return now


@pytest.mark.parametrize("age, alive", [(30, True), (180, True), (181, False), (3600, False)])
def test_the_pair_link_is_alive_with_a_handshake_up_to_three_minutes_old(k, clock, age, alive):
    k.handshake(int(clock.t) - age)
    assert rfp.handshake_age() == pytest.approx(age)
    assert rfp.pair_alive() is alive


def test_no_handshake_yet_or_no_interface_is_not_alive(k, clock):
    k.handshake(0)
    assert rfp.handshake_age() is None and rfp.pair_alive() is False, "рукопожатие «0» сочтено живым"
    k.handshake(int(clock.t) - 10)
    k.down()
    assert rfp.handshake_age() is None and rfp.pair_alive() is False
    k.pair.kernel[PAIR_IF] = {}
    assert rfp.pair_alive() is False, "пира нет — линк жив"


def test_no_awg_binary_surfaces_as_unavailable(k, clock):
    """Нет `awg` (у core) — это не «линк жив» и не «молчит», а отказ обвязки: решает вызывающий."""
    k.handshake(int(clock.t) - 10)
    for prefix in (("awg", "show"), ("awg", "set")):
        k.core.host.on(prefix, ApiError("unavailable", {"cmd": "awg"}))
    with pytest.raises(base.RoutingUnavailable):
        rfp.pair_alive()
