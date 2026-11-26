import os
import subprocess

import pytest

from media_health import cards

FONT = os.environ.get("MEDIA_HEALTH_TEST_FONT")
needs_font = pytest.mark.skipif(not FONT, reason="MEDIA_HEALTH_TEST_FONT not set")


def card_clip(path, title):
    """3 s black, 4 s white title card, 8 s moving picture."""
    vf = ("[0:v]drawtext=fontfile={}:text='{}':fontsize=40:x=(w-tw)/2:y=(h-th)/2[card];"
          "[2:v][card][1:v]concat=n=3:v=1:a=0[v]").format(FONT, title)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=white:size=640x360:rate=10:d=4",
                    "-f", "lavfi", "-i", "testsrc=size=640x360:rate=10:d=8",
                    "-f", "lavfi", "-i", "color=c=black:size=640x360:rate=10:d=3",
                    "-filter_complex", vf, "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast", str(path)], check=True)
    return str(path)


TITLES = ["George and the Giant Thumb", "Shutter Monkey", "Hamster Cam", "The Great Monkey Detective", "Wind Symphony"]


def test_candidates_are_stills_starting_soon_after_a_black():
    rec = {"blacks": [[10.0, 1.0], [100.0, 0.5]]}
    assert cards.candidates(rec, [(11.2, 3.0), (30.0, 2.0), (104.5, 2.0)]) == [11.2]


@needs_font
def test_freeze_after_one_second_black_is_found(tmp_path):
    p = card_clip(tmp_path / "c.mkv", "Shutter Monkey")
    fr = cards.freezes(p)
    assert any(abs(t - 3.0) < 0.3 and d >= 3 for t, d in fr)
    assert cards.candidates({"blacks": [[2.0, 1.0]]}, fr) == [pytest.approx(3.0, abs=0.3)]


@needs_font
def test_verify_part_flags_wrong_episode(tmp_path):
    p = card_clip(tmp_path / "c.mkv", "Shutter Monkey")
    r = cards.verify_part(p, "The Great Monkey Detective", TITLES)
    assert r["verdict"] == "mismatch" and r["best"] == "Shutter Monkey"
    assert cards.verify_part(p, "Shutter Monkey", TITLES)["verdict"] == "match"


def test_verify_part_without_a_card_is_unreadable(tmp_path):
    p = str(tmp_path / "n.mkv")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=10:d=10",
                    "-c:v", "libx264", "-preset", "ultrafast", p], check=True)
    assert cards.verify_part(p, "Shutter Monkey", TITLES)["verdict"] == "unreadable"


@needs_font
def test_contact_sheet_writes_an_image(tmp_path):
    p = card_clip(tmp_path / "c.mkv", "Hamster Cam")
    out = str(tmp_path / "sheet.png")
    cards.contact_sheet([(p, 3.0), (p, 7.0)], out)
    assert os.path.getsize(out) > 0


# real Tesseract output from the 2026-11-25 heal run (all were wrongly called mismatches)
ABBY = ["Bozzly and the Missing Pill Bug", "A Princess and the Peepers", "Grumbles Family Reunion", "Hatching the Plan"]
RUBBLE = ["The Crew Builds a Surf Bridge", "The Crew Builds a Bridge", "The Crew Builds a Skate Park"]
SPONGEBOB = ["Friendiversary", "Karen 2.0", "Mandatory Music", "Glove World R.I.P.", "F.U.N.", "MuscleBob BuffPants"]


def test_ocr_noise_sharing_filler_words_is_unreadable_not_a_mismatch():
    assert cards.judge("20y and the rl (U 1 @1 N cllGue D ~— 2a 0 /b | Lo A< A G | 20y and the",
                       "Bozzly and the Missing Pill Bug", ABBY)["verdict"] == "unreadable"
    assert cards.judge("® nicxelodeon | ® nickelodeon || LI B 5 5 3 L 5 5 B, N N 1N N v Lo ! -",
                       "Friendiversary", SPONGEBOB)["verdict"] == "unreadable"
    assert cards.judge("-y == —— 13 L = L N i sy b, N == N N ‘n", "MuscleBob BuffPants", SPONGEBOB)["verdict"] == "unreadable"


def test_partial_read_of_the_expected_title_is_a_match():
    r = cards.judge("p77” \" £ CB rl”’ < A\\ VTV T TITIIIIS BUILDS A SUBE' BRIDGE T ITITIITIT",
                    "The Crew Builds a Surf Bridge", RUBBLE)
    assert r["verdict"] == "match"


def test_a_clearly_different_title_is_a_mismatch():
    r = cards.judge("THE CREW BUILDS A SKATE PARK written by", "The Crew Builds a Surf Bridge", RUBBLE)
    assert r["verdict"] == "mismatch" and r["best"] == "The Crew Builds a Skate Park"
    r = cards.judge("Shutter Monkey | Written by LAZAR SARIC", "The Great Monkey Detective",
                    ["Shutter Monkey", "The Great Monkey Detective", "Hamster Cam"])
    assert r["verdict"] == "mismatch" and r["best"] == "Shutter Monkey"
