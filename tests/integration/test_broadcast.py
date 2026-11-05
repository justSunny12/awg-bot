"""Броадкаст: адресаты (дедуп пользователь+друг, исключение админа, только активные
друзья), отчёт доставки, счётчик успех/провал."""

from awgbot.bot import notifier


def test_recipients_dedup_and_exclude_admin(services, make_active_client):
    import awgbot.common.config as cfg
    # админ (tg == ADMIN_ID) + два пользователя; служебный пользователь tg=None не в счёт
    make_active_client(name="admin", tg_id=cfg.ADMIN_ID)
    make_active_client(name="c2", tg_id=2002)
    make_active_client(name="c3", tg_id=2003)
    everyone = [c.id for c in services.db.list_clients()]
    ids = services.db.broadcast_recipients_for_clients(everyone, exclude_tg_id=cfg.ADMIN_ID)
    assert cfg.ADMIN_ID not in ids            # админ исключён
    assert set(ids) == {2002, 2003}           # только реальные пользователи, без служебного


async def test_broadcast_counts_ok_and_failed():
    sent = []

    class Bot:
        async def send_message(self, tg_id, text, **kw):
            if tg_id == 99:
                raise RuntimeError("blocked")
            sent.append(tg_id)

    ok, failed = await notifier.broadcast(Bot(), [1, 2, 99, 3], "привет")
    assert ok == 3 and failed == [99]
    assert sent == [1, 2, 3]


async def test_broadcast_empty_list():
    class Bot:
        async def send_message(self, *a, **k): raise AssertionError("не должно зваться")
    ok, failed = await notifier.broadcast(Bot(), [], "x")
    assert ok == 0 and failed == []


async def test_broadcast_pacing_and_order_preserved():
    """Порядок доставки сохранён, все не-нулевые адресаты обойдены."""
    seen = []

    class Bot:
        async def send_message(self, tg_id, text, **kw):
            seen.append(tg_id)

    ok, failed = await notifier.broadcast(Bot(), [5, 0, 7, None, 9], "x")
    assert seen == [5, 7, 9]          # 0/None пропущены
    assert ok == 3 and failed == []


# ── адресаты объявления по набору профилей ───────────────────────────────────────

def test_client_recipients_include_owner_and_active_friends(services, make_active_client):
    """Друзья входят потому, что устройство у них от ЭТОГО профиля.

    Объявление вида «профиль ставится на паузу» касается их напрямую, а узнать
    иначе им неоткуда: владелец пересказывать не обязан.
    """
    import awgbot.common.config as cfg
    c = make_active_client(name="c1", tg_id=3001)
    dc = services.add_device(c.id, "Телефон")
    code = services.make_device_friendly(dc.device_id)
    services.activate_friend(code, tg_id=3099)

    ids = services.db.broadcast_recipients_for_clients([c.id], exclude_tg_id=cfg.ADMIN_ID)
    assert ids == [3001, 3099]


def test_client_recipients_exclude_other_profiles(services, make_active_client):
    """Изоляция — суть фичи: соседний профиль объявления видеть не должен."""
    import awgbot.common.config as cfg
    c1 = make_active_client(name="c1", tg_id=3001)
    make_active_client(name="c2", tg_id=3002)

    ids = services.db.broadcast_recipients_for_clients([c1.id], exclude_tg_id=cfg.ADMIN_ID)
    assert ids == [3001]


def test_pending_friend_is_neither_a_recipient_nor_a_reason_for_the_clause(
        services, make_active_client):
    """Приглашённый, но не подключившийся друг — не адресат: tg_id у него ещё
    нет, а если бы и был, слать некуда. И оговорку «и те, с кем поделился» на
    экране выбора он не включает."""
    import awgbot.common.config as cfg
    c = make_active_client(name="c1", tg_id=3001)
    dc = services.add_device(c.id, "Телефон")
    services.make_device_friendly(dc.device_id)          # код выдан, не активирован

    ids = services.db.broadcast_recipients_for_clients([c.id], exclude_tg_id=cfg.ADMIN_ID)
    assert ids == [3001]
    assert services.db.broadcast_has_friends([c.id], cfg.ADMIN_ID) is False


def test_same_person_twice_gets_one_delivery(services, make_active_client):
    """Тот же DISTINCT-инвариант, что у общей рассылки: один человек — одна
    доставка, даже если он попал в выборку с двух сторон.

    Человек — владелец профиля c1 и держатель устройства из профиля c2:
    в выборку по обоим профилям он попадает с двух сторон.
    """
    import awgbot.common.config as cfg
    c = make_active_client(name="c1", tg_id=3001)
    c2 = make_active_client(name="c2", tg_id=3002)
    dc = services.add_device(c2.id, "Телефон")
    assert services.activate_friend(services.make_device_friendly(dc.device_id), tg_id=3001).ok

    ids = services.db.broadcast_recipients_for_clients([c.id, c2.id], exclude_tg_id=cfg.ADMIN_ID)
    assert ids == [3001, 3002], "один человек получил бы объявление дважды"


def test_recipients_union_over_several_profiles(services, make_active_client):
    """Несколько отмеченных профилей — объединение без дублей.

    Мультивыбор ради этого и сделан: один текст уходит нескольким профилям
    разом, а не N раз прогоняется весь путь ввод-превью-отправка.
    """
    import awgbot.common.config as cfg
    c1 = make_active_client(name="c1", tg_id=5001)
    c2 = make_active_client(name="c2", tg_id=5002)
    dc = services.add_device(c1.id, "Телефон")
    code = services.make_device_friendly(dc.device_id)
    services.activate_friend(code, tg_id=5099)

    ids = services.db.broadcast_recipients_for_clients([c1.id, c2.id],
                                                      exclude_tg_id=cfg.ADMIN_ID)
    assert ids == [5001, 5002, 5099]


def test_empty_selection_yields_nobody(services, make_active_client):
    """Пустой выбор — пустой список, а не «все». Ошибка в другую сторону тут
    необратима: разосланное объявление уже прочитано."""
    import awgbot.common.config as cfg
    make_active_client(name="c1", tg_id=5003)
    assert services.db.broadcast_recipients_for_clients([], exclude_tg_id=cfg.ADMIN_ID) == []


def test_friends_clause_only_when_friends_exist(services, make_active_client):
    """Про держателей устройств упоминаем ТОЛЬКО когда они реально есть.

    Предупреждение на каждом объявлении перестаёт читаться ровно к тому разу,
    когда оно важно.
    """
    import awgbot.common.config as cfg
    from awgbot.bot import texts

    solo = make_active_client(name="Один", tg_id=6001)
    assert services.db.broadcast_has_friends([solo.id], cfg.ADMIN_ID) is False
    preview = texts.broadcast_preview("текст", 1, [solo], False)
    assert preview.startswith("👇 <b>Так увидят получатели</b> · 1 адресат, владелец профиля: Один\n\n"), preview
    assert "делится" not in preview

    dc = services.add_device(solo.id, "Телефон")
    code = services.make_device_friendly(dc.device_id)
    services.activate_friend(code, tg_id=6099)
    assert services.db.broadcast_has_friends([solo.id], cfg.ADMIN_ID) is True
    preview2 = texts.broadcast_preview("текст", 2, [solo], True)
    assert "2 адресата, владелец профиля: Один и тот, с кем он делится устройствами" in preview2, preview2


def test_audience_names_are_profile_links(services, make_active_client):
    """Имена отмеченных профилей в приглашении к тексту и превью — ссылки на
    карточки (cl-<id>): к подтверждению легко забыть, кого отметил, а
    ссылка сразу показывает, кто это."""
    from awgbot.bot import texts
    c = make_active_client(name="Один", tg_id=6002)
    link = f'<a href="https://t.me/awg_test_bot?start=cl-{c.id}">Один</a>'
    assert texts.broadcast_prompt([c], False, bot_username="awg_test_bot").startswith(
        f"📢 <b>Текст для профиля:</b> {link}\n")
    assert link in texts.broadcast_preview("т", 1, [c], False, bot_username="awg_test_bot")


def test_audience_wording_matches_number_of_profiles(make_active_client):
    """Единственный профиль и несколько согласуются по-разному."""
    from awgbot.bot import texts
    k = make_active_client(name="Ксюша", tg_id=6003)
    d = make_active_client(name="Дима", tg_id=6004)
    assert texts.broadcast_prompt([k], False).startswith("📢 <b>Текст для профиля:</b> Ксюша\n")
    assert texts.broadcast_prompt([k, d], False).startswith("📢 <b>Текст для профилей:</b> Ксюша, Дима\n")
    assert "с кем он делится" in texts.broadcast_preview("т", 2, [k], True)
    assert "с кем они делятся" in texts.broadcast_preview("т", 3, [k, d], True)

def test_the_report_to_one_profile_says_sent_to_its_owner(services, make_active_client):
    """Один профиль — «Отправлено владельцу профиля … и тому, с кем он делится»;
    несколько — «Разослано владельцам профилей … и тем, с кем они делятся».
    «Разослано» одному адресату и «владельцам» одного — человек ищет, кому ещё ушло."""
    from awgbot.bot import texts
    one = make_active_client(name="Один", tg_id=6011)
    two = make_active_client(name="Два", tg_id=6012)
    got = texts.broadcast_report([one], True, 2, [])
    assert got == "✅ Отправлено владельцу профиля: Один и тому, с кем он делится устройствами — доставлено: 2 адресата", got
    got = texts.broadcast_report([one], False, 1, [])
    assert got == "✅ Отправлено владельцу профиля: Один — доставлено: 1 адресат", got
    got = texts.broadcast_report([one, two], True, 3, [])
    assert got == ("✅ Разослано владельцам профилей: Один, Два и тем, с кем они делятся устройствами — "
                   "доставлено: 3 адресата"), got
    got = texts.broadcast_report([one, two], False, 2, [])
    assert got == "✅ Разослано владельцам профилей: Один, Два — доставлено: 2 адресата", got


def test_the_preview_names_owners_in_the_nominative(services, make_active_client):
    """Превью — именительный падеж («владельцы профилей: … и те, с кем …»), отчёт —
    дательный: перепутанный падеж читается как ошибка в каждом объявлении."""
    from awgbot.bot import texts
    one = make_active_client(name="Один", tg_id=6021)
    two = make_active_client(name="Два", tg_id=6022)
    p = texts.broadcast_preview("т", 4, [one, two], True)
    assert p.startswith("👇 <b>Так увидят получатели</b> · 4 адресата, владельцы профилей: Один, Два и те, с кем они "
                        "делятся устройствами\n\n"), p
    p = texts.broadcast_preview_photos(2, [one, two], False)
    assert "· 2 адресата, владельцы профилей: Один, Два" in p and "делятся" not in p, p
