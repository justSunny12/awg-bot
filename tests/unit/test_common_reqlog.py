"""Идентификатор запроса в журнале (common/log.py): `req=b17` у исполнителя,
`req=b17>a52` у соседа, которого он позвал.

Цена ошибки: идентификатор, не восстановленный после запроса, — строки
следующего запроса журнала, приписанные чужому; цепочка без приставки —
`journalctl … | grep b17` не находит, что сделал core по нажатию в боте.
"""
import logging
import threading

import pytest

from awgbot.common import log as reqlog
from awgbot.proto.dispatch import read
from awgbot.proto.transport.inproc import InProc
from tests.protokit import make_dispatcher

pytestmark = pytest.mark.unit


def test_origin_outside_a_request():
    assert reqlog.current() == ""
    assert reqlog.origin("bot", 17) == "b17"
    assert reqlog.origin("agent", 52) == "a52"
    assert reqlog.origin("core", 1) == "c1"
    assert reqlog.origin("nobody", 3) == "?3"


def test_origin_inside_a_request_chains():
    with reqlog.request("b17"):
        assert reqlog.current() == "b17"
        assert reqlog.origin("agent", 52) == "b17>a52"
        with reqlog.request("b17>a52"):
            assert reqlog.origin("core", 3) == "b17>a52>c3"
        assert reqlog.current() == "b17", "вложенный запрос не вернул прежний идентификатор"
    assert reqlog.current() == ""


def test_request_restores_after_exception():
    with pytest.raises(RuntimeError):
        with reqlog.request("x1"):
            raise RuntimeError
    assert reqlog.current() == ""


def test_request_is_per_thread():
    seen = []
    with reqlog.request("b1"):
        t = threading.Thread(target=lambda: seen.append(reqlog.current()))
        t.start()
        t.join()
    assert seen == [""], "идентификатор запроса утёк в чужой поток"


def _record():
    return logging.LogRecord("t", logging.INFO, __file__, 1, "msg", None, None)


def test_request_filter_adds_req_field():
    f = reqlog.RequestFilter()
    rec = _record()
    assert f.filter(rec) is True and rec.req == ""
    with reqlog.request("b17>a52"):
        rec = _record()
        f.filter(rec)
    assert rec.req == " req=b17>a52"


class _Catch(logging.Handler):
    def __init__(self):
        super().__init__()
        self.addFilter(reqlog.RequestFilter())
        self.lines = []

    def emit(self, record):
        self.lines.append((record.getMessage(), record.req))


class Logs:
    @read
    def note(self, text: str) -> None:
        logging.getLogger("awgbot.test.reqlog").warning("внутри: %s", text)


def test_id_is_visible_in_log_written_inside_a_method():
    """Строка журнала, написанная методом при вызове через диспетчер, несёт
    идентификатор запроса клиента — и с цепочкой, если клиент сам внутри запроса."""
    d, _ = make_dispatcher()
    d.add("logs", Logs())
    ip = InProc(d, client="bot", part="bot", via="agent")
    ip.hello()
    catch = _Catch()
    logger = logging.getLogger("awgbot.test.reqlog")
    logger.addHandler(catch)
    try:
        ip.call("logs.note", {"text": "раз"}, actor="telegram:1")
        with reqlog.request("x7"):
            ip.call("logs.note", {"text": "два"}, actor="telegram:1")
    finally:
        logger.removeHandler(catch)
    (m1, r1), (m2, r2) = catch.lines
    assert m1 == "внутри: раз" and r1 == " req=b2", r1             # первый номер — у привета
    assert m2 == "внутри: два" and r2 == " req=x7>b3", r2
    assert reqlog.current() == ""
