"""Поле `cfg` снимка (`gw.cfg.prints` → `snapshot.CfgPrints`): поколение последнего применённого документа и
отпечатки разделов по стоящему — функциями провода `wire/gwchan/prints.py`.

Цена ошибки: отпечаток, посчитанный не по тому, что стоит, — сервер шлёт документ на каждом снимке (бесконечная
доставка) либо молча считает доехавшим то, чего на шлюзе нет; заглушка с непустым отпечатком — сервер вечно видит
расхождение почты у шлюза без ящика.
"""
from __future__ import annotations

from awgbot.agent.wire.gwchan import doc, prints

from ._make import ADMIN, ENV, STANDING_UPLINK, document, draft_of, env_fact, link_conf, mail


def test_the_prints_describe_what_stands_on_the_gateway(rig):
    s = rig.scene
    s.box = draft_of(mail())
    got = rig.api.prints(env_fact(rig.scene.env), rig.scene.gwhost.plumbing()).prints
    assert got.get("env") == prints.env_print(ENV), got
    assert got.get("link") == prints.link_print(link_conf()), got
    assert got.get("uplink") == prints.uplink_print(STANDING_UPLINK), got
    assert got.get("mail") == prints.mail_print(mail()), got
    assert got.get("admin") == prints.admin_print(ADMIN), got


def test_a_missing_uplink_has_an_empty_print_and_no_mailbox_has_the_print_of_no_mailbox(rig):
    """Аплинка нет — пусто; ящика нет — отпечаток «ящика нет», тот же, что у раздела сервера без ящика: иначе
    сервер без ящика слал бы раздел без конца."""
    rig.scene.box = None
    rig.scene.up = None
    got = rig.api.prints(env_fact(rig.scene.env), rig.scene.gwhost.plumbing()).prints
    assert got.get("mail") == prints.mail_print(doc.NO_MAIL) and got.get("uplink", None) == "", got


def test_the_watch_print_is_that_of_the_working_settings(rig):
    rig.scene.watch["resource_alerts.thresholds_percent.cpu"] = 93
    got = rig.api.prints(env_fact(rig.scene.env), rig.scene.gwhost.plumbing()).prints
    assert got.get("watch") == prints.watch_print(rig.scene.watch), got
    assert got.get("watch") != prints.watch_print({**rig.scene.watch, "resource_alerts.thresholds_percent.cpu": 80})


def test_the_generation_is_the_last_applied_document(rig):
    assert rig.api.prints(env_fact(rig.scene.env), rig.scene.gwhost.plumbing()).gen == 0
    rig.send(document(gen=14, server=doc.ServerSec(name="srv-one")))
    got = rig.api.prints(env_fact(rig.scene.env), rig.scene.gwhost.plumbing())
    assert got.gen == 14 and got.prints.get("server") == prints.server_print("srv-one"), got


def test_after_an_applied_document_the_prints_match_the_server_prints(rig):
    """То, что применено, отпечатком совпадает с тем, что сервер считает своим: иначе документ уезжал бы снова."""
    rig.scene.box = None
    d = document(gen=3, server=doc.ServerSec(name="srv-one"), link=doc.LinkConf(conf=link_conf("vpn2.example.org:51821")),
                 mail=mail())
    rig.send(d)
    got = rig.api.prints(env_fact(rig.scene.env), rig.scene.gwhost.plumbing()).prints
    for name in ("server", "env", "link", "mail"):
        want = {"server": prints.server_print("srv-one"), "env": prints.env_print(ENV),
                "link": prints.link_print(link_conf("vpn2.example.org:51821")), "mail": prints.mail_print(mail())}[name]
        assert got.get(name) == want, f"{name}: {got.get(name)} ≠ {want}"


def test_a_failed_host_read_is_not_a_stub(rig):
    """Конфиг линка не прочитан (обход `gw.host` не прочитал его — `Plumbing.link_print` «не узнать») — «не узнать»,
    а не «линка нет»: раздел не назван; пустой отпечаток заглушки — ложь серверу."""
    rig.scene.link_read = False
    got = rig.api.prints(env_fact(rig.scene.env), rig.scene.gwhost.plumbing()).prints
    assert "link" not in got, f"непрочитанный линк назван отпечатком {got.get('link')!r}"


def test_the_prints_do_not_read_the_secret_link_conf(rig):
    """Снимок собирается на каждом поводе: отпечаток линка — несекретным полем обхода, конфиг с ключами по проводу
    агент ↔ служба хоста ради него не ходит."""
    before = len(rig.scene.gwhost.calls_of("link_conf"))
    for _ in range(3):
        got = rig.api.prints(env_fact(rig.scene.env), rig.scene.gwhost.plumbing()).prints
    assert len(rig.scene.gwhost.calls_of("link_conf")) == before, "отпечатки снимка читают секретный конфиг линка"
    assert got.get("link") == prints.link_print(link_conf())


def test_no_link_conf_is_an_empty_link_print(rig):
    rig.scene.link_text = ""
    got = rig.api.prints(env_fact(rig.scene.env), rig.scene.gwhost.plumbing()).prints
    assert got.get("link", None) == "", got


def test_the_prints_read_nothing_from_the_host(rig):
    """Снимок собирается на каждом поводе: строки юнита даёт вызывающий, отпечаток аплинка — факт обхода; живых
    чтений `gw.host` (строк юнита, стоящего аплинка) у отпечатков нет; факты такта — те, что прочитал вызывающий."""
    g = rig.scene.gwhost
    plumbing = g.plumbing()
    before = {op: len(g.calls_of(op)) for op in ("env", "uplink_conf", "link_conf", "plumbing")}
    got = rig.api.prints(env_fact(rig.scene.env), plumbing).prints
    assert {op: len(g.calls_of(op)) for op in before} == before, "отпечатки снимка читают gw.host живьём"
    assert got.get("uplink") == prints.uplink_print(STANDING_UPLINK) and got.get("env") == prints.env_print(ENV)


def test_unread_unit_lines_do_not_name_the_env_section(rig):
    got = rig.api.prints(None, rig.scene.gwhost.plumbing()).prints
    assert "env" not in got, f"непрочитанные строки юнита названы отпечатком {got.get('env')!r}"
    assert got.get("link") == prints.link_print(link_conf())


def test_an_uplink_the_tick_did_not_read_is_not_named(rig):
    rig.scene.uplink_read = False
    got = rig.api.prints(env_fact(rig.scene.env), rig.scene.gwhost.plumbing()).prints
    assert "uplink" not in got, f"непрочитанный аплинк назван отпечатком {got.get('uplink')!r}"
