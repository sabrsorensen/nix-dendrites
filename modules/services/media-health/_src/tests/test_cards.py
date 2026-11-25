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
