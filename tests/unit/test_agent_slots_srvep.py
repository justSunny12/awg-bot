"""Адрес сервера, по которому до него дошёл шлюз слота (`agent/slots/_srvep.py`): ключ
`gwlink_srv_ep_<слот>` по полю снимка `srv_ep`, адрес в документе этого слота (линк и зонд
кворума к серверу), снятие подстановок правкой собственного адреса сервера. Стенд модуля
канала слотов (tests/slotschanstand.py) с подставными соседями.

Цена ошибки: ключ по снимку без поля или при неизвестном своём адресе — качели документа
при откате шлюза и при сбое резолвера; подстановка в документ соседнего слота — ложный
адрес одного шлюза рвёт линки остальных; подстановка, пережившая правку собственного
адреса, — у адреса два источника, и администратор не может вернуть шлюзы на записанный;
снятие по слоту отдельными записями — документ части слотов уходит с прежним адресом.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.slots import _srvep
from awgbot.common import srvaddr, wgconf
from awgbot.common.gwchan import gwsnapshot
from awgbot.domain.services.gateway_link import slotkeys
from tests.slotschanstand import Stand
from tests.unit.test_wgconf_allowed import LINK

pytestmark = pytest.mark.unit

OLD, NEW, OTHER = "198.51.100.4", "203.0.113.7", "203.0.113.99"
PROBE_H = ("[Interface]\nAddress = 169.254.88.5/32\nPrivateKey = DUMMY\n\n[Peer]\nPublicKey = DUMMY\n"
           f"AllowedIPs = 169.254.88.1/32\nEndpoint = {OLD}:43125\n")
PROBE_R = PROBE_H.replace("169.254.88.1/32", "169.254.88.2/32").replace(OLD, "192.0.2.50")


@pytest.fixture()
def st(tmp_path):
    stand = Stand(tmp_path / "chan.db")
    stand.w.own_host = stand.w.own_ip = OLD
    stand.slot(1)
    stand.slot(2)
    yield stand
    stand.close()


def _snap(st, slot: int = 1, **fields) -> None:
    assert st.chan.snapshot_in(slot, {"agent_version": "4.9.0", "rev": 1, **fields}, 1, True)


def _key(st, slot: int = 1) -> dict:
    raw = st.raw(f"gwlink_srv_ep_{slot}")
    return json.loads(raw) if raw else {}


def _told(st) -> list[tuple]:
    out = [c for c in st.w.calls if c[0] == "address"]
    st.w.calls[:] = [c for c in st.w.calls if c[0] != "address"]
    return out


# ── ключ по снимку ───────────────────────────────────────────────────────────

def test_an_address_other_than_the_own_one_is_kept_for_the_slot(st):
    _snap(st, srv_ep=NEW)
    got = _key(st)
    assert (got["ip"], got["own"]) == (NEW, OLD) and got["at"], got
    assert _key(st, 2) == {}, "ключ соседнего слота тронут"
    assert _told(st) == [("address", {"id": 1, "name": "slot-1"}, NEW, OLD)], "расхождение не названо резерву"


def test_the_own_address_removes_the_key(st):
    _snap(st, srv_ep=NEW)
    _told(st)
    _snap(st, srv_ep=OLD)
    assert st.raw("gwlink_srv_ep_1") == "" and _told(st) == []


def test_a_snapshot_without_the_field_does_not_touch_the_key(st):
    _snap(st, srv_ep=NEW)
    _told(st)
    _snap(st)
    assert _key(st)["ip"] == NEW and _told(st) == []
    st.chan.snapshot_in(1, {"srv_ep": None}, 2, False)      # линк не свежий: шлюз снял поле дельтой
    assert "srv_ep" not in st.chan.snapshot(1) and _key(st)["ip"] == NEW


def test_an_unknown_own_address_decides_nothing(st):
    st.w.own_ip = ""
    _snap(st, srv_ep=NEW)
    assert st.raw("gwlink_srv_ep_1") is None and _told(st) == []
    st.w.own_ip = OLD
    _snap(st, srv_ep=NEW)
    st.w.own_ip = ""
    _snap(st, srv_ep=OLD)
    assert _key(st)["ip"] == NEW, "не узнав свой адрес, сервер снял подстановку"


@pytest.mark.parametrize("junk", ["vpn.example.org", "127.0.0.1", "0.0.0.0", "203.0.113.7:51820", 7, ["203.0.113.7"], ""])
def test_a_field_out_of_form_is_dropped_by_the_snapshot_cleaning(st, junk):
    assert "srv_ep" not in gwsnapshot.sanitize({"srv_ep": junk})
    _snap(st, srv_ep=junk)
    assert st.raw("gwlink_srv_ep_1") is None and _told(st) == []


def test_the_same_fact_is_written_once(st):
    _snap(st, srv_ep=NEW)
    at = _key(st)["at"]
    st.tick(300)
    _snap(st, srv_ep=NEW)
    assert _key(st)["at"] == at, "тот же адрес переписан с новым моментом"
    assert len(_told(st)) == 2, "о расхождении резерву говорится на каждый снимок: «сказано» ведёт он"


def test_the_key_goes_with_the_device_and_the_slot(st):
    assert "gwlink_srv_ep" in slotkeys.names(when=slotkeys.DEVICE, part="link"), "ключа нет в реестре слотовых ключей"
    _snap(st, srv_ep=NEW)
    st.chan.forget(1)
    assert st.raw("gwlink_srv_ep_1") == ""


def test_the_field_is_of_the_new_form_only():
    assert "srv_ep" in gwsnapshot.FIELDS_ID1 and "srv_ep" not in gwsnapshot.FIELDS
    assert gwsnapshot.sanitize({"srv_ep": NEW}) == {"srv_ep": NEW}
    assert gwsnapshot.sanitize({"srv_ep": None}) == {"srv_ep": None}, "снятие поля дельтой не доходит"


# ── документ слота ───────────────────────────────────────────────────────────

@pytest.fixture()
def doc(st):
    st.w.link_sources.update(awglink=LINK, awglink2=LINK)
    st.w.has.add("gwcfg_quorum")
    for slot in (1, 2):
        st.w.quorum[slot] = {"l": "a", "g": 1, "members": ["a", "b", "a1", "a2"], "t": 2, "port": 8789, "e": 3,
                             "probes": {"h": PROBE_H, "r": PROBE_R}, "point": {}, "timing": {}}
    return st


def _endpoint(st, slot: int) -> str:
    gw = st.w.gws[slot]
    text = st.chan.cfg.link_conf(gw, st.chan.cfg.env(gw))
    assert text, st.chan.cfg.link_error(slot)
    return wgconf.parse(text).get("Peer", "Endpoint")


def test_the_link_and_the_probe_of_that_slot_carry_the_proven_address(doc):
    assert _endpoint(doc, 1) == f"{OLD}:443"
    _snap(doc, srv_ep=NEW)
    assert _endpoint(doc, 1) == f"{NEW}:443", "порт линка — прежний"
    assert _endpoint(doc, 2) == f"{OLD}:443", "адрес одного шлюза попал в документ другого слота"
    probes = doc.chan.cfg.desired(doc.w.gws[1])["quorum"]["probes"]
    assert probes == {"h": srvaddr.with_host(PROBE_H, NEW), "r": PROBE_R}, "зонд к клону тронут или зонд к серверу — нет"
    assert doc.chan.cfg.desired(doc.w.gws[2])["quorum"]["probes"]["h"] == PROBE_H
    assert doc.w.quorum[1]["probes"]["h"] == PROBE_H, "раздел резерва переписан на месте"


def test_a_proof_made_under_another_own_address_no_longer_counts(doc):
    """Собственный адрес правили, пока процесс стоял (реакции не было): ключ перестаёт действовать сам."""
    _snap(doc, srv_ep=NEW)
    doc.w.own_host = doc.w.own_ip = OTHER
    assert _srvep.host(doc.chan, 1) == "" and _endpoint(doc, 1) == f"{OTHER}:443"


# ── правка собственного адреса ───────────────────────────────────────────────

def _changed(st) -> None:
    (react,) = st.w.host_changed
    react()


def test_the_module_listens_to_the_host_setting_once(st):
    assert len(st.w.host_changed) == 1, "реакция на правку адреса сервера не поставлена (или поставлена не раз)"


def test_the_fix_of_the_own_address_drops_every_substitution_in_one_write(st):
    _snap(st, 1, srv_ep=NEW)
    _snap(st, 2, srv_ep=OTHER)
    st.w.own_host = st.w.own_ip = NEW
    st.w.calls.clear()
    before = st.kernel.commits
    _changed(st)
    assert st.raw("gwlink_srv_ep_1") == "" and st.raw("gwlink_srv_ep_2") == ""
    assert st.kernel.commits == before + 1, "подстановки сняты не одной записью"
    assert ("touch",) in st.w.calls, "документы не ушли сразу"


def test_a_change_that_left_the_own_address_as_it_was_keeps_them(st):
    """Правили адрес для пользователей при заданном собственном: собственный адрес тот же."""
    _snap(st, srv_ep=NEW)
    st.w.calls.clear()
    before = st.kernel.commits
    _changed(st)
    assert _key(st)["ip"] == NEW and st.kernel.commits == before
    assert ("touch",) in st.w.calls


def test_a_gateway_that_did_not_follow_proves_its_address_again(doc):
    """Администратор вписал не тот адрес: шлюз откатил линк и снова назвал свой — ключ возвращается."""
    _snap(doc, srv_ep=NEW)
    doc.w.own_host = doc.w.own_ip = OTHER
    _changed(doc)
    assert _endpoint(doc, 1) == f"{OTHER}:443", "после правки документ не на записанном адресе"
    _snap(doc, srv_ep=NEW)
    assert _key(doc) and _key(doc)["own"] == OTHER and _endpoint(doc, 1) == f"{NEW}:443"
