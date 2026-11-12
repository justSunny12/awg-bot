"""core: принятая таблица файервола хоста, которой нет в ядре, и проба, чей
срок вышел, а принятая в ядро не вернулась (`core/fw/host/guard.py`).

Цена ошибки:
- таблицы нет в ядре (служба nftables не загрузила файл при старте системы,
  `nft flush ruleset`), а старт core или команда с той же таблицей её не
  ставят, ждут такта — до минуты у пользователей VPN нет маскарада, вход
  снаружи без фильтра, а команда «применить» отвечает «применена»;
- строку `include` в общем конфиге nftables сняли — таблица не переживает
  ни одной перезагрузки, пока закрепление делается только при первой
  постановке;
- проба, чей срок вышел, а принятая не встала, отвечает «пробы нет» — итог
  «возвращено прежнее» говорится, пока в ядре пробный список, а новая проба
  наследует вышедший срок и снимается ближайшим тактом.

Хост — подставной (`FakeHost`), ядро таблицы — `GuardKernel`, часы пробы —
подставные (`_Box` из тестов модуля).
"""
from __future__ import annotations

import pytest

from awgbot.core.fw import api as fw_api
from awgbot.core.fw.host.guard import TRIAL_CHAIN
from awgbot.core.fw.host.render import render
from awgbot.core.fw.model import HostPut
from awgbot.core.os.host import Done
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError
from awgbot.proto.transport.inproc import InProc
from tests.corekit import GUARD_ENABLE, GUARD_FILE, FakeHost, File, GuardKernel, core_over
from tests.unit.test_core_fw_host import MAIN_CONF, OTHER, SPEC, TRY, TRY2, _Box

pytestmark = pytest.mark.unit

BUSY = Done(1, "", "Error: busy")


@pytest.fixture()
def accepted(tmp_path):
    box = _Box(tmp_path)
    assert box.g.put(SPEC) == HostPut(True, False)
    return box


def _loads(box):
    return len(box.kernel.loads)


# ── принятая таблица, которой нет в ядре ────────────────────────────────────

@pytest.mark.parametrize("lost", [False, True])
def test_the_core_start_puts_a_lost_table_back_before_the_tick(accepted, lost):
    if lost:
        accepted.kernel.reboot()                         # файл и принятое на месте, в ядре пусто
    n = _loads(accepted)
    accepted.guard().restore()
    assert accepted.kernel.text == render(SPEC)
    assert _loads(accepted) == n + (1 if lost else 0), "таблица на месте — старт её не ставит"


@pytest.mark.parametrize("lost", [False, True])
def test_the_same_table_put_puts_a_lost_table_back_and_says_so(accepted, lost):
    if lost:
        accepted.kernel.reboot()
    got = accepted.g.put(SPEC)
    assert got == HostPut(lost, False)
    assert accepted.kernel.text == accepted.file() == render(SPEC)


@pytest.mark.parametrize("how", ["file", "file_gone", "admin"])
def test_the_same_table_put_checks_what_the_tick_checks(accepted, how):
    if how == "file":
        accepted.host.files[GUARD_FILE] = File(b"# manual\n", 0o644)
    elif how == "file_gone":
        accepted.host.files.pop(GUARD_FILE)
    else:
        accepted.kernel.edit("admin4", ["10.8.1.2", "10.8.1.77"])
    assert accepted.g.put(SPEC).changed
    assert accepted.file() == accepted.kernel.text == render(SPEC)
    assert accepted.kernel.members("admin4") == ["10.8.1.2"]


def test_a_refused_load_of_a_lost_table_is_a_refusal(accepted):
    accepted.kernel.reboot()
    accepted.kernel.load_fail = BUSY
    with pytest.raises(ApiError) as ei:
        accepted.g.put(SPEC)
    assert ei.value.name == "failed" and accepted.kernel.text is None
    accepted.kernel.load_fail = None
    assert accepted.g.put(SPEC).changed, "повтор снова ставит, а не «та же таблица»"


@pytest.mark.parametrize("when", ["put_other", "put_same_lost", "start_lost", "tick_lost"])
def test_every_placement_pins_the_load_at_boot_again(accepted, when):
    accepted.host.files[MAIN_CONF] = File(b"#!/usr/sbin/nft -f\nflush ruleset\n", 0o644)   # include сняли
    n = len(accepted.host.events)
    if when == "put_other":
        accepted.g.put(OTHER)
    else:
        accepted.kernel.reboot()
        if when == "put_same_lost":
            accepted.g.put(SPEC)
        elif when == "start_lost":
            accepted.guard().restore()
        else:
            accepted.g.check()
    conf = accepted.host.files[MAIN_CONF].data.decode()
    assert conf.startswith("#!/usr/sbin/nft -f\nflush ruleset\n") and conf.count('include "/etc/nftables.d/*.nft"') == 1
    assert GUARD_ENABLE in [e.argv for e in accepted.since(n)]


def test_a_placement_with_the_include_in_place_leaves_the_main_conf(accepted):
    n = len(accepted.host.events)
    accepted.g.put(OTHER)
    assert MAIN_CONF not in [e.path for e in accepted.since(n) if e.kind == "write"]


def test_the_same_table_inside_a_trial_window_still_touches_nothing(accepted):
    accepted.g.try_(TRY, 120)
    accepted.kernel.reboot()                             # в окне пробы её срывы — дело такта
    n = len(accepted.host.events)
    assert accepted.g.put(SPEC) == HostPut(False, False)
    assert accepted.since(n) == []


# ── проба: срок вышел, принятая не встала ───────────────────────────────────

def _spent(box):
    """Проба на 120 с, срок вышел, возврат принятой отказал."""
    box.g.try_(TRY, 120)
    box.clock.t += 121
    box.kernel.load_fail = BUSY
    with pytest.raises(ApiError):
        box.g.check()
    box.kernel.load_fail = None
    assert box.trial_in_kernel()


def test_a_spent_trial_reads_as_over_not_as_no_trial(accepted):
    accepted.g.try_(TRY, 120)
    assert accepted.g.state().try_over is False
    accepted.clock.t += 121
    accepted.kernel.load_fail = BUSY
    with pytest.raises(ApiError):
        accepted.g.check()
    st = accepted.g.state()
    assert (st.try_left, st.try_over) == (0, True)
    accepted.kernel.load_fail = None
    accepted.g.check()                                   # такт повторяет возврат
    st = accepted.g.state()
    assert (st.try_left, st.try_over) == (0, False) and accepted.kernel.text == render(SPEC)


@pytest.mark.parametrize("revert_fails", [False, True])
def test_a_trial_after_a_spent_one_gets_its_own_term(accepted, revert_fails):
    accepted.g.try_(TRY, 120)
    accepted.clock.t += 121
    if revert_fails:
        accepted.kernel.load_fail = BUSY
    try:
        accepted.g.check()
    except ApiError:
        pass
    accepted.kernel.load_fail = None
    accepted.g.try_(TRY2, 120)
    assert accepted.g.state().try_left == 120
    accepted.g.check()
    assert accepted.trial_in_kernel() and accepted.kernel.text.startswith(render(TRY2))


def test_a_trial_after_a_spent_one_first_returns_the_accepted_table(accepted):
    _spent(accepted)
    n = _loads(accepted)
    accepted.g.try_(TRY2, 120)
    assert accepted.kernel.loads[n][1] == render(SPEC), "сначала — принятая"
    assert accepted.kernel.loads[n + 1][1].startswith(render(TRY2))


def test_a_trial_after_a_spent_one_is_refused_when_the_return_fails(accepted):
    _spent(accepted)
    accepted.kernel.load_fail = BUSY
    with pytest.raises(ApiError) as ei:
        accepted.g.try_(TRY2, 120)
    assert ei.value.name == "failed"
    st = accepted.g.state()
    assert (st.try_left, st.try_over) == (0, True), "прежняя проба числится, как была"
    assert accepted.kernel.text.startswith(render(TRY)) and accepted.mark in accepted.host.files


@pytest.mark.parametrize("how", ["try_end", "put_same"])
def test_a_spent_trial_is_ended_by_try_end_and_by_the_same_table(accepted, how):
    _spent(accepted)
    if how == "try_end":
        assert accepted.g.try_end() is True
    else:
        assert accepted.g.put(SPEC) == HostPut(True, True)
    st = accepted.g.state()
    assert (st.try_left, st.try_over) == (0, False)
    assert accepted.kernel.text == render(SPEC) and accepted.mark not in accepted.host.files


# ── проба, оборванная перезапуском, чья принятая не встала ──────────────────

def _orphaned(box):
    box.g.try_(TRY, 120)
    g2 = box.guard()                                     # core перезапущен
    box.kernel.load_fail = BUSY
    with pytest.raises(ApiError):
        g2.restore()
    box.kernel.load_fail = None
    return g2


def test_an_orphaned_trial_still_in_the_kernel_reads_as_over(accepted):
    g2 = _orphaned(accepted)
    st = g2.state()
    assert (st.try_left, st.try_over) == (0, True)
    g2.check()
    assert g2.state().try_over is False and accepted.kernel.text == render(SPEC)


def test_try_end_returns_the_accepted_table_of_an_orphaned_trial(accepted):
    g2 = _orphaned(accepted)
    assert g2.try_end() is True
    assert accepted.kernel.text == render(SPEC) and accepted.mark not in accepted.host.files
    assert g2.try_end() is False


def test_a_trial_after_an_orphaned_one_first_returns_the_accepted_table(accepted):
    g2 = _orphaned(accepted)
    n = _loads(accepted)
    g2.try_(TRY2, 60)
    assert accepted.kernel.loads[n][1] == render(SPEC)
    assert g2.state().try_left == 60 and accepted.mark in accepted.host.files
    assert accepted.kernel.has_chain(TRIAL_CHAIN)


def test_the_whole_core_start_puts_a_lost_table_back(tmp_path):
    """Сборка core целиком: старт (`restore`) ставит таблицу, которой нет в ядре, до первой команды."""
    host = FakeHost()
    kernel = GuardKernel(host)
    ip = InProc(core_over(host, str(tmp_path / "desired")).dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    remote(fw_api.Api, "fw", ip).host_put(SPEC)
    kernel.reboot()
    core_over(host, str(tmp_path / "desired")).restore()
    assert kernel.text == render(SPEC)
