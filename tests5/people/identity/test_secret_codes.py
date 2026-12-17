"""Коды на один показ — по договорам области людей: секрет отдаёт только действие «выпустить».

Цена ошибки: действие, которое заводит ресурс, отдаёт код — тогда повтор доставки того же нажатия получает
`failed{shown_once}` и не узнаёт номера заведённого; выпуск, чей ответ не помечен секретом, хранит код сутки в
таблице исходов и отдаёт его повтору; предъявленный код входит в отпечаток повтора.
"""
from __future__ import annotations

from typing import Any, get_type_hints

from awgbot.agent.devices import api as devices_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.people import api as people_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.users import api as users_api
from awgbot.proto.codec import MethodCodec, SchemaError, secret_in
from awgbot.proto.idem import fingerprint
from awgbot.proto.ops import kind_of, ops_of, secret_of
from awgbot.proto.frame import Request

APIS: dict[str, Any] = {"identity": identity_api.Api, "users": users_api.Api, "people": people_api.Api,
                        "devices": devices_api.Api, "subscription": subscription_api.Api}
ISSUE = {"identity.admin_code", "identity.code_issue", "users.invite", "devices.handover",
         "devices.handover_regenerate", "subscription.resume_code"}


def _secret_answer(module: str, fn: Any) -> bool:
    try:
        return MethodCodec(fn, owner=module).secret_result
    except SchemaError:                    # провод такую операцию не носит — секретность видна по типу ответа
        return secret_in(get_type_hints(fn, include_extras=True)["return"])


def test_only_the_issue_actions_answer_with_a_code():
    found = {f"{m}.{n}" for m, api in APIS.items() for n, fn in ops_of(api, m).items()
             if kind_of(fn) == "act" and _secret_answer(m, fn)}
    assert found == ISSUE


def test_the_admin_code_is_a_secret_by_its_type_not_by_a_mark():
    fn = identity_api.Api.admin_code
    assert secret_of(fn) is False and MethodCodec(fn, owner="identity").secret_result is True


def test_a_claimed_code_is_not_in_the_print_of_the_repeat():
    codec = MethodCodec(identity_api.Api.claim, owner="identity")
    assert codec.secret_params == ("code",)
    one = fingerprint(Request("identity.claim", {"code": "CDUMMY00001", "label": "A"}), codec.secret_types)
    two = fingerprint(Request("identity.claim", {"code": "CDUMMY00002", "label": "A"}), codec.secret_types)
    other = fingerprint(Request("identity.claim", {"code": "CDUMMY00001", "label": "B"}), codec.secret_types)
    assert one == two and one != other
