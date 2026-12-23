"""Jaldoot well water levels (pre- and post-monsoon) for all of India from the public Jaldoot portal, kept up to date.

Jaldoot (Ministry of Rural Development and Panchayati Raj, launched September 2022): the village employment
assistant measures 2-3 open (dug) wells per village each May (pre-monsoon) and October (post-monsoon) and uploads
the depth to water with the well's coordinates. The public portal (mnregaweb4.nic.in/jaldootweb, Reports > Water
Level Report) gives, for each season, state -> district -> block pages; the block page lists every well with a Well
ID that stays the same across seasons. Per-well tables exist from pre-monsoon 2024 (the 2022 and 2023 reports give
only counts in depth classes).

Personal data: the portal rows include the witness's name and phone number, the well's name (often the owner's
name), a landmark and a photo. None of these is kept: only ids, place names, diameter, level and coordinates.

Updating: seasons are found by trying each year from 2024 to the current one; a block already saved for a season is
not fetched again. So the same command, run after each May and October campaign, adds the new season.
Polite: one request a second, retries. Run where the portal is reachable (an Indian network); it needs no key.

    .venv/bin/python dynamic/jaldoot/fetch.py [--seasons pre2024,post2024,...] [--states Maharashtra,Karnataka]
    .venv/bin/python dynamic/jaldoot/fetch.py --sample     # one block of the latest season, into out/sample/

Output: DATA_DIR/raw/jaldoot/<season>/<STATE>__<DISTRICT>__<BLOCK>.csv (state, district, block, panchayat, village,
        well_id, diameter_m, dtw_m, lat, lon)
Known problems (checked by hand in Daund block, 2026-12-22), flagged in standardise.py, not here: many wells share
one coordinate (uploaded from an office); many wells have no reading in a season; levels are often whole metres;
some post-monsoon levels are deeper than the same well's pre-monsoon level.
"""
import argparse
import io
import re
import sys
import time
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

import pandas as pd
import requests
from rapidfuzz import fuzz

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402

BASE = "https://mnregaweb4.nic.in/Jaldootweb/ReportABA/"
KEEP = {"State": "state", "District": "district", "Block": "block", "Panchayat": "panchayat", "Village": "village",
        "Well ID": "well_id", "Well Diameter": "diameter_m", "Water Level": "dtw_m", "Latitude": "lat",
        "Longitude": "lon"}


def season_pages():
    return {f"{p}{y}": f"WellCoveredReport{p.capitalize()}_{y}.aspx" for y in range(2024, date.today().year + 1)
            for p in ("pre", "post")}


def norm(s):
    return re.sub(r"[^a-z]", "", str(s).lower())


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self._href, self._text = [], None, []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href, self._text = dict(attrs).get("href"), []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append(("".join(self._text).strip(), self._href))
            self._href = None


SESSION = requests.Session()
SESSION.headers["User-Agent"] = "Mozilla/5.0 (useful-water-datasets; CoRE Stack research)"


def get(url, tries=4, quiet=False):
    for i in range(tries):
        try:
            r = SESSION.get(url, timeout=120)
            if r.status_code == 200:
                time.sleep(1.0)
                return r.text
            err = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            err = type(e).__name__
        time.sleep(5 * (i + 1))
    if not quiet:
        print(f"  failed: {url} ({err})", flush=True)
    return None


def links(html, url, level):
    p = Links()
    p.feed(html)
    return [(t, urljoin(url, h)) for t, h in p.links if h and f"level={level}" in h]


def pick(name, options, thr=85):
    """best option (text, url) for a name: exact normalised match, else fuzzy >= thr."""
    n = norm(name)
    for t, u in options:
        if norm(t) == n:
            return t, u
    best = max(options, key=lambda o: fuzz.ratio(n, norm(o[0])), default=None)
    if best and fuzz.ratio(n, norm(best[0])) >= thr:
        return best
    return None


def well_table(html):
    for t in pd.read_html(io.StringIO(html)):
        cols = [str(c) for c in t.columns]
        if any("Well ID" in c for c in cols):
            ren = {}
            for c in cols:
                for k, v in KEEP.items():
                    if k in c and v not in ren.values():
                        ren[c] = v
            t = t.rename(columns=ren)
            return t[[c for c in KEEP.values() if c in t.columns]]
    return None


def main():
    ap = argparse.ArgumentParser(description="Jaldoot well levels for all of India, kept up to date")
    ap.add_argument("--seasons", default="", help="comma list (default: every season the portal has)")
    ap.add_argument("--states", default="", help="comma list of state names (default: all)")
    ap.add_argument("--sample", action="store_true")
    a = ap.parse_args()
    pages = season_pages()
    seasons = a.seasons.split(",") if a.seasons else list(pages)
    raw = settings.raw_dir("jaldoot", a.sample)
    want_states = {norm(s) for s in a.states.split(",") if s.strip()}
    if a.sample:
        seasons = seasons[::-1]
    n_new = 0
    for season in seasons:
        top = BASE + pages[season]
        html = get(top, tries=1, quiet=True)
        states = links(html or "", top, "S")
        if not states:
            print(f"{season}: not on the portal (yet)", flush=True)
            continue
        for st, su in states:
            if want_states and norm(st) not in want_states:
                continue
            dists = links(get(su) or "", su, "D")
            for di, du in dists:
                blocks = links(get(du) or "", du, "B")
                for bt, bu in blocks:
                    f = raw / season / f"{norm(st).upper()}__{norm(di).upper()}__{norm(bt).upper()}.csv"
                    if f.exists() and f.stat().st_size > 0:
                        continue
                    bh = get(bu)
                    t = well_table(bh) if bh else None
                    if t is None:
                        print(f"{season}: no well table for {st}/{di}/{bt}", flush=True)
                        continue
                    f.parent.mkdir(parents=True, exist_ok=True)
                    t.to_csv(f, index=False)
                    n_new += 1
                    print(f"{season}: {st}/{di}/{bt}: {len(t)} wells, "
                          f"{pd.to_numeric(t.get('dtw_m'), errors='coerce').notna().sum()} with a level", flush=True)
                    if a.sample:
                        print(f"sample written: {f}")
                        return
    print(f"new block files: {n_new}")


if __name__ == "__main__":
    main()
