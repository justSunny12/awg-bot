"""Исполнение порта `notify.eventq.Presence`: три положения шлюза (без бота; с ботом до /start; свой канал).

Очередь спрашивает порт при каждом выпуске: у шлюза без бота критичное уходит письмом, прочее — строкой журнала;
до /start события ждут, а «после доставки» серий исполняется при выпуске; со своим каналом — по доставке.

Цена ошибки: шлюз без бота принят за шлюз с ботом — тревога о мёртвом линке ждёт подписчика, которого нет, и письмо
не уходит; свой канал принят за «без бота» — администратор с ботом получает письма вместо сообщений и теряет
несрочное; отметка прежнего бота принята за открытый диалог — после смены бота серии «взводятся» доставкой,
которой не будет; ответ порта, который ходит в сеть, — каждый выпуск события ждёт сеть.
"""
from __future__ import annotations

from ._make import BOT, OTHER_BOT, mon_stand, presence


def test_without_a_bot_the_interface_is_absent(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.bot_on = False
    p = presence(st)
    assert (p.absent(), p.own()) == (True, False)


def test_with_a_bot_and_the_dialog_open_it_is_the_own_channel(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.seen_by = f"telegram:{BOT}"
    p = presence(st)
    assert (p.absent(), p.own()) == (False, True)


def test_with_a_bot_before_start_neither(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.seen_by = None
    p = presence(st)
    assert (p.absent(), p.own()) == (False, False)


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
    assert (p.absent(), p.own()) == (True, False)


def test_no_admin_yet_is_no_own_channel(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.identity.reset("admin").answer("admin", None)
    p = presence(st)
    assert (p.absent(), p.own()) == (False, False)


def test_the_port_answers_without_the_network_and_the_host(tmp_path):
    st, scene = mon_stand(tmp_path)
    p = presence(st)
    p.own()
    p.absent()
    assert scene.net.rounds() == 0 and scene.host.ops() == []
    assert not set(scene.ops()) & {"gw.host.probe", "health.hardware"}, "порт пошёл к хосту"
    assert set(scene.ops()) <= {"channels.telegram.adapter", "identity.admin"}
