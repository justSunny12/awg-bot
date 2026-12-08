"""Порт входа на проводе: форма отказа службы хоста в `PortFact.why` даёт те же байты, что и прежде, — бот и
агент разных сборок одной версии читают факт одинаково. `change` (идущая смена) — поле договора с 5.0.0."""
import json

import pytest

from awgbot.agent.sshaccess.model import PortFact
from awgbot.proto.codec import codec_of
from awgbot.proto.errors import HostRefusal

# строки сняты кодеком до того, как форма отказа сменила модуль: равенство — и есть «провод не изменился»
_REFUSED = PortFact(table=22, sshd="unknown", listening=[],
                    why=HostRefusal(op="host.listeners", code="failed", why="exit", detail="DUMMY", path=""),
                    drift=False)
_REFUSED_WIRE = ('{"change": null, "drift": false, "listening": [], "sshd": "unknown", "table": 22, "why": {"code": "failed", '
                 '"detail": "DUMMY", "op": "host.listeners", "path": "", "why": "exit"}}')
_SILENT = PortFact(table=22, sshd="unknown", listening=[], why=None, drift=False)
_SILENT_WIRE = '{"change": null, "drift": false, "listening": [], "sshd": "unknown", "table": 22, "why": null}'


@pytest.mark.parametrize(("fact", "wire"), [(_REFUSED, _REFUSED_WIRE), (_SILENT, _SILENT_WIRE)],
                         ids=["why-refusal", "why-none"])
def test_port_fact_keeps_its_wire_bytes(fact, wire):
    codec = codec_of(PortFact)
    assert json.dumps(codec.enc(fact, ""), sort_keys=True) == wire
    assert codec.dec(json.loads(wire), "") == fact
