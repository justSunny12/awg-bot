"""Соседи действий модуля файервола (`Ports.around`): своя правка настроек на всё
подтверждение пробы, слово шлюзам после правки списка входа, «SMB в туннеле» за
включённым и выключенным фильтром, итог пробы, снятой выключением, — до такта.

Цена ошибки: подтверждение, чьи записи настроек не помечены своими, — наблюдатель
настроек ставит таблицу второй раз посреди подтверждения; список входа, о котором
шлюзы узнают тактом, — новый адрес администратора на шлюзе не пускают до сверки;
фильтр выключили, а записи «SMB в туннеле» остались — имена видят все
пользователи; итог снятой пробы потерян — сообщение о пробе с кнопками отката
висит в чате; соседи у команды терминала — её действия зовут то, чего прежде не
звали.
"""
from __future__ import annotations

import contextlib
import dataclasses
from types import SimpleNamespace
from typing import Iterator

import pytest

from awgbot.agent.firewall import model as m
from awgbot.agent.firewall.ops import Firewall, Refused
from awgbot.proto.errors import ApiError
from tests.fwstand import Stand

pytestmark = pytest.mark.unit

A, B = "203.0.113.7", "198.51.100.0/24"


class Around:
    """Соседи, записывающие свой вызов; записи настроек внутри отметки видны по `put`."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    @contextlib.contextmanager
    def own(self) -> Iterator[None]:
        self.calls.append("own+")
        try:
            yield
        finally:
            self.calls.append("own-")

    def admin_ips(self) -> None:
        self.calls.append("admin_ips")

    def filter_moved(self) -> None:
        self.calls.append("filter")


@pytest.fixture()
def st(tmp_path):
    stand = Stand(tmp_path / "fw.db")
    yield stand
    stand.close()


@pytest.fixture()
def nb(st) -> Around:
    return Around()


@pytest.fixture()
def fw(st, nb) -> Firewall:
    mod = Firewall(st.kernel, clock=st.clock, actor=lambda: st.actor, ports=dataclasses.replace(st.fw.p, around=nb))
    st.settings.watch = lambda: nb.calls.append("put")
    return mod


def _on(st: Stand, fw: Firewall, *allow: str) -> None:
    st.settings.list, st.settings.on = list(allow), True
    assert fw.sync() == "applied"


# ── подтверждение пробы ──────────────────────────────────────────────────────

def test_the_confirm_writes_the_settings_inside_the_own_mark_and_follows_the_filter_after(st, nb, fw):
    trial = fw.trial_start([A], 60)
    nb.calls.clear()
    end = fw.confirm(trial.id)
    assert end.outcome == "confirmed"
    assert nb.calls[0] == "own+" and nb.calls[-2:] == ["own-", "filter"], nb.calls
    assert "put" in nb.calls and set(nb.calls[1:-2]) == {"put"}, "запись настроек вне своей отметки"


def test_a_confirm_of_a_trial_that_is_gone_follows_nothing(st, nb, fw):
    fw.trial_start([A], 60)
    nb.calls.clear()
    with pytest.raises(ApiError) as e:
        fw.confirm(99)
    assert e.value.data["why"] == m.TRIAL_GONE
    assert nb.calls == ["own+", "own-"], "подтверждение чужого номера подтянуло соседей"


def test_a_confirm_refused_by_the_host_service_follows_nothing(st, nb, fw):
    trial = fw.trial_start([A], 60)
    st.core.refuse["host_put"] = Refused("failed", "", "DUMMY")
    nb.calls.clear()
    with pytest.raises(ApiError) as e:
        fw.confirm(trial.id)
    assert e.value.data["why"] == m.NOT_ACCEPTED
    assert "filter" not in nb.calls and nb.calls[0] == "own+" and nb.calls[-1] == "own-", nb.calls


# ── включение и выключение ───────────────────────────────────────────────────

def test_enable_follows_the_filter_after_the_table_and_a_refused_one_does_not(st, nb, fw):
    st.settings.list = [A]
    st.core.refuse["host_put"] = Refused("failed", "", "DUMMY")
    with pytest.raises(ApiError):
        fw.enable()
    assert "filter" not in nb.calls
    nb.calls.clear()
    fw.enable()
    assert nb.calls[-1] == "filter", nb.calls


def test_disable_follows_the_filter_even_when_the_nat_form_is_refused(st, nb, fw):
    _on(st, fw, A)
    st.core.refuse["host_put"] = Refused("failed", "", "DUMMY")
    nb.calls.clear()
    off = fw.disable()
    assert off.refused is not None and nb.calls[-1] == "filter", nb.calls
    assert fw.off_pending() is None, "пробы не было — итога для такта нет"


def test_a_trial_cancelled_by_disable_waits_for_the_tick_until_told(st, nb, fw):
    _on(st, fw, A, B)
    st.actor = "telegram:1"
    fw.trial_start([A], 60)                            # проба из чата не нужна, но её и не запрещено начать
    off = fw.disable()
    assert off.trial is not None and off.trial.told
    assert fw.off_pending() is off.trial
    fw.off_told(off.trial)
    assert fw.off_pending() is None
    again = Firewall(st.kernel, clock=st.clock, actor=lambda: st.actor, ports=fw.p)
    assert again.off_pending() is None, "итог снятой пробы держит память процесса, а не база"


# ── список входа ─────────────────────────────────────────────────────────────

def test_adding_tells_the_gateways_even_when_the_table_is_refused(st, nb, fw):
    _on(st, fw, A)
    st.core.refuse["host_put"] = Refused("failed", "", "DUMMY")
    nb.calls.clear()
    got = fw.allow_add([B])
    assert got.refused is not None and nb.calls[-1] == "admin_ips", nb.calls


def test_removing_from_the_chat_tells_the_gateways_and_a_trial_does_not(st, nb, fw):
    _on(st, fw, A, B)
    st.actor = "telegram:1"
    nb.calls.clear()
    assert fw.allow_remove([B]).trial is None
    assert nb.calls[-1] == "admin_ips", nb.calls
    st.settings.list = [A, B]
    st.actor = "cli:root"
    nb.calls.clear()
    assert fw.allow_remove([B]).trial is not None
    assert "admin_ips" not in nb.calls, "сужение пробой списка в настройках не меняло — шлюзам говорить не о чем"


def test_a_removal_refused_by_the_host_service_tells_nobody(st, nb, fw):
    _on(st, fw, A, B)
    st.actor = "telegram:1"
    st.core.refuse["host_put"] = Refused("failed", "", "DUMMY")
    nb.calls.clear()
    with pytest.raises(ApiError):
        fw.allow_remove([B])
    assert "admin_ips" not in nb.calls


def test_without_neighbours_the_actions_still_work(st):
    st.settings.list = [A]
    st.fw.enable()
    assert st.fw.allow_add([B]).entries == [B] and st.fw.disable().trial is None


# ── терминал ─────────────────────────────────────────────────────────────────

def test_the_terminal_twin_runs_without_the_neighbours(st, nb, fw):
    from awgbot.runtime import fwterm
    services = SimpleNamespace(agent=SimpleNamespace(firewall=fw, kernel=st.kernel))
    twin = fwterm.terminal(services)["firewall"]
    assert twin._fw.p.around is None and fw.p.around is nb
