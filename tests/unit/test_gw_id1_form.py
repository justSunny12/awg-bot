"""
Форма канала со стороны шлюза: новая (сервер назвал возможность `id1` в
первом сообщении) — раздел бота вместо токена, адаптеры в снимке и в первом
сообщении сервера; прежняя (сервер без неё) — во всём как прежде; выход в
Telegram через резерв — только у шлюза со своим ботом.

Цена ошибки: раздел бота «без бота», принятый как пустой токен, — бот шлюза
остаётся на прежнем токене, а сервер считает его выключенным; раздел токена
от сервера прежнего выпуска, не принятый шлюзом новой версии, — аварийная смена
токена не доходит; ответ и отпечатки новой формы серверу прежнего выпуска —
он не узнает, что раздел применён, и везёт его снова; `rsvtg1` у шлюза без бота
— основа ставит разделу резерва флаг выхода в Telegram, которым некому
пользоваться; снимок новой формы с полем прежней — у слота пропадает ссылка на
бота шлюза.

Хост шлюза — `_Host` теста документа конфигурации, env агента — файл во
временном каталоге, Telegram — подмена getMe; клиент канала — со сценарием
сервера из тестов сессии.
"""
from __future__ import annotations

import os

import pytest

from awgbot.common import config, idwire
from awgbot.common.gwchan import gwcfg, gwsnapshot, id1
from awgbot.runtime import linkclient
from tests.unit import _linkclient_session_common as _ls
from tests.unit import test_gw_cfg_apply as _apply
from tests.unit import test_gwsnapshot as _snap

pytestmark = pytest.mark.unit

conf_dir, svc, host = _apply.conf_dir, _apply.svc, _apply.host
conf, vps, gateway_role = _ls.conf, _ls.vps, _ls.gateway_role
pi = _snap.pi

CUR = "123456789:AA-dummy-token-for-tests"
NEW = "123456789:AA-new-dummy-token-tests"
SERVER_CAPS = list(id1.server_caps(id1.gateway_caps()))


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """env агента: токен бота и соседние строки; агент работает на CUR."""
    path = tmp_path / "etc-env"
    path.write_text(f"BOT_TOKEN={CUR}\nADMIN_ID=42\n", encoding="utf-8")
    os.chmod(path, 0o600)
    monkeypatch.setenv("AWG_BOT_ENV", str(path))
    monkeypatch.setattr(config, "BOT_TOKEN", CUR)
    return path


@pytest.fixture()
def getme(svc, monkeypatch):
    """getMe новым токеном — тот же бот, что в токене; вызовы — по списку."""
    calls: list[str] = []

    def _getme(token):
        calls.append(token)
        return "ok", int(token.split(":", 1)[0])
    monkeypatch.setattr(svc, "_cfg_token_getme", _getme)
    return calls


def _doc(names: tuple[str, ...], gen: int = 7, **sections) -> dict:
    return gwcfg.build(gen, _apply.DIGEST, {"env": dict(_apply.SAME_ENV), **sections}, names)


def _env_lines(path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


# ── раздел bot ───────────────────────────────────────────────────────────────

def test_the_bot_section_turns_the_bot_on(svc, host, env, getme, monkeypatch):
    monkeypatch.setattr(config, "BOT_TOKEN", "")
    env.write_text("ADMIN_ID=42\n", encoding="utf-8")
    svc.set_link_role(True, caps=SERVER_CAPS)
    res = svc.apply_cfg(_doc(id1.SECTIONS, bot={"p": idwire.PROVIDER, "token": NEW}))
    assert "bot" in res["ack"]["applied"] and res["restart"] and "bot" in res["changed"]
    assert f"BOT_TOKEN={NEW}" in _env_lines(env) and "ADMIN_ID=42" in _env_lines(env) and getme == [NEW]


def test_the_bot_section_changes_the_token_of_the_same_bot(svc, host, env, getme):
    svc.set_link_role(True, caps=SERVER_CAPS)
    res = svc.apply_cfg(_doc(id1.SECTIONS, bot={"p": idwire.PROVIDER, "token": NEW}))
    assert "bot" in res["ack"]["applied"] and res["restart"]
    assert f"BOT_TOKEN={NEW}" in _env_lines(env) and f"BOT_TOKEN={CUR}" not in _env_lines(env)
    assert svc.cfg_token_note_pending(), "человеку не скажут, что бот на новом токене"


def test_no_bot_takes_the_token_line_away_and_restarts(svc, host, env, getme):
    svc.set_link_role(True, caps=SERVER_CAPS)
    res = svc.apply_cfg(_doc(id1.SECTIONS, bot={"p": ""}))
    assert "bot" in res["ack"]["applied"] and res["restart"] and getme == []
    assert _env_lines(env) == ["ADMIN_ID=42"], "строка BOT_TOKEN не убрана или задеты соседние"
    assert not svc.cfg_token_note_pending(), "«бот на новом токене» после выключения бота"
    assert os.stat(env).st_mode & 0o777 == 0o600


@pytest.mark.parametrize("token, section", [(CUR, {"p": idwire.PROVIDER, "token": CUR}), ("", {"p": ""})],
                         ids=["same-token", "already-no-bot"])
def test_the_same_bot_section_changes_nothing(svc, host, env, getme, monkeypatch, token, section):
    monkeypatch.setattr(config, "BOT_TOKEN", token)
    before = env.read_text(encoding="utf-8")
    svc.set_link_role(True, caps=SERVER_CAPS)
    res = svc.apply_cfg(_doc(id1.SECTIONS, bot=section))
    assert "bot" in res["ack"]["applied"] and not res["restart"] and "bot" not in res["changed"]
    assert env.read_text(encoding="utf-8") == before and getme == []


def test_a_bot_section_out_of_form_refuses_the_document(svc, host, env, getme):
    svc.set_link_role(True, caps=SERVER_CAPS)
    res = svc.apply_cfg(_doc(id1.SECTIONS, bot={"p": "telegram", "token": NEW, "extra": 1}))
    assert set(res["ack"]["failed"]) == {"*"} and res["ack"]["applied"] == [] and getme == []


@pytest.mark.parametrize("token", [CUR, ""], ids=["bot", "no-bot"])
def test_the_bot_print_is_over_the_standing_token(svc, host, monkeypatch, token):
    monkeypatch.setattr(config, "BOT_TOKEN", token)
    svc.set_link_role(True, caps=SERVER_CAPS)
    fp = svc.cfg_fingerprints()
    want = id1.bot_print({"p": idwire.PROVIDER, "token": token} if token else {"p": ""})
    assert fp["bot"] == want and "token" not in fp and fp["admin"] == id1.admin_print([])
    assert token not in str(fp) or not token, "в снимок ушёл сам токен"


# ── сервер без новой формы ───────────────────────────────────────────────────

@pytest.mark.parametrize("caps", [None, list(id1.SERVER_CAPS_PRIOR)], ids=["before-role", "prior-server"])
def test_a_server_without_the_capability_gets_the_prior_form(svc, host, env, getme, caps):
    if caps is not None:
        svc.set_link_role(True, caps=caps)
    res = svc.apply_cfg(_doc(gwcfg.SECTIONS, token={"value": NEW}))
    assert "token" in res["ack"]["applied"] and res["restart"] and f"BOT_TOKEN={NEW}" in _env_lines(env)
    named = {*res["ack"]["applied"], *res["ack"]["wait"], *res["ack"]["declined"], *res["ack"]["failed"]}
    assert named <= set(gwcfg.SECTIONS), "ответ назвал раздел новой формы"
    fp = svc.cfg_fingerprints()
    assert "token" in fp and not {"bot", "admin"} & set(fp)


def test_a_server_without_the_capability_never_changes_the_admin(svc, host):
    svc.set_link_role(True, caps=list(id1.SERVER_CAPS_PRIOR))
    body = {**_doc(gwcfg.SECTIONS), "admin": [{"p": "telegram", "s": "222"}], "bot": {"p": ""}}
    res = svc.apply_cfg(body)
    assert res["ack"]["failed"] == {} and res["ask"] == [] and res["ack"]["wait"] == {}
    assert svc.cfg_questions() == [] and svc.agent.identity.admin() is None


def test_a_new_form_document_does_not_take_the_token_section(svc, host, env, getme):
    svc.set_link_role(True, caps=SERVER_CAPS)
    res = svc.apply_cfg({**_doc(id1.SECTIONS), "token": {"value": NEW}})
    assert not {"token", "bot"} & set(res["ack"]["applied"]) and getme == [] and f"BOT_TOKEN={CUR}" in _env_lines(env)


# ── снимок обеих форм ────────────────────────────────────────────────────────

def test_the_snapshot_of_the_prior_form_names_one_bot(svc, pi, monkeypatch):
    _snap._no_network(monkeypatch)
    svc._guard_info = pi.info()
    svc.bot_username, svc.bot_name = "DUMMY_gw_bot", "DUMMY"
    snap = svc.gw_snapshot()
    assert snap["agent_bot"] == {"username": "DUMMY_gw_bot", "name": "DUMMY"} and "adapters" not in snap
    assert set(snap["cfg"]) == {"gen", *gwsnapshot._CFG_SECTIONS}


@pytest.mark.parametrize("token, want", [(CUR, [{"p": "telegram", "handle": "DUMMY_gw_bot", "name": "DUMMY"}]),
                                         ("", [])], ids=["bot", "no-bot"])
def test_the_snapshot_of_the_new_form_names_the_adapters(svc, pi, monkeypatch, token, want):
    _snap._no_network(monkeypatch)
    monkeypatch.setattr(config, "BOT_TOKEN", token)
    svc._guard_info = pi.info()
    svc.bot_username, svc.bot_name = "DUMMY_gw_bot", "DUMMY"
    svc.set_link_role(True, caps=SERVER_CAPS)
    snap = svc.gw_snapshot()
    assert snap["adapters"] == want and "agent_bot" not in snap
    assert set(snap["cfg"]) == {"gen", *(set(gwsnapshot._CFG_SECTIONS) - {"token"}), *gwsnapshot._CFG_SECTIONS_ID1}
    assert snap["cfg"]["bot"] == svc.cfg_fingerprints()["bot"] and snap["cfg"]["admin"]
    seen = gwsnapshot.sanitize(snap)
    assert seen["adapters"] == want and seen["cfg"]["bot"] == snap["cfg"]["bot"]
    assert gwsnapshot.bot_of(seen) == ({"username": "DUMMY_gw_bot", "name": "DUMMY"} if want else None)
    assert set(snap) <= set(gwsnapshot.FIELDS_ID1), "поле сверх закрытого списка новой формы"


# ── первое сообщение сервера: адаптеры ───────────────────────────────────────

class _Roles(_ls._Agent):
    def __init__(self):
        super().__init__()
        self.bots: list = []

    def set_link_role(self, active, standby=None, name=None, caps=None, server=..., lan_virtual=..., bot=...):
        super().set_link_role(active, standby, name, caps, server, lan_virtual, bot)
        self.bots.append(bot)


@pytest.mark.parametrize("role, want", [
    ({"caps": SERVER_CAPS, "adapters": [{"p": "telegram", "handle": "DUMMY_srv_bot", "name": "DUMMY"}]},
     "DUMMY_srv_bot"),
    ({"caps": SERVER_CAPS, "adapters": []}, ""),
    ({"caps": SERVER_CAPS, "adapters": [{"p": "telegram", "handle": "не имя", "name": "x"}]}, ""),
    ({"caps": list(id1.SERVER_CAPS_PRIOR), "bot": "DUMMY_old_bot", "adapters": []}, "DUMMY_old_bot"),
    ({"caps": SERVER_CAPS, "bot": "DUMMY_old_bot"}, ""),
], ids=["new", "new-no-bot", "new-out-of-form", "prior", "new-without-adapters"])
async def test_the_server_bot_comes_from_the_adapters_of_a_new_form_role(gateway_role, conf, role, want):
    agent = _Roles()
    await linkclient.LinkClient(agent)._dispatch({"t": "role", "active": True, **role})
    assert agent.bots == [want]


def test_the_server_bot_of_the_role_is_the_link_to_its_chat(svc, host):
    svc.set_link_role(True, caps=SERVER_CAPS, bot="DUMMY_srv_bot")
    assert svc.link_server_bot() == {"username": "DUMMY_srv_bot"} and svc.cfg_spoken()
    svc.set_link_role(True, caps=list(id1.SERVER_CAPS_PRIOR))
    assert not svc.cfg_spoken(), "сервер вернулся на прежний выпуск — форма осталась новой"


# ── возможности в hello ──────────────────────────────────────────────────────

@pytest.mark.parametrize("token", [CUR, ""], ids=["bot", "no-bot"])
async def test_the_hello_names_the_new_form_always_and_the_telegram_path_only_with_a_bot(vps, monkeypatch, token):
    monkeypatch.setattr(config, "BOT_TOKEN", token)
    conn = vps.answers()
    await linkclient.LinkClient(_ls._Agent())._connect_once()
    caps = conn.hello()["caps"]
    assert id1.CAP in caps and ("rsvtg1" in caps) == bool(token)
    assert [c for c in caps if c != "rsvtg1"] == [c for c in id1.gateway_caps() if c != "rsvtg1"]


@pytest.mark.parametrize("token", [CUR, ""], ids=["bot", "no-bot"])
async def test_the_pairing_hello_names_the_new_form_without_the_settings_copy(vps, monkeypatch, token):
    monkeypatch.setattr(config, "BOT_TOKEN", token)

    class _Pairing(_ls._Agent):
        def join_hello(self):
            return {"join": "0123456789abcdef", "eph": "DUMMY"}

        def join_active(self):
            return True

    conn = vps.answers()
    await linkclient.LinkClient(_Pairing())._connect_once()
    caps = conn.hello()["caps"]
    assert id1.CAP in caps and "keep1" not in caps and ("rsvtg1" in caps) == bool(token)
