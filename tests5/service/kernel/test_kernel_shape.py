"""Ядро агента: признак открытой транзакции, «занято» при занятом замке записи у ключа идемпотентности, одна форма
отказа службы хоста внутри отказа модуля, один пояс хранения.

Цена ошибки: отказ замка базы на ключе идемпотентности уходит клиенту сбоем с трассой, хотя действие не начато и
повтор безопасен; клиенту нужны разные разборы одного и того же отказа хоста; журнал действий пишет моменты не по
часам ядра.
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.agent.kernel import actlog, clock, secretfile
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.host.errors import api_error, host_part
from awgbot.agent.kernel.idem import DbIdem
from awgbot.proto.errors import ApiError, HostRefusal
from tests5.kit import kernel_db


def test_in_tx_is_true_only_inside_a_transaction_or_a_snapshot(tmp_path):
    k = kernel_db(tmp_path / "a.db")
    try:
        assert not k.in_tx()
        with k.tx():
            assert k.in_tx()
            with k.tx():
                assert k.in_tx()
            assert k.in_tx(), "конец вложенной рамки закрыл признак внешней"
        assert not k.in_tx()
        with k.snapshot():
            assert k.in_tx()
        assert not k.in_tx()
        with pytest.raises(RuntimeError):
            with k.tx():
                raise RuntimeError("DUMMY")
        assert not k.in_tx(), "откат оставил поток «внутри»"
    finally:
        k.close()


def test_a_key_whose_write_lock_is_not_taken_is_busy_and_stays_free(tmp_path):
    path = tmp_path / "a.db"
    kernel_db(path).close()
    k = Kernel(path, busy_timeout_ms=50)
    store = DbIdem(k)
    other = sqlite3.connect(path)
    other.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(ApiError) as e:
            store.begin("telegram", "telegram:1|K1", "p")
        assert (e.value.name, e.value.data) == ("busy", {"retry": True, "why": "db"})
    finally:
        other.rollback()
        other.close()
    assert store.begin("telegram", "telegram:1|K1", "p") is None, "ключ остался занятым несостоявшимся действием"
    k.close()


@pytest.mark.parametrize("path", ["", "/var/lib/awg-bot/DUMMY"])
def test_a_host_refusal_has_one_shape_nested_and_in_unavailable(path):
    r = HostRefusal(op="peer.add", code="failed", why="script", detail="ENOSPC DUMMY", path=path)
    part = host_part(r)
    want = {"op": "peer.add", "code": "failed", "why": "script", "detail": "ENOSPC DUMMY"}
    assert part == (want | {"path": path} if path else want)
    err = api_error(r)
    assert err.name == "unavailable" and err.data == {"via": "core", **part}
    assert list(err.data) == ["via", *part], "порядок полей отказа сменился"


def test_the_action_log_keeps_moments_in_the_one_storage_zone_of_the_kernel():
    assert actlog.STORE_TZ is clock.STORE_TZ


def test_the_secret_file_names_all_its_public_forms():
    assert "EnvBytes" in secretfile.__all__
