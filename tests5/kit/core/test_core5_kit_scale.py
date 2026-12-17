"""Обвязка службы хоста: правило сроков под множителем — `scale_for`, `core_scaled` и сторож
`core_env` (`guarded_env`).

Цена ошибки: множитель, выбранный числом без знания пути, сжимает срок отвечающей программы до
десятых секунды — тест зелёный на пустой машине и красный под нагрузкой полного прогона. Сторож,
который молчит, возвращает этот класс красных; сторож, который не называет программу и нужный
множитель, оставляет перевод теста угадыванию.
"""
from __future__ import annotations

import pytest

from awgbot.core.host import sshd
from awgbot.core.os.host import LinuxHost

from tests5.kit.core import assembly
from tests5.kit.core.assembly import Launch
from tests5.kit.core.client import CoreCaller
from tests5.kit.core.fixtures import SCALE_FLOOR, START_S, LazyCore, guarded_env, scale_for, squeeze_problem
from tests5.kit.core.system import FakeSystem


@pytest.mark.parametrize("deadline, want", [
    (1.0, 1.0), (START_S, 1.0), (4.0, START_S / 4.0), (20.0, START_S / 20.0),
    (START_S / SCALE_FLOOR, SCALE_FLOOR), (600.0, SCALE_FLOOR)])
def test_scale_for_keeps_the_squeezed_term_at_start_s_between_the_floor_and_one(deadline, want):
    assert scale_for(deadline) == pytest.approx(want)


def _port_busy(tmp_path, monkeypatch, scale: float | None) -> None:
    """`host.port_busy` (одна программа `ss` со сроком `sshd.READ_S`) под сторожем сроков."""
    system = FakeSystem(tmp_path / "core5")
    system.program("ss", out="")
    with guarded_env(system, monkeypatch) as env:
        if scale is not None:
            env["AWG_CORE_TIME_SCALE"] = str(scale)
        lazy = LazyCore(env)
        try:
            CoreCaller(lazy, "agent").call("host.port_busy", port=8080)
        finally:
            lazy.close()


def test_the_guard_fails_the_test_naming_the_program_its_term_and_the_scale_it_needs(tmp_path, monkeypatch):
    with pytest.raises(pytest.fail.Exception) as got:
        _port_busy(tmp_path, monkeypatch, SCALE_FLOOR)
    text = str(got.value)
    assert "ss" in text and f"{sshd.READ_S:g}" in text and f"{START_S / sshd.READ_S:.3g}" in text, text


def test_the_guard_is_quiet_under_the_scale_for_the_shortest_term(tmp_path, monkeypatch):
    _port_busy(tmp_path, monkeypatch, scale_for(sshd.READ_S))


def test_the_guard_is_quiet_without_a_scale_even_for_a_term_shorter_than_start_s():
    assert squeeze_problem([Launch("peek", START_S / 2, 1.0)]) is None
    assert squeeze_problem([Launch("peek", START_S / 2, 0.5)]) is not None


def test_the_guard_names_the_shortest_term_and_the_other_short_programs():
    text = squeeze_problem([Launch("systemctl restart", 30.0, 0.05), Launch("nft", 4.0, 0.05),
                            Launch("ss", 4.5, 0.05), Launch("dpkg-query", 60.0, 0.05)])
    assert text is not None and text.startswith("программа nft:") and f"{START_S / 4.0:.3g}" in text, text
    assert "ss" in text and "systemctl restart" in text and "dpkg-query" not in text, text


def test_core_env_puts_every_launch_under_the_spy(core_env):
    assert LinuxHost.run.__module__ == assembly.__name__, "core_env не поставил шпиона на запуски программ"
