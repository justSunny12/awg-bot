"""Исполнение порта `notify.eventq.Presence`: два положения шлюза (своего канала нет — до /start или бот не работает;
свой канал).

Очередь спрашивает порт при каждом выпуске: без своего канала события ждут, а «после доставки» серий исполняется при
выпуске; со своим каналом — по доставке.

Цена ошибки: выключенный адаптер принят за свой канал — серии «взводятся» доставкой, которой не будет, и тревога
выпускается каждым тактом; отметка прежнего бота принята за открытый диалог — то же после смены бота; ответ порта,
который ходит в сеть, — каждый выпуск события ждёт сеть.
"""
from __future__ import annotations

from ._make import BOT, OTHER_BOT, mon_stand, presence


def test_with_the_adapter_off_there_is_no_own_channel_even_with_the_old_mark(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.seen_by = f"telegram:{BOT}"
    scene.bot_on = False
    assert presence(st).own() is False


def test_with_a_bot_and_the_dialog_open_it_is_the_own_channel(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.seen_by = f"telegram:{BOT}"
    p = presence(st)
    assert p.own() is True


def test_with_a_bot_before_start_neither(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.seen_by = None
    assert presence(st).own() is False


def test_a_mark_of_the_previous_bot_does_not_open_the_dialog(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.seen_by = f"telegram:{OTHER_BOT}"
    assert presence(st).own() is False


def test_the_answer_follows_the_adapter_and_the_mark_on_every_ask(tmp_path):
    st, scene = mon_stand(tmp_path)
    p = presence(st)
    scene.seen_by = None
    assert p.own() is False
    scene.seen_by = f"telegram:{BOT}"
    assert p.own() is True, "порт ответил запомненным, а не нынешним"
    scene.bot_on = False
    assert p.own() is False


def test_no_admin_yet_is_no_own_channel(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.identity.reset("admin").answer("admin", None)
    assert presence(st).own() is False


def test_the_port_answers_without_the_network_and_the_host(tmp_path):
    st, scene = mon_stand(tmp_path)
    p = presence(st)
    p.own()
    assert scene.net.rounds() == 0 and scene.host.ops() == []
    assert not set(scene.ops()) & {"gw.host.probe", "health.hardware"}, "порт пошёл к хосту"
    assert set(scene.ops()) <= {"channels.telegram.adapter", "identity.admin"}
