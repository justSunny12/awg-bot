"""Факты такта шлюза из `st_gw_host` (`Store.seen`): запись, в которой поле записал код другого выпуска,
читается — лишнее поле пропускается; запись без обязательного поля — по-прежнему «такта не было».

Цена ошибки: после отката между 5.x панель шлюза и живость линка пусты до следующего такта, а `peers.alive` до
него отвечает «не узнать».
"""
from __future__ import annotations

import json

from awgbot.agent.gw.host.store import MODULE, OWNER, SEEN, Seen, Store
from awgbot.agent.kernel.state import State, table_of
from tests5.kit import FakeClock
from tests5.kit.db import kernel_db, module_def

from ._make import make_probe


def _stored(tmp_path):
    kernel = kernel_db(tmp_path / "db.sqlite", [module_def(MODULE)])
    store = Store(kernel)
    probe = make_probe(FakeClock())
    seen = Seen(link=probe.link, uplink=probe.uplink, plumbing=probe.plumbing)
    with store.tx():
        store.seen_put(seen)
    return kernel, store, seen


def _rewrite(kernel, change) -> None:
    state = State(kernel, table_of(OWNER), owner=MODULE)
    doc = json.loads(state.get(SEEN))
    change(doc)
    with kernel.tx(owner=MODULE):
        state.put(SEEN, json.dumps(doc))


def test_a_record_with_fields_this_code_does_not_know_is_read(tmp_path):
    kernel, store, seen = _stored(tmp_path)

    def more(doc):
        doc["later"] = 1
        doc["link"]["later"] = 2
    _rewrite(kernel, more)
    assert store.seen() == seen


def test_a_record_without_a_required_field_is_no_tick(tmp_path):
    kernel, store, _ = _stored(tmp_path)
    _rewrite(kernel, lambda doc: doc.pop("uplink"))
    assert store.seen() is None


def test_a_record_with_the_old_liveness_fields_is_read(tmp_path):
    """Запись прежнего вида — с живостью внутри фактов такта — читается: живость с этих пор — свой ключ."""
    kernel, store, seen = _stored(tmp_path)

    def old(doc):
        doc.update({"alive_ok": True, "alive_at": "2026-01-15T12:00:00+03:00", "down_since": None})
    _rewrite(kernel, old)
    assert store.seen() == seen
