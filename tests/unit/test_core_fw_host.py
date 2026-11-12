"""core: таблица файервола хоста `inet awg_bot_guard` — форма спецификации,
текст, принятая и пробная постановка, сквозь провод.

Цена ошибки здесь — запертый сервер или фильтр, который тихо не стоит:
- значение не по форме, дошедшее до текста, становится правилом nft (имя
  интерфейса с кавычкой, адрес с зоной IPv6);
- текст, разошедшийся с прежним хоть на байт, — сверка «таблица другая» на
  каждом хосте после обновления и правила, которых никто не проверял;
- пробная таблица в файле загрузки — непроверенный фильтр переживает
  перезагрузку и запирает вход, который проба должна была только примерить;
- проба, которая не кончается (таймер не сработал, отметка потерялась при
  перезапуске), — то же самое без перезагрузки.

Хост — подставной (`FakeHost`), ядро таблицы — `GuardKernel` из
tests/corekit.py, часы пробы — подставные, таймер — подменой.
"""
from __future__ import annotations

import itertools
import logging
import subprocess
import sys
import threading
import types
from dataclasses import replace
from pathlib import Path

import pytest

from awgbot.common import timeouts
from awgbot.core.desired import Desired
from awgbot.core.fw import api as fw_api
from awgbot.core.fw.host import guard as guard_mod
from awgbot.core.fw.host import parts
from awgbot.core.fw.host.guard import RESOURCE, TRIAL_CHAIN, Guard
from awgbot.core.fw.host.render import render
from awgbot.core.fw.model import TRY_MAX, TRY_MIN, Counted, HostNote, HostPut, HostSpec, Quarantine, Relay, SetLive
from awgbot.core.os.host import Done
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import time_ms
from awgbot.proto.transport.inproc import InProc
from tests.corekit import GUARD_CHECK, GUARD_ENABLE, GUARD_FILE, GUARD_SET, FakeHost, File, GuardKernel, core_over

pytestmark = pytest.mark.unit

MAIN_CONF = "/etc/nftables.conf"
SPEC = HostSpec(ssh_port=2222, ssh_allow4=("203.0.113.7/32",), tunnel_nets4=("10.8.1.0/24",),
                tunnel_admin4=("10.8.1.2",), tunnel_ifs=("awg0",), udp_ports=(51820,), nat_exclude_ifs=("awg0",))
TRY = replace(SPEC, ssh_allow4=("198.51.100.9/32",))
TRY2 = replace(SPEC, ssh_allow4=("198.51.100.10/32",))
OTHER = replace(SPEC, tunnel_admin4=("10.8.1.2", "10.8.1.3"))


# ── форма спецификации ───────────────────────────────────────────────────────

BAD = [
    ("tunnel_ifs", ('awg"0',)), ("tunnel_ifs", ("awg0\nadd rule",)), ("tunnel_ifs", ("a" * 16,)),
    ("tunnel_ifs", ("-awg",)), ("nat_exclude_ifs", ("awg 0",)), ("peer_link_ifs", ("awg;",)),
    ("peer_link_block", ('l"',)), ("link_ifs", ("",)), ("wan_ifs", ("eth0}",)), ("quarantine_ifs", ("x\n",)),
    ("pair_if", 'awgpair"'), ("guest_veth_if", "a" * 16), ("guest_rf_if", "a b"), ("probe_if", "awg0\n"),
    ("zone_tg_if", "{x}"),
    ("ssh_allow4", ("10.0.0.0/33",)), ("ssh_allow4", ("2001:db8::/32",)), ("ssh_allow4", ("10.8.1.5/24",)),
    ("ssh_allow4", ("203.0.113.7 ",)), ("tunnel_nets4", ("10.8.1.0/24; drop",)), ("guest_pool4", ("x",)),
    ("tg_pool4", ("149.154.160.0/20}",)), ("tg_out4", ("91.108.4.0/22,1.1.1.1",)),
    ("ssh_allow6", ("fe80::1%eth0/128",)), ("ssh_allow6", ("10.0.0.0/8",)), ("ssh_allow6", ("2001:db8::/129",)),
    ("tunnel_admin4", ("10.8.1.2/32",)), ("tunnel_admin4", ("010.8.1.2",)), ("link_peers4", ("10.99.99.2 ",)),
    ("admin_dns4", "10.8.1.300"), ("pair_peer4", "fe80::1"), ("guest_zone4", "169.254.77.2/30"),
    ("guest_rf_zone4", "x"), ("relay_host4", "198.51.100.77:51830"), ("probe_resp4", ""),
    ("rfp_offer4", "169.254.99.2\n"), ("rfp_self4", "1.2.3"),
    ("lan_space4", "10.240.0.0/12;"), ("guest_zone_net4", "169.254.77.1/30"), ("probe_net4", "fe80::/64"),
    ("zone_tg_net4", "x/30"), ("probe_block4", "169.254.88.0/33"),
    ("ssh_port", 0), ("ssh_port", 65536), ("ssh_port", True), ("udp_ports", (0,)), ("open_tcp", (65536,)),
    ("open_udp", (-1,)), ("link_channel_extra", ("8788",)), ("guest_udp_ports", (70000,)), ("relay_udp_ports", (0,)),
    ("link_channel_port", 65536), ("pair_port", -1), ("guest_udp_port", 1.5), ("guest_webhook_port", 99999),
    ("relay_port", -2), ("relay_udp_port", 65536), ("probe_port", "8789"),
    ("guest_phase", "bogus"), ("guest_phase", "serving\n"),
    ("quarantine_pairs", (Quarantine('awg"x', "10.99.97.1", "10.99.97.2"),)),
    ("quarantine_pairs", (Quarantine("awglink3", "10.99.97.1", "x"),)),
    ("quarantine_pairs", (Quarantine("awglink3", "10.99.97.256", "10.99.97.2"),)),
    ("ssh_notes", (HostNote("a b.example.org", ("203.0.113.9/32",)),)),
    ("ssh_notes", (HostNote("dyn.example.org\n# x", ("203.0.113.9/32",)),)),
    ("ssh_notes", (HostNote("dyn.example.org", ("fe80::1%x/128",)),)),
    ("ssh_notes", (HostNote("dyn.example.org", ("203.0.113.9/32 ",)),)),
]


@pytest.mark.parametrize("field, value", BAD, ids=[f"{f}-{i}" for i, (f, _v) in enumerate(BAD)])
def test_a_value_out_of_shape_is_refused_by_its_field_name(field, value):
    """Строка не по форме стала бы в тексте правилом: имя поля в отказе — чтобы
    по журналу core было видно, какая настройка его дала."""
    spec = replace(SPEC, **{field: value})
    with pytest.raises(ValueError, match=rf"не по форме: {field}$"):
        parts.check(spec)
    with pytest.raises(ValueError):
        render(spec)


GOOD = [
    ("tunnel_ifs", ("a" * 15, "awg0.1", "awg-link_2")), ("ssh_allow6", ("2001:db8::/32", "2001:db8::1")),
    ("ssh_allow4", ("203.0.113.7", "198.51.100.0/24")), ("link_channel_port", 0), ("pair_port", 65535),
    ("guest_phase", "relay"), ("ssh_notes", (HostNote("dyn.example.org", ("203.0.113.9/32", "2001:db8::1/128")),)),
    ("quarantine_pairs", (Quarantine("awglink3", "10.99.97.1", "10.99.97.2"),)), ("pair_if", None),
    ("admin_dns4", None), ("lan_space4", "10.240.0.0/12"),
]


@pytest.mark.parametrize("field, value", GOOD, ids=[f for f, _v in GOOD])
def test_values_in_shape_pass(field, value):
    spec = replace(SPEC, **{field: value})
    parts.check(spec)
    assert render(spec).startswith("#!/usr/sbin/nft -f\n")


def test_noverlap_keeps_disjoint_sets_and_collapses_overlaps():
    """Пересечение в наборе с интервалами — «conflicting intervals», и nft
    отвергает таблицу целиком: она застывала бы прежней на каждом такте."""
    disjoint = ["91.108.4.0/22", "149.154.160.0/20", "10.0.0.0/24", "10.0.1.0/24"]
    assert parts.noverlap(disjoint) == disjoint, "порядок без пересечений — как есть (текст = состояние)"
    assert parts.noverlap(["10.0.0.0/8", "10.1.2.3/32", "192.168.0.0/24"]) == ["10.0.0.0/8", "192.168.0.0/24"]
    assert parts.noverlap(["203.0.113.9/32", "203.0.113.9/32"]) == ["203.0.113.9/32"], "дубль — тоже пересечение"
    assert parts.noverlap(["2001:db8::/32", "2001:db8::1/128", "10.0.0.0/8"]) == ["10.0.0.0/8", "2001:db8::/32"]
    assert parts.noverlap(["не адрес", "10.0.0.0/8"]) == ["не адрес", "10.0.0.0/8"]
    assert parts.noverlap([]) == []


# ── текст: байт в байт как у прежнего сборщика ──────────────────────────────
# Эталон — сборщик текста таблицы из истории репозитория (до переноса в core).
# Текст — состояние таблицы: другой байт означает «таблица другая» на каждом
# хосте после обновления.

REF = "ce2b7b50"                       # последний коммит, где текст собирал пакет nftguard


def _git_show(path: str) -> str:
    root = Path(__file__).resolve().parents[2]
    try:
        done = subprocess.run(["git", "show", f"{REF}:{path}"], cwd=root, capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as e:
        pytest.skip(f"git недоступен — эталона прежнего сборщика нет: {e}")
    if done.returncode != 0:
        pytest.skip(f"в истории нет {REF}:{path} — эталона прежнего сборщика нет")
    return done.stdout.decode("utf-8")


@pytest.fixture(scope="module")
def old_render():
    """Прежний `nftguard.render` во временном модуле: его имена пакета (`pkg.*`)
    — нынешние константы плюс прежние `host_lines` и `noverlap`."""
    from awgbot.infra import nftguard
    allow = types.ModuleType("_old_nftguard_allow")
    exec(compile(_git_show("awgbot/infra/nftguard/allow.py"), "old/allow.py", "exec"), allow.__dict__)
    mod = types.ModuleType("_old_nftguard_render")
    # прежний сборщик брал литерал набора интерфейсов у `infra/nftjson`; модуля в дереве больше нет (последний
    # его пользователь, учёт РФ-трафика, переехал в core) — он тоже из истории, на время сборки прежнего кода
    nft = types.ModuleType("awgbot.infra.nftjson")
    exec(compile(_git_show("awgbot/infra/nftjson.py"), "old/nftjson.py", "exec"), nft.__dict__)
    sys.modules[nft.__name__] = nft
    try:
        exec(compile(_git_show("awgbot/infra/nftguard/render.py"), "old/render.py", "exec"), mod.__dict__)
    finally:
        del sys.modules[nft.__name__]
    pkg = types.SimpleNamespace(**{k: getattr(nftguard, k) for k in dir(nftguard) if not k.startswith("__")})
    pkg.host_lines, pkg.noverlap = allow.host_lines, allow.noverlap
    pkg._set_block, pkg._ports = mod._set_block, mod._ports
    allow.pkg = mod.pkg = pkg
    return mod.render


BASE = dict(ssh_port=2222, ssh_allow4=["203.0.113.9/32", "198.51.100.0/24"], ssh_allow6=["2001:db8::/32"],
            tunnel_nets4=["10.8.1.0/24", "10.8.2.0/24"], tunnel_admin4=["10.8.1.2", "10.8.1.7"],
            tunnel_ifs=["awg0", "awg1"], udp_ports=[51820, 51821], open_tcp=[80, 443], open_udp=[5353],
            ssh_hosts={"dyn.example.org": ["203.0.113.9/32"], "b.example.org": ["2001:db8::1/128", "198.51.100.3/32"]},
            nat_exclude_ifs=["awg0", "awg1", "awglink"], link_peers4=["10.99.99.2", "10.99.98.2"],
            link_ifs=["awglink", "awglink2"], link_channel_port=8787, link_channel_extra=[8788],
            admin_dns4="10.255.53.53", lan_space4="10.240.0.0/12", wan_ifs=["eth0"],
            peer_link_ifs=["awglink", "awglink2"], peer_link_block=["awglink", "awglink2", "awglink3"])
VARIANTS = {
    "filter": [dict(filter=True), dict(filter=False)],
    "open": [dict(), dict(ssh_open=True, ssh_allow4=[], ssh_allow6=[], ssh_hosts={})],
    "nat": [dict(), dict(nat=False), dict(tunnel_nets4=[])],
    "forward": [dict(), dict(own_forward=False)],
    "quarantine": [dict(), dict(quarantine_ifs=["awglink3"], quarantine_pairs=[("awglink3", "10.99.97.1", "10.99.97.2")]),
                   dict(quarantine_ifs=["awglink3"], quarantine_pairs=[("awglink3", "10.99.97.1", "10.99.97.2")],
                        link_channel_port=0)],
    "pair": [dict(), dict(pair_if="awgpair", pair_peer4="169.254.99.2", pair_port=8790),
             dict(pair_if="awgpair", pair_peer4="169.254.99.2", pair_port=8790, rfp_offer4="169.254.99.2"),
             dict(pair_if="awgpair", pair_peer4="169.254.99.2", pair_port=8790, rfp_self4="169.254.99.1")],
    "probe": [dict(), dict(probe_if="awg0", probe_net4="169.254.88.0/26", probe_resp4="169.254.88.1", probe_port=8789)],
    "guest": [dict(),
              dict(guest_phase="taking", guest_udp_port=51830, guest_veth_if="awggv-h", guest_zone4="169.254.77.2",
                   guest_zone_net4="169.254.77.0/30", guest_pool4=["169.254.96.0/24"], guest_rf_if="awggr-h",
                   guest_rf_zone4="169.254.77.6"),
              dict(guest_phase="serving", guest_udp_ports=[51830, 51831], guest_veth_if="awggv-h",
                   guest_zone4="169.254.77.2", guest_zone_net4="169.254.77.0/30", guest_webhook_port=8443,
                   tg_pool4=["149.154.160.0/20", "149.154.167.0/24"], guest_rf_if="awggr-h",
                   guest_rf_zone4="169.254.77.6"),
              dict(guest_phase="relay", relay_to="198.51.100.77:51830", relay_udp_port=51830),
              dict(guest_phase="relay", relay_to="198.51.100.77:51830", relay_udp_port=51830,
                   relay_udp_ports=[51830, 51831], wan_ifs=[])],
    "zone_tg": [dict(), dict(zone_tg_if="awggx-h", zone_tg_net4="169.254.77.8/30"),
                dict(zone_tg_if="awggx-h", zone_tg_net4="169.254.77.8/30", tg_out4=["91.108.4.0/22"], wan_ifs=[])],
}


def test_the_core_text_is_byte_for_byte_the_previous_one(old_render):
    """Все сочетания групп полей (фильтр, открытый вход, NAT, пересылка,
    карантин, пара, кворум, гостевая зона во всех фазах, выход агентов из
    зоны): текст core через перевод фасада — тот же, что собирал пакет."""
    from awgbot.infra import nftguard
    keys = list(VARIANTS)
    bad, total = [], 0
    for combo in itertools.product(*(VARIANTS[k] for k in keys)):
        fields = dict(BASE)
        for part in combo:
            fields.update(part)
        spec = nftguard.GuardSpec(**fields)
        total += 1
        new = nftguard.render(spec)
        if old_render(spec) != new:
            bad.append({k: VARIANTS[k].index(p) for k, p in zip(keys, combo)})
        assert new == render(nftguard.to_host(spec)), "фасад показывает не тот текст, что ставит core"
    assert total == 8640
    assert not bad, f"текст разошёлся с прежним в {len(bad)} сочетаниях, первые: {bad[:3]}"


# ── Guard: подставной хост, ядро и часы ─────────────────────────────────────

class _Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class _Box:
    """Guard над подставным хостом: `host`, ядро `kernel`, часы `clock`, отметка
    пробы `mark`; `guard()` — новый Guard над тем же хостом и принятым (так
    выглядит перезапуск core)."""

    def __init__(self, tmp_path, *, timers=False):
        self.host = FakeHost()
        self.kernel = GuardKernel(self.host)
        self.desired = Desired(tmp_path / "desired")
        self.desired.open()
        self.state = tmp_path
        self.clock = _Clock()
        self.timers = timers
        self.mark = str(tmp_path / "fw-host-trial")
        self.g = self.guard()

    def guard(self):
        return Guard(self.host, self.desired, self.state, clock=self.clock, timers=self.timers)

    def file(self):
        f = self.host.files.get(GUARD_FILE)
        return None if f is None else f.data.decode("utf-8")

    def since(self, n):
        return self.host.events[n:]

    def file_writes(self):
        return [e.data.decode("utf-8") for e in self.host.events if e.kind == "write" and e.path == GUARD_FILE]

    def trial_in_kernel(self):
        return self.kernel.has_chain(TRIAL_CHAIN)


@pytest.fixture()
def box(tmp_path):
    return _Box(tmp_path)


@pytest.fixture()
def accepted(box):
    """Принятая таблица SPEC уже стоит."""
    assert box.g.put(SPEC) == HostPut(True, False)
    return box


# ── put ──────────────────────────────────────────────────────────────────────

def test_the_first_put_checks_writes_loads_and_pins_the_table(box):
    """Порядок важен: файл не опережает проверку, ядру — записанный файл;
    первое появление таблицы закрепляется загрузкой при старте системы."""
    assert box.g.put(SPEC) == HostPut(True, False)
    text = render(SPEC)
    steps = [(e.kind, e.argv[:3] if e.kind == "run" else e.path) for e in box.host.events]
    assert steps == [("run", GUARD_CHECK[:3]), ("mkdir", "/etc/nftables.d"), ("write", GUARD_FILE),
                     ("run", ("nft", "-f", GUARD_FILE)), ("write", MAIN_CONF), ("run", GUARD_ENABLE)], steps
    assert box.kernel.checks == [text] and box.kernel.text == text and box.file() == text
    assert box.host.files[GUARD_FILE].mode == 0o644, "файл загрузки читает служба nftables"
    conf = box.host.files[MAIN_CONF].data.decode()
    assert conf.startswith("#!/usr/sbin/nft -f\n") and 'include "/etc/nftables.d/*.nft"' in conf
    assert box.desired.get(RESOURCE).body == {"text": text, "filter": True, "admin4": ["10.8.1.2"]}


def test_the_same_table_does_not_touch_the_host(accepted):
    n = len(accepted.host.events)
    assert accepted.g.put(SPEC) == HostPut(False, False)
    assert all(e.kind == "run" and e.argv[:2] == ("nft", "-j") for e in accepted.since(n)), \
        "та же таблица на месте — только чтение ядра: ни проверки, ни файла, ни постановки"


def test_another_table_is_pinned_again_and_the_include_is_not_doubled(accepted):
    n = len(accepted.host.events)
    assert accepted.g.put(OTHER) == HostPut(True, False)
    assert GUARD_ENABLE in [e.argv for e in accepted.since(n)], "закрепление — при каждой постановке"
    assert accepted.host.files[MAIN_CONF].data.decode().count("include") == 1
    assert accepted.file() == accepted.kernel.text == render(OTHER)


def test_pinning_keeps_the_main_conf_and_adds_the_include_once(box):
    box.host.files[MAIN_CONF] = File(b"#!/usr/sbin/nft -f\nflush ruleset\n", 0o644)
    box.g.put(SPEC)
    conf = box.host.files[MAIN_CONF].data.decode()
    assert conf.startswith("#!/usr/sbin/nft -f\nflush ruleset\n") and conf.count("include") == 1
    assert conf.count("#!/usr/sbin/nft") == 1, "шапка не дублируется"
    # файл таблицы потерян — закрепление повторяется, но строка include одна
    box.host.files.pop(GUARD_FILE)
    box.kernel.reboot()
    box.g.check()
    assert box.host.files[MAIN_CONF].data.decode().count("include") == 1


def test_a_refused_enable_is_a_log_line_not_a_refusal(box, caplog):
    box.kernel.enable_fail = Done(1, "", "Failed to enable unit: Unit file nftables.service does not exist.")
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        assert box.g.put(SPEC).changed
    assert box.kernel.text == render(SPEC) and box.file() == render(SPEC)
    assert "служба nftables не включена" in caplog.text


def test_an_unwritable_main_conf_is_a_log_line_not_a_refusal(box, caplog, monkeypatch):
    real = box.host.write

    def write(path, data, *, mode=0o600):
        if path == MAIN_CONF:
            raise PermissionError(13, "Read-only file system", path)
        return real(path, data, mode=mode)
    monkeypatch.setattr(box.host, "write", write)
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        assert box.g.put(SPEC).changed
    assert box.kernel.text == render(SPEC)
    assert "не закреплена" in caplog.text


def test_a_check_refusal_changes_nothing_and_the_next_put_tries_again(accepted):
    accepted.kernel.check_fail = Done(1, "", "Error: syntax error")
    n = len(accepted.host.events)
    with pytest.raises(ApiError) as ei:
        accepted.g.put(OTHER)
    assert ei.value.name == "failed"
    assert [e.kind for e in accepted.since(n)] == ["run"], "после отказа проверки — ни файла, ни ядра"
    assert accepted.file() == accepted.kernel.text == render(SPEC)
    assert accepted.desired.get(RESOURCE).body["text"] == render(SPEC), "отвергнутая не стала принятой"
    accepted.kernel.check_fail = None
    assert accepted.g.put(OTHER).changed, "повтор той же таблицы — снова попытка, а не «та же»"


def test_a_load_refusal_gives_the_previous_file_back(accepted):
    accepted.kernel.load_fail = Done(1, "", "Error: Could not process rule")
    with pytest.raises(ApiError):
        accepted.g.put(OTHER)
    assert accepted.file() == accepted.kernel.text == render(SPEC), "в файле текст, который ядро не приняло"
    assert accepted.desired.get(RESOURCE).body["text"] == render(SPEC)


def test_a_load_refusal_on_the_first_put_leaves_no_file(box):
    box.kernel.load_fail = Done(1, "", "Error: Could not process rule")
    with pytest.raises(ApiError):
        box.g.put(SPEC)
    assert box.file() is None and box.desired.get(RESOURCE) is None
    assert GUARD_ENABLE not in box.host.commands(), "не принятую таблицу не закрепляют"


def test_a_place_taken_by_a_file_is_a_refusal(box):
    box.host.files["/etc/nftables.d"] = File(b"", 0o644)
    with pytest.raises(OSError):
        box.g.put(SPEC)
    assert box.kernel.text is None and box.desired.get(RESOURCE) is None


def test_a_spec_out_of_shape_is_invalid_before_the_host(box):
    with pytest.raises(ApiError) as ei:
        box.g.put(replace(SPEC, tunnel_ifs=('awg"0',)))
    assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "shape")
    assert box.host.events == []


# ── проба ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("seconds", [TRY_MIN - 1, TRY_MAX + 1, 0])
def test_a_term_out_of_range_is_invalid(accepted, seconds):
    n = len(accepted.host.events)
    with pytest.raises(ApiError) as ei:
        accepted.g.try_(TRY, seconds)
    assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "range")
    assert accepted.since(n) == []


def test_a_trial_without_an_accepted_table_is_invalid(box):
    """Возвращаться было бы не к чему: проба без принятой — навсегда."""
    with pytest.raises(ApiError) as ei:
        box.g.try_(TRY, 60)
    assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "no_accepted")
    assert box.host.events == []


def test_a_trial_goes_only_to_the_kernel_and_marks_itself_first(accepted):
    n = len(accepted.host.events)
    accepted.g.try_(TRY, 120)
    steps = [(e.kind, e.argv if e.kind == "run" else e.path) for e in accepted.since(n)]
    assert steps == [("run", GUARD_CHECK), ("write", accepted.mark), ("run", ("nft", "-f", "-"))], \
        "отметка — до ядра: упади процесс после загрузки, старт вернёт принятую"
    loaded = accepted.kernel.loads[-1]
    assert loaded[0] == "stdin" and loaded[1].startswith(render(TRY))
    assert f"add chain inet awg_bot_guard {TRIAL_CHAIN}" in loaded[1], "пробная несёт метку"
    assert accepted.kernel.checks[-1] == loaded[1], "проверялся тот же текст, что загружен"
    assert accepted.file() == render(SPEC), "файл загрузки пробу не видит"
    assert accepted.g.state().try_left == 120


def test_a_kernel_refusal_of_the_trial_leaves_no_mark(accepted):
    accepted.kernel.load_fail = Done(1, "", "Error")
    with pytest.raises(ApiError):
        accepted.g.try_(TRY, 120)
    assert accepted.mark not in accepted.host.files
    accepted.kernel.load_fail = None
    assert accepted.g.state().try_left == 0 and accepted.kernel.text == render(SPEC)


def test_a_check_refusal_of_the_trial_writes_no_mark(accepted):
    accepted.kernel.check_fail = Done(1, "", "Error: syntax")
    n = len(accepted.host.events)
    with pytest.raises(ApiError):
        accepted.g.try_(TRY, 120)
    assert [e.kind for e in accepted.since(n)] == ["run"]


def test_a_second_trial_changes_the_table_but_not_the_term(accepted):
    """Пробу нельзя продлить: иначе повтор команды держал бы непроверенный
    фильтр сколько угодно."""
    accepted.g.try_(TRY, 120)
    accepted.clock.t += 50
    accepted.g.try_(TRY2, TRY_MAX)
    assert accepted.g.state().try_left == 70
    assert accepted.kernel.text.startswith(render(TRY2)) and accepted.trial_in_kernel()
    assert accepted.mark in accepted.host.files


def test_try_end_returns_the_accepted_table(accepted):
    assert accepted.g.try_end() is False, "пробы нет — False, хост не тронут"
    accepted.g.try_(TRY, 120)
    assert accepted.g.try_end() is True
    assert accepted.kernel.text == render(SPEC) and not accepted.trial_in_kernel()
    assert accepted.mark not in accepted.host.files and accepted.g.state().try_left == 0
    assert accepted.g.try_end() is False


def test_the_same_accepted_table_during_a_trial_keeps_the_trial(accepted):
    accepted.g.try_(TRY, 120)
    n = len(accepted.host.events)
    assert accepted.g.put(SPEC) == HostPut(False, False)
    assert accepted.since(n) == []
    assert accepted.trial_in_kernel() and accepted.g.state().try_left == 120


def test_another_accepted_table_during_a_trial_ends_it(accepted):
    accepted.g.try_(TRY, 120)
    assert accepted.g.put(OTHER) == HostPut(True, True)
    assert accepted.kernel.text == accepted.file() == render(OTHER) and not accepted.trial_in_kernel()
    assert accepted.mark not in accepted.host.files and accepted.g.state().try_left == 0


def test_a_failed_accepted_put_during_a_trial_keeps_the_trial(accepted):
    accepted.g.try_(TRY, 120)
    accepted.kernel.check_fail = Done(1, "", "Error")
    with pytest.raises(ApiError):
        accepted.g.put(OTHER)
    accepted.kernel.check_fail = None
    assert accepted.trial_in_kernel() and accepted.g.state().try_left == 120


# ── срок: такт и таймер ─────────────────────────────────────────────────────

def test_the_tick_does_not_return_the_accepted_table_inside_the_window(accepted):
    accepted.g.try_(TRY, 120)
    accepted.clock.t += 119
    n = len(accepted.host.events)
    accepted.g.check()
    assert [e for e in accepted.since(n) if e.kind != "run" or e.argv[:2] != ("nft", "-j")] == []
    assert accepted.trial_in_kernel()


def test_the_tick_ends_the_trial_after_the_term(accepted):
    accepted.g.try_(TRY, 120)
    accepted.clock.t += 120
    accepted.g.check()
    assert accepted.kernel.text == render(SPEC) and accepted.mark not in accepted.host.files
    assert accepted.g.state().try_left == 0


class _Timer:
    made: list = []

    def __init__(self, seconds, fn, args=()):
        self.seconds, self.fn, self.args = seconds, fn, args
        self.started = self.cancelled = False
        self.daemon = False
        _Timer.made.append(self)

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True

    def fire(self):
        self.fn(*self.args)


@pytest.fixture()
def timed(tmp_path, monkeypatch):
    _Timer.made = []
    monkeypatch.setattr(threading, "Timer", _Timer)
    b = _Box(tmp_path, timers=True)
    b.g.put(SPEC)
    return b


def test_the_timer_is_armed_for_the_term_and_ends_the_trial(timed):
    timed.g.try_(TRY, 120)
    (t,) = _Timer.made
    assert t.started and t.daemon and t.seconds == 120
    t.fire()
    assert timed.kernel.text == render(SPEC) and timed.mark not in timed.host.files
    assert timed.g.state().try_left == 0


def test_a_second_trial_arms_no_second_timer(timed):
    timed.g.try_(TRY, 120)
    timed.g.try_(TRY2, 120)
    assert len(_Timer.made) == 1


def test_try_end_and_another_accepted_put_cancel_the_timer(timed):
    timed.g.try_(TRY, 120)
    timed.g.try_end()
    assert _Timer.made[-1].cancelled
    timed.g.try_(TRY, 120)
    timed.g.put(OTHER)
    assert _Timer.made[-1].cancelled


def test_a_stale_timer_does_not_end_the_next_trial(timed):
    timed.g.try_(TRY, 120)
    first = _Timer.made[-1]
    timed.g.try_end()
    timed.g.try_(TRY2, 120)
    first.fire()
    assert timed.trial_in_kernel() and timed.g.state().try_left > 0, "таймер прежней пробы снял новую"


def test_a_failed_return_at_expiry_keeps_the_trial_for_the_tick(timed, caplog):
    """Принятая по сроку не встала — проба числится (срок её вышел), отметка на
    месте: такт повторит, а не забудет о пробе в ядре."""
    timed.g.try_(TRY, 120)
    timed.kernel.load_fail = Done(1, "", "Error: busy")
    with caplog.at_level(logging.ERROR, logger="awgbot.core"):
        _Timer.made[-1].fire()
    assert "вернёт такт" in caplog.text
    assert timed.trial_in_kernel() and timed.mark in timed.host.files
    timed.kernel.load_fail = None
    timed.clock.t += 120
    timed.g.check()
    assert timed.kernel.text == render(SPEC) and timed.mark not in timed.host.files


def test_stop_ends_the_trial_with_the_accepted_table(timed):
    """Остановка core в окне пробы: пробная не переживает остановку — ядру
    принятая, таймер и отметка сняты."""
    timed.g.try_(TRY, 120)
    timed.g.stop()
    assert _Timer.made[-1].cancelled
    assert timed.kernel.text == render(SPEC) and not timed.trial_in_kernel()
    assert timed.mark not in timed.host.files and timed.g.state().try_left == 0


def test_a_failed_return_at_stop_keeps_the_mark_for_the_next_start(timed, caplog):
    """Принятая при остановке не встала — отказ наружу не идёт (остановка
    продолжается), а отметка остаётся: следующий старт вернёт принятую."""
    timed.g.try_(TRY, 120)
    timed.kernel.load_fail = Done(1, "", "Error: busy")
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        timed.g.stop()
    assert _Timer.made[-1].cancelled and timed.mark in timed.host.files
    assert caplog.records, "отказ при остановке — без строки журнала"
    timed.kernel.load_fail = None
    timed.guard().restore()
    assert timed.kernel.text == render(SPEC) and timed.mark not in timed.host.files


def test_stop_without_a_trial_is_quiet(box):
    box.g.stop()
    assert box.host.events == []


# ── перезапуск ───────────────────────────────────────────────────────────────

def test_restore_with_a_mark_returns_the_accepted_table(accepted):
    accepted.g.try_(TRY, 120)
    g2 = accepted.guard()                               # core перезапущен: пробы в памяти нет
    g2.restore()
    assert accepted.kernel.text == render(SPEC) and accepted.mark not in accepted.host.files
    assert g2.state().try_left == 0


def test_restore_without_a_mark_touches_nothing(accepted):
    n = len(accepted.host.events)
    accepted.guard().restore()
    assert all(e.kind == "run" and e.argv[:2] == ("nft", "-j") for e in accepted.since(n)), \
        "таблица на месте — старт только читает ядро"


def test_a_mark_without_an_accepted_table_is_just_removed(box):
    box.host.files[box.mark] = File(b"1\n", 0o600)
    box.g.restore()
    assert box.mark not in box.host.files and box.kernel.loads == []


def test_a_failed_restore_keeps_the_mark_and_the_tick_repeats(accepted):
    accepted.g.try_(TRY, 120)
    g2 = accepted.guard()
    accepted.kernel.load_fail = Done(1, "", "Error")
    with pytest.raises(ApiError):
        g2.restore()
    assert accepted.mark in accepted.host.files
    accepted.kernel.load_fail = None
    g2.check()
    assert accepted.kernel.text == render(SPEC) and accepted.mark not in accepted.host.files


# ── такт вне пробы ───────────────────────────────────────────────────────────

def test_the_tick_is_quiet_when_all_is_in_place(accepted):
    n = len(accepted.host.events)
    accepted.g.check()
    assert all(e.kind == "run" and e.argv[:2] == ("nft", "-j") for e in accepted.since(n))


def test_the_tick_without_an_accepted_table_does_nothing(box):
    box.g.check()
    assert box.host.events == []


@pytest.mark.parametrize("how", ["file", "file_gone", "table", "admin"])
def test_the_tick_returns_the_accepted_table(accepted, how):
    if how == "file":
        accepted.host.files[GUARD_FILE] = File(b"# manual\n", 0o644)
    elif how == "file_gone":
        accepted.host.files.pop(GUARD_FILE)
    elif how == "table":
        accepted.kernel.reboot()
    else:
        accepted.kernel.edit("admin4", ["10.8.1.2", "10.8.1.77"])
    accepted.g.check()
    assert accepted.file() == accepted.kernel.text == render(SPEC)
    assert accepted.kernel.members("admin4") == ["10.8.1.2"]


def test_without_the_filter_a_drifted_admin_set_is_not_the_tick_s_business(box):
    spec = replace(SPEC, filter=False)
    box.g.put(spec)
    n = len(box.kernel.loads)
    box.kernel.edit("tunnel_nets4", ["10.8.1.0/24"])     # форма только с NAT: набора устройств нет
    box.g.check()
    assert len(box.kernel.loads) == n


# ── таблицу сменили мимо core в окне пробы ──────────────────────────────────

def test_a_trial_replaced_from_outside_reads_as_no_trial_and_the_tick_ends_it(accepted):
    """Служба nftables перезапущена в окне пробы (в ядре — файл загрузки):
    пробы в ядре нет, и «осталось N с» было бы неправдой — человек проверял бы
    вход на прежней таблице. Чтение состояния только отвечает «пробы нет»: оно
    одно чтение ядра и ничего ядру не ставит (иначе не уложилось бы в класс
    `read`); пробу снимает и отметку убирает такт."""
    accepted.g.try_(TRY, 120)
    accepted.kernel.text = render(SPEC)                  # загрузка файла мимо core
    loads, n = len(accepted.kernel.loads), len(accepted.host.events)
    assert accepted.g.state().try_left == 0, "метки нет — а чтение говорит, что проба идёт"
    assert [e.argv[:3] for e in accepted.since(n)] == [("nft", "-j", "list")], \
        "чтение состояния — одно обращение к ядру и ничего больше"
    assert len(accepted.kernel.loads) == loads, "чтение состояния что-то ставило в ядро"
    assert accepted.mark in accepted.host.files, "отметку снимает такт, а не чтение"
    accepted.g.check()
    assert accepted.mark not in accepted.host.files, "такт не снял отметку сорванной пробы"
    assert accepted.kernel.text == render(SPEC) and accepted.g.state().try_left == 0


def test_a_trial_table_deleted_from_outside_is_returned_by_the_tick(accepted):
    accepted.g.try_(TRY, 120)
    accepted.kernel.reboot()
    accepted.g.check()
    assert accepted.kernel.text == render(SPEC) and accepted.mark not in accepted.host.files
    assert accepted.g.state().try_left == 0


def test_a_failed_return_after_displacement_still_ends_the_trial(accepted, caplog):
    """Такт увидел, что пробную таблицу снесли мимо core, а принятая не встала:
    проба всё равно снята (пробовать нечего — иначе её срок истекал бы над
    чужой таблицей), а принятую вернёт следующий такт."""
    accepted.g.try_(TRY, 120)
    accepted.kernel.reboot()
    accepted.kernel.load_fail = Done(1, "", "Error")
    with caplog.at_level(logging.ERROR, logger="awgbot.core"), pytest.raises(ApiError):
        accepted.g.check()
    assert "вернёт такт" in caplog.text
    assert accepted.mark not in accepted.host.files, "сорванная проба осталась числиться"
    assert accepted.g.state().try_left == 0
    accepted.kernel.load_fail = None
    accepted.g.check()
    assert accepted.kernel.text == render(SPEC), "такт вернул принятую"


def test_a_new_trial_after_displacement_gets_its_own_term(accepted):
    """Пробную таблицу сменили мимо core, а человек тут же пробует снова: это
    новая проба со своим сроком. Унаследуй она остаток прежней — фильтр,
    который человек только начал проверять, снялся бы через секунды."""
    accepted.g.try_(TRY, 120)
    accepted.clock.t += 110
    accepted.kernel.text = render(SPEC)                  # служба nftables перезапущена
    accepted.g.try_(TRY2, 60)
    assert accepted.g.state().try_left == 60, "новая проба унаследовала срок сорванной"
    assert accepted.mark in accepted.host.files, "новая проба без отметки — перезапуск её не снимет"
    assert accepted.trial_in_kernel() and accepted.kernel.text.startswith(render(TRY2))
    accepted.clock.t += 59
    accepted.g.check()
    assert accepted.trial_in_kernel(), "такт снял новую пробу по сроку прежней"
    accepted.clock.t += 1
    accepted.g.check()
    assert accepted.kernel.text == render(SPEC) and accepted.mark not in accepted.host.files


def test_a_new_trial_after_displacement_arms_its_own_timer(timed):
    """Таймер сорванной пробы отменён, новый заведён на новый срок — иначе
    прежний снял бы новую пробу раньше времени."""
    timed.g.try_(TRY, 120)
    first = _Timer.made[-1]
    timed.kernel.text = render(SPEC)
    timed.g.try_(TRY2, 60)
    assert first.cancelled, "таймер сорванной пробы остался взведён"
    assert len(_Timer.made) == 2 and _Timer.made[-1].seconds == 60 and _Timer.made[-1].started
    first.fire()
    assert timed.trial_in_kernel(), "таймер сорванной пробы снял новую"


def test_the_load_file_never_sees_a_trial(accepted):
    """Через всю жизнь пробы — постановку, повтор, такт, срок, снятие, другую
    принятую — в файл загрузки пишется только принятая."""
    g = accepted.g
    g.try_(TRY, 120)
    g.try_(TRY2, 120)
    g.check()
    accepted.clock.t += 200
    g.check()
    g.try_(TRY, 60)
    g.try_end()
    g.try_(TRY2, 60)
    g.put(OTHER)
    g.try_(TRY, 60)
    g.restore()
    accepted.guard().restore()
    writes = accepted.file_writes()
    assert writes and all(TRIAL_CHAIN not in w for w in writes)
    assert set(writes) <= {render(SPEC), render(OTHER)}


# ── чтение ядра ──────────────────────────────────────────────────────────────

def test_state_reports_table_file_nat_and_term(box):
    st = box.g.state()
    assert (st.table, st.accepted, st.in_file, st.nat, st.try_left) == (False, False, False, False, 0)
    box.g.put(SPEC)
    st = box.g.state()
    assert (st.table, st.accepted, st.in_file, st.nat) == (True, True, True, True)
    box.host.files[GUARD_FILE] = File(b"# manual\n", 0o644)
    assert box.g.state().in_file is False
    box.g.put(replace(SPEC, nat=False))
    assert box.g.state().nat is False


def test_live_sets_from_the_kernel(accepted):
    assert accepted.g.live("ssh_allow4") == SetLive(True, ("203.0.113.7",))
    assert accepted.g.live("link_peers4") == SetLive(True, ())
    accepted.kernel.reboot()
    assert accepted.g.live("ssh_allow4") == SetLive(False)


@pytest.mark.parametrize("name", ["blocked4", "admin4 ", "", "x" * 31])
def test_a_set_outside_the_table_is_invalid(accepted, name):
    n = len(accepted.host.events)
    for read in (accepted.g.live, accepted.g.counters):
        with pytest.raises(ApiError) as ei:
            read(name)
        assert ei.value.name == "invalid"
    assert accepted.since(n) == []


def test_counters_and_the_relay_from_the_kernel(box):
    spec = replace(SPEC, guest_phase="relay", relay_host4="198.51.100.77", relay_port=51830, relay_udp_port=51830,
                   wan_ifs=("eth0",))
    box.g.put(spec)
    box.kernel.relay_packets = 9
    assert box.g.relay() == Relay(True, 9)
    assert box.g.counters("tg_seen4") == (), "набора нет (зона не принимает вебхук) — пусто, не отказ"
    box.g.put(SPEC)
    assert box.g.relay() == Relay(False, 0), "пересылки нет — правила нет"
    box.g.put(replace(SPEC, guest_phase="serving", guest_veth_if="awggv-h", guest_zone4="169.254.77.2",
                      guest_zone_net4="169.254.77.0/30", guest_webhook_port=8443, tg_pool4=("149.154.160.0/20",),
                      guest_udp_ports=(51830,)))
    box.kernel.learn("tg_seen4", "203.0.113.5", 4)
    box.kernel.learn("tg_seen4", "198.51.100.9", 1)
    assert box.g.counters("tg_seen4") == (Counted("198.51.100.9", 1), Counted("203.0.113.5", 4))


def test_a_broken_kernel_answer_is_a_failure(accepted):
    accepted.host.on((*GUARD_SET, "admin4"), Done(0, "{oops", ""))
    with pytest.raises(ApiError) as ei:
        accepted.g.live("admin4")
    assert (ei.value.name, ei.value.data.get("why")) == ("failed", "output")


# ── сквозь провод ────────────────────────────────────────────────────────────

def _stub(tmp_path, host=None):
    host = host or FakeHost()
    GuardKernel(host)
    built = core_over(host, str(tmp_path / "desired"))
    ip = InProc(built.dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    return host, built, ip, remote(fw_api.Api, "fw", ip)


def test_host_operations_over_the_wire(tmp_path):
    host, _built, _ip, api = _stub(tmp_path)
    assert api.host_put(SPEC) == HostPut(True, False)
    assert host.files[GUARD_FILE].data.decode() == render(SPEC)
    api.host_try(TRY, 120)
    assert 0 < api.host_state().try_left <= 120
    assert api.host_put(SPEC) == HostPut(False, False)
    assert api.host_try_end() is True and api.host_try_end() is False
    assert api.host_set("admin4") == SetLive(True, ("10.8.1.2",))
    assert api.host_counters("tg_seen4") == ()
    assert api.host_relay() == Relay(False, 0)


def test_reads_are_read_class_and_changes_are_apply_class():
    for name in ("host_put", "host_try", "host_try_end"):
        assert time_ms(getattr(fw_api.Api, name)) == timeouts.CLASS_MS["apply"], name
    for name in ("host_state", "host_set", "host_counters", "host_relay"):
        assert time_ms(getattr(fw_api.Api, name)) == timeouts.CLASS_MS["read"], name


def test_the_steps_of_the_first_put_fit_in_its_class(box):
    """Проверка, файл, ядро и закрепление — в одном вызове: сумма сроков
    шагов меньше потолка операции, иначе отказ не успел бы уйти ответом."""
    box.g.put(SPEC)
    spent = sum(e.timeout for e in box.host.events if e.kind == "run")
    assert spent < time_ms(fw_api.Api.host_put) / 1000, f"сроки шагов {spent} с — не меньше потолка операции"


def test_the_steps_of_a_state_read_fit_in_its_class(accepted):
    """Чтение состояния в окне пробы спрашивает ядро о метке пробы и о
    таблице: сумма сроков — меньше потолка класса `read`."""
    accepted.g.try_(TRY, 120)
    n = len(accepted.host.events)
    accepted.g.state()
    spent = sum(e.timeout for e in accepted.since(n) if e.kind == "run")
    assert spent < time_ms(fw_api.Api.host_state) / 1000, f"сроки шагов {spent} с — не меньше потолка чтения"


def test_the_steps_of_a_trial_fit_in_its_class(accepted):
    """Повтор пробы в её окне — самый длинный путь `try_`: чтение метки,
    проверка, загрузка. Сумма сроков — меньше потолка класса `apply`, иначе
    отказ ядра не успел бы уйти ответом."""
    accepted.g.try_(TRY, 120)
    n = len(accepted.host.events)
    accepted.g.try_(TRY2, 120)
    runs = [e for e in accepted.since(n) if e.kind == "run"]
    assert [e.argv[:3] for e in runs] == [("nft", "-j", "list"), ("nft", "-c", "-f"), ("nft", "-f", "-")], \
        "шаги повтора пробы не те, что этот тест суммирует"
    spent = sum(e.timeout for e in runs)
    assert spent < time_ms(fw_api.Api.host_try) / 1000, f"сроки шагов {spent} с — не меньше потолка операции"


def _built_with_paths(tmp_path, rules, conf):
    from awgbot.core import server
    host = FakeHost()
    kernel = GuardKernel(host)
    desired = Desired(tmp_path / "desired")
    desired.open()
    built = server.build(host, desired, state=tmp_path, fw_rules=rules, fw_conf=conf)
    ip = InProc(built.dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    return host, kernel, remote(fw_api.Api, "fw", ip)


def test_a_core_built_with_its_own_paths_keeps_off_the_system_files(tmp_path):
    """Узел стенда (и любой core с путями из настроек): таблица ложится в свой
    файл, строка include — в свой конфиг. Попади они в системные — узлы одной
    машины затирали бы друг другу таблицу загрузки при старте."""
    rules = str(tmp_path / "node" / "guard.nft")
    conf = str(tmp_path / "node" / "nftables.conf")
    host, kernel, api = _built_with_paths(tmp_path, rules, conf)
    assert api.host_put(SPEC) == HostPut(True, False)
    assert host.files[rules].data.decode() == render(SPEC) == kernel.text
    assert kernel.loads[-1][0] == rules, "ядру загружен не свой файл узла"
    assert "include" in host.files[conf].data.decode(), "строка include не попала в свой конфиг"
    assert GUARD_FILE not in host.files and MAIN_CONF not in host.files, "core писал в системные файлы"
    assert api.host_state().in_file is True, "чтение состояния сверяло не свой файл"
    host.files[rules] = File(b"# manual\n", 0o644)
    assert api.host_state().in_file is False


def test_the_include_in_its_own_conf_covers_its_own_rules_file(tmp_path):
    """Общий конфиг nftables, названный при сборке, подключает именно файл
    таблицы, названный при сборке: загрузи система этот конфиг — встанет своя
    таблица, а не то, что лежит в системном каталоге."""
    rules = str(tmp_path / "node" / "guard.nft")
    conf = str(tmp_path / "node" / "nftables.conf")
    host, _kernel, api = _built_with_paths(tmp_path, rules, conf)
    api.host_put(SPEC)
    text = host.files[conf].data.decode()
    assert str(tmp_path / "node") in text, f"include в своём конфиге смотрит не на свой файл:\n{text}"


@pytest.mark.parametrize("seconds", [TRY_MIN - 1, TRY_MAX + 1])
def test_a_term_out_of_range_is_refused_by_the_codec(tmp_path, seconds):
    host, _built, ip, api = _stub(tmp_path)
    api.host_put(SPEC)
    n = len(host.events)
    with pytest.raises(ValueError):
        api.host_try(TRY, seconds)
    with pytest.raises(RemoteError) as ei:
        ip.call("fw.host_try", {"spec": {"ssh_port": 2222}, "seconds": seconds})
    assert ei.value.name == "invalid"
    assert host.events[n:] == []


def test_an_interface_name_out_of_shape_is_refused_before_the_host(tmp_path):
    host, _built, ip, api = _stub(tmp_path)
    with pytest.raises(RemoteError) as ei:
        ip.call("fw.host_put", {"spec": {"ssh_port": 2222, "tunnel_ifs": ['awg"0']}})
    assert ei.value.name == "invalid"
    assert host.events == [] and GUARD_FILE not in host.files


def test_a_list_longer_than_the_contract_is_refused(tmp_path):
    host, _built, ip, api = _stub(tmp_path)
    with pytest.raises(ValueError, match="above_max"):
        api.host_put(replace(SPEC, tunnel_ifs=tuple(f"awg{i}" for i in range(65))))
    with pytest.raises(RemoteError) as ei:
        ip.call("fw.host_put", {"spec": {"ssh_port": 2222, "tunnel_ifs": [f"awg{i}" for i in range(65)]}})
    assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "above_max")
    assert host.events == []


def test_the_core_stop_ends_the_trial(tmp_path, monkeypatch):
    _Timer.made = []
    monkeypatch.setattr(threading, "Timer", _Timer)
    host, built, _ip, api = _stub(tmp_path)
    api.host_put(SPEC)
    api.host_try(TRY, 120)
    built.stop()
    assert _Timer.made and _Timer.made[-1].cancelled
    assert not any(p.endswith("/fw-host-trial") for p in host.files), "отметка пробы пережила остановку"
    assert host.files[GUARD_FILE].data.decode() == render(SPEC)


def test_the_core_restore_returns_an_orphaned_trial(tmp_path, monkeypatch):
    """Перезапуск core в окне пробы: новый процесс по отметке возвращает ядру
    принятую — пробная не переживает перезапуск."""
    _Timer.made = []
    monkeypatch.setattr(threading, "Timer", _Timer)
    host = FakeHost()
    kernel = GuardKernel(host)
    built = core_over(host, str(tmp_path / "desired"))
    ip = InProc(built.dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    api = remote(fw_api.Api, "fw", ip)
    api.host_put(SPEC)
    api.host_try(TRY, 120)
    assert kernel.has_chain(TRIAL_CHAIN)
    again = core_over(host, str(tmp_path / "desired"))
    again.restore()
    assert kernel.text == render(SPEC) and not any(p.endswith("/fw-host-trial") for p in host.files)


def test_guard_module_names_its_trial_mark_chain():
    assert guard_mod.TRIAL_CHAIN == TRIAL_CHAIN and TRIAL_CHAIN not in parts.SETS
