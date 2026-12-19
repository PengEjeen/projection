import json, subprocess, sys
from pathlib import Path
d = Path(__file__).resolve().parent.parent / "out/smoke"
a, b = d / "f_0001.png", d / "f_0002.png"
assert a.exists() and b.exists(), "frames missing"
assert a.read_bytes() != b.read_bytes(), "frames identical"
out = subprocess.check_output(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
    "-show_entries", "stream=nb_read_frames", "-of", "json", str(d / "smoke.mp4")])
n = json.loads(out)["streams"][0]["nb_read_frames"]
assert n == "2", f"mp4 frames {n}"
print("smoke OK")
