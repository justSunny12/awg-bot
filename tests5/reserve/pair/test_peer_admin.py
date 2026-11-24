"""Администратор второго сервера (`PeerAdmin`, автомат `peer_admin`): описатель из конверта сопряжения и из `st`,
«оба сервера ведёт один человек», совпадение с чужим участником, срыв; строки `peer_admin.T01`, `T02`, `T04`,
`T05`, `T06`, `T07`, `T08`, `T11`."""
from __future__ import annotations

from ._make import (MY_DESC, PEER_DESC, PEER_SUBJECT, PEER_SUBJECT2, SID, Rig, link_inviter, make,
                    peer_st, subjects)

NEW_DESC = ({"p": "telegram", "s": PEER_SUBJECT2},)
SAME_PERSON = ({"p": "telegram", "s": PEER_SUBJECT}, {"p": "telegram", "s": PEER_SUBJECT2})


def _puts(rig: Rig) -> list[list[str]]:
    return [subjects(c["bindings"]) for c in rig.identity.calls_of("peer_admin_put")]


def _named(rig: Rig) -> list[str]:
    return subjects(rig.peer_admin.named())


def test_pairing_names_the_admin_of_the_other_server_without_a_word(inviter: Rig):
    """Цена ошибки: администратор второго сервера без роли — после переезда он не управляет своими пользователями;
    либо «администратор второго сервера сменился» приходит на первой же паре."""
    link_inviter(inviter)
    assert _named(inviter) == [PEER_SUBJECT]
    view = inviter.admin_view()
    assert (view.named, view.same, view.clash) == (True, False, False)
    assert inviter.events.of("evt_reservePair_admin_changed") == []
    assert inviter.fired("T01", "peer_admin")


def test_a_pairing_without_an_admin_names_nobody(inviter: Rig):
    """Цена ошибки: пустой описатель назначает роль кому-то по умолчанию."""
    link_inviter(inviter, admin=())
    assert inviter.store.peer() is not None, "пара не встала из-за пустого описателя"
    assert _named(inviter) == [] and inviter.admin_view().named is False
    assert inviter.fired("T02", "peer_admin"), f"не по строке T02: {inviter.rules('peer_admin')}"


def test_a_pairing_whose_admin_is_bound_elsewhere_still_pairs_without_the_role(inviter: Rig):
    """Цена ошибки: совпадение описателя с двумя участниками здесь срывает всю пару (или даёт роль не тому)."""
    inviter.identity.reset("peer_admin_put").refuse("peer_admin_put", "failed",
                                                    {"why": "bound_elsewhere", "participant": 5})
    link_inviter(inviter)
    assert inviter.store.peer() is not None and inviter.pair_view().state == "linked"
    assert inviter.admin_view().named is False


def test_one_person_on_both_servers_is_seen(tmp_path):
    """Цена ошибки: администратор, ведущий оба сервера, получает двойные уведомления как «чужой»."""
    rig = make(tmp_path, role="inviter")
    link_inviter(rig, admin=MY_DESC)
    assert rig.admin_view().same is True


def test_a_new_admin_in_st_rebinds_and_is_told_once(inviter: Rig):
    """Цена ошибки: второй сервер сменил администратора, а роль у прежнего человека — он управляет чужими
    пользователями; либо о смене говорят на каждом `st`."""
    link_inviter(inviter)
    inviter.peer_admin.st_in(peer_st(admin=NEW_DESC))
    inviter.peer_admin.st_in(peer_st(admin=NEW_DESC))
    assert _puts(inviter)[-1] == [PEER_SUBJECT2] and _named(inviter) == [PEER_SUBJECT2]
    assert len(_puts(inviter)) == 2, "тот же описатель применялся снова"
    changed = inviter.events.of("evt_reservePair_admin_changed")
    assert len(changed) == 1 and changed[0].fields.get("peer") == "Beta"
    assert inviter.fired("T04", "peer_admin"), f"не по строке T04: {inviter.rules('peer_admin')}"


def test_the_same_person_with_another_binding_is_no_change_of_person(inviter: Rig):
    """Цена ошибки: администратор второго сервера добавил второй аккаунт — здесь говорят «администратор сменился»."""
    link_inviter(inviter)
    inviter.peer_admin.st_in(peer_st(admin=SAME_PERSON))
    assert _puts(inviter)[-1] == [PEER_SUBJECT, PEER_SUBJECT2]
    assert inviter.events.of("evt_reservePair_admin_changed") == []


def test_the_same_descriptor_changes_nothing(inviter: Rig):
    """Цена ошибки: каждое `st` переписывает роль — лишние записи и сброс отметок «диалог открыт»."""
    link_inviter(inviter)
    before = len(_puts(inviter))
    inviter.peer_admin.st_in(peer_st(admin=PEER_DESC))
    assert len(_puts(inviter)) == before and inviter.events.of("evt_reservePair_admin_changed") == []


def test_in_following_the_change_waits_for_the_epoch(inviter: Rig):
    """Цена ошибки: следующий журнал сервер переписывает роль сам — решения эпохи пишет второй сервер, и две базы
    расходятся."""
    link_inviter(inviter)
    before = len(_puts(inviter))
    inviter.view_put("jrn_meta", role="following", holder="peer")
    inviter.peer_admin.st_in(peer_st(admin=NEW_DESC))
    assert len(_puts(inviter)) == before and _named(inviter) == [PEER_SUBJECT], "роль сменена в следовании"
    inviter.view_put("jrn_meta", role="holder", holder="self")
    inviter.peer_admin.st_in(peer_st(admin=NEW_DESC))
    assert _named(inviter) == [PEER_SUBJECT2], "после возврата эпохи смена не применилась"


def test_bindings_of_two_people_here_change_nothing_and_are_told_once_per_value(inviter: Rig):
    """Цена ошибки: описатель, совпавший с чужим участником, отдаёт ему роль — или «совпадение» приходит на
    каждом `st`."""
    link_inviter(inviter)
    inviter.identity.reset("peer_admin_put").refuse("peer_admin_put", "failed",
                                                    {"why": "bound_elsewhere", "participant": 7})
    inviter.peer_admin.st_in(peer_st(admin=NEW_DESC))
    inviter.peer_admin.st_in(peer_st(admin=NEW_DESC))
    assert inviter.admin_view().clash is True and _named(inviter) == [PEER_SUBJECT]
    clash = inviter.events.of("evt_reservePair_admin_clash")
    assert len(clash) == 1 and clash[0].fields.get("peer") == "Beta"
    assert inviter.fired("T05", "peer_admin"), f"не по строке T05: {inviter.rules('peer_admin')}"


def test_too_many_bindings_is_not_a_clash_word(inviter: Rig):
    """Цена ошибки: сверх предела привязок говорится как «совпадение с другим человеком» — ищут двойника."""
    link_inviter(inviter)
    inviter.identity.reset("peer_admin_put").refuse("peer_admin_put", "failed", {"why": "bindings_full"})
    inviter.peer_admin.st_in(peer_st(admin=NEW_DESC))
    assert inviter.events.of("evt_reservePair_admin_clash") == []
    assert _named(inviter) == [PEER_SUBJECT]


def test_the_clash_resolved_here_applies_at_the_next_st(inviter: Rig):
    """Цена ошибки: после того как совпадение разобрали, описатель так и не применяется (или отметка остаётся)."""
    link_inviter(inviter)
    inviter.identity.reset("peer_admin_put").refuse("peer_admin_put", "failed",
                                                    {"why": "bound_elsewhere", "participant": 7})
    inviter.peer_admin.st_in(peer_st(admin=NEW_DESC))
    inviter.identity.reset("peer_admin_put").answer_with("peer_admin_put", lambda bindings: None)
    inviter.peer_admin.st_in(peer_st(admin=NEW_DESC))
    assert inviter.admin_view().clash is False and _named(inviter) == [PEER_SUBJECT2]
    assert len(inviter.events.of("evt_reservePair_admin_changed")) == 1
    assert inviter.fired("T06", "peer_admin"), f"не по строке T06: {inviter.rules('peer_admin')}"


def test_a_failed_put_changes_nothing_and_the_next_st_repeats(inviter: Rig):
    """Цена ошибки: срыв записи роли оставляет полузаписанное состояние, а следующее `st` смену уже не видит."""
    link_inviter(inviter)
    inviter.identity.reset("peer_admin_put").raises("peer_admin_put", RuntimeError("DUMMY identity down"))
    try:
        inviter.peer_admin.st_in(peer_st(admin=NEW_DESC))
    except RuntimeError:
        pass
    assert _named(inviter) == [PEER_SUBJECT] and inviter.admin_view().clash is False
    assert inviter.events.of("evt_reservePair_admin_changed") == []
    inviter.identity.reset("peer_admin_put").answer_with("peer_admin_put", lambda bindings: None)
    inviter.peer_admin.st_in(peer_st(admin=NEW_DESC))
    assert _named(inviter) == [PEER_SUBJECT2], "следующее st не повторило смену"


def test_st_through_word_in_reaches_the_admin_too(inviter: Rig):
    """Цена ошибки: сеанс передаёт `st` только автомату `pair` — смена администратора второго сервера не доходит."""
    link_inviter(inviter)
    inviter.pairing.word_in(peer_st(admin=NEW_DESC), sid=SID)
    assert _named(inviter) == [PEER_SUBJECT2]


def test_an_st_without_a_descriptor_leaves_the_named_admin(inviter: Rig):
    """Цена ошибки: вторая сторона на время осталась без администратора (отвязал Telegram) — здесь роль снята, и
    после переезда ему нечем управлять своими пользователями."""
    link_inviter(inviter)
    before = len(_puts(inviter))
    inviter.peer_admin.st_in(peer_st(admin=()))
    inviter.pairing.word_in(peer_st(admin=()), sid=SID)
    assert len(_puts(inviter)) == before, "пустой описатель дошёл до роли"
    assert _named(inviter) == [PEER_SUBJECT] and inviter.admin_view().named is True
    assert inviter.events.of("evt_reservePair_admin_changed") == []


def test_a_named_row_left_without_a_pair_names_nobody(inviter: Rig):
    """Цена ошибки: строка администратора пережила строку пары (база поднята из копии) — роль отдаётся человеку
    сервера, с которым пары нет."""
    link_inviter(inviter)
    with inviter.kernel.tx(immediate=True, owner="reserve") as cur:
        inviter.store.peer_drop(cur)
    assert _named(inviter) == []


def test_no_pair_names_nobody(inviter: Rig):
    """Цена ошибки: порт `identity.PeerNamed` без пары отдаёт прежние привязки — роль возвращается удалённому."""
    assert _named(inviter) == []
    inviter.peer_admin.st_in(peer_st(admin=NEW_DESC))
    assert _named(inviter) == [] and inviter.identity.calls_of("peer_admin_put") == []
