"""«🚑 Восстановить»: перевыставить обвязку, внеочередной обзор сервисов своей сети, итог кодами, занятость — `busy`,
снимок серверу — и при неудаче.

Цена ошибки: восстановление параллельно с применением документа — две записи юнита обвязки разом, шлюз без
обвязки; итог словами — бот шлюза и терминал не различают «юнит ещё работает» и «скрипт отказал»; без обзора
сервисов — SMB соседей после восстановления молчит до следующего обзора; без снимка — сервер показывает шлюз
сломанным, хотя его починили.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.host.model import Reasserted
from tests5.kit import refused

from ._make import PUSH, mon_stand


def test_repair_reasserts_the_plumbing_and_scans_the_services(tmp_path):
    st, scene = mon_stand(tmp_path)
    got = st.api.repair()
    assert got == Reasserted(state="done")
    assert scene.args_of("gw.host", "reassert") == [{"why": "repair", "throttled": False}]
    assert scene.args_of("gw.svc", "scan") == [{}], "внеочередной обзор сервисов не пошёл"


@pytest.mark.parametrize("outcome", [Reasserted(state="failed", why="nft", detail="DUMMY nft said no"),
                                     Reasserted(state="timeout"), Reasserted(state="throttled")])
def test_the_outcome_is_the_reassert_codes_as_they_are(tmp_path, outcome):
    st, scene = mon_stand(tmp_path)
    scene.reasserted = outcome
    assert st.api.repair() == outcome


@pytest.mark.parametrize("why", ["applying", "activating", "retrying"])
def test_busy_plumbing_is_a_busy_refusal(tmp_path, why):
    st, scene = mon_stand(tmp_path)
    scene.gwhost.reset("reassert").refuse("reassert", "busy", {"why": why})
    err = refused(st.api.repair)
    assert (err.name, err.data.get("why")) == ("busy", why)


def test_a_host_refusal_of_the_reassert_is_the_common_form(tmp_path):
    from ._make import refusal
    st, scene = mon_stand(tmp_path)
    scene.gwhost.reset("reassert").raises("reassert", refusal("link.gw_reassert"))
    err = refused(st.api.repair)
    assert err.name == "unavailable" and err.data.get("via") == "core"


@pytest.mark.parametrize("state", ["done", "failed"])
def test_the_snapshot_to_the_server_follows_the_repair_either_way(tmp_path, state):
    st, scene = mon_stand(tmp_path)
    scene.reasserted = Reasserted(state=state)                       # type: ignore[arg-type]
    st.api.repair()
    assert PUSH in st.sched.woken(), "после восстановления снимок серверу не разбужен"


def test_repair_raises_no_alarm(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.reasserted = Reasserted(state="failed", why="nft")
    st.api.repair()
    assert st.events.kinds() == []
