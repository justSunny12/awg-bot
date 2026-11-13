"""
Раздел uplink документа конфигурации: на агенте (domain/gateway/cfg/uplink.py
— решение и наблюдение «аплинк мёртв», uplinktxn.py — транзакция под замком
обвязки, восстановление и тик; порядок в apply.py; ответ человека в
decide.cfg_answer) и на ВПС (domain/services/gwchannel/cfg.py:
gwcfg_uplink, gwcfg_old_uplink, gwcfg_ack_take, отпечаток в карточке слота).

Аплинк — единственная дорога агента в Telegram. Цена ошибки: новый конфиг,
поставленный молча, может отрезать агента от чата; не поднявшийся и не
откатившийся — тоже, и шлюз чинят руками; ключи признания, опередившие или
отставшие от конфига, — обвязка опускает линк как у чужого устройства;
прогон юнита на загрузке, вклинившийся в транзакцию, — юнит со старыми
ключами; отпечаток, посчитанный со строками политики, — вечная доставка;
вопрос второй раз на то же значение — спам в чате агента; аварийное правило,
сработавшее на первом же замере, — аплинк меняется без человека из-за
разового сбоя; переезд профилей без аплинка двойника — агент немеет в финале.

Хост — `_Host` из теста документа (юнит, конфиг линка, /etc/awg-gw) плюс
аплинк: конфиг awg0 во временном каталоге и скрипт обвязки в режимах
--uplink / --uplink-commit / --uplink-revert — ответ подставного хоста core
(скрипт запускает core), который ведёт себя как настоящий (копия прежнего —
`awg0.conf.before`, ставит файл со строками политики, возвращает прежний байт
в байт). Хендшейк аплинка — по `uplink_age` (секунды; None — пир не отвечал
ни разу; "absent" — интерфейса нет; "unknown" — `awg show` не ответил). Замок
обвязки — настоящий flock core (`ApplyLock`) на файле в каталоге core теста;
его часы — подставные часы теста. Ключи — настоящие X25519 на лету.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import time
from pathlib import Path

import pytest

from awgbot.agent.gw.cfg.uplink import Uplink
from awgbot.common import config
from awgbot.core.os.host import Done
from awgbot.domain import gwcfg
from awgbot.domain.gateway import GatewayServices
from awgbot.domain.gateway import base as gwbase
from awgbot.domain.gateway.cfg import uplink as upmod
from awgbot.domain.gateway.cfg import uplinktxn as txnmod
from awgbot.infra import gwguard
from awgbot.util import wgconf
from tests.unit import test_gw_cfg_apply as _apply
from tests.unit._gw_unit_common import gw_lock
from tests.unit.test_gw_cfg_apply import _Clock, _doc
from tests.unit.test_gwlink_rekey import keypair
from awgbot.proto import events as ev
from tests import eventkit
from awgbot.domain.services.gwchannel.common import chan
from awgbot.domain.gateway.agentmods import gw

pytestmark = pytest.mark.unit

conf_dir = _apply.conf_dir
svc = _apply.svc

POLICY = ('PostUp = ip rule list | grep -q "fwmark 0x1 lookup 100" || ip rule add fwmark 0x1 lookup 100\n'
          "PostUp = ip route replace default dev %i table 100\n"
          "PostUp = sysctl -qw net.ipv4.conf.%i.rp_filter=2\n"
          "PostDown = ip route del default dev %i table 100 2>/dev/null || true\n")

EMERGENCY_SAME = ("⚠️ Аплинк молчал 10 мин — применил новый конфиг с сервера AWG без подтверждения: "
                  "ключ устройства тот же")
EMERGENCY_TWIN = ("⚠️ Аплинк молчал 10 мин — применил новый конфиг с сервера AWG без подтверждения: "
                  "сервер AWG выдал его этому шлюзу")
REVERTED = "⚠️ Новый конфиг аплинка не поднялся — вернул прежний"
RECOVERED = "⚠️ Применение конфига аплинка прервал перезапуск агента — вернул прежний"

# итоги такта аплинка — события очереди (запись `kind.variant`, поля)
TICK_RECOVERED = (ev.name(ev.evt_gateway_uplink_rolled_back, "interrupted"), {})
TICK_NOT_RECOVERED = (ev.name(ev.evt_gateway_uplink_rollback_failed, "interrupted"), {})
TICK_DEFERRED_OK = (ev.name(ev.evt_gateway_uplink_rolled_back, "deferred"), {})
TICK_DEFERRED_FAIL = (ev.name(ev.evt_gateway_uplink_rollback_failed, "deferred"), {})
TICK_EMERGENCY_SAME = (ev.evt_gateway_uplink_emergency_applied, {"same_device": True})
TICK_EMERGENCY_TWIN = (ev.evt_gateway_uplink_emergency_applied, {"same_device": False})
TICK_REVERTED = (ev.name(ev.evt_gateway_uplink_apply_failed, "reverted"), {})


def _told(s) -> list[tuple[str, dict]]:
    """События человеку (запись, поля) — забранные из очереди."""
    return [(e.name, dict(e.fields)) for e in eventkit.take(s)]


def _notes(s) -> list[str]:
    """Строки итога документа после заголовка — забранные из очереди; итога нет — пусто."""
    return [str(n) for e in eventkit.take(s) if e.kind == ev.evt_gateway_cfg_applied for n in e.fields["notes"]]


def _ticked(s) -> tuple[object, list[tuple[str, dict]]]:
    """Такт аплинка: (ответ серверу, события, которые выпустил именно этот такт)."""
    eventkit.take(s)
    res = s.cfg_uplink_tick()
    assert set(res) == {"answer"}, res
    return res["answer"], _told(s)


def uplink_conf(priv: str, srv_pub: str, endpoint: str = "vps.example.org:43125") -> str:
    """Конфиг аплинка так, как его шлёт сервер: как у устройства, без DNS, Table = off."""
    return (f"[Interface]\nPrivateKey = {priv}\nAddress = 10.8.1.5/32\nTable = off\nJc = 4\nJmin = 40\nJmax = 70\n\n"
            f"[Peer]\nPublicKey = {srv_pub}\nPresharedKey = DUMMY-UPLINK-PSK=\nEndpoint = {endpoint}\n"
            "AllowedIPs = 0.0.0.0/0\nPersistentKeepalive = 25\n")


def rendered(text: str) -> str:
    """Как ставит скрипт обвязки: строки политики сразу за Table = off."""
    return text.replace("Table = off\n", "Table = off\n" + POLICY)


def _plain(text: str) -> str:
    """`Environment="K=V"` → `Environment=K=V`: вид строки, а не её смысл."""
    return re.sub(r'^Environment="([^"\n]*)"$', r"Environment=\1", text, flags=re.M)


class _Host(_apply._Host):
    """Шлюз с аплинком awg0.

    `uplink_age` — секунд с хендшейка аплинка (None — не было; "absent",
    "unknown" — см. шапку); `comes_up` — даст ли аплинк хендшейк после нового
    конфига; `refuse` — скрипт отвергнет конфиг проверкой (ничего не тронув);
    `uplink_rc` — юнит аплинка с новым конфигом не стартует (скрипт сам
    возвращает прежний и убирает копию); `revert_rc` — прежний не поднимется
    при --uplink-revert. `uplink_runs` — что подали в --uplink, `finishes` —
    commit/revert по порядку, `held` — держал ли кто-то замок обвязки в
    момент каждого вызова скрипта, `lock_env` — AWG_GW_LOCK_HELD каждого вызова."""

    def __init__(self, tmp_path, monkeypatch):
        super().__init__(tmp_path, monkeypatch)
        self.conf_dir = tmp_path / "amneziawg"; self.conf_dir.mkdir()
        # замок обвязки держит core: тот же файл, что берёт его ApplyLock
        self.lock = Path(gw_lock(self.core)._path)
        monkeypatch.setattr(config, "GW_CONF_DIR", str(self.conf_dir))
        monkeypatch.setattr(config, "GW_UPLINK_IF", "awg0")
        monkeypatch.setattr(gwguard, "STATUS_FILE", str(tmp_path / "gateway.status"))
        self.dev_priv, self.dev_pub = keypair()
        _, self.srv_pub = keypair()
        self.server_text = uplink_conf(self.dev_priv, self.srv_pub)
        self.uplink = self.conf_dir / "awg0.conf"
        self.before = self.conf_dir / "awg0.conf.before"
        self.uplink.write_text(rendered(self.server_text), encoding="utf-8")
        self.uplink_bytes = self.uplink.read_bytes()
        # юнит нового образца: со строкой прогона юнита (её ставит скрипт и агент)
        self.put(self.text().replace(
            "GATEWAY_PUBKEY=AAAAPUBKEY=", f"GATEWAY_PUBKEY={self.dev_pub}").replace(
            "EnvironmentFile=", "Environment=AWG_GW_UNIT_RUN=1\nEnvironmentFile=", 1))
        self.unit_before = self.text()
        self.uplink_age: int | str | None = 5
        self.comes_up = True
        self.refuse = False
        self.uplink_rc = 0
        self.revert_rc = 0
        self.uplink_runs: list[tuple[str, str, str]] = []    # (файл агента, текст, UPLINK_IF)
        self.finishes: list[str] = []
        self.held: list[bool] = []
        self.lock_env: list[str] = []
        self.keys_at_uplink: list[tuple[str, str]] = []      # ключи признания в юните в момент --uplink
        self.host.on(("awg", "show", "awg0", "latest-handshakes"), self._uplink_handshakes)
        self.host.on(("ip", "link", "show", "dev", "awg0"), self._uplink_link)

    def _lock_is_held(self) -> bool:
        fd = os.open(str(self.lock), os.O_WRONLY | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        finally:
            os.close(fd)
        return False

    def _script(self, run):
        self.calls.append(run.argv)
        self.held.append(self._lock_is_held())
        self.lock_env.append(run.env.get("AWG_GW_LOCK_HELD", ""))

    def agent_name(self, text: str) -> str:
        """Какой файл агента подан скрипту: core получает конфиг строками и
        кладёт свой временный файл — имя файла агента узнаётся по содержимому."""
        def canon(t):
            try:
                return wgconf.canonical(wgconf.parse(t), "uplink")
            except wgconf.WgConfError:
                return None
        files = sorted(f for f in self.etc.iterdir() if f.is_file()) if self.etc.is_dir() else []
        for f in files:                                   # сначала байт в байт (uplink.next), потом по смыслу
            if f.read_text(encoding="utf-8") == text:
                return f.name
        want = canon(text)
        for f in files:
            if canon(f.read_text(encoding="utf-8")) == want:
                return f.name
        return "?"

    def _setup(self, run):
        if run.mode == "--uplink":
            self._script(run)
            assert run.text is not None, f"core позвал --uplink без файла конфига: {run.argv}"
            self.uplink_runs.append((self.agent_name(run.text), run.text, run.env.get("UPLINK_IF", "")))
            self.keys_at_uplink.append(self.unit_keys())
            if self.refuse:
                # как настоящий: причина строкой ОШИБКА, итог — «uplink: refused» последней строкой
                return 1, "  ОШИБКА: в конфиге аплинка нет Table = off — не установлен\nuplink: refused\n"
            if self.uplink_rc:
                return 1, "  ОШИБКА: аплинк с новым конфигом не поднялся — откатываю на прежний\n"
            new = rendered(run.text)
            if self.uplink.read_text(encoding="utf-8") == new:
                return 0, "uplink: unchanged\n"
            self.before.write_bytes(self.uplink.read_bytes())
            self.uplink.write_text(new, encoding="utf-8")
            self.uplink_age = 1 if self.comes_up else None
            return 0, "uplink: installed\n"
        if run.mode in ("--uplink-commit", "--uplink-revert"):
            self._script(run)
            if run.mode == "--uplink-commit":
                self.finishes.append("commit")
                self.before.unlink(missing_ok=True)
                return 0, "uplink: committed\n"
            self.finishes.append("revert")
            if not self.before.exists():
                return 0, "uplink: unchanged\n"
            self.uplink.write_bytes(self.before.read_bytes())
            self.before.unlink()
            if self.revert_rc:
                return 1, "ОШИБКА: аплинк на прежнем конфиге не поднялся\n"
            self.uplink_age = 5
            return 0, "uplink: reverted\n"
        return super()._setup(run)

    def _uplink_handshakes(self, argv, stdin):
        """Ядро у core: `awg show awg0 latest-handshakes` — хендшейк аплинка;
        "absent"/"unknown" — команда не ответила."""
        self.calls.append(list(argv))
        if self.uplink_age in ("absent", "unknown"):
            return Done(1, "", "Unable to access interface\n")
        stamp = 0 if self.uplink_age is None else int(time.time()) - self.uplink_age
        return Done(0, f"DUMMYPUB=\t{stamp}\n", "")

    def _uplink_link(self, argv, stdin):
        """`ip link show dev awg0` — есть ли интерфейс (спрашивает core, когда
        `awg show` не ответил): «unknown» — есть, «absent» — нет."""
        self.calls.append(list(argv))
        if self.uplink_age == "unknown":
            return Done(0, "7: awg0: <POINTOPOINT,UP>\n", "")
        return Done(1, "", 'Device "awg0" does not exist.')

    def unit_as_before(self) -> bool:
        """Юнит тот же, что до транзакции, строка в строку; строку окружения
        в кавычках и без systemd читает одинаково, а откат core пишет её в
        кавычках (байт в байт с генератором — отдельный случай в
        test_core_unit.py)."""
        return _plain(self.text()) == _plain(self.unit_before)

    def unit_keys(self) -> tuple[str, str]:
        return gwguard.unit_env("GATEWAY_PUBKEY"), gwguard.unit_env("GATEWAY_PREV_PUBKEY")

    def txn_files(self) -> list[str]:
        """Файлы транзакции и ожидания с ключом устройства, что остались в /etc/awg-gw."""
        return sorted(n for n in ("uplink.next", "uplink.txn", "uplink.pending") if (self.etc / n).exists())

    def hold_lock(self) -> int:
        """Чужой прогон обвязки держит замок (вернуть — os.close)."""
        fd = os.open(str(self.lock), os.O_WRONLY | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd


@pytest.fixture()
def host(tmp_path, monkeypatch):
    h = _Host(tmp_path, monkeypatch)
    yield h
    assert h.stray == [], f"агент звал systemctl юнита обвязки сам, мимо core: {h.stray}"


def _value(host, *, text: str | None = None, pubkey: str | None = None, prev: str = "") -> dict:
    return {"conf": host.server_text if text is None else text,
            "pubkey": host.dev_pub if pubkey is None else pubkey, "prev_pubkey": prev}


def _moved(host, endpoint: str = "vps2.example.org:43125") -> str:
    """Тот же ключ устройства, другой Endpoint (правка обфускации, адреса ВПС)."""
    return uplink_conf(host.dev_priv, host.srv_pub, endpoint=endpoint)


def _installed_as(host, text: str) -> str:
    return rendered(wgconf.render(wgconf.parse(text), "uplink"))


def _dead_for(svc, clock, seconds: float) -> None:
    """Агент наблюдает мёртвый аплинк `seconds` секунд монотонного времени:
    первый замер начинает окно, второй — через `seconds`."""
    gw(svc).cfg.uplink.observe()
    clock.t += seconds


# ── то же и ключи признания ──────────────────────────────────────────────────

def test_the_standing_uplink_counts_as_the_same_despite_the_policy_lines(svc, host):
    """Стоящий конфиг несёт PostUp политики, которые дописал скрипт; сервер
    шлёт без них. Отпечаток обязан совпасть — иначе документ ехал бы на
    каждом снимке, а агент спрашивал бы о нём без конца."""
    assert svc.cfg_fingerprints()["uplink"] == gwcfg.uplink_print(host.server_text, host.dev_pub, ""), (
        "отпечаток снимка не совпал с серверным для того же аплинка")
    res = svc.apply_cfg(_doc(uplink=_value(host)))
    assert "uplink" in res["ack"]["applied"] and res["ask"] == [] and _told(svc) == [], res
    assert host.uplink_runs == [] and host.text() == host.unit_before


def test_only_new_recognition_keys_are_written_to_the_unit_silently(svc, host):
    """Конфиг тот же, сменился прежний ключ признания (окно переезда): стоящий
    аплинк ими признаётся — строки юнита переписываются молча, аплинк не
    трогается; повтор того же документа — ничего."""
    _, other = keypair()
    res = svc.apply_cfg(_doc(uplink=_value(host, prev=other)))
    assert host.unit_keys() == (host.dev_pub, other), host.text()
    assert host.uplink_runs == [] and host.finishes == [], "аплинк переподнят ради ключей признания"
    assert "uplink" in res["ack"]["applied"] and "uplink" in res["changed"] and res["ask"] == []
    [(kind, fields)] = _told(svc)
    assert kind == ev.evt_gateway_cfg_applied and "uplink" in fields["sections"], fields
    again = svc.apply_cfg(_doc(uplink=_value(host, prev=other)))
    assert _told(svc) == [] and again["changed"] == [], again


def test_recognition_keys_wait_for_a_running_unit_pass_and_do_not_overtake_it(svc, host, monkeypatch):
    """Ключи признания пишутся под замком обвязки: прогон юнита, держащий
    замок дольше 5 минут, — отказ с причиной, юнит не тронут (иначе прогон
    записал бы юнит поверх со старыми ключами)."""
    _Clock(monkeypatch)
    _, other = keypair()
    fd = host.hold_lock()
    try:
        res = gw(svc).cfg.uplink.keys_only(_value(host, prev=other))
    finally:
        os.close(fd)
    assert res["ok"] is False and res["busy"] is True and res["error"].startswith("юнит не переписан"), res
    assert host.text() == host.unit_before, "ключи признания записаны в обход замка обвязки"


def test_busy_recognition_keys_ask_the_server_to_repeat(svc, host, monkeypatch):
    """Документ с новыми ключами признания пришёл, пока обвязку держит
    прогон юнита: раздел не «отвергнут», а ответ с retry — сервер повторит
    тот же документ, а не будет ждать нового расхождения снимка."""
    _Clock(monkeypatch)
    _, other = keypair()
    fd = host.hold_lock()
    try:
        res = svc.apply_cfg(_doc(uplink=_value(host, prev=other)))
    finally:
        os.close(fd)
    assert res["ack"].get("retry") is True and "uplink" in res["ack"]["failed"], res["ack"]
    assert host.text() == host.unit_before


# ── вопрос человеку и ожидающий конфиг ───────────────────────────────────────

def test_a_new_uplink_waits_for_the_human_and_touches_nothing(svc, host):
    """Новый конфиг при живом аплинке — приглашение: серверу wait с
    отпечатком, человеку — вопрос первым в очереди, ни юнит, ни аплинк не
    тронуты; тот же документ снова — второго вопроса нет."""
    value = _value(host, text=_moved(host))
    res = svc.apply_cfg(_doc(uplink=value))
    server = gwcfg.uplink_print(value["conf"], value["pubkey"], "")
    assert res["ack"]["wait"] == {"uplink": server} and res["ask"] == ["uplink"], res["ack"]
    assert host.uplink_runs == [] and host.text() == host.unit_before
    assert host.uplink.read_bytes() == host.uplink_bytes
    assert svc.cfg_questions() == ["uplink"]
    q = svc.cfg_question("uplink")
    assert q == {"section": "uplink", "fp": gwcfg.key_fp(host.dev_pub, host.srv_pub), "device": host.dev_pub[:4]}, q
    again = svc.apply_cfg(_doc(uplink=value))
    assert again["ask"] == [] and again["ack"]["wait"] == {"uplink": server}, "вопрос задан второй раз"


def test_the_waiting_uplink_keeps_its_private_key_in_a_root_only_file_not_in_the_db(svc, host):
    """Пока вопрос висит, конфиг с приватным ключом устройства лежит в
    /etc/awg-gw/uplink.pending (0600), а в базе — только ключи признания:
    копия базы в бэкапе не должна уносить ключ аплинка. Снятый вопрос убирает
    и файл."""
    value = _value(host, text=_moved(host))
    svc.apply_cfg(_doc(uplink=value))
    pending = host.etc / "uplink.pending"
    assert pending.read_text(encoding="utf-8") == value["conf"], "конфиг ожидающего аплинка не в файле"
    assert pending.stat().st_mode & 0o777 == 0o600, oct(pending.stat().st_mode)
    raw = svc.db.get_state(svc._CFG_PENDING_KEY) or ""
    assert host.dev_priv not in raw and "conf" not in json.loads(raw)["uplink"], raw
    assert gw(svc).cfg.pending()["uplink"]["conf"] == value["conf"], "ожидающий конфиг не собран из файла"
    gw(svc).cfg.release("uplink")
    assert not pending.exists(), "снятый вопрос оставил ключ устройства на диске"


def test_the_uplink_question_comes_before_mail_and_after_the_link_keys(svc, host):
    """Очередь: ключи линка (переход уже идёт), затем аплинк, затем почта и
    фраза — аплинк держит связь агента с чатом."""
    priv, _ = keypair()
    _, vpub = keypair()
    from tests.unit.test_wgconf_allowed import LINK
    new_link = LINK.replace("DUMMY-LINK-PRIVATE-KEY=", priv).replace("DUMMY-VPS-PUBLIC-KEY=", vpub)
    assert svc.rekey_next_in({"id": "a1b2c3d4e5f6", "conf": new_link})["ask"] is True
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host))))
    assert svc.cfg_questions() == ["link", "uplink"], svc.cfg_questions()


def test_a_hand_edit_of_the_uplink_withdraws_the_question(svc, host):
    """Аплинк поправили руками, пока вопрос висел, — вопрос потерял смысл и
    снимается без памятки."""
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host))))
    host.uplink.write_text(rendered(_moved(host, "vps3.example.org:43125")), encoding="utf-8")
    assert svc.cfg_questions() == [] and svc.cfg_keep() == {}


def test_keeping_the_own_uplink_is_remembered_for_this_server_value(svc, host):
    """«Оставить своё»: серверу declined с отпечатком; тот же документ —
    declined без вопроса; новое серверное значение — новый вопрос."""
    value = _value(host, text=_moved(host))
    svc.apply_cfg(_doc(uplink=value))
    ans = gw(svc).cfg.answer("uplink", False)
    ack = svc.cfg_answer_ack(ans)
    server = gwcfg.uplink_print(value["conf"], value["pubkey"], "")
    assert ack["declined"] == {"uplink": server} and ack["applied"] == [], ack
    assert host.txn_files() == [], "после отказа ключ устройства остался на диске"
    res = svc.apply_cfg(_doc(uplink=value))
    assert res["ack"]["declined"] == {"uplink": server} and res["ask"] == [] and svc.cfg_questions() == []
    newer = _value(host, text=_moved(host, "vps4.example.org:43125"))
    assert svc.apply_cfg(_doc(uplink=newer))["ask"] == ["uplink"]
    assert host.uplink_runs == []


# ── «Применить»: транзакция с пробой ─────────────────────────────────────────

def test_accepting_installs_the_uplink_and_the_keys_together(svc, host, monkeypatch):
    """«Применить»: конфиг ставит скрипт (--uplink с UPLINK_IF), ключи
    признания — в юнит той же транзакцией, аплинк дал хендшейк — копия
    прежнего убрана (--uplink-commit); вопрос снят, серверу — applied, файлов
    транзакции нет."""
    _Clock(monkeypatch)
    _, prev = keypair()
    value = _value(host, text=_moved(host), prev=prev)
    svc.apply_cfg(_doc(uplink=value))
    ans = gw(svc).cfg.answer("uplink", True)
    assert ans["ok"] and ans["accepted"] and ans["note"] == {"state": "ok"} and not ans.get("failed"), ans
    assert svc.cfg_answer_ack(ans)["applied"] == ["uplink"]
    assert [(n, i) for n, _, i in host.uplink_runs] == [("uplink.next", "awg0")], host.uplink_runs
    assert host.finishes == ["commit"], host.finishes
    assert host.uplink.read_text(encoding="utf-8") == _installed_as(host, _moved(host))
    assert not host.before.exists(), "копия прежнего аплинка осталась после удачной пробы"
    assert host.unit_keys() == (host.dev_pub, prev)
    assert host.keys_at_uplink == [(host.dev_pub, prev)], (
        f"ключи признания встали в юнит не до --uplink: {host.keys_at_uplink}")
    assert svc.cfg_questions() == [] and gw(svc).cfg.wait() == {} and gw(svc).cfg.pending() == {}
    assert host.txn_files() == [], "файлы транзакции с ключом устройства остались"


def test_the_whole_transaction_runs_under_the_setup_lock(svc, host, monkeypatch):
    """Каждый вызов скрипта в транзакции идёт, пока агент держит замок
    обвязки, и с AWG_GW_LOCK_HELD=1 — иначе скрипт ждал бы сам себя, а прогон
    юнита на загрузке мог бы вклиниться между ключами признания и конфигом.
    После транзакции замок свободен."""
    _Clock(monkeypatch)
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host))))
    gw(svc).cfg.answer("uplink", True)
    assert host.held == [True, True], f"скрипт звали без замка обвязки: {host.held}"
    assert host.lock_env == ["1", "1"], host.lock_env
    assert host._lock_is_held() is False, "замок обвязки остался взятым после транзакции"


def test_an_uplink_without_a_handshake_in_a_minute_is_rolled_back(svc, host, monkeypatch):
    """Новый конфиг встал, но хендшейка за 60 с нет: прежний конфиг — назад
    режимом --uplink-revert байт в байт (из копии, без второй проверки),
    юнит — прежним текстом; серверу — failed с причиной, вопрос снят."""
    clock = _Clock(monkeypatch)
    _, prev = keypair()
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host), prev=prev)))
    host.comes_up = False
    ans = gw(svc).cfg.answer("uplink", True)
    assert ans["failed"] == f"аплинк не поднялся за {txnmod.UPLINK_PROBE_SECONDS} с", ans
    assert ans["note"]["how"] == "reverted", ans["note"]
    assert [n for n, _, _ in host.uplink_runs] == ["uplink.next"] and host.finishes == ["revert"], (
        host.uplink_runs, host.finishes)
    assert host.uplink.read_bytes() == host.uplink_bytes, "на месте остался не поднявшийся аплинк"
    assert not host.before.exists()
    assert host.unit_as_before(), "ключи признания не вернулись"
    assert clock.slept >= txnmod.UPLINK_PROBE_SECONDS - 3, f"пробовали {clock.slept} с"
    assert svc.cfg_answer_ack(ans)["failed"] == {"uplink": ans["failed"]}
    assert host.txn_files() == []


def test_a_previous_uplink_that_does_not_come_back_is_reported_as_such(svc, host, monkeypatch):
    """Новый не поднялся, и прежний не поднялся тоже: итог — revert_failed,
    человеку — не «вернул прежний», а что прежний не вернулся."""
    _Clock(monkeypatch)
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host))))
    host.comes_up = False
    host.revert_rc = 1
    res = svc.cfg_uplink_apply(gw(svc).cfg.pending()["uplink"])
    assert res["state"] == "revert_failed" and res["ok"] is False, res
    note = Uplink.fail_note(res)
    assert note.startswith("🔴 Новый конфиг аплинка не поднялся, прежний вернуть не удалось: ОШИБКА"), note
    assert res.get("back_why", "").startswith("ОШИБКА"), "причина отказа отката — настоящая, из вывода скрипта"
    assert host.unit_as_before(), "юнит не вернули, хотя аплинк не встал"


def test_a_unit_that_fails_to_start_is_reverted_by_the_script_itself(svc, host, monkeypatch):
    """Юнит аплинка с новым конфигом не стартовал — скрипт сам поставил
    прежний и убрал копию; агент зовёт --uplink-revert (он ответит
    «unchanged»), возвращает юнит; итог — reverted, причина — последняя строка."""
    _Clock(monkeypatch)
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host), prev=keypair()[1])))
    host.uplink_rc = 1
    ans = gw(svc).cfg.answer("uplink", True)
    assert "откатываю на прежний" in ans["failed"] and ans["note"]["how"] == "reverted", ans
    assert len(host.uplink_runs) == 1 and host.finishes == ["revert"], host.finishes
    assert host.unit_as_before() and host.uplink.read_bytes() == host.uplink_bytes


def test_a_script_check_refusal_touches_nothing_and_releases_the_lock(svc, host, monkeypatch):
    """Скрипт отверг конфиг проверкой (итог «uplink: refused»): на диске
    ничего не менялось — итог refused, а не «вернул прежний»; юнит — прежним;
    причина человеку и серверу — строка ОШИБКА, а не служебный итог. Замок
    обвязки после начала транзакции у core, поэтому итог (`--uplink-revert`)
    зовётся и здесь — копии нет, скрипт отвечает «unchanged» и ничего не
    ставит, а замок отпущен: иначе следующий прогон обвязки ждал бы его до
    предельного срока."""
    _Clock(monkeypatch)
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host), prev=keypair()[1])))
    host.refuse = True
    ans = gw(svc).cfg.answer("uplink", True)
    assert ans["note"]["how"] == "refused", ans
    assert "нет Table = off" in ans["failed"], f"причина отказа потеряна: {ans['failed']!r}"
    assert host.finishes == ["revert"] and not host.before.exists(), (
        "итог транзакции после отказа скрипта не позван — замок обвязки остался бы у core")
    assert host._lock_is_held() is False, "замок обвязки остался взятым после отказа скрипта"
    assert host.unit_as_before() and host.uplink.read_bytes() == host.uplink_bytes
    assert host.txn_files() == []


def test_a_write_failure_touches_neither_the_unit_nor_the_uplink(svc, host, monkeypatch):
    """Диск не принял конфиг транзакции — юнит прежний, скрипт не звали."""
    _Clock(monkeypatch)
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host), prev=keypair()[1])))
    value = gw(svc).cfg.pending()["uplink"]

    def full(path, text):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(svc, "_cfg_write_private", full)
    res = svc.cfg_uplink_apply(value)
    assert res["state"] == "refused" and res["error"].startswith("конфиг аплинка не записан"), res
    assert host.uplink_runs == [] and host.finishes == [] and host.text() == host.unit_before


def test_without_a_known_uplink_nothing_is_installed(svc, host, monkeypatch):
    """Аплинк этого устройства не найден (нет в настройках, в статусе
    скрипта, среди интерфейсов) — ставить некуда: отказ с причиной."""
    monkeypatch.setattr(config, "GW_UPLINK_IF", "")
    res = svc.cfg_uplink_apply(_value(host, text=_moved(host)))
    assert res == {"ok": False, "error": "аплинк этого устройства не найден", "state": "refused"}, res
    assert host.uplink_runs == [] and host.text() == host.unit_before


def test_an_agent_busy_with_another_apply_answers_busy_at_once(svc, host, monkeypatch):
    """Агент применяет env+линк (до четверти часа) — «Применить» не ждёт его
    замка: сразу busy, ничего не тронуто, человек не смотрит на «⏳» минутами."""
    clock = _Clock(monkeypatch)
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host))))
    with gwbase._APPLY_LOCK:
        res = svc.cfg_uplink_apply(gw(svc).cfg.pending()["uplink"])
    assert res["state"] == "busy" and res["ok"] is False, res
    assert clock.slept == 0, f"ждали замка агента {clock.slept} с"
    assert host.uplink_runs == [] and host.text() == host.unit_before


def test_a_busy_setup_leaves_the_question_and_touches_nothing(svc, host, monkeypatch):
    """Обвязку держит другой прогон дольше 5 минут: «Применить» не трогает ни
    юнит, ни аплинк, ответ — busy без отказа серверу, вопрос висит —
    человек нажмёт ещё раз."""
    _Clock(monkeypatch)
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host))))
    fd = host.hold_lock()
    try:
        ans = gw(svc).cfg.answer("uplink", True)
    finally:
        os.close(fd)
    assert ans.get("busy") is True and not ans.get("failed"), ans
    assert svc.cfg_questions() == ["uplink"], "занятая обвязка сняла вопрос"
    assert (host.etc / "uplink.pending").exists(), "занятая обвязка выбросила ожидающий конфиг"
    assert host.uplink_runs == [] and host.text() == host.unit_before


# ── перезапуск агента посреди транзакции ─────────────────────────────────────

class _Killed(BaseException):
    """Агент убит посреди транзакции (systemctl restart, OOM)."""


def test_a_restart_in_the_middle_of_the_transaction_puts_the_old_uplink_back(svc, host, monkeypatch, tmp_path):
    """Агента убили после --uplink, до пробы: на диске новый конфиг, копия
    прежнего, новые ключи признания и журнал. Новый процесс на ближайшем тике
    видит журнал без идущей транзакции — прежний конфиг и прежний юнит
    назад, файлы транзакции прочь, человеку — одна строка; второй тик молчит."""
    _Clock(monkeypatch)
    _, prev = keypair()
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host), prev=prev)))
    real = gwguard.uplink_begin

    def install_then_die(path, iface, *a, **kw):
        real(path, iface, *a, **kw)                      # core поставил конфиг и держит замок обвязки
        raise _Killed()
    monkeypatch.setattr(gwguard, "uplink_begin", install_then_die)
    with pytest.raises(_Killed):
        gw(svc).cfg.answer("uplink", True)
    monkeypatch.setattr(gwguard, "uplink_begin", real)
    assert host.unit_keys() == (host.dev_pub, prev) and (host.etc / "uplink.txn").exists(), "сценарий не тот"
    journal = json.loads((host.etc / "uplink.txn").read_text(encoding="utf-8"))
    assert journal["unit"] == {"GATEWAY_PUBKEY": host.dev_pub, "GATEWAY_PREV_PUBKEY": ""}, \
        f"в журнале транзакции не прежние строки ключей признания: {journal['unit']!r}"
    fresh = GatewayServices(svc.db)
    _answer, told = _ticked(fresh)
    assert told == [TICK_RECOVERED], told
    assert host.unit_as_before(), "после перезапуска остались новые ключи признания"
    assert host.uplink.read_bytes() == host.uplink_bytes and not host.before.exists()
    assert sorted(n for n in ("uplink.next", "uplink.txn") if (host.etc / n).exists()) == []
    assert _ticked(fresh)[1] == [], "о прерванной транзакции сказано дважды"
    assert fresh.cfg_questions() == ["uplink"], "вопрос пропал — человеку не на что ответить снова"
    # замок, оставшийся у core от начала транзакции, откат отпустил — следующий прогон обвязки его возьмёт
    assert host.finishes == ["revert"] and host.held == [True, True], (host.finishes, host.held)
    assert host._lock_is_held() is False, "замок обвязки остался у core после отката прерванной транзакции"


def test_a_journal_of_the_previous_release_with_the_unit_text_is_not_put_over_the_unit(svc, host, monkeypatch):
    """Журнал прерванной транзакции прежнего выпуска несёт текст юнита целиком.
    Такой откат core не делает (правит только строки окружения): конфиг
    аплинка возвращается, юнит не переписывается чужим текстом, журнал
    убирается, человеку — что прежний не вернулся целиком, и только один раз.
    Иначе на каждом тике агент пытался бы вернуть текст и молчал бы о том, что
    ключи признания могли остаться новыми."""
    _Clock(monkeypatch)
    host.before.write_bytes(host.uplink_bytes)
    host.etc.mkdir(parents=True, exist_ok=True)
    (host.etc / "uplink.txn").write_text(json.dumps({"iface": "awg0", "unit": host.unit_before, "at": time.time()}),
                                         encoding="utf-8")
    _answer, told = _ticked(GatewayServices(svc.db))
    assert told == [TICK_NOT_RECOVERED], told
    assert host.text() == host.unit_before and host.writes() == [], "юнит переписан по журналу прежнего выпуска"
    assert not (host.etc / "uplink.txn").exists(), "журнал остался — откат повторялся бы каждым тиком"
    assert _ticked(GatewayServices(svc.db))[1] == [], "о прерванной транзакции сказано дважды"


def _stale_before(host, text: str = "[Interface]\n# конфиг до сорванной транзакции\n") -> None:
    """Копия прежнего от сорванной транзакции (commit её не убрал), старше стоящего конфига."""
    host.before.write_text(text, encoding="utf-8")
    st = host.uplink.stat()
    os.utime(host.before, ns=(st.st_atime_ns, st.st_mtime_ns - 60_000_000_000))


def test_a_stale_copy_of_an_older_uplink_is_not_put_back_by_the_next_interrupted_transaction(
        svc, host, monkeypatch):
    """Прежняя транзакция сорвалась так, что копия .before осталась (commit не
    убрал); следующую прервал перезапуск до --uplink. Откат по журналу не
    ставит древнюю копию поверх стоящего конфига: её убирают перед транзакцией."""
    _Clock(monkeypatch)
    _stale_before(host)
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host))))

    def die(path, iface, *a, **kw):
        raise _Killed()
    monkeypatch.setattr(gwguard, "uplink_begin", die)
    with pytest.raises(_Killed):
        gw(svc).cfg.answer("uplink", True)
    assert (host.etc / "uplink.txn").exists(), "сценарий не тот"
    assert not host.before.exists(), "устаревшая копия прежнего аплинка пережила начало транзакции"
    fresh = GatewayServices(svc.db)
    fresh.cfg_uplink_tick()
    assert host.uplink.read_bytes() == host.uplink_bytes, "откат поставил древнюю копию поверх стоящего конфига"
    # начала у core не было (агент умер до него): откат по журналу идёт под коротким замком
    assert host.finishes == ["revert"] and host.held == [True], (host.finishes, host.held)
    assert host._lock_is_held() is False, "короткий замок отката остался взятым"


def test_a_stale_copy_is_dropped_and_the_transaction_goes_on(svc, host, monkeypatch):
    _Clock(monkeypatch)
    _stale_before(host)
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host))))
    assert gw(svc).cfg.answer("uplink", True)["accepted"]
    assert host.uplink.read_text(encoding="utf-8") == _installed_as(host, _moved(host))
    assert host.finishes == ["commit"] and not host.before.exists()


def test_a_copy_newer_than_the_standing_conf_is_left_alone(svc, host):
    host.before.write_text("[Interface]\n", encoding="utf-8")
    st = host.uplink.stat()
    os.utime(host.before, ns=(st.st_atime_ns, st.st_mtime_ns + 60_000_000_000))
    gw(svc).cfg.uplink.drop_stale_before("awg0")
    assert host.before.exists()


def test_a_document_after_an_interrupted_transaction_is_compared_with_the_restored_uplink(
        svc, host, monkeypatch):
    """Документ пришёл раньше тика после перезапуска: прерванная транзакция
    откатывается ДО сравнения — иначе полуновый аплинк на диске сравнился бы
    с серверным как «то же», и вопрос пропал бы при прежнем аплинке."""
    _Clock(monkeypatch)
    value = _value(host, text=_moved(host))
    svc.apply_cfg(_doc(uplink=value))
    real = gwguard.uplink_begin

    def install_then_die(path, iface, *a, **kw):
        real(path, iface, *a, **kw)                      # core поставил конфиг и держит замок обвязки
        raise _Killed()
    monkeypatch.setattr(gwguard, "uplink_begin", install_then_die)
    with pytest.raises(_Killed):
        gw(svc).cfg.answer("uplink", True)
    monkeypatch.setattr(gwguard, "uplink_begin", real)
    fresh = GatewayServices(svc.db)
    res = fresh.apply_cfg(_doc(uplink=value))
    assert RECOVERED in _notes(fresh)
    assert host.uplink.read_bytes() == host.uplink_bytes and host.unit_as_before()
    assert res["ack"]["wait"] == {"uplink": gwcfg.uplink_print(value["conf"], value["pubkey"], "")}, (
        "полуновый аплинк сравнился как «то же»: " + str(res["ack"]))


def test_a_running_transaction_is_not_mistaken_for_an_interrupted_one(svc, host):
    """Журнал есть, но транзакция идёт в этом процессе (замок агента взят) —
    восстановление молчит и ничего не трогает."""
    (host.etc).mkdir(parents=True, exist_ok=True)
    (host.etc / "uplink.txn").write_text(json.dumps({"iface": "awg0", "unit": "чужой текст", "at": 0}),
                                          encoding="utf-8")
    with gwbase._APPLY_LOCK:
        assert gw(svc).cfg.uplink.recover() == ""
    assert (host.etc / "uplink.txn").exists() and host.text() == host.unit_before


# ── отказы «повторить позже» и отложенный откат ─────────────────────────────
# core занят или не запущен (`later`) — действие не исполнено и исход известен:
# журнал отката остаётся, откат повторяет такт; отказ по существу — журнал прочь.

@pytest.mark.parametrize("err, state", [(gwguard.GwGuardError("юнит обвязки: служба хоста отказала (failed, read)"), "refused"),
                                        (gwguard.GwGuardLater("юнит обвязки: служба хоста отказала (unavailable, absent)"),
                                         "busy")], ids=["refused", "later"])
def test_an_unreadable_unit_stops_the_transaction_before_any_change(svc, host, monkeypatch, err, state):
    """Строки юнита не прочитались — журнал не пишется «строк не было» (откат
    снял бы ключи признания): отказ до первого изменения; core не запущен —
    `busy`, человек нажмёт ещё раз. Ни скрипта, ни файлов транзакции."""
    _Clock(monkeypatch)
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host), prev=keypair()[1])))

    def refuse():
        raise err
    monkeypatch.setattr(gwguard, "unit_env_strict", refuse)
    res = svc.cfg_uplink_apply(gw(svc).cfg.pending()["uplink"])
    assert res["state"] == state and res["ok"] is False, res
    assert host.uplink_runs == [] and host.finishes == [], (host.uplink_runs, host.finishes)
    assert host.text() == host.unit_before and host.uplink.read_bytes() == host.uplink_bytes
    assert sorted(n for n in ("uplink.next", "uplink.txn") if (host.etc / n).exists()) == []
    assert host._lock_is_held() is False


def test_a_begin_refused_with_later_touches_nothing(svc, host, monkeypatch):
    """Начало транзакции не дошло до core (core не запущен): ничего не
    тронуто — `busy`, откат не зовётся, файлы транзакции прочь."""
    _Clock(monkeypatch)
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host), prev=keypair()[1])))

    def later(*a, **kw):
        raise gwguard.GwGuardLater("конфиг аплинка: служба хоста отказала (unavailable, connect)")
    monkeypatch.setattr(gwguard, "uplink_begin", later)
    res = svc.cfg_uplink_apply(gw(svc).cfg.pending()["uplink"])
    assert res["state"] == "busy", res
    assert host.finishes == [] and host.text() == host.unit_before
    assert sorted(n for n in ("uplink.next", "uplink.txn") if (host.etc / n).exists()) == []


def test_a_begin_with_an_unknown_outcome_is_rolled_back_in_full(svc, host, monkeypatch):
    """Начало отказало не «позже» (ответ core потерян после того, как он
    записал ключи в юнит и поставил конфиг): исход неизвестный — полный откат
    тем же вызовом core: прежний конфиг байт в байт и прежние ключи признания,
    замок отпущен, файлы транзакции прочь."""
    _Clock(monkeypatch)
    _, prev = keypair()
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host), prev=prev)))
    real = gwguard.uplink_begin

    def lost(path, iface, *a, **kw):
        real(path, iface, *a, **kw)                      # core поставил конфиг и держит замок
        raise gwguard.GwGuardError("конфиг аплинка: служба хоста отказала (failed, timeout)")
    monkeypatch.setattr(gwguard, "uplink_begin", lost)
    res = svc.cfg_uplink_apply(gw(svc).cfg.pending()["uplink"])
    assert res["state"] == "reverted" and res["ok"] is False, res
    assert host.finishes == ["revert"], host.finishes
    assert host.uplink.read_bytes() == host.uplink_bytes, "после неизвестного исхода остался новый конфиг"
    assert host.unit_as_before(), "после неизвестного исхода остались новые ключи признания"
    assert host._lock_is_held() is False
    assert sorted(n for n in ("uplink.next", "uplink.txn") if (host.etc / n).exists()) == []


def _deferred(svc, host, monkeypatch):
    """Новый конфиг не поднялся, а откат core отложил (занят): журнал остаётся
    с отметкой `pending`. Возвращает итог транзакции и прежний конец транзакции."""
    _Clock(monkeypatch)
    _, prev = keypair()
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host), prev=prev)))
    host.comes_up = False
    real = gwguard.uplink_end
    monkeypatch.setattr(gwguard, "uplink_end",
                        lambda *a, **kw: ("later", "итог аплинка: служба хоста отказала (unavailable, absent)"))
    res = svc.cfg_uplink_apply(gw(svc).cfg.pending()["uplink"])
    return res, real, prev


def test_a_deferred_revert_keeps_the_journal_and_says_it_is_deferred(svc, host, monkeypatch):
    """Откат не исполнен (core недоступен): журнал с прежними строками цел и
    помечен `pending`, итог — `revert_failed`, причина — «откат отложен», а не
    «прежний вернуть не удалось» навсегда."""
    res, _, _ = _deferred(svc, host, monkeypatch)
    assert res["state"] == "revert_failed" and res["ok"] is False, res
    assert res["back_why"].startswith("откат отложен: "), res
    journal = json.loads((host.etc / "uplink.txn").read_text(encoding="utf-8"))
    assert journal.get("pending") is True, journal
    assert journal["unit"]["GATEWAY_PUBKEY"] == host.dev_pub, "в журнале не прежние строки"


def test_the_tick_finishes_a_deferred_revert_and_says_so_once(svc, host, monkeypatch):
    """Следующий такт, когда core снова отвечает: откат исполнен — прежний
    конфиг и прежние ключи на месте, замок свободен, журнал прочь; человеку —
    «отложенный откат выполнен», один раз."""
    _, real, _ = _deferred(svc, host, monkeypatch)
    monkeypatch.setattr(gwguard, "uplink_end", real)
    fresh = GatewayServices(svc.db)
    assert _ticked(fresh)[1] == [TICK_DEFERRED_OK]
    assert host.uplink.read_bytes() == host.uplink_bytes and host.unit_as_before()
    assert host._lock_is_held() is False
    assert not (host.etc / "uplink.txn").exists()
    assert _ticked(fresh)[1] == [], "об отложенном откате сказано дважды"


def test_a_deferred_revert_that_fails_on_the_tick_says_the_old_one_is_not_back(svc, host, monkeypatch):
    _, real, _ = _deferred(svc, host, monkeypatch)
    monkeypatch.setattr(gwguard, "uplink_end", real)
    host.revert_rc = 1
    fresh = GatewayServices(svc.db)
    assert _ticked(fresh)[1] == [TICK_DEFERRED_FAIL]
    assert not (host.etc / "uplink.txn").exists(), "отказ по существу — журнал прочь: повтор ничего не даст"
    assert _ticked(fresh)[1] == []


def test_a_tick_while_core_is_still_unavailable_keeps_the_journal_and_is_silent(svc, host, monkeypatch):
    """Такт, а core всё ещё недоступен: восстановление молчит, журнал цел с
    отметкой — откат повторит следующий такт; ни одной заметки в чат."""
    _deferred(svc, host, monkeypatch)
    fresh = GatewayServices(svc.db)
    assert _ticked(fresh)[1] == [], "недоступный core дал заметку в чат"
    journal = json.loads((host.etc / "uplink.txn").read_text(encoding="utf-8"))
    assert journal.get("pending") is True, journal


def test_an_interrupted_transaction_with_core_unavailable_keeps_the_journal(svc, host, monkeypatch):
    """Перезапуск агента посреди транзакции, а core на такте недоступен: журнал
    не стирается (прежде стирался бы — и прежний аплинк не вернулся бы
    никогда), отметки «отложен» нет до живой попытки; живой core — обычный
    откат «прервал перезапуск»."""
    _Clock(monkeypatch)
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host), prev=keypair()[1])))
    real_begin = gwguard.uplink_begin

    def install_then_die(path, iface, *a, **kw):
        real_begin(path, iface, *a, **kw)
        raise _Killed()
    monkeypatch.setattr(gwguard, "uplink_begin", install_then_die)
    with pytest.raises(_Killed):
        gw(svc).cfg.answer("uplink", True)
    monkeypatch.setattr(gwguard, "uplink_begin", real_begin)
    real_end = gwguard.uplink_end
    monkeypatch.setattr(gwguard, "uplink_end", lambda *a, **kw: ("later", "обвязка занята другим прогоном (ours)"))
    fresh = GatewayServices(svc.db)
    assert _ticked(fresh)[1] == []
    assert (host.etc / "uplink.txn").exists(), "журнал прерванной транзакции стёрт при недоступном core"
    monkeypatch.setattr(gwguard, "uplink_end", real_end)
    told = _ticked(fresh)[1]
    assert told in ([TICK_RECOVERED], [TICK_DEFERRED_OK]), told
    assert host.uplink.read_bytes() == host.uplink_bytes and host.unit_as_before()


# ── «аплинк мёртв» — только по наблюдению ────────────────────────────────────

def test_the_first_dead_reading_is_not_an_emergency(svc, host, monkeypatch):
    """Первый же замер без хендшейка — не авария: окно только начинается.
    Документ, пришедший в эту секунду, — приглашение, а не молча."""
    _Clock(monkeypatch)
    host.uplink_age = None
    res = svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host))))
    assert res["ask"] == ["uplink"] and host.uplink_runs == [], res


@pytest.mark.parametrize("dead", [None, "absent", upmod.UPLINK_ALIVE_SECONDS + 1])
def test_ten_minutes_of_observed_silence_make_the_uplink_dead(svc, host, monkeypatch, dead):
    """Пир не отвечал ни разу, интерфейса нет, хендшейк старше 3 минут —
    всё это «без хендшейка»; мёртв аплинк только через 600 с монотонного
    времени подряд, не раньше."""
    clock = _Clock(monkeypatch)
    host.uplink_age = dead
    assert gw(svc).cfg.uplink.observe() is False
    clock.t += upmod.UPLINK_DEAD_SECONDS - 1
    assert gw(svc).cfg.uplink.observe() is False, "мёртв раньше 10 минут"
    clock.t += 1
    assert gw(svc).cfg.uplink.observe() is True


def test_a_fresh_handshake_resets_the_window(svc, host, monkeypatch):
    clock = _Clock(monkeypatch)
    host.uplink_age = None
    gw(svc).cfg.uplink.observe()
    clock.t += 500
    host.uplink_age = 10
    assert gw(svc).cfg.uplink.observe() is False
    host.uplink_age = None
    clock.t += 200
    assert gw(svc).cfg.uplink.observe() is False, "окно не началось заново после живого замера"


def test_a_failing_awg_show_neither_starts_nor_breaks_the_window(svc, host, monkeypatch):
    """`awg show` не ответил (интерфейс есть) — «не знаю»: сбой команды под
    нагрузкой не начинает окно (иначе 10 минут сбоев = замена аплинка без
    человека) и не обрывает уже идущее."""
    clock = _Clock(monkeypatch)
    host.uplink_age = "unknown"
    gw(svc).cfg.uplink.observe()
    clock.t += upmod.UPLINK_DEAD_SECONDS * 2
    assert gw(svc).cfg.uplink.observe() is False, "сбой awg show засчитан как мёртвый аплинк"
    host.uplink_age = None
    gw(svc).cfg.uplink.observe()
    clock.t += 300
    host.uplink_age = "unknown"
    assert gw(svc).cfg.uplink.observe() is False
    clock.t += 300
    assert gw(svc).cfg.uplink.observe() is True, "сбой awg show оборвал идущее окно"


# ── аварийное правило ────────────────────────────────────────────────────────

def test_a_dead_uplink_takes_the_new_conf_without_asking_and_says_so(svc, host, monkeypatch):
    """Аплинк молчит дольше 10 минут по наблюдению — подтвердить в чате
    нечем: конфиг того же устройства ставится без вопроса, с той же пробой,
    и человеку уходит объяснение."""
    clock = _Clock(monkeypatch)
    host.uplink_age = None
    _dead_for(svc, clock, upmod.UPLINK_DEAD_SECONDS)
    _, prev = keypair()
    res = svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host), prev=prev)))
    assert "uplink" in res["ack"]["applied"] and res["ask"] == [] and not res["ack"]["wait"], res["ack"]
    assert _told(svc) == [(ev.evt_gateway_cfg_applied, {"sections": [], "notes": [EMERGENCY_SAME]})]
    assert host.unit_keys() == (host.dev_pub, prev) and [n for n, _, _ in host.uplink_runs] == ["uplink.next"]
    assert host.finishes == ["commit"]


def test_an_uplink_alive_within_ten_minutes_still_asks(svc, host, monkeypatch):
    """Девять минут без хендшейка — ещё не авария: приглашение, а не молча."""
    clock = _Clock(monkeypatch)
    host.uplink_age = None
    _dead_for(svc, clock, upmod.UPLINK_DEAD_SECONDS - 60)
    res = svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host))))
    assert res["ask"] == ["uplink"] and host.uplink_runs == []


def test_an_emergency_conf_that_does_not_come_up_keeps_the_question(svc, host, monkeypatch):
    """Аварийный конфиг тоже под пробой: не поднялся — прежний назад, юнит
    прежний, человеку — «вернул прежний»; раздел не «отвергнут», а ждёт
    вопросом (причина может быть временной) — тик повторит попытку."""
    clock = _Clock(monkeypatch)
    host.uplink_age = None
    _dead_for(svc, clock, upmod.UPLINK_DEAD_SECONDS)
    host.comes_up = False
    value = _value(host, text=_moved(host))
    res = svc.apply_cfg(_doc(uplink=value))
    assert "uplink" not in res["ack"]["failed"] and "uplink" not in res["ack"]["applied"], res["ack"]
    assert res["ack"]["wait"] == {"uplink": gwcfg.uplink_print(value["conf"], value["pubkey"], "")}, res["ack"]
    assert REVERTED in _notes(svc)
    assert host.finishes == ["revert"] and host.unit_as_before()
    assert host.uplink.read_bytes() == host.uplink_bytes
    assert svc.cfg_questions() == ["uplink"], "неудачная аварийная попытка сняла вопрос"


def test_a_declined_value_is_not_installed_even_when_the_uplink_is_dead(svc, host, monkeypatch):
    """Человек оставил своё — этот же серверный конфиг аварийно не ставится,
    сколько бы аплинк ни молчал."""
    clock = _Clock(monkeypatch)
    value = _value(host, text=_moved(host))
    svc.apply_cfg(_doc(uplink=value))
    gw(svc).cfg.answer("uplink", False)
    host.uplink_age = None
    _dead_for(svc, clock, upmod.UPLINK_DEAD_SECONDS)
    res = svc.apply_cfg(_doc(uplink=value))
    assert "uplink" in res["ack"]["declined"] and host.uplink_runs == [], res["ack"]
    assert _ticked(svc) == (None, [])
    assert host.uplink_runs == []


# ── аварийное правило на тике ────────────────────────────────────────────────

def test_the_tick_installs_a_waiting_conf_once_the_uplink_has_been_dead_ten_minutes(svc, host, monkeypatch):
    """Финал переезда роняет аплинк и тут же рождает документ: при его
    приходе «10 минут» не набежали — вопрос. Тик через 10 минут молчания
    ставит его сам: ответ серверу — applied того документа, человеку —
    объяснение, вопрос и ожидающий файл сняты."""
    clock = _Clock(monkeypatch)
    value = _value(host, text=_moved(host))
    first = svc.apply_cfg(_doc(gen=9, uplink=value))
    assert first["ask"] == ["uplink"]
    host.uplink_age = None
    assert _ticked(svc) == (None, []), "аварийно на первом же мёртвом замере"
    clock.t += upmod.UPLINK_DEAD_SECONDS
    ans, told = _ticked(svc)
    assert told == [TICK_EMERGENCY_SAME], told
    assert ans and ans["accepted"] and ans["section"] == "uplink" and ans["gen"] == 9, ans
    assert svc.cfg_answer_ack(ans)["applied"] == ["uplink"]
    assert host.uplink.read_text(encoding="utf-8") == _installed_as(host, value["conf"])
    assert svc.cfg_questions() == [] and host.txn_files() == []
    assert _ticked(svc) == (None, []), "второй тик снова что-то сделал"


def test_the_emergency_note_names_a_twin_device_when_the_key_changed(svc, host, monkeypatch):
    """Конфиг другого устройства (двойник в переезде) — пояснение, что его
    выдал этому шлюзу сервер, а не «ключ тот же»."""
    clock = _Clock(monkeypatch)
    twin_priv, twin_pub = keypair()
    value = {"conf": uplink_conf(twin_priv, host.srv_pub), "pubkey": twin_pub, "prev_pubkey": host.dev_pub}
    svc.apply_cfg(_doc(uplink=value))
    host.uplink_age = None
    svc.cfg_uplink_tick()
    clock.t += upmod.UPLINK_DEAD_SECONDS
    assert _ticked(svc)[1] == [TICK_EMERGENCY_TWIN]


def test_a_failed_emergency_attempt_on_the_tick_waits_ten_minutes_before_the_next(svc, host, monkeypatch):
    """Аварийная попытка не удалась — заметка человеку, вопрос висит; на
    следующих тиках раньше 10 минут — ни попытки, ни заметки; через 10 минут
    — снова."""
    clock = _Clock(monkeypatch)
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host))))
    host.uplink_age = None
    svc.cfg_uplink_tick()
    clock.t += upmod.UPLINK_DEAD_SECONDS
    host.comes_up = False
    ans, told = _ticked(svc)
    attempt = clock.t                                      # отсчёт — от конца неудачной попытки (с пробой)
    assert ans is None and told == [TICK_REVERTED], told
    assert svc.cfg_questions() == ["uplink"]
    runs = len(host.uplink_runs)
    host.uplink_age = None                                 # прежний «вернулся», но так и молчит
    clock.t = attempt + txnmod.EMERGENCY_RETRY_SECONDS - 10
    assert _ticked(svc) == (None, [])
    assert len(host.uplink_runs) == runs, "повтор аварийной попытки раньше 10 минут"
    clock.t += 10
    host.comes_up = True
    _ans, told = _ticked(svc)
    assert told == [TICK_EMERGENCY_SAME] and len(host.uplink_runs) == runs + 1, told


def test_a_busy_setup_on_the_tick_is_silent_and_retried_on_the_next_tick(svc, host, monkeypatch):
    """Тик не ждёт замка обвязки: занята — ни попытки, ни заметки, и 10
    минут до следующей попытки не отсчитываются — следующий же тик пробует."""
    clock = _Clock(monkeypatch)
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host))))
    host.uplink_age = None
    svc.cfg_uplink_tick()
    clock.t += upmod.UPLINK_DEAD_SECONDS
    fd = host.hold_lock()
    try:
        assert _ticked(svc) == (None, [])
    finally:
        os.close(fd)
    assert host.uplink_runs == [] and host.text() == host.unit_before
    assert clock.slept < 5, f"тик ждал замка {clock.slept} с"
    clock.t += 10
    assert _ticked(svc)[1] == [TICK_EMERGENCY_SAME], "после занятой обвязки попытка ждёт 10 минут"


def test_the_tick_marks_an_old_unit_for_the_comparison(svc, host):
    """Юнит старого образца (без строки AWG_GW_UNIT_RUN=1) получает её на
    первом же такте агента — иначе сверка прогона юнита с диском не
    сработает до первого полного прогона после обновления; есть — не трогается."""
    host.put(host.text().replace("Environment=AWG_GW_UNIT_RUN=1\n", ""))
    assert "AWG_GW_UNIT_RUN" not in host.text(), "модель: юнит уже размечен"
    svc.cfg_uplink_tick()
    assert gwguard.unit_env("AWG_GW_UNIT_RUN") == "1", host.text()
    marked = host.text()
    svc.cfg_uplink_tick()
    assert host.text() == marked


def test_the_tick_without_a_question_does_nothing_even_when_the_uplink_is_dead(svc, host, monkeypatch):
    clock = _Clock(monkeypatch)
    host.uplink_age = None
    svc.cfg_uplink_tick()
    clock.t += upmod.UPLINK_DEAD_SECONDS * 2
    assert _ticked(svc) == (None, [])
    assert host.uplink_runs == []


# ── сторона ВПС ──────────────────────────────────────────────────────────────

from tests.integration import test_gwcfg_delivery as _srv            # noqa: E402

srv_host = _srv.host


@pytest.fixture()
def real_keys(fake_awg, monkeypatch):
    """Ключи устройств — настоящие X25519: отпечаток пары считается от
    приватного ключа в конфиге."""
    from awgbot.infra import awg
    monkeypatch.setattr(awg, "gen_keypair", keypair)
    monkeypatch.setattr(awg, "pubkey_of", wgconf.pubkey_of)


@pytest.fixture()
def uslot(real_keys, services, fake_awg, fake_routing, make_active_client, monkeypatch, srv_host):
    """Слот 1 (как в тесте доставки документа) с настоящими ключами устройства."""
    return _srv.slot.__wrapped__(services, fake_awg, fake_routing, make_active_client, monkeypatch, srv_host)


def _caps(services, *caps):
    from awgbot.util import gwlink
    services.gwlink_session_opened(1, "3.3.0", gwlink.PROTO, caps=caps)


def test_the_server_sends_the_uplink_section(services, uslot):
    """Раздел аплинка едет всегда (агенты не ниже 3.3.0 подтверждают его в
    чате): конфиг устройства в форме для шлюза и ключ признания; прежнего
    ключа вне переезда нет."""
    _caps(services, "cfg1", "confirm1")
    up = chan(services).cfg.uplink(uslot)
    dev = services.db.get_device(uslot.device_id)
    assert up == {"conf": services.gateway_uplink_conf(dev), "pubkey": dev.public_key, "prev_pubkey": ""}, up
    conf = wgconf.parse(up["conf"])
    assert conf.get("Interface", "Table").lower() == "off" and not conf.get("Interface", "DNS")
    assert gwcfg.check_uplink(up) is not None, "агент отверг бы аплинк, который шлёт сервер"


def test_during_the_move_the_slot_gets_the_twin_uplink_and_the_old_key(services, uslot, mig):
    """Окно переезда: желаемый аплинк — двойника (новый ключ), прежний ключ
    — отдельно: обвязка признаёт оба, пока шлюз не подтвердил новый. Финал
    до подтверждения — шлюз в списке предупреждения диалога финала."""
    _caps(services, "cfg1", "confirm1")
    services.migration_start()
    dev = services.db.get_device(uslot.device_id)
    twin = services.db.twin_of_device(dev.id)
    assert twin is not None, "у устройства шлюза нет двойника"
    up = chan(services).cfg.uplink(uslot)
    assert up["pubkey"] == twin.public_key and up["prev_pubkey"] == dev.public_key, up
    assert wgconf.pubkey_of(wgconf.parse(up["conf"]).get("Interface", "PrivateKey")) == twin.public_key
    old = services.gwcfg_old_uplink()
    assert [(name, slot) for name, _, slot in old] == [(services._gw_display(uslot), uslot.id)], old
    services.db.update_device_fields(twin.id, last_handshake=int(time.time()))
    assert services.gwcfg_old_uplink() == [], "шлюз уже на двойнике, а финал его пугает"


def test_the_slot_card_shows_the_fingerprint_of_the_waiting_uplink(services, uslot):
    """Карточка слота показывает отпечаток пары ключей аплинка, который ждёт
    «Применить» в чате агента, — тот же, что агент пишет в приглашении."""
    _caps(services, "cfg1", "confirm1")
    doc = services.gwcfg_doc(uslot)
    snap = {"cfg": {"gen": doc["gen"], **doc["prints"]}}
    assert chan(services).cfg.card(uslot, snap)["uplink_fp"] == ""
    chan(services).cfg.ack_in(1, gwcfg.ack_build(doc["gen"], doc["hash"], wait={"uplink": doc["prints"]["uplink"]}))
    card = chan(services).cfg.card(uslot, snap)
    conf = wgconf.parse(doc["sections"]["uplink"]["conf"])
    dev = services.db.get_device(uslot.device_id)
    assert card["wait"] == ["uplink"]
    assert card["uplink_fp"] == gwcfg.key_fp(dev.public_key, conf.get("Peer", "PublicKey")) != "", card


def test_an_uplink_the_agent_would_refuse_is_not_sent_and_the_card_says_why(services, uslot, monkeypatch):
    """Раздел, который агент отверг бы проверкой, не едет: отказ одного
    раздела агент считает отказом документа целиком — env, линк, почта
    встали бы тоже. Причина — в карточке слота; починили — причина стёрта."""
    _caps(services, "cfg1", "confirm1")
    good = services.gateway_uplink_conf
    monkeypatch.setattr(services, "gateway_uplink_conf",
                        lambda dev: good(dev).replace("[Peer]", "DNS = 10.8.1.1\n\n[Peer]", 1))
    assert chan(services).cfg.uplink(uslot) is None, "сервер шлёт аплинк, который агент отвергнет"
    doc = services.gwcfg_doc(uslot)
    assert "uplink" not in gwcfg.build(doc["gen"], doc["hash"], doc["sections"]), "раздел уехал бы агенту"
    card = chan(services).cfg.card(uslot, {"cfg": {"gen": doc["gen"]}})
    assert "DNS" in card["uplink_err"], card["uplink_err"]
    monkeypatch.setattr(services, "gateway_uplink_conf", good)
    assert chan(services).cfg.uplink(uslot) is not None
    assert chan(services).cfg.card(uslot, {"cfg": {"gen": doc["gen"]}})["uplink_err"] == "", "причина не стёрта"


def test_a_refusal_in_the_gateway_chat_tells_the_admin_once_per_value(services, uslot):
    """Н5: в ответе шлюза впервые появился отказ от аплинка с этим отпечатком —
    одно уведомление; тот же ответ снова (повтор после переподключения) —
    тишина; отказ от нового значения — снова одно."""
    _caps(services, "cfg1", "confirm1")
    doc = services.gwcfg_doc(uslot)
    fp = doc["prints"]["uplink"]
    def said(body) -> list:
        """События сервера об этом ответе шлюза (забираются из очереди)."""
        _, notes = services.gwcfg_ack_take(1, body)
        assert notes == [], "об ответе — событием очереди, не уведомлением"
        return eventkit.take(services)
    eventkit.take(services)
    notes = said(gwcfg.ack_build(doc["gen"], doc["hash"], declined={"uplink": fp}))
    assert [e.kind for e in notes] == [ev.evt_gateway_uplink_declined]
    assert notes[0].fields == {"slot": {"id": 1, "name": services._gw_display(uslot)}}
    assert said(gwcfg.ack_build(doc["gen"], doc["hash"], declined={"uplink": fp})) == [], \
        "отказ от того же аплинка объявлен дважды"
    # ответ заменён временным отказом и ответом на другой документ — память о сказанном не теряется
    assert said(gwcfg.ack_build(doc["gen"], doc["hash"], retry=True, failed={"env": "занято"})) == []
    assert said(gwcfg.ack_build(doc["gen"] + 1, "ab" * 8, declined={"uplink": fp})) == [], \
        "после retry отказ от того же аплинка объявлен снова"
    other = said(gwcfg.ack_build(doc["gen"], doc["hash"], declined={"uplink": "f" * 16}))
    assert [e.kind for e in other] == [ev.evt_gateway_uplink_declined]
    assert said(gwcfg.ack_build(doc["gen"], doc["hash"], applied=["uplink"])) == [], "уведомление без отказа"


def test_every_obfuscation_key_of_a_client_conf_is_allowed_in_the_uplink():
    """Сторож: конфиг аплинка — конфиг устройства из configgen; ключ
    обфускации, который configgen печатает, а белый список аплинка не знает,
    — агент и скрипт отвергнут аплинк каждого шлюза, как только сервер AWG
    начнёт его задавать."""
    from awgbot.domain import configgen
    allowed = {line.split()[2] for line in wgconf.ALLOW_LIST.read_text(encoding="utf-8").splitlines()
               if line.split()[:2] == ["uplink", "Interface"]}
    missing = [k for k in configgen._OBF_ORDER if k not in allowed]
    assert missing == [], f"нет в белом списке аплинка: {missing}"


@pytest.mark.parametrize("table", ["Off", "OFF", "auto", "100", None])
def test_the_agent_check_wants_table_off_exactly_as_the_script_does(table):
    """Скрипт обвязки ищет строку `Table = off` буквально; агент, принявший
    «Off», обещал бы серверу то, что скрипт отвергнет («не установлен»), — и
    аварийное правило вечно билось бы в этот отказ."""
    priv, pub = keypair()
    _, srv = keypair()
    text = uplink_conf(priv, srv)
    text = text.replace("Table = off\n", "" if table is None else f"Table = {table}\n")
    with pytest.raises(gwcfg.CfgError, match="Table = off"):
        gwcfg.check_uplink({"conf": text, "pubkey": pub, "prev_pubkey": ""})
    assert gwcfg.check_uplink({"conf": uplink_conf(priv, srv), "pubkey": pub, "prev_pubkey": ""}) is not None


# ── правило fresh: первый аплинк шлюза, подключённого командой ───────────────

@pytest.mark.parametrize("joined", [True, False])
def test_a_gateway_joined_by_command_takes_its_first_uplink_without_asking(svc, host, monkeypatch, joined):
    """Аплинка нет вовсе, а код подключения подтверждён — вопрос задать
    негде (чата бота шлюза ещё нет): первый конфиг ставится без вопроса, под
    той же пробой и без «аварийной» строки. Без подтверждённого кода — как
    раньше, приглашение."""
    host.uplink.write_text("", encoding="utf-8")         # аплинка нет: подставной скрипт ждёт файл
    host.uplink_age = "absent"
    monkeypatch.setattr(svc, "join_fresh_uplink", lambda: joined, raising=False)
    res = svc.apply_cfg(_doc(uplink=_value(host)))
    if joined:
        assert "uplink" in res["ack"]["applied"] and res["ask"] == [], res
        assert not {EMERGENCY_SAME, EMERGENCY_TWIN} & set(_notes(svc)), "первый аплинк назван аварийным"
        assert [n for n, _, _ in host.uplink_runs] == ["uplink.next"] and host.finishes == ["commit"]
    else:
        assert res["ask"] == ["uplink"] and host.uplink_runs == [], res


def test_a_joined_gateway_takes_the_uplink_before_the_token_and_reasserts(svc, host, monkeypatch):
    """В первом документе шлюза, подключённого командой, аплинка нет —
    getMe нового токена идёт через аплинк: токен — после аплинка; обвязку,
    вставшую без аплинка и ключей признания, — заново полным прогоном."""
    host.uplink.write_text("", encoding="utf-8")
    host.uplink_age = "absent"
    monkeypatch.setattr(svc, "join_fresh_uplink", lambda: True, raising=False)
    order = []
    monkeypatch.setattr(svc, "cfg_token_apply", lambda value: (order.append(("token", len(host.uplink_runs))),
                                                                {"state": "applied", "error": ""})[1])
    monkeypatch.setattr(svc, "reassert_guarded", lambda why, **kw: (order.append(("reassert", why)), (True, ""))[1])
    res = svc.apply_cfg(_doc(uplink=_value(host), token={"value": "123456789:AA" + "D" * 33}))
    assert "uplink" in res["ack"]["applied"] and "token" in res["ack"]["applied"], res["ack"]
    assert order[0][0] == "reassert" and order[-1] == ("token", 1), f"токен раньше аплинка: {order}"
    assert res.get("restart") is True


def test_a_normal_gateway_keeps_the_token_first(svc, host, monkeypatch):
    order = []
    monkeypatch.setattr(svc, "cfg_token_apply", lambda value: (order.append(len(host.uplink_runs)),
                                                                {"state": "same", "error": ""})[1])
    svc.apply_cfg(_doc(uplink=_value(host), token={"value": "123456789:AA" + "D" * 33}))
    assert order == [0]


# ── итог «принято»: повтор на «позже», откат на обрыве ──────────────────────
# Журнал транзакции к итогу «принято» уже стёрт — такт итог не дозовёт. Ответ
# «позже» (core перегружен, вызов оборвался) без повтора оставил бы замок
# обвязки у core до предельного срока (15 минут без прогонов юнита) и копию
# прежнего аплинка на диске.
def _commit_answers(monkeypatch, answers):
    """Итог «принято» отвечает по очереди из `answers` (`None` — настоящий core);
    откат — всегда настоящий. Возвращает журнал вызовов итога «принято»."""
    real = gwguard.uplink_end
    calls = []

    def end(iface, commit, *a, **kw):
        if not commit:
            return real(iface, commit, *a, **kw)
        calls.append(1)
        got = answers[min(len(calls), len(answers)) - 1]
        return real(iface, commit, *a, **kw) if got is None else got
    monkeypatch.setattr(gwguard, "uplink_end", end)
    monkeypatch.setattr(txnmod, "COMMIT_RETRY_S", 0.0)
    return calls


LATER_END = ("later", "итог аплинка: служба хоста отказала (timeout)")


def test_a_commit_answered_later_is_repeated_until_core_takes_it(svc, host, monkeypatch):
    _Clock(monkeypatch)
    calls = _commit_answers(monkeypatch, [LATER_END, LATER_END, None])
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host), prev=keypair()[1])))
    ans = gw(svc).cfg.answer("uplink", True)
    assert ans["ok"] and svc.cfg_answer_ack(ans)["applied"] == ["uplink"], ans
    assert len(calls) == 3, f"итог «принято» позвали {len(calls)} раз"
    assert host.finishes == ["commit"], host.finishes
    assert not host.before.exists(), "копия прежнего аплинка осталась"
    assert host._lock_is_held() is False, "замок обвязки остался у core"


def test_three_later_answers_give_up_with_a_log_line_and_the_uplink_stays_applied(svc, host, monkeypatch, caplog):
    import logging
    _Clock(monkeypatch)
    calls = _commit_answers(monkeypatch, [LATER_END])
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host), prev=keypair()[1])))
    with caplog.at_level(logging.WARNING):
        ans = gw(svc).cfg.answer("uplink", True)
    assert len(calls) == txnmod.COMMIT_TRIES == 3, f"повторов больше или меньше обещанного: {len(calls)}"
    assert ans["ok"] and svc.cfg_answer_ack(ans)["applied"] == ["uplink"], "аплинк, давший хендшейк, не принят"
    assert any("копия прежнего аплинка не убрана" in r.getMessage() for r in caplog.records), caplog.text
    assert host.uplink.read_text(encoding="utf-8") == _installed_as(host, _moved(host)), "новый аплинк не на месте"


@pytest.mark.parametrize("answer", [("failed", "ОШИБКА: копия не убрана"), ("ok", "uplink: committed")],
                         ids=["failed", "ok"])
def test_a_commit_answered_ok_or_failed_is_not_repeated(svc, host, monkeypatch, answer):
    _Clock(monkeypatch)
    calls = _commit_answers(monkeypatch, [answer])
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host), prev=keypair()[1])))
    ans = gw(svc).cfg.answer("uplink", True)
    assert len(calls) == 1, f"итог «{answer[0]}» повторили: {len(calls)}"
    assert ans["ok"], ans


@pytest.mark.parametrize("refusal", [("timeout", {}), ("unavailable", {"why": "io"})], ids=["timeout", "io"])
def test_a_revert_cut_by_a_timeout_is_deferred_and_the_tick_finishes_it(svc, host, monkeypatch, refusal):
    """Откат не уложился в срок вызова или вызов оборвался посреди: исход
    неизвестен, но откат идемпотентен — журнал цел с отметкой `pending`, такт
    повторяет и говорит «Отложенный откат … выполнен». Прежде такой откат читался
    отказом по существу: журнал стирался, прежний аплинк не возвращался никогда."""
    import types
    from awgbot.infra.gwguard import script as gwscript
    from awgbot.proto.errors import RemoteError
    _Clock(monkeypatch)
    svc.apply_cfg(_doc(uplink=_value(host, text=_moved(host), prev=keypair()[1])))
    host.comes_up = False
    real_link = gwscript._link

    def cut_end(*a, **kw):
        raise RemoteError(*refusal, via="core")
    monkeypatch.setattr(gwscript, "_link", lambda: types.SimpleNamespace(
        gw_uplink_begin=real_link().gw_uplink_begin, gw_uplink_end=cut_end))
    res = svc.cfg_uplink_apply(gw(svc).cfg.pending()["uplink"])
    assert res["state"] == "revert_failed" and res["back_why"].startswith("откат отложен: "), res
    journal = json.loads((host.etc / "uplink.txn").read_text(encoding="utf-8"))
    assert journal.get("pending") is True, journal
    monkeypatch.setattr(gwscript, "_link", real_link)
    fresh = GatewayServices(svc.db)
    assert _ticked(fresh)[1] == [TICK_DEFERRED_OK]
    assert host.uplink.read_bytes() == host.uplink_bytes and host.unit_as_before()
    assert not (host.etc / "uplink.txn").exists()
