"""core: группа `update` — уборка снимка данных прежней версии по сроку
(`update.prev_sweep`, `core/update/ops.py`).

Установщик (`awg-bot __prev_data_sweep`) отвечает кодом 0 и одной строкой;
хост — подставной (`FakeHost`), строка — его ответ.

Цена ошибки:
- строка не по форме принята за «снимка нет» или «убран» — администратор
  получил ложное «`awg-bot rollback` больше недоступен» либо не узнал, что
  уборка не работает;
- отказ установщика (код, срок) принят за ответ — то же;
- уборка ушла временным юнитом без ожидания — итог некому прочесть;
- гостевой экземпляр или процесс открытия резерва убрал снимок хоста резерва.
"""
from __future__ import annotations

import pytest

from awgbot.common import timeouts
from awgbot.core.os.host import Done
from awgbot.core.os.programs import AWG_BOT
from awgbot.core.update import api as update_api
from awgbot.core.update import model as M
from awgbot.core.update import ops as U
from awgbot.core.update.ops import Update
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.proto.transport.inproc import InProc
from tests.corekit import FakeHost, File, core_over

pytestmark = pytest.mark.unit

SWEEP = (AWG_BOT, "__prev_data_sweep")
HOST_TIMEOUT = ApiError("failed", {"cmd": "awg-bot", "why": "timeout", "tail": ""})   # как у LinuxHost


def _box(tmp_path, *, installer: bool = True):
    host = FakeHost(helpers=(AWG_BOT,))
    if installer:
        host.files[AWG_BOT] = File(b"", 0o755)
    return host, Update(host, keys_dir=tmp_path / "no-keys")


def test_the_sweep_is_an_action_of_the_apply_class_within_its_program_term():
    """Команда может убрать снимок — это действие; срок программы — 30 с, и
    он меньше потолка операции."""
    op = ops_of(update_api.Api, "update")["prev_sweep"]
    assert kind_of(op) == "act" and time_ms(op) == timeouts.CLASS_MS["apply"]
    assert U.SWEEP_S == 30.0 and U.SWEEP_S * 1000 < timeouts.CLASS_MS["apply"]


@pytest.mark.parametrize("line, want", [
    ("none", M.PrevData("none", "", 0)),
    ("busy", M.PrevData("busy", "", 0)),
    ("pending 4.2.0", M.PrevData("pending", "4.2.0", 0)),
    ("kept 4.2.0 1794000000", M.PrevData("kept", "4.2.0", 1794000000)),
    ("kept 4.2.0.3 0", M.PrevData("kept", "4.2.0.3", 0)),
    ("dropped 4.2.0", M.PrevData("dropped", "4.2.0", 0)),
    ("dropped ?", M.PrevData("dropped", "", 0)),               # версия в снимке не записана
    ("pending ?", M.PrevData("pending", "", 0)),
    ("kept ? 1794000000", M.PrevData("kept", "", 1794000000)),
])
def test_every_line_of_the_installer_becomes_the_model(tmp_path, line, want):
    """Обычный запуск с ожиданием итога (не юнит): одна строка — одно состояние."""
    host, up = _box(tmp_path)
    host.on(SWEEP, Done(0, line + "\n", ""))
    assert up.prev_sweep() == want
    (run,) = [e for e in host.events if e.kind == "run"]
    assert run.argv == SWEEP and run.timeout == U.SWEEP_S and run.env == {} and run.stdin is None
    assert "write" not in host.kinds() and "remove" not in host.kinds()


def test_a_dropped_snapshot_is_a_line_in_the_log_of_the_host_service(tmp_path, caplog):
    host, up = _box(tmp_path)
    host.on(SWEEP, Done(0, "dropped 4.2.0\n", ""))
    with caplog.at_level("INFO", logger="awgbot.core"):
        up.prev_sweep()
    assert "снимок данных v4.2.0 убран по сроку" in caplog.text


@pytest.mark.parametrize("out", [
    "", "\n", "ok", "none 4.2.0", "busy 1", "pending", "dropped", "kept", "kept 4.2.0", "kept 4.2.0 скоро",
    "kept 4.2.0 -5", "kept 4.2.0 1234567890123", "dropped 4.2.0 1794000000", "pending 4.2.0 x",
    "dropped " + "9" * 33, "none\nnone", "dropped 4.2.0\nkept 4.2.0 1", "Dropped 4.2.0", "dropped  4.2.0",
    "нужен root",
])
def test_a_line_out_of_shape_is_a_refusal_not_an_answer(tmp_path, caplog, out):
    host, up = _box(tmp_path)
    host.on(SWEEP, Done(0, out, ""))
    with caplog.at_level("WARNING", logger="awgbot.core"):
        with pytest.raises(ApiError) as ei:
            up.prev_sweep()
    assert ei.value.name == "failed" and ei.value.data == {"cmd": "awg-bot", "why": "output"}
    assert "ответила не по форме" in caplog.text


@pytest.mark.parametrize("answer, data", [
    (Done(1, "", "нужен root"), {"cmd": "awg-bot", "code": 1}),
    (Done(2, "dropped 4.2.0\n", ""), {"cmd": "awg-bot", "code": 2}),      # строка при ненулевом коде — не ответ
    (Done(127, "", ""), {"cmd": "awg-bot", "code": 127}),
    (HOST_TIMEOUT, {"cmd": "awg-bot", "why": "timeout"}),
], ids=["code-1", "code-2-with-line", "code-127", "timeout"])
def test_a_failed_or_late_installer_is_a_refusal(tmp_path, caplog, answer, data):
    host, up = _box(tmp_path)
    host.on(SWEEP, answer)
    with caplog.at_level("WARNING", logger="awgbot.core"):
        with pytest.raises(ApiError) as ei:
            up.prev_sweep()
    assert ei.value.name == "failed" and data.items() <= ei.value.data.items(), ei.value
    assert "уборка снимка данных не ответила" in caplog.text


def test_without_the_installer_nothing_is_started(tmp_path):
    host, up = _box(tmp_path, installer=False)
    with pytest.raises(ApiError) as ei:
        up.prev_sweep()
    assert ei.value.name == "failed" and ei.value.data == {"cmd": "awg-bot", "why": "absent"}
    assert host.events == []


# ── провод ───────────────────────────────────────────────────────────────────

def _wire(tmp_path, client: str = "agent"):
    host = FakeHost(helpers=(AWG_BOT,))
    host.files[AWG_BOT] = File(b"", 0o755)
    built = core_over(host, tmp_path / "desired")
    ip = InProc(built.dispatcher, client=client, part=client if client != "cli" else "agent", via="core")
    ip.hello()
    return host, remote(update_api.Api, "update", ip)


def test_the_answer_crosses_the_wire_as_the_model_and_a_refusal_as_a_refusal(tmp_path):
    host, stub = _wire(tmp_path)
    host.on(SWEEP, Done(0, "kept 4.2.0 1794000000\n", ""))
    assert stub.prev_sweep() == M.PrevData("kept", "4.2.0", 1794000000)
    host.on(SWEEP, Done(0, "что-то иное\n", ""))
    with pytest.raises(RemoteError) as ei:
        stub.prev_sweep()
    assert ei.value.name == "failed" and ei.value.data == {"cmd": "awg-bot", "why": "output"} and ei.value.via == "core"


@pytest.mark.parametrize("client", ["guest", "open"])
def test_only_the_agent_of_the_host_may_sweep(tmp_path, client):
    host, stub = _wire(tmp_path, client)
    with pytest.raises(RemoteError) as ei:
        stub.prev_sweep()
    assert ei.value.name == "unknown_op", ei.value
    assert host.events == []
