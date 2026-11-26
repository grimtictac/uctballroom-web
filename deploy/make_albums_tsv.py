#!/usr/bin/env python3
"""Print an albums.tsv for deploy/import_batch.py from folders of photos.

    python3 deploy/make_albums_tsv.py ~/Pictures/OUT/Medals27/*  > albums/albums3.tsv

Each folder given becomes one album: the slug is the folder name in lowercase with hyphens, and the title
is the folder name as written. Edit the file afterwards if you want nicer titles.
"""
import re
import sys
from pathlib import Path

for arg in sys.argv[1:]:
    folder = Path(arg).expanduser().resolve()
    if not folder.is_dir():
        continue
    slug = re.sub(r"[^a-z0-9]+", "-", folder.name.lower()).strip("-")
    print(f'{slug}\t"{folder.name}"\t{folder}')
