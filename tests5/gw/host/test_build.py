"""Сборка `gw.host`: два собранных (свой договор и `peers.Service`), такт перерезолва аплинка, ни одного события.

Цена ошибки: такт без сдвига — запрос DNS каждую минуту в одну и ту же секунду, маячок по расписанию; такт с первым
запуском на старте — DNS при каждом перезапуске агента; `peers` не собран — строка «сервер доступен» на шлюзе
отвечает отказом; метод исполнителя вне договора — путь в обход замка применения.
"""
from __future__ import annotations

import inspect

from awgbot.agent.gw.host import api as host_api
from awgbot.agent.kernel.sched import Every
from awgbot.agent.peers import api as peers_api

from ._make import host_stand, peers_of


def test_the_build_gives_the_module_and_the_awg_service_of_the_gateway(tmp_path):
    st, _ = host_stand(tmp_path)
    assert st.built.contract is host_api.Api
    assert [b.name for b in st.extra] == ["peers"], "второй собранный — не peers"
    assert st.extra[0].contract is peers_api.Service
    assert peers_of(st) is not None


def test_the_executor_has_no_public_methods_outside_the_contract(tmp_path):
    """22 прежних метода обвязки закрыты телами операций: лишний публичный метод — ход мимо замка и проверок."""
    st, _ = host_stand(tmp_path)
    public = {n for n, _ in inspect.getmembers(type(st.api), inspect.isfunction) if not n.startswith("_")}
    assert public <= set(host_api.SERVED["gateway"]), f"вне договора: {sorted(public - host_api.SERVED['gateway'])}"


def test_the_follow_tick_is_every_minute_with_a_24_second_jitter_and_not_at_start(tmp_path):
    st, _ = host_stand(tmp_path)
    jobs = {j.name: j for j in st.built.jobs}
    assert set(jobs) == {"gw.host.follow"}, f"такты модуля: {sorted(jobs)}"
    job = jobs["gw.host.follow"]
    assert st.sched.when("gw.host.follow") == Every(60)
    assert job.network is True and job.jitter == 24, "сетевой такт без сдвига 24 с"
    assert job.at_start is False, "первый перерезолв — не на старте (через период со сдвигом)"


def test_building_and_starting_emit_nothing(tmp_path):
    st, scene = host_stand(tmp_path)
    st.start()
    assert st.events.kinds() == [] and st.events.signals() == []
    assert scene.writes() == [], f"старт без журнала транзакции что-то записал на хосте: {scene.writes()}"
