"""Download only the parts of CLEVR v1.0 that this project needs.

The official archive is a single 18 GB zip. A zip can be read in pieces, so this script
uses HTTP range requests to fetch just the val split.

    python scripts/download_clevr.py metadata                          # val JSONs (~15 MB)
    python scripts/download_clevr.py images --test-set data/test_set.json  # only those images
    python scripts/download_clevr.py images --all                      # all 15,000 val images (2.8 GB)

Files already on disk are skipped, so an interrupted download can simply be restarted.
"""
from __future__ import annotations

import argparse
import io
import json
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

URL = "https://dl.fbaipublicfiles.com/clevr/CLEVR_v1.0.zip"


class HttpRangeFile(io.RawIOBase):
    """Read-only, seekable view of a remote file."""

    def __init__(self, url: str) -> None:
        self.url, self.pos = url, 0
        with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=60) as r:
            self.size = int(r.headers["Content-Length"])

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = 0) -> int:
        self.pos = {0: 0, 1: self.pos, 2: self.size}[whence] + offset
        return self.pos

    def readinto(self, buffer) -> int:
        if self.pos >= self.size:
            return 0
        end = min(self.pos + len(buffer), self.size) - 1
        request = urllib.request.Request(self.url, headers={"Range": f"bytes={self.pos}-{end}"})
        with urllib.request.urlopen(request, timeout=120) as r:
            data = r.read()
        buffer[: len(data)] = data
        self.pos += len(data)
        return len(data)


def open_zip(buffer_size: int) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BufferedReader(HttpRangeFile(URL), buffer_size))


def extract(names: list[str], dest: Path, buffer_size: int) -> None:
    """Extract archive members below `dest`. zipfile verifies each member's CRC."""
    missing = [n for n in names if not (dest / n).exists()]
    if not missing:
        return
    archive = open_zip(buffer_size)
    for name in missing:
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".part")
        partial.write_bytes(archive.read(name))
        partial.rename(target)  # so an interrupted download never leaves a broken file


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("what", choices=["metadata", "images"])
    p.add_argument("--dest", type=Path, default=Path("data"))
    p.add_argument("--test-set", type=Path, default=Path("data/test_set.json"))
    p.add_argument("--all", action="store_true", help="all val images, not only the test set's")
    p.add_argument("--workers", type=int, default=8)
    args = p.parse_args()

    if args.what == "metadata":
        names = [f"CLEVR_v1.0/{n}" for n in (
            "questions/CLEVR_val_questions.json", "scenes/CLEVR_val_scenes.json",
            "README.txt", "LICENSE.txt")]
        extract(names, args.dest, buffer_size=1 << 23)
    else:
        if args.all:
            archive = open_zip(1 << 20)
            names = [n for n in archive.namelist() if "/images/val/" in n and n.endswith(".png")]
        else:
            items = json.loads(args.test_set.read_text())
            names = [f"CLEVR_v1.0/images/val/{Path(i['image_path']).name}" for i in items]
        # Contiguous chunks, so that neighbouring images share a read buffer.
        size = -(-len(names) // args.workers)
        chunks = [names[i:i + size] for i in range(0, len(names), size)]
        with ThreadPoolExecutor(args.workers) as pool:
            list(pool.map(lambda c: extract(c, args.dest, buffer_size=1 << 18), chunks))
    print(f"Done: {len(names)} files under {args.dest / 'CLEVR_v1.0'}")


if __name__ == "__main__":
    main()
