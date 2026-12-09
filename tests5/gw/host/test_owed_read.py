"""Чтение «стоит ли долг перевыставления» (`gw.host.owed()`): память процесса поверх базы.

Цена ошибки: такт `gw.cfg` читает базу каждые несколько минут ради ответа, которого почти никогда нет; долг, поставленный
транзакцией, не виден — ответ, ждущий его, досказывается при стоящем долге.
"""
from __future__ import annotations

from awgbot.agent.gw.host.store import Store

from ._make import env_put, host_stand, refusal, restart

NEW_ADMIN = "198.51.100.70"


def test_the_debt_is_read_from_the_database_once(tmp_path, monkeypatch):
    reads: list[int] = []
    real = Store.owed

    def owed(self: Store) -> bool:
        reads.append(1)
        return real(self)

    monkeypatch.setattr(Store, "owed", owed)
    st, _ = host_stand(tmp_path)
    assert [st.api.owed() for _ in range(3)] == [False, False, False]
    assert len(reads) <= 1, f"чтение долга шло в базу {len(reads)} раз"


def test_a_debt_set_by_a_transaction_is_seen(tmp_path):
    st, scene = host_stand(tmp_path)
    assert st.api.owed() is False
    scene.fail("link.gw_env_put", refusal("link.gw_env_put", "failed", "write", ""))
    st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert st.api.owed() is True


def test_a_debt_left_before_a_restart_is_known_without_reading_the_database(tmp_path, monkeypatch):
    """База читается при сборке, до потоков: первое чтение посреди работы могло бы затереть долг, поставленный
    транзакцией другого потока."""
    st, scene = host_stand(tmp_path)
    scene.fail("link.gw_env_put", refusal("link.gw_env_put", "failed", "write", ""))
    st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    st = restart(st, scene)
    reads: list[int] = []
    real = Store.owed

    def owed(self: Store) -> bool:
        reads.append(1)
        return real(self)
    monkeypatch.setattr(Store, "owed", owed)
    assert st.api.owed() is True
    assert reads == [], "долг прочитан из базы после сборки"
