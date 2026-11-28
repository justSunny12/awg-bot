"""Формы отказов, собранных явно вместо вливания чужих данных и текста исключения, — прежние.

Образцы — данные отказа на прежнем коде (вливание `**exit_failed(…).data`, `**bad.data`,
`**invalid(…).data` через имя, текст исключения IMAP/SMTP с заменой `b'` по фразе): ключи, их
порядок и значения. Текст системы в причине обновления шлюза — из отказа соседа, обрезанным.
"""
from __future__ import annotations

import imaplib
import smtplib

from awgbot.agent.gw.sshaccess.ops import _bad
from awgbot.agent.gw.upd.plan import refused_code, said
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.notify.mail._net import _said
from awgbot.agent.settings import _parse
from awgbot.agent.settings.ops import _invalid
from awgbot.core.os.host import Done
from awgbot.core.unit.adapter import _verb_failed
from awgbot.core.unit.ops import _restart_failed
from awgbot.proto.errors import ApiError, HostRefusal


def _form(e: ApiError) -> tuple[str, list[tuple[str, object]]]:
    return e.name, list(e.data.items())


def test_systemctl_refusals_keep_the_keys_of_exit_failed_with_their_own_code():
    done = Done(code=5, out="", err="Job for x.service failed\nsee journal\n")
    tail = [("program", "systemctl"), ("code", 5), ("detail", "Job for x.service failed see journal")]
    assert _form(_verb_failed("start", done)) == ("failed", [("why", "start"), *tail])
    assert _form(_restart_failed(done)) == ("failed", [("why", "restart"), *tail])


def test_settings_refusals_carry_the_data_of_their_code_only():
    assert _form(_invalid(_parse.Bad("range", lo=1, hi=None))) == ("invalid", [("why", "range"), ("lo", 1), ("hi", None)])
    assert _form(_invalid(_parse.Bad("choice", choices=["a", "b"]))) == ("invalid", [("why", "choice"),
                                                                                    ("choices", ["a", "b"])])
    assert _form(_invalid(_parse.Bad("long", max=64))) == ("invalid", [("why", "long"), ("max", 64)])
    assert _form(_invalid(_parse.Bad("key", key="x.y"))) == ("invalid", [("why", "key"), ("key", "x.y")])
    assert _form(_invalid(_parse.Bad("not_toggle", key="x.y"))) == ("invalid", [("why", "not_toggle"), ("key", "x.y")])
    assert _form(_invalid(_parse.Bad("format"))) == ("invalid", [("why", "format")])


def test_a_gateway_copy_value_out_of_shape_names_the_field_and_the_place():
    assert _form(_bad("ports", 2)) == ("invalid", [("field", "ports"), ("path", "ports.2"), ("why", "shape")])


def test_mail_exception_texts_are_as_before():
    assert _said(imaplib.IMAP4.error(b"[AUTHENTICATIONFAILED] Invalid credentials")) == \
        "b'[AUTHENTICATIONFAILED] Invalid credentials'"
    assert _said(smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted")) == \
        "(535, '5.7.8 Username and Password not accepted')"
    assert _said(OSError(111, "Connection refused")) == "[Errno 111] Connection refused"
    assert _said(TimeoutError()) == "TimeoutError"


def test_gateway_update_reasons_take_code_and_system_text_from_the_refusal():
    host = HostRefused(HostRefusal(op="pkg.check", code="failed", why="exit", detail="line one\nline two"))
    assert (refused_code(host), said(host)) == ("exit", "line one line two")
    bare = HostRefused(HostRefusal(op="pkg.check", code="unavailable"))
    assert (refused_code(bare), said(bare)) == ("unavailable", "")
    assert (refused_code(ApiError("busy")), said(ApiError("busy"))) == ("busy", "")
    agent = ApiError("failed", {"why": "no_prev", "detail": "x" * 1200})
    assert refused_code(agent) == "no_prev" and len(said(agent)) == 1000 and said(agent).endswith("…")


def test_event_field_samples_are_not_refusal_data_but_the_same_table_under_another_name_is():
    """Сторож причин `proto`: образцы полей каталога (`SAMPLES`) — значения видов, а не отказ."""
    from tests5.kit.arch.reasons import bad_reasons
    sample = 'SAMPLES: Final = {"setting_flaw": {"why": "range", "value": "25", "file": "a/b.yaml"}}'
    assert bad_reasons(sample) == []
    assert bad_reasons(sample.replace("SAMPLES", "FLAWS")) != []
