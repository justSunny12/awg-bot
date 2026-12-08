"""Старт службы хоста в обвязке: роль хоста называется явно, шаги старта исполняются, как у
процесса, помощник по любому пути корня, отказ «до привета».

Цена ошибки: сборка без шагов старта проверяет службу хоста, которой в бою нет (модель не
сведена с файлом, временные конфиги прежнего процесса не убраны); роль, подставленная
умолчанием, — тест шлюза проходит над службой хоста сервера; отказ шага старта, уронивший
сборку, — тест падает не там, где ошибка.
"""
from __future__ import annotations

import base64
import logging
import subprocess

import pytest

from tests5.kit.core import assembly, outcome
from tests5.kit.core.client import CoreCaller
from tests5.kit.core.fixtures import LazyCore

CLEAN_ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C", "LC_ALL": "C"}


class _Steps:
    def __init__(self, fail: str | None = None) -> None:
        self.done: list[str] = []
        self.fail = fail

    def restore(self) -> None:
        self._step("restore")

    def settle(self) -> None:
        self._step("settle")

    def check(self) -> None:
        self._step("check")

    def _step(self, name: str) -> None:
        self.done.append(name)
        if name == self.fail:
            raise RuntimeError(f"{name}: отказ шага")


def test_the_start_runs_restore_then_settle():
    core = _Steps()
    assembly.start(core)
    assert core.done == ["restore", "settle"]


def test_a_failed_restore_is_a_log_line_and_settle_still_runs(caplog):
    core = _Steps(fail="restore")
    with caplog.at_level(logging.ERROR, logger="awgbot.core"):
        assembly.start(core)
    assert core.done == ["restore", "settle"]
    assert any("restore" in r.getMessage() for r in caplog.records), caplog.text


def test_a_tick_runs_check_and_a_failed_one_is_a_log_line(caplog):
    core = _Steps(fail="check")
    with caplog.at_level(logging.ERROR, logger="awgbot.core"):
        assembly.tick(core)
        assembly.tick(core)
    assert core.done == ["check", "check"], "такт не исполнен или отказ первого остановил второй"
    assert any("такт" in r.getMessage() for r in caplog.records), caplog.text


def test_the_tick_fixture_runs_the_check_of_the_same_service(core_system, core_as, core_tick):
    """Такт той же сборки, что у `core_as`: после принятого списка блокировок такт сверяет его
    с ядром — читает набор программой `nft`; вызов операции сам такта не делает."""
    core_system.program("nft", out="")
    core_as("agent").call("fw.drop_put", addrs=("198.51.100.7",), gen=1)

    def reads() -> int:
        return sum(1 for c in core_system.calls("nft") if "list" in c.args)
    before = reads()
    core_tick()
    assert reads() > before, "такт не сверил принятые блокировки с ядром"


def test_the_lazy_core_starts_the_service_when_it_is_built(core_system, core_env):
    """Шаг старта модуля `iface` пересобирает конфиг интерфейса сервера (с моделью) — значит, он прошёл."""
    conf = "/etc/amnezia/amneziawg/awg0.conf"
    priv = base64.b64encode(b"\x11" * 32).decode()
    body = f"[Interface]\nPrivateKey = {priv}\nAddress = 192.0.2.1/24\nListenPort = 40000\n"
    core_system.file(conf, body, 0o600)
    first = LazyCore(core_env)
    try:
        CoreCaller(first, "agent").call("iface.addrs", iface="awg0")     # модель заводит операция агента
    finally:
        first.close()
    core_system.file(conf, body + "PostUp = touch /x\n", 0o600)
    lazy = LazyCore(core_env)
    try:
        _ = lazy.core
        assert "PostUp" not in core_system.read(conf).decode(), "шаги старта не исполнены"
    finally:
        lazy.close()


@pytest.mark.parametrize("role", [None, "", "router"])
def test_a_service_without_a_known_role_does_not_assemble(core_env, role):
    env = {k: v for k, v in core_env.items() if k != "AWG_CORE_ROLE"}
    if role is not None:
        env["AWG_CORE_ROLE"] = role
    with pytest.raises(ValueError, match="AWG_CORE_ROLE"):
        assembly.assemble(env)


def test_the_gateway_fixture_names_the_gateway_role(core_env, core_gateway):
    assert core_env["AWG_CORE_ROLE"] == "gateway" and core_gateway is core_env


def test_a_program_at_any_host_path_answers_by_the_rules_of_its_file_name(core_system):
    real = core_system.program_at("/usr/local/sbin/awg-lan-lists.sh")
    core_system.program("awg-lan-lists.sh", out="готово\n", install=False)
    done = subprocess.run([str(real), "refresh"], env=CLEAN_ENV, capture_output=True, stdin=subprocess.DEVNULL)
    assert (done.returncode, done.stdout) == (0, "готово\n".encode())
    [call] = core_system.calls("awg-lan-lists.sh")
    assert call.args == ("refresh",)
    assert real == core_system.path("/usr/local/sbin/awg-lan-lists.sh")


def test_a_call_before_the_hello_is_denied_hello(core_dispatcher):
    err = CoreCaller(core_dispatcher, "agent", greet=False).refused("job.running")
    outcome.assert_refusal(err, "denied", "hello")


def test_a_second_hello_is_denied_hello(core_dispatcher):
    caller = CoreCaller(core_dispatcher, "agent")
    caller.hello()
    with pytest.raises(Exception) as got:
        caller.hello()
    outcome.assert_refusal(got.value, "denied", "hello")       # type: ignore[arg-type]
