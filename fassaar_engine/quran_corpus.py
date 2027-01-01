"""Shared verbatim Tanzil editions, https://tanzil.net (see notices in both files)."""

import hashlib

HASHES = {
    "simple-clean": "228df2a717671aeb9d2ff573002bd28d6b3f973f4bc7153554e3a81663d67610",
    "uthmani": "bf4f57b968d03f4131c070b1e285da9be0e0a108a21c910e872801ca273312c8",
}


def read_verses(directory):
    for edition, expected in HASHES.items():
        path = directory / f"{edition}.txt"
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"Unexpected Tanzil reference {path}")
        for line in data.decode("utf-8-sig").splitlines():
            if line and not line.startswith("#"):
                surah, ayah, text = line.split("|", 2)
                yield edition, int(surah), int(ayah), text
