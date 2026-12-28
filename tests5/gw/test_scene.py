"""Общее стендов модулей шлюза (`tests5/gw/_scene.py`): отметка вызова внутри настоящей транзакции ядра.

Цена ошибки: глубину транзакции стенд читает у ядра по имени поля — переименованное поле молча значило бы «транзакции
нет», и проверки «хоста внутри транзакции не зовут» проходили бы, ничего не увидев.
"""
from __future__ import annotations

from ._scene import watch_tx
from .own._make import own_stand


def test_a_host_call_inside_a_kernel_transaction_is_marked(tmp_path):
    st, scene, _ = own_stand(tmp_path)
    watch_tx(st, scene)
    run = scene._logged("lan.x", lambda: None)
    run()
    with st.kernel.tx(owner="gw.own"):
        run()
    run()
    assert scene.under_tx == ["lan.x"]
