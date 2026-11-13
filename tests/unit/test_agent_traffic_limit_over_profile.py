"""Предел трафика устройства не выше предела профиля-владельца — правило операции агента.

- предел выше предела профиля — `failed{why: over_profile, limit}` (`limit` — предел профиля), и
  ничего не записано: ни предел, ни история;
- ровно предел профиля — можно (прежние экраны отказывали только строго выше);
- 0 («без предела») у устройства — можно всегда, и при пределе профиля;
- у профиля без предела — любой предел;
- добавка профиля в потолок не входит: человек видит предел профиля без неё;
- пара переезда: правило то же с любой записи пары, отказ не трогает ни одну.

Цена ошибки: устройство с обещанием больше профиля — человек видит «осталось 100 ГБ», а его
закрывает предел профиля; отказ, записавший предел до проверки, — экран говорит «нельзя», а предел
уже стоит.
"""
from __future__ import annotations

import pytest

from awgbot.agent.traffic.model import OVER_PROFILE
from awgbot.proto.errors import ApiError
from tests.trafficstand import GB, Stand

pytestmark = pytest.mark.unit


@pytest.fixture()
def st(tmp_path):
    s = Stand(tmp_path / "bot.db")
    yield s
    s.close()


def _history(st, device):
    return st.rows("SELECT * FROM device_quota_histories WHERE device_id = ?", (device,))


def test_a_device_limit_above_the_profile_is_refused_with_the_profile_limit_and_writes_nothing(st):
    p = st.profile(limit=10 * GB)
    d = st.device(p, limit=GB)
    with pytest.raises(ApiError) as e:
        st.traffic.limit_device_put(d, 10 * GB + 1)
    assert (e.value.name, e.value.data) == ("failed", {"why": OVER_PROFILE, "limit": 10 * GB})
    assert st.row(d)["traffic_limit"] == GB
    assert _history(st, d) == [], "отказ записал историю предела"


def test_exactly_the_profile_limit_and_below_are_allowed(st):
    p = st.profile(limit=10 * GB)
    d = st.device(p)
    assert st.traffic.limit_device_put(d, 10 * GB).limit == 10 * GB
    assert st.traffic.limit_device_put(d, 3 * GB).limit == 3 * GB
    assert st.row(d)["traffic_limit"] == 3 * GB


def test_no_device_limit_is_always_allowed(st):
    p = st.profile(limit=GB)
    d = st.device(p, limit=GB)
    assert st.traffic.limit_device_put(d, 0).limit == 0
    assert st.row(d)["traffic_limit"] == 0


def test_a_profile_without_a_limit_takes_any_device_limit(st):
    p = st.profile()
    d = st.device(p)
    assert st.traffic.limit_device_put(d, 1_000_000 * GB).limit == 1_000_000 * GB


def test_the_bonus_is_not_part_of_the_ceiling(st):
    p = st.profile(limit=10 * GB)
    with st.db._kernel.tx():
        st.db._kernel.conn().execute("UPDATE client_quota SET bonus_bytes = ? WHERE client_id = ?", (5 * GB, p))
    d = st.device(p)
    with pytest.raises(ApiError) as e:
        st.traffic.limit_device_put(d, 12 * GB)
    assert e.value.data["why"] == OVER_PROFILE


def test_the_rule_holds_from_either_row_of_the_migration_pair(st):
    p = st.profile(limit=5 * GB)
    old = st.device(p, limit=GB)
    twin = st.device(p, limit=GB, twin_of=old)
    for row in (old, twin):
        with pytest.raises(ApiError) as e:
            st.traffic.limit_device_put(row, 6 * GB)
        assert e.value.data == {"why": OVER_PROFILE, "limit": 5 * GB}
    assert (st.row(old)["traffic_limit"], st.row(twin)["traffic_limit"]) == (GB, GB)
    st.traffic.limit_device_put(twin, 5 * GB)
    assert (st.row(old)["traffic_limit"], st.row(twin)["traffic_limit"]) == (5 * GB, 5 * GB)
