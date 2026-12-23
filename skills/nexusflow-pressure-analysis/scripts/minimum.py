import json
import math
import re
import sys
from pathlib import Path


def minimum(text):
    lines = text.splitlines()
    if len(lines) < 2 or lines[0] != "time,kPa":
        raise ValueError("Expected time,kPa and at least one sample")
    previous = ""
    best = None
    for line in lines[1:]:
        match = re.fullmatch(r"((?:[01][0-9]|2[0-3]):[0-5][0-9]),(-?[0-9]+(?:\.[0-9]+)?)", line)
        if not match or match[1] <= previous or not math.isfinite(float(match[2])):
            raise ValueError("Invalid sample or out-of-order timestamp")
        previous, value = match[1], float(match[2])
        if best is None or value < best["kPa"]:
            best = {"time": previous, "kPa": value, "samples": len(lines)-1}
    return best


if __name__ == "__main__":
    print(json.dumps(minimum(Path(sys.argv[1]).read_text(encoding="utf-8-sig"))))
