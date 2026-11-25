from media_health.titles import match_titles, strong_titles, target_episodes, title_check

EPS = [
    {"s": 1, "e": 13, "title": "Armed and Dangerous"},
    {"s": 1, "e": 14, "title": "Fistful of Mail"},
    {"s": 1, "e": 39, "title": "All About Cat"},
    {"s": 1, "e": 40, "title": "Trespassing"},
    {"s": 2, "e": 1, "title": "Something Smells"},
    {"s": 2, "e": 2, "title": "Bossy Boots"},
]
OUT_OF_ORDER = "CatDog.S01E14E15.Fistful.of.Mail.&.Armed.and.Dangerous.576p.AMZN.WEB-DL.DDP2.0.H.264 BTN.mkv"


def test_out_of_order_titles_give_ascending_target():
    check = title_check(OUT_OF_ORDER, EPS)
    assert check["verdict"] == "conflict"
    assert target_episodes("x/" + OUT_OF_ORDER, {"check": check}) == (1, [13, 14])


def test_typo_title_is_unmatched_not_mismatched():
    check = title_check("CatDog.S01E40E41.All.About.Cat.&.Tresspassing.576p.AMZN.WEB-DL.DDP2.0.H.264 BTN.mkv", EPS)
    assert check["verdict"] == "unmatched"
    assert strong_titles(check) is None


def test_combined_segment_matches_two_consecutive_episodes():
    m = match_titles("SpongeBob.S02E01.Something.Smells.Bossy.Boots.1080p.AMZN.WEB-DL.mkv", EPS, 2)
    assert [(x[0], x[1]) for x in m] == [(2, 1), (2, 2)]


def test_confirmed_titles_keep_filename_numbers():
    check = title_check("Show.S02E01E02.Something.Smells.-.Bossy.Boots.1080p.WEB-DL.mkv", EPS)
    assert check["verdict"] == "confirmed"
    assert target_episodes("x/Show.S02E01E02.Something.Smells.-.Bossy.Boots.1080p.WEB-DL.mkv", {"check": check}) == (2, [1, 2])


def test_no_titles_falls_back_to_filename():
    rel = "x/Rubble.and.Crew.S02E24E25.1080p.AMZN.WEB-DL.DDP2.0.H.264-deadorbit.mkv"
    check = title_check(rel.split("/")[1], EPS)
    assert check["verdict"] == "no-titles"
    assert target_episodes(rel, {"check": check}) == (2, [24, 25])
