"""
События о расхождении конфигурации шлюза по снимку канала
(domain/services/gateway_link: gw_bundle_drift_notes, _gw_drift_note,
_gw_drift_pending, _gw_admin_drift_lines) и окружение сборки бандла
(LINK_KEEPALIVE). Что сказано — по очереди событий: имя и поля, из которых
шаблон собирает слова (слова сверяет тест шаблона); экранирование и ссылки —
текстом, который доставит интерфейс Telegram.

Канал обязателен, и конфигурацию он довозит сам документом: памяти о выдаче
нет, судит только снимок — что реально стоит на шлюзе против того, что ВПС
выдал бы сейчас. Человеку пишем лишь о том, что канал не закроет: отказ шлюза
применить ТЕКУЩИЙ документ.
Цена ошибок: уведомление за уведомлением о том, что канал довезёт сам (и
привычка их не читать), — или месяцы с файерволом шлюза, который не знает
новых устройств админа, потому что шлюз молча отверг набор.
"""
from __future__ import annotations

import datetime

import pytest

from awgbot.common import config, settings
from awgbot.proto import events as ev
from awgbot.util import gwlink, timeutil
from tests import eventkit, eventto
from tests.conftest import SH
from awgbot.domain.services.gwchannel.common import chan

pytestmark = pytest.mark.integration

ADMIN = config.ADMIN_ID
_DRIFT = (ev.evt_gateway_config_drift, ev.evt_gateway_config_drift_cleared)


def _said(services) -> list:
    """События одного прохода о расхождении (забираются: следующий проход видит только свои)."""
    eventkit.take(services)                              # выпущенное шагами сценария до прохода
    assert services.gw_bundle_drift_notes() == [], "о расхождении — событием очереди, не уведомлением"
    return [e for e in eventkit.take(services) if e.kind in _DRIFT]


@pytest.fixture()
def slot(services, fake_awg, fake_routing, make_active_client, monkeypatch):
    """Слот шлюза с режимом без VPN; маршрутизация включена; снимка и сессии нет."""
    admin = make_active_client(name="Админ", tg_id=ADMIN, device_limit=0)
    pi = services.add_device(admin.id, "NASPi")
    services.db.gateway_add(pi.device_id, "awglink", 443, "10.99.99.0/30", slot_id=1)
    services.agent.mark.set_lan_subnets(1, "192.168.68.0/24")
    services.agent.gwpeers.set_lan_mode(1, True)
    monkeypatch.setattr(services, "gateway_resolver_addr", lambda g: "10.9.1.1" if g.lan_mode else "")
    monkeypatch.setattr(services, "_run_link_script", lambda mode, env=None: None)
    monkeypatch.setattr(config, "ROUTING_ENABLED", True)
    real = settings.get_bool
    monkeypatch.setattr(settings, "get_bool", lambda k, d=False:
                        True if k == "app.routing.enabled" else real(k, d))
    return services.db.gateway(1)


def _admin(services):
    return services.db.get_client_by_tg(ADMIN)


def _installed(services, **over) -> dict:
    """То, что стоит на шлюзе, когда всё доехало, — с правками по сценарию."""
    env = services.gwlink_issued_env(services.db.gateway(1))
    got = {gwlink.snap_field(k): v for k, v in env.items()}
    got.update(over)
    return got


def _snap(services, bundle: dict) -> None:
    services.gwlink_snapshot_in(1, {"bundle": bundle, "agent_version": "3.3.0", "rev": 1}, 1, True)


def _online(services) -> None:
    services.gwlink_session_opened(1, "3.3.0", 2, ["cfg1", "confirm1", "token1"])


def _refuse(services, error: str = "exit 1") -> None:
    """Шлюз ответил отказом применить раздел env документа, который ВПС хочет
    сейчас (отпечаток документа — в ответе)."""
    from awgbot.domain import gwcfg
    doc = services.gwcfg_doc(services.db.gateway(1))
    chan(services).cfg.ack_in(1, gwcfg.ack_build(doc["gen"], doc["hash"], failed={"env": error}))


def _offline_for(services, days: float) -> None:
    """Канал лёг давно: сессии нет, последний раз на связи и снимок — дни назад."""
    services.gwlink_session_closed(1)
    old = timeutil.to_iso(timeutil.now() - datetime.timedelta(days=days))
    services.db.set_state("gwlink_seen_1", old)
    services.db.set_state("gwlink_snap_at_1", old)


# ── когда молчим ─────────────────────────────────────────────────────────────

def test_a_gateway_off_the_channel_is_never_notified_however_long_it_is_silent(services, slot):
    """Шлюз не на связи месяц, на нём другие подсети, чужие подсети соседей и
    прежний список устройств админа. Канал довезёт ключи обвязки, как только
    шлюз вернётся, а расхождение всё это время видно в карточке; уведомление
    по возрасту молчания — тот самый шум «перевыпусти», от которого ушли."""
    services.add_device(_admin(services).id, "Ноутбук")
    _snap(services, _installed(services, lan_subnets="192.168.1.0/24",
                               peer_lan_nets="192.168.2.0/24", admin_ips="10.8.1.250"))
    _refuse(services)
    _offline_for(services, 30)
    assert services.gwlink_config_drift_items(slot), "сценарий без расхождения ничего не проверяет"
    assert _said(services) == [], "шлюз не на связи, а бот шлёт уведомление"
    _offline_for(services, 400)
    assert _said(services) == [], "молчание дольше — и уведомление пришло"


def test_a_delivery_in_flight_is_not_notified(services, slot):
    """Шлюз на связи, свои подсети на нём прежние: канал их уже везёт (ответа
    нет) или шлюз применил и снимок ещё не догнал (ответ «ок»). Уведомление
    здесь сообщило бы о том, что вот-вот закроется само."""
    _snap(services, _installed(services, lan_subnets="192.168.1.0/24", resolver="1.1.1.1"))
    _online(services)
    assert _said(services) == [], "доставка в пути, а бот уже шлёт уведомление"
    from awgbot.domain import gwcfg
    doc = services.gwcfg_doc(slot)
    chan(services).cfg.ack_in(1, gwcfg.ack_build(doc["gen"], doc["hash"], applied=["env"]))
    assert _said(services) == [], "шлюз ответил «ок», а бот шлёт уведомление"


def test_without_a_snapshot_there_is_nothing_to_notify_about(services, slot):
    """Шлюз ещё не сообщал, что у него стоит: судить не по чему. Ни смена
    устройств админа, ни открытая сессия, ни отказ шлюза уведомления без
    снимка не порождают — иначе вернулась бы догадка по памяти о выдаче."""
    services.add_device(_admin(services).id, "Ноутбук")
    _online(services)
    _refuse(services)
    assert services.gwlink_snapshot(1) == {}, "сценарий — без снимка"
    assert _said(services) == []
    # снимок без блока конфигурации (агент его не прислал) — то же «не по чему»
    services.gwlink_snapshot_in(1, {"agent_version": "3.3.0", "rev": 1}, 1, True)
    assert _said(services) == [], "снимок без bundle сошёл за расхождение"


def test_nothing_is_notified_while_routing_is_off(services, slot, monkeypatch):
    """Маршрутизация выключена — шлюзы не несут трафик, и уведомлять о их
    конфигурации незачем, даже при живом отказе."""
    _snap(services, _installed(services, lan_subnets="192.168.1.0/24"))
    _online(services)
    _refuse(services)
    monkeypatch.setattr(config, "ROUTING_ENABLED", False)
    assert _said(services) == []
    monkeypatch.setattr(config, "ROUTING_ENABLED", True)
    assert len(_said(services)) == 1, "проверка выше ничего не доказывала"


# ── отказ шлюза ──────────────────────────────────────────────────────────────

def test_a_refusal_of_the_current_set_is_notified_once(services, slot):
    """Шлюз на связи и отказался применить именно то, что ВПС хочет сейчас:
    канал этого сам не закроет. Одно уведомление: что разошлось, почему шлюз
    не применил (экранировано — причина с чужой машины). Ни хвоста
    «Перевыпусти», ни кнопки файла: файла перевыпуска больше нет."""
    services.bot_username = "awgtestbot"
    _snap(services, _installed(services, lan_subnets="192.168.1.0/24"))
    _online(services)
    _refuse(services, "dnsmasq <b>не</b> поднялся & всё")
    notes = _said(services)
    assert [e.kind for e in notes] == [ev.evt_gateway_config_drift], notes
    note = notes[0]
    f = note.fields
    assert f["slot"] == {"id": 1, "name": "NASPi"}
    assert (f["keys"], f["server"], f["gateway"]) == (["LAN_SUBNETS"], ["192.168.68.0/24"], ["192.168.1.0/24"]), \
        "не сказано, что с чем разошлось"
    assert f["reason"] == "dnsmasq <b>не</b> поднялся & всё"
    shown = eventto.shown(services, note)
    assert '<a href="https://t.me/awgtestbot?start=gw-1">NASPi</a>' in shown.splitlines()[0], shown
    assert "dnsmasq &lt;b&gt;не&lt;/b&gt; поднялся &amp; всё" in shown, "причина с чужой машины не экранирована"
    assert not note.actions and note.role == "admin" and note.urgency == "normal"
    assert _said(services) == [], "то же расхождение — второе уведомление"


def test_a_new_set_of_differences_is_notified_again_once(services, slot):
    """Уведомление — одно на набор расхождений: добавилось новое — ещё одно,
    и снова одно."""
    _snap(services, _installed(services, lan_subnets="192.168.1.0/24"))
    _online(services)
    _refuse(services)
    assert len(_said(services)) == 1
    _snap(services, _installed(services, lan_subnets="192.168.1.0/24", resolver="1.1.1.1"))
    notes = _said(services)
    assert [e.kind for e in notes] == [ev.evt_gateway_config_drift] and "RESOLVER" in notes[0].fields["keys"], \
        "новое расхождение прошло молча"
    assert _said(services) == []


# ── подсети других шлюзов ────────────────────────────────────────────────────

def test_markup_from_the_gateway_does_not_reach_the_message(services, slot):
    """Значения на шлюзе приехали с чужой машины. `<` без экранирования
    Telegram отвергает целиком — уведомление не дошло бы вовсе."""
    _snap(services, _installed(services, peer_lan_nets="<b>x</b>&"))
    _online(services)
    _refuse(services)
    notes = _said(services)
    assert [e.kind for e in notes] == [ev.evt_gateway_config_drift]
    shown = eventto.shown(services, notes[0])
    assert "<b>x</b>" not in shown and "&lt;b&gt;x&lt;/b&gt;&amp;" in shown, shown


# ── устройства админа ────────────────────────────────────────────────────────

def _admin_event(services):
    _online(services)
    _refuse(services)
    notes = _said(services)
    assert [e.kind for e in notes] == [ev.evt_gateway_config_drift], notes
    assert notes[0].fields["keys"] == ["ADMIN_IPS"], notes[0].fields
    return notes[0]


def _admin_note(services) -> dict:
    """Поля события об устройствах администратора: группы адресов и имена по ним."""
    return _admin_event(services).fields


def test_admin_devices_missing_on_the_gateway_are_named(services, slot):
    """Человек завёл два устройства, шлюз отверг новый список. Адреса без имён
    ему ничего не говорят — строка на устройство с именем и адресом, по
    порядку адресов; заголовок группы во множественном числе."""
    before = services.gwlink_issued_env(slot)["ADMIN_IPS"]
    a = services.add_device(_admin(services).id, "Ноутбук")
    b = services.add_device(_admin(services).id, "Телефон")
    _snap(services, _installed(services, admin_ips=before))
    f = _admin_note(services)
    assert (f["admin_missing"], f["admin_missing_names"]) == ([a.address, b.address], ["Ноутбук", "Телефон"]), f
    assert f["admin_gone"] == [] and f["admin_alien"] == [], "лишних адресов на шлюзе нет, а группа есть"


def test_a_single_missing_admin_device_reads_in_singular(services, slot):
    before = services.gwlink_issued_env(slot)["ADMIN_IPS"]
    a = services.add_device(_admin(services).id, "<i>Ноут</i>")
    _snap(services, _installed(services, admin_ips=before))
    e = _admin_event(services)
    assert (e.fields["admin_missing"], e.fields["admin_missing_names"]) == ([a.address], ["<i>Ноут</i>"])
    assert f" · &lt;i&gt;Ноут&lt;/i&gt; (<code>{a.address}</code>)" in eventto.shown(services, e).splitlines(), (
        "имя устройства задаёт человек: без экранирования Telegram отверг бы сообщение")


def test_a_removed_admin_device_left_on_the_gateway_is_named_from_history(services, slot):
    """Устройство удалено, а шлюз всё ещё пускает его адрес как админский —
    это дыра: адрес достанется следующему устройству любого пользователя. Имя
    удалённого берётся из истории, чтобы человек понял, о чём речь."""
    old = services.add_device(_admin(services).id, "Старый планшет")
    with_old = services.gwlink_issued_env(slot)["ADMIN_IPS"]
    services.remove_device(old.device_id)
    _snap(services, _installed(services, admin_ips=with_old))
    f = _admin_note(services)
    assert (f["admin_gone"], f["admin_gone_names"]) == ([old.address], ["Старый планшет"]), f
    assert f["admin_missing"] == [], "недостающих нет, а группа есть"


def test_a_reused_address_is_named_by_its_latest_history_record(services, slot):
    """Адрес освобождался дважды: сначала его держал «Первый», потом —
    «Второй». На шлюзе он остался от последнего — назвать надо его."""
    admin = _admin(services)
    first = services.add_device(admin.id, "Первый")
    services.remove_device(first.device_id)
    second = services.add_device(admin.id, "Второй")
    assert second.address == first.address, "аллокатор не отдал адрес повторно — сценарий не тот"
    with_second = services.gwlink_issued_env(slot)["ADMIN_IPS"]
    services.remove_device(second.device_id)
    # первая запись — на час раньше: в одну секунду порядок записей не различить
    services.db._connection().execute(
        "UPDATE devices_histories SET archived_at = ? WHERE name = 'Первый'",
        (timeutil.to_iso(timeutil.now() - datetime.timedelta(hours=1)),))
    _snap(services, _installed(services, admin_ips=with_second))
    f = _admin_note(services)
    assert (f["admin_gone"], f["admin_gone_names"]) == ([second.address], ["Второй"]), f


def test_unknown_and_many_addresses_are_listed_whole_from_the_snapshot(services, slot):
    """Адреса, которых нет ни у живых устройств, ни в истории, — строкой с
    одним адресом. Их много: строка расхождения обрезана до 160 знаков, но
    группы строятся по самому снимку — ни один адрес не теряется. Разметка в
    списке со шлюза до сообщения не доходит."""
    mine = services.gwlink_issued_env(slot)["ADMIN_IPS"]
    extra = [f"10.8.1.{n}" for n in range(200, 216)]
    _snap(services, _installed(services, admin_ips=" ".join([mine, *extra, "<b>x</b>"])))
    assert services.gwlink_config_drift_items(slot)[0][3].endswith("…"), "строка не обрезана — сценарий не тот"
    e = _admin_event(services)
    assert (e.fields["admin_gone"], e.fields["admin_gone_names"]) == (extra, [""] * len(extra)), e.fields
    assert "<b>x</b>" not in eventto.shown(services, e), "разметка со шлюза дошла до сообщения"


# ── отбой ────────────────────────────────────────────────────────────────────

def test_a_difference_that_went_away_gets_one_quiet_all_clear(services, slot):
    """Шлюз применил — на нём то же, что выдаёт сервер. После уведомления —
    один отбой, чтобы было видно, что дело закрыто; дальше тишина."""
    _snap(services, _installed(services, lan_subnets="192.168.1.0/24"))
    _online(services)
    _refuse(services)
    assert len(_said(services)) == 1
    _snap(services, _installed(services))
    notes = _said(services)
    assert [(e.kind, e.fields) for e in notes] == [(ev.evt_gateway_config_drift_cleared,
                                                    {"slot": {"id": 1, "name": "NASPi"}})], notes
    assert notes[0].urgency == "normal" and notes[0].role == "admin"
    assert _said(services) == [], "отбой повторился"


def test_no_all_clear_without_a_notification_before_it(services, slot):
    """Расхождение было, но о нём не уведомляли (канал вёз его сам). Сошлось —
    отбой о том, о чём человек не слышал, был бы шумом."""
    _snap(services, _installed(services, lan_subnets="192.168.1.0/24"))
    _online(services)
    assert _said(services) == []
    _snap(services, _installed(services))
    assert _said(services) == [], "отбой без уведомления"


# ── окружение скрипта линка ──────────────────────────────────────────────────

@pytest.mark.parametrize("value, want", [(25, "25"), ("20-30", "20-30"), ("25-35", "25-35")])
def test_the_link_script_gets_the_link_keepalive_from_the_client_config(services, slot, monkeypatch,
                                                                     value, want):
    """Ритм keepalive линка — тот же, что у пиров устройств. Скрипт линка
    читает YAML awk-ом только в двойных кавычках: `keepalive_seconds: 25` без
    них у него пропадал в «25-35». Бот читает YAML целиком и везёт значение
    окружением — иначе линк шёл бы не в том ритме, что пользователи."""
    real = settings.get
    monkeypatch.setattr(settings, "get", lambda k, d=None:
                        value if k == "app.client_config.keepalive_seconds" else real(k, d))
    env = services._slot_env(services.db.gateway(1))
    assert env["LINK_KEEPALIVE"] == want


def test_the_keepalive_the_slot_env_carries_survives_the_link_script(services, slot, monkeypatch):
    """Значение из окружения проходит разбор скрипта линка как есть: если
    скрипт счёл бы его мусором, он молча откатил бы линк к «25-35»."""
    import subprocess
    from pathlib import Path
    real = settings.get
    monkeypatch.setattr(settings, "get", lambda k, d=None:
                        25 if k == "app.client_config.keepalive_seconds" else real(k, d))
    env = services._slot_env(services.db.gateway(1))
    script = (Path(__file__).resolve().parents[2] / "install" / "routing-link-setup.sh").read_text(encoding="utf-8")
    head = script.split('LINK_KEEPALIVE="${LINK_KEEPALIVE', 1)[1].split("\nesac\n", 1)[0]
    prog = '_cfg_keepalive=""\nLINK_KEEPALIVE="${LINK_KEEPALIVE' + head + '\nesac\nprintf "%s" "$LINK_KEEPALIVE"'
    r = subprocess.run([SH, "-c", prog], capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin", "LINK_KEEPALIVE": env["LINK_KEEPALIVE"]})
    assert r.returncode == 0, r.stderr
    assert r.stdout == "25", f"скрипт линка превратил {env['LINK_KEEPALIVE']!r} в {r.stdout!r}"


def test_lan_subnets_take_only_the_three_private_ranges(services, fake_awg, fake_routing,
                                                          make_active_client, monkeypatch):
    """Публичным и служебным (198.18/15, 192.0.2/24 — для is_private они
    «частные») адресам в локальной сети не место. Плюс границы: не уже /30, не
    шире /16 (на шлюз в туннеле приходится /16), не в служебных адресах сервера
    (10.240.0.0/12), без пересечений в одном списке; снятая подсеть уходит из
    таблицы адресов в туннеле, маршрутов настоящих подсетей больше нет."""
    admin = make_active_client(name="Админ", tg_id=ADMIN, device_limit=0)
    pi = services.add_device(admin.id, "NASPi")
    services.db.gateway_add(pi.device_id, "awglink", 443, "10.99.99.0/30", slot_id=1)
    bad = {"8.8.8.0/24": "частная", "198.18.0.0/15": "частная", "192.0.2.0/24": "частная",
           "100.64.0.0/10": "частная", "127.0.0.0/8": "частная", "192.168.1.5/32": "один адрес",
           "10.0.0.0/7": "частная", "10.0.0.0/8": "шире /16", "10.241.3.0/24": "в служебном пространстве сервера AWG"}
    res = services.agent.mark.set_lan_subnets(1, "192.168.1.0/24 " + " ".join(bad))
    assert res["kept"] == ["192.168.1.0/24"]
    reasons = {tok: why for tok, why in res["rejected"]}
    for tok, want in bad.items():
        assert want in reasons.get(tok, ""), (tok, reasons.get(tok))
    res = services.agent.mark.set_lan_subnets(1, "192.168.1.0/24 192.168.0.0/16 172.16.5.0/24")
    assert res["kept"] == ["192.168.1.0/24", "172.16.5.0/24"]
    assert any("пересекается" in why for _t, why in res["rejected"])
    assert "192.168.1.0/24" in fake_routing.lanmap
    services.agent.mark.set_lan_subnets(1, "172.16.5.0/24")
    assert "192.168.1.0/24" not in fake_routing.lanmap and "172.16.5.0/24 : 10.240.5.0/24" in fake_routing.lanmap


# ── временный отказ, устройства других профилей, предел строк ────────────────

def test_an_address_handed_to_another_profile_is_named_as_such_not_as_removed(services, slot, make_active_client):
    """Адрес устройства админа передан другому профилю, а шлюз всё ещё пускает
    его как админский. Это не «удалённое устройство» — оно живо и чужое,
    и подпись обязана сказать именно это."""
    other = make_active_client(name="Гость", tg_id=ADMIN + 1, device_limit=0)
    dev = services.add_device(other.id, "Чужой ноутбук")
    _snap(services, _installed(services, admin_ips=services.gwlink_issued_env(slot)["ADMIN_IPS"] + f" {dev.address}"))
    f = _admin_note(services)
    assert (f["admin_alien"], f["admin_alien_names"]) == ([dev.address], ["Чужой ноутбук"]), f
    assert f["admin_gone"] == [], "живое устройство подписано как удалённое"


def test_a_long_group_is_cut_with_a_tail_count(services, slot):
    """Сорок устройств в группе — сорок строк уведомления, и у больших парков
    текст перерос бы предел сообщения, а подпись набора уже записана: второго
    шанса не было бы. Группа режется, хвост называет остаток."""
    mine = services.gwlink_issued_env(slot)["ADMIN_IPS"]
    extra = [f"10.8.1.{n}" for n in range(100, 125)]
    _snap(services, _installed(services, admin_ips=" ".join([mine, *extra])))
    e = _admin_event(services)
    assert e.fields["admin_gone"] == extra, "группа в событии — целиком, режет шаблон"
    lines = eventto.shown(services, e).splitlines()
    assert lines[-21:-1] == [f" · <code>{a}</code>" for a in extra[:20]] and lines[-1].endswith(" 5"), lines


def test_the_notification_signature_sees_the_whole_list_not_its_first_160_characters(services, slot):
    """Двадцать устройств: строка расхождения обрезана, и два разных списка
    совпадали бы в первых 160 знаках. Подпись набора считается по полным
    значениям — новое устройство после отказа даёт новое уведомление."""
    admin = _admin(services)
    for n in range(19):
        services.add_device(admin.id, f"Устройство {n}")
    _snap(services, _installed(services, admin_ips="10.8.1.250"))
    _online(services)
    _refuse(services)
    assert len(_said(services)) == 1
    services.add_device(admin.id, "Ещё одно")
    _refuse(services)                                    # отказ и на новый набор
    assert services.gwlink_config_drift_items(slot)[0][2].endswith("…"), "строка не обрезана — сценарий не тот"
    assert len(_said(services)) == 1, "новый список устройств сошёл за прежний"


# ── агент с документом конфигурации (cfg1) ───────────────────────────────────
# Документ везёт и подсети соседей, и конфиг линка: человеку пишем только об
# отказе шлюза применить ТЕКУЩИЙ документ. Конфиг линка здесь не собирается
# (источника на тестовой машине нет) — его сборка проверена отдельно.

@pytest.fixture()
def cfg1(services, slot, monkeypatch):
    """Шлюз на связи с агентом, который принимает документ; конфиг линка —
    подменён пустым."""
    monkeypatch.setattr(services, "gwcfg_link_conf", lambda gw, env: "")
    services.gwlink_session_opened(1, "3.3.0", 2, ["cfg1"])
    return slot


def _snap_cfg(services, bundle: dict, **over) -> None:
    """Снимок агента с полем cfg: отпечатки — как у желаемого, с правками."""
    doc = services.gwcfg_doc(services.db.gateway(1))
    services.gwlink_snapshot_in(1, {"bundle": bundle, "cfg": {"gen": doc["gen"], **doc["prints"], **over},
                                    "agent_version": "3.3.0", "rev": 1}, 1, True)


def _cfg_refuse(services, failed: dict, *, digest: str | None = None, **extra) -> None:
    doc = services.gwcfg_doc(services.db.gateway(1))
    chan(services).cfg.ack_in(1, {"gen": doc["gen"], "hash": doc["hash"] if digest is None else digest,
                              "applied": [], "failed": failed, **extra})


def test_a_cfg1_refusal_of_the_current_document_is_notified_once(services, cfg1):
    """Шлюз с документом отверг текущий документ — расхождение пережило
    доставку, и канал его сам не закроет. Одно уведомление: что разошлось и
    почему шлюз не применил (экранировано — причина с чужой машины)."""
    _snap_cfg(services, _installed(services, lan_subnets="192.168.1.0/24"), env="0" * 16)
    _cfg_refuse(services, {"env": "dnsmasq <b>не</b> поднялся", "link": "dnsmasq <b>не</b> поднялся"})
    notes = _said(services)
    assert [e.kind for e in notes] == [ev.evt_gateway_config_drift], notes
    f = notes[0].fields
    assert f["keys"] == ["LAN_SUBNETS", "link"], f
    assert (f["server"][0], f["gateway"][0]) == ("192.168.68.0/24", "192.168.1.0/24"), f
    assert f["reason"].startswith("dnsmasq <b>не</b> поднялся"), f
    assert _said(services) == [], "тот же отказ — второе уведомление"


def test_a_cfg1_gateway_without_a_refusal_is_silent_whatever_drifts(services, cfg1):
    """Без отказа молчим даже при расхождении — и подсетей соседей тоже: агенту
    с документом их везёт канал, а не файл. Ответ «применено» — тоже тишина:
    снимок вот-вот догонит."""
    _snap_cfg(services, _installed(services, lan_subnets="192.168.1.0/24", peer_lan_nets="192.168.2.0/24",
                                   admin_ips="10.8.1.250"), env="0" * 16)
    assert services.gwlink_config_drift_items(cfg1), "сценарий без расхождения ничего не проверяет"
    assert _said(services) == [], "агенту с документом пришло уведомление без отказа"
    doc = services.gwcfg_doc(services.db.gateway(1))
    chan(services).cfg.ack_in(1, {"gen": doc["gen"], "hash": doc["hash"], "applied": ["env"]})
    assert _said(services) == [], "шлюз ответил «применено», а бот шлёт уведомление"


def test_a_cfg1_refusal_of_a_previous_document_is_not_notified(services, cfg1):
    """Шлюз отверг прежний документ, человек уже поправил подсети на ВПС.
    Старый отказ — не про новый документ: «не применил» сейчас было бы ложью."""
    _cfg_refuse(services, {"env": "exit 1"})
    services.agent.mark.set_lan_subnets(1, "192.168.70.0/24")
    _snap_cfg(services, _installed(services, lan_subnets="192.168.68.0/24"), env="0" * 16)
    assert _said(services) == [], "отказ на прежний документ сошёл за отказ на текущий"
    _cfg_refuse(services, {"env": "exit 1"})
    assert len(_said(services)) == 1, "проверка выше ничего не доказывала"


def test_a_refused_link_is_named_in_the_head_without_values(services, cfg1):
    """Шлюз отверг только конфиг линка. У конфига нет «значений у сервера и на
    шлюзе» — он назван в заголовке, а строк расхождения подсетей нет: их
    шлюз не отвергал."""
    _snap_cfg(services, _installed(services, lan_subnets="192.168.1.0/24"), link="0" * 16)
    _cfg_refuse(services, {"link": "AllowedIPs: 172.16.0.0/12 шире /16"})
    notes = _said(services)
    assert [e.kind for e in notes] == [ev.evt_gateway_config_drift], notes
    f = notes[0].fields
    assert f["keys"] == ["link"] and f["reason"] == "AllowedIPs: 172.16.0.0/12 шире /16", f
    assert len(eventto.shown(services, notes[0]).splitlines()) == 2, "лишние строки у конфига линка"


def test_a_whole_document_refused_names_what_drifts(services, cfg1):
    """Документ не прошёл проверку целиком (`*`): расходящиеся значения названы
    все, причина — второй строкой."""
    _snap_cfg(services, _installed(services, resolver="1.1.1.1"), env="0" * 16)
    _cfg_refuse(services, {"*": "PEER_LAN_NETS: 172.16.0.0/12 — префикс вне /16–/30"})
    notes = _said(services)
    assert [e.kind for e in notes] == [ev.evt_gateway_config_drift] and "RESOLVER" in notes[0].fields["keys"], notes
    assert notes[0].fields["reason"].startswith("PEER_LAN_NETS")


def test_a_cfg1_temporary_refusal_is_not_a_refusal(services, cfg1):
    """Агент отвечает «повтори» (юнит обвязки ещё работал) с причиной в
    failed — так его собирает сам агент. Сервер повторит документ сам; ни
    уведомления «не применил», ни отказа в карточке: отката не было."""
    from awgbot.domain import gwcfg
    _snap_cfg(services, _installed(services, lan_subnets="192.168.1.0/24"), env="0" * 16)
    doc = services.gwcfg_doc(services.db.gateway(1))
    chan(services).cfg.ack_in(1, gwcfg.ack_build(doc["gen"], doc["hash"], retry=True,
                                             failed={"env": "юнит обвязки ещё работает"}))
    assert _said(services) == [], "временный отказ агента принят за настоящий"
    card = chan(services).cfg.card(services.db.gateway(1), services.gwlink_snapshot(1))
    assert card["failed"] == {}, "карточка покажет «не применил — вернул прежнюю» на «повтори»"


def test_a_cfg1_notification_carries_no_file_button(services, cfg1):
    """Кнопки «📤 Конфигурация» под уведомлением нет: файла перевыпуска
    больше нет, а кнопка звала бы перевыпускать то, что канал уже пытался
    довезти."""
    _snap_cfg(services, _installed(services, lan_subnets="192.168.1.0/24"), env="0" * 16)
    _cfg_refuse(services, {"env": "exit 1"})
    notes = _said(services)
    assert [e.kind for e in notes] == [ev.evt_gateway_config_drift]
    assert not notes[0].actions, f"кнопка файла под уведомлением: {notes[0].actions}"


def test_a_refused_link_alone_is_notified_too(services, cfg1, monkeypatch):
    """Сменили keepalive пользователей — меняется только конфиг линка, окружение
    обвязки совпадает. Шлюз отверг конфиг линка: это отказ на текущий
    документ, и о нём должно прийти уведомление, как об отказе в env, —
    иначе человек узнает о нём, только открыв карточку."""
    _snap_cfg(services, _installed(services), link="0" * 16)
    assert not services.gwlink_config_drift_items(cfg1), "сценарий — без расхождения окружения"
    _cfg_refuse(services, {"link": "проба линка не прошла — вернул прежний"})
    notes = _said(services)
    assert [e.kind for e in notes] == [ev.evt_gateway_config_drift], "отказ применить конфиг линка прошёл без уведомления"
    assert notes[0].fields["reason"].startswith("проба линка не прошла")


# ── хвост группы — ссылкой на экран со всем расхождением ─────────────────────
# Группа устройств админа в уведомлении режется на 20 строк; хвост «и ещё N»
# — ссылка list-drift-<слот>. Событие доставляет интерфейс Telegram, и там
# ссылка получает метку «-n»: экран откроется новым сообщением внизу чата, а
# не на месте меню где-то выше. Экран собирается из того же снимка заново —
# без обрезки значений и без предела строк в группе.

def _many_removed(services, slot, n: int = 25) -> list[str]:
    mine = services.gwlink_issued_env(slot)["ADMIN_IPS"]
    extra = [f"10.8.1.{a}" for a in range(100, 100 + n)]
    _snap(services, _installed(services, admin_ips=" ".join([mine, *extra])))
    return extra


async def test_the_tail_of_a_long_group_links_to_the_whole_drift_and_gets_the_new_mark_on_sending(
        services, slot, fake_bot):
    """Хвост «и ещё 5» — ссылка на экран расхождения слота; в чат она уходит
    с меткой «-n» один раз, имя шлюза в шапке — тоже. Без ссылки человек
    знал бы, что адресов больше, и не мог бы их увидеть нигде."""
    services.bot_username = "awgtestbot"
    _many_removed(services, slot)
    _online(services)
    _refuse(services)
    eventkit.take(services)
    assert services.gw_bundle_drift_notes() == []
    tail = eventto.shown(services, eventkit.queued(services, ev.evt_gateway_config_drift)[0]).splitlines()[-1]
    assert tail == ' · … <a href="https://t.me/awgtestbot?start=list-drift-1">и ещё 5</a>', tail
    await eventkit.deliver(services, fake_bot)
    sent = [r for r in fake_bot.records if r[0] == "send_message"]
    assert len(sent) == 1, fake_bot.records
    out = sent[0][2]
    assert 'start=list-drift-1-n">и ещё 5</a>' in out, out.splitlines()[-1]
    assert 'start=gw-1-n">NASPi</a>' in out.splitlines()[0], out.splitlines()[0]
    assert "-n-n" not in out, "метка дописана дважды"


def test_without_the_bot_name_the_tail_stays_text(services, slot):
    """Первые секунды после старта имени бота ещё нет — хвост текстом, как
    раньше, а не битая ссылка."""
    services.bot_username = ""
    _many_removed(services, slot)
    tail = eventto.shown(services, _admin_event(services)).splitlines()[-1]
    assert "href" not in tail and tail.endswith(" 5"), tail


def test_the_whole_drift_view_lists_every_address_and_uncut_values(services, slot):
    """Экран «весь список» расхождения: все 25 адресов группы, а не 20; строка
    значения подсетей соседей — целиком, без обрезки «…» в 160 знаков, и
    совпадает с расхождением, собранным без обрезки."""
    from awgbot.domain.services.gwchannel import drift_lines
    extra = _many_removed(services, slot)
    long_peers = " ".join(f"192.168.{n}.0/24" for n in range(100, 130))
    got = services.gwlink_snapshot(1)["bundle"]
    _snap(services, {**got, "peer_lan_nets": long_peers})
    cut = services.gwlink_config_drift_items(slot)
    whole = services.gwlink_config_drift_items(slot, cut=False)
    assert any(t.endswith("…") for _k, _h, _m, t in cut), "значение не обрезано — сценарий не тот"
    view = services.gw_drift_view(1)
    assert view["name"] == "NASPi" and view["n"] == len(whole) == 2, view["n"]
    lines = view["lines"]
    want = drift_lines([x for x in whole if x[0] != "ADMIN_IPS"], html=True)
    assert want[0] in lines and "…" not in want[0] and "192.168.129.0/24" in want[0], (
        "строка значения на экране обрезана или не та")
    i = lines.index("На шлюзе как устройства администратора помечены удалённые устройства:")
    assert lines[i + 1:i + 1 + len(extra)] == [f" · <code>{a}</code>" for a in extra], lines[i:]
    assert not any("и ещё" in x for x in lines), "на экране всего списка — снова хвост"


def test_the_whole_drift_view_of_a_settled_slot_is_empty_and_of_a_removed_slot_fails(services, slot):
    """Шлюз догнал — расхождений сейчас нет (экран скажет это словами); слот
    снят — ошибка сервиса, экран покажет «🛰 Выбранный шлюз снят»."""
    from awgbot.domain.services import ServiceError
    _snap(services, _installed(services))
    assert services.gw_drift_view(1) == {"name": "NASPi", "lines": [], "n": 0}
    with pytest.raises(ServiceError):
        services.gw_drift_view(9)
