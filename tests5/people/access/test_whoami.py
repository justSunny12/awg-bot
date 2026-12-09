"""«Кто я» (`access.whoami`) и сигнал «ответ устарел» (`access.changed` → `sig_access_changed`).

Цена ошибки: бот рисует пользователю экран администратора или держателю — экран владельца; посторонний
получает отказ вместо «вы никто» и не может предъявить код; после смены ролей бот помнит прежний ответ,
потому что сигнал не ушёл, — или ушёл из откатанной транзакции и сбросил память зря.
"""
from __future__ import annotations

import ast
import inspect

import pytest

from awgbot.agent.access import ops as access_ops
from awgbot.agent.access.needs import Seen
from awgbot.agent.access.model import HeldRef, Who

from ._make import Ports, access_stand, no_owners


def _stand(tmp_path, seen: Seen | None, *, profile=(None, None, ""), held=None, role="server"):
    ports = Ports(owners=no_owners() if role == "gateway" else None)
    ports.actors.answer("of_actor", seen)
    ports.actors.answer("unclaimed", False)
    if role != "gateway":
        ports.owners.answer("profile_of", profile)
        ports.owners.answer_with("held", lambda holder: (held or {}).get(holder, []))
    st, _ = access_stand(tmp_path, ports=ports, role=role)
    return st, ports


def test_a_stranger_is_named_without_roles_not_refused(tmp_path):
    st, ports = _stand(tmp_path, None)
    st.act_as("telegram:100200300")
    assert st.api.whoami() == Who(actor="telegram:100200300", participant=None, roles=[], profile=None, holder=None,
                                  held=[], name="", state="none")
    assert ports.actors.calls_of("of_actor") == [{"provider": "telegram", "subject": "100200300"}], \
        "участника искали не по привязке актора"


def test_whoami_has_no_refusal_of_its_own():
    """Без актора `whoami` не зовут (провод отказывает `denied{actor}` раньше тела, свои вызывающие актора
    проверяют сами): отказа, которого договор не называет, у тела нет."""
    tree = ast.parse(inspect.getsource(access_ops))
    body = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "whoami")
    raises = [ast.unparse(n) for n in ast.walk(body) if isinstance(n, ast.Raise)]
    assert raises == [], raises


def test_the_adapter_actor_is_the_adapter_role_without_a_participant(tmp_path):
    ports = Ports()                                       # порт участников не запрограммирован: искать нельзя
    st, _ = access_stand(tmp_path, ports=ports)
    st.act_as("adapter:telegram")
    got = st.api.whoami()
    assert (got.roles, got.participant, got.profile, got.holder, got.held) == (["adapter"], None, None, None, [])


def test_a_user_with_a_profile_is_active(tmp_path):
    st, _ = _stand(tmp_path, Seen(participant=5, roles=[], name="подпись"), profile=(50, None, "Проба"))
    st.act_as("telegram:500")
    assert st.api.whoami() == Who(actor="telegram:500", participant=5, roles=["user"], profile=50, holder=None,
                                  held=[], name="Проба", state="active")


def test_a_user_whose_profile_holds_handed_devices_is_also_the_holder(tmp_path):
    """Обычный профиль, которому передавали устройства, — он же и держатель: экран держателя без второго обхода."""
    st, _ = _stand(tmp_path, Seen(participant=5, roles=[], name=""), profile=(50, None, "Проба"),
                   held={50: [HeldRef(device=41, owner=80)]})
    st.act_as("telegram:500")
    got = st.api.whoami()
    assert got.roles == ["user", "holder"] and got.holder == 50 and got.held == [HeldRef(device=41, owner=80)]
    assert got.state == "active"


def test_only_a_holder_is_invited_and_named_by_the_participant(tmp_path):
    st, _ = _stand(tmp_path, Seen(participant=6, roles=[], name="подпись"), profile=(None, 60, ""),
                   held={60: [HeldRef(device=41, owner=80), HeldRef(device=43, owner=81)]})
    st.act_as("telegram:600")
    assert st.api.whoami() == Who(actor="telegram:600", participant=6, roles=["holder"], profile=None, holder=60,
                                  held=[HeldRef(device=41, owner=80), HeldRef(device=43, owner=81)], name="подпись",
                                  state="invited")


def test_the_holder_role_of_an_ordinary_profile_lasts_while_something_is_held(tmp_path):
    st, _ = _stand(tmp_path, Seen(participant=5, roles=[], name=""), profile=(50, None, "Проба"), held={50: []})
    st.act_as("telegram:500")
    got = st.api.whoami()
    assert "holder" not in got.roles and got.holder is None and got.held == [], \
        "роль держателя у обычного профиля без переданных устройств"


def test_a_profile_made_for_handed_devices_stays_the_holder_with_nothing_held(tmp_path):
    """Профиль, заведённый под переданное, — держатель и тогда, когда переданное у него забрали: экран
    держателя, а не «вы никто» (своего профиля у него нет)."""
    st, _ = _stand(tmp_path, Seen(participant=6, roles=[], name="подпись"), profile=(None, 60, ""), held={60: []})
    st.act_as("telegram:600")
    got = st.api.whoami()
    assert (got.roles, got.holder, got.held, got.state) == (["holder"], 60, [], "invited")


def test_roles_go_from_wide_to_narrow(tmp_path):
    st, _ = _stand(tmp_path, Seen(participant=1, roles=["admin"], name=""), profile=(10, None, ""),
                   held={10: [HeldRef(device=41, owner=80)]})
    st.act_as("telegram:100")
    assert st.api.whoami().roles == ["admin", "user", "holder"]


def test_the_admin_without_a_profile_is_admin_only(tmp_path):
    st, _ = _stand(tmp_path, Seen(participant=1, roles=["admin"], name=""))
    st.act_as("cli:root")
    got = st.api.whoami()
    assert (got.roles, got.participant, got.profile, got.state) == (["admin"], 1, None, "none")


def test_on_the_gateway_there_are_no_profiles(tmp_path):
    st, _ = _stand(tmp_path, Seen(participant=1, roles=["admin"], name=""), role="gateway")
    st.act_as("telegram:100")
    got = st.api.whoami()
    assert (got.roles, got.profile, got.holder, got.held, got.state) == (["admin"], None, None, [], "none")


# ── сигнал «ответ устарел» ───────────────────────────────────────────────────

def test_changed_signals_the_interfaces_after_the_commit(tmp_path):
    st, _ = _stand(tmp_path, None)
    with st.kernel.tx():
        st.api.changed("telegram:500")
        assert st.events.signals() == [], "сигнал ушёл до коммита вызывающего"
    assert [(s.name, s.fields.get("actor")) for s in st.events.signalled] == [("sig_access_changed", "telegram:500")]
    assert st.events.emitted == [], "смена доступа выпустила событие людям"


def test_changed_without_an_actor_is_for_everyone(tmp_path):
    st, _ = _stand(tmp_path, None)
    with st.kernel.tx():
        st.api.changed()
    assert [(s.name, s.fields.get("actor")) for s in st.events.signalled] == [("sig_access_changed", None)]


def test_a_rolled_back_change_does_not_signal(tmp_path):
    st, _ = _stand(tmp_path, None)
    with pytest.raises(RuntimeError):
        with st.kernel.tx():
            st.api.changed("telegram:500")
            raise RuntimeError("запись вызывающего откатилась")
    assert st.events.signals() == [], "сигнал ушёл из откатанной транзакции"
