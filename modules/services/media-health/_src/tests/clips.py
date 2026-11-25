"""Tiny synthetic videos for media tests (160x90, 10 fps, keyframe every 5 s)."""

import subprocess


def make_clip(path, seconds, blacks=(), srt=None):
    """blacks: [(start, end)] painted black. srt: subtitle file to mux in (MKV)."""
    vf = ",".join("drawbox=enable='between(t,{},{})':color=black:t=fill".format(a, b) for a, b in blacks) or "null"
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=160x90:rate=10:duration={}".format(seconds),
           "-f", "lavfi", "-i", "sine=frequency=440:duration={}".format(seconds)]
    if srt:
        cmd += ["-i", srt]
    cmd += ["-vf", vf, "-map", "0:v", "-map", "1:a"] + (["-map", "2:s"] if srt else []) + \
           ["-c:v", "libx264", "-preset", "ultrafast", "-g", "50", "-keyint_min", "50", "-sc_threshold", "0",
            "-c:a", "aac", "-b:a", "32k"] + (["-c:s", "srt"] if srt else []) + [str(path)]
    subprocess.run(cmd, check=True)
    return str(path)
