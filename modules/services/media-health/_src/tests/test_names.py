from media_health.names import output_names, parse_name, title_segments


def test_dash_range_with_e_prefix():
    p = parse_name("PAW.Patrol.S11E26-E27.Pups.vs.The.Robo-Ducky.-.Pups.Save.the.Lost.Penguin.1080p.PMTP.WEB-DL.DDP5.1.H.264-Dooky.mkv")
    assert (p["season"], p["eps"]) == (11, [26, 27])


def test_dash_range_without_e_prefix():
    assert parse_name("Daniel.Tigers.Neighborhood.S06E30-31.X.1080p.PBSK.WEB-DL.AAC.2.0.H.264-4f8c.mkv")["eps"] == [30, 31]


def test_nxnn_tag():
    assert parse_name("Hello Kitty Super Style! - 10x02 - Plushie Life.mkv")["eps"] == [2]


def test_dotted_season_episode_tag():
    assert parse_name("Hello Kitty Super Style!.S11.E03.Three`s a Crowd.1080p.WEB.AAC-2.H264-NOGRP.mp4")["season"] == 11


def test_no_tag_is_none():
    assert parse_name("[Some-Stuffs] Pocket Monsters (2023) 157 (1080p) [2717F17E].mkv") is None


def test_title_segments_split_on_ampersand():
    assert title_segments("CatDog.S01E14E15.Fistful.of.Mail.&.Armed.and.Dangerous.576p.AMZN.WEB-DL.DDP2.0.H.264 BTN.mkv") == ["Fistful of Mail", "Armed and Dangerous"]


def test_title_segments_keep_hyphenated_words():
    assert title_segments("PAW.Patrol.S11E26-E27.Pups.vs.The.Robo-Ducky.-.Pups.Save.the.Lost.Penguin.1080p.PMTP.WEB-DL.DDP5.1.H.264-Dooky.mkv") == ["Pups vs The Robo-Ducky", "Pups Save the Lost Penguin"]


def test_output_names_ignore_it_as_title_word():
    rel = "x/CatDog.S02E15E16E17.The.Unnatural.&.Skiing.&.Dog.Ate.It.576p.AMZN.WEB-DL.DDP2.0.H.264 BTN.mkv"
    assert output_names(rel, 2, [15]) == ["CatDog.S02E15.576p.AMZN.WEB-DL.DDP2.0.H.264 BTN.mkv"]


def test_output_names_per_part_seasons():
    rel = "x/SpongeBob.SquarePants.S04E19.1080p.AMZN.WEB-DL.DD2.0.H264-BTN.mkv"
    assert output_names(rel, 4, [[4, 32], [5, 10]]) == [
        "SpongeBob.SquarePants.S04E32.1080p.AMZN.WEB-DL.DD2.0.H264-BTN.mkv",
        "SpongeBob.SquarePants.S05E10.1080p.AMZN.WEB-DL.DD2.0.H264-BTN.mkv",
    ]


def test_output_names_always_mkv():
    rel = "x/SpongeBob.SquarePants.S15E07E08.Wiener.Takes.All.-.Stuck.1080p.PMTP.WEB-DL.DDP5.1.H.264-NOGRP.mp4"
    assert output_names(rel, 15, [7, 8])[1] == "SpongeBob.SquarePants.S15E08.1080p.PMTP.WEB-DL.DDP5.1.H.264-NOGRP.mkv"
