#!/usr/bin/env python3
"""Builds Quran Companion's mosque files (Nearby mosques) from OpenStreetMap and publishes them.

    python -X utf8 scripts/build_mosques.py --work DIR            # download, pack, check
    python -X utf8 scripts/build_mosques.py --work DIR --publish  # the same, then the releases
    python -X utf8 scripts/build_mosques.py --work DIR --places [--publish]   # the town names

The mosques come from OpenStreetMap's Overpass servers, in one query a week. The names of the towns
around them (1.6 million, and they hardly change) come from `places.jsonl.gz` of the release
`mosque-places`, made now and then with --places on a PC from the QLever server, which refuses
GitHub's machines.

Weekly: .github/workflows/mosques.yml. Each build is a release of its own, `mosques-<date>`; the
app reads `index.json` of `mosques-latest`, which names the build in use. The index changes last,
after every file was read back from the new release, so a build that fails leaves the phones with
the files they have. The two newest builds before it are kept.

Data (c) OpenStreetMap contributors, ODbL 1.0.
"""

from __future__ import annotations

import argparse
import functools
import datetime
import gzip
import hashlib
import json
import math
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SERVER = 'https://qlever.dev/api/osm-planet'
AGENT = 'mosque-files/1.0 (+https://github.com/AbedKarmi/quran-companion-models)'
GH_REPO = 'AbedKarmi/quran-companion-models'
LATEST = 'mosques-latest'
PLACES = 'mosque-places'
OVERPASS = ['https://overpass-api.de/api/interpreter',
            'https://overpass.private.coffee/api/interpreter']
DOWNLOAD = f'https://github.com/{GH_REPO}/releases/download/'
KEEP_BUILDS = 3
# Fewer mosques than this (296,891 on 2026-12-25), or than 98% of the build in use: the server's
# answer is not whole.
MIN_MOSQUES = 280_000
DEGREES, MARGIN_KM = 5, 30.0

PREFIX = ('PREFIX osmkey: <https://www.openstreetmap.org/wiki/Key:>\n'
          'PREFIX geo: <http://www.opengis.net/ont/geosparql#>\n')
# The tags OverpassClient.element reads (lib/mosques/overpass.dart).
TAGS = ['name', 'name:ar', 'name:en', 'denomination', 'addr:street', 'addr:place',
        'addr:housenumber', 'addr:city', 'addr:village', 'addr:town', 'addr:suburb',
        'addr:city:ar', 'addr:city:en', 'addr:postcode', 'phone', 'contact:phone',
        'phone:mobile', 'contact:mobile', 'website', 'contact:website', 'url',
        'opening_hours', 'wheelchair', 'female', 'women', 'women_section', 'female_section',
        'women:prayer']
# OsmPlace.kinds (lib/mosques/towns.dart).
KINDS = ['city', 'town', 'village', 'hamlet', 'suburb', 'quarter', 'neighbourhood']
KEY = '<https://www.openstreetmap.org/wiki/Key:%s>'
OSM = 'https://www.openstreetmap.org/'
CELL = 0.1  # degrees: places are kept near mosques only (matchKm is 10 km)


def log(*a):
    print(*a, flush=True)


def fetch(job):
    """One QLever answer in a file (kept: a second run the same day does not ask again)."""
    path, query = job
    if path.exists():
        return
    req = urllib.request.Request(
        SERVER, data=urllib.parse.urlencode({'query': PREFIX + query}).encode(),
        headers={'Accept': 'text/tab-separated-values', 'Accept-Encoding': 'gzip',
                 'User-Agent': AGENT})
    part = path.with_suffix('.part')
    with urllib.request.urlopen(req, timeout=300) as r:
        body = gzip.GzipFile(fileobj=r) if r.headers.get('Content-Encoding') == 'gzip' else r
        with open(part, 'wb') as f:
            shutil.copyfileobj(body, f, 1 << 20)
    part.replace(path)
    log(f'  {path.name}: {path.stat().st_size / 1e6:.1f} MB')


def rows(path):
    with open(path, encoding='utf-8', newline='\n') as f:
        next(f)
        for line in f:
            yield line.rstrip('\n').split('\t')


def text(s):
    """A TSV literal: "..." with \\ escapes, maybe @lang or ^^type; numbers come bare."""
    m = re.match(r'^"(.*)"(?:@[\w-]+|\^\^.*)?$', s, re.S)
    if not m:
        return s
    return re.sub(r'\\(.)', lambda e: {'n': ' ', 't': ' ', 'r': ' '}.get(e[1], e[1]), m[1])


def osm_id(iri):
    return iri.strip('<>').removeprefix(OSM)


NUM = re.compile(r'(-?[\d.]+(?:e-?\d+)?) (-?[\d.]+(?:e-?\d+)?)')


def centre(wkt):
    """The middle of the object's box, as Overpass's `out center`."""
    xy = [(float(a), float(b)) for a, b in NUM.findall(wkt)]
    if not xy:
        return None
    xs, ys = [p[0] for p in xy], [p[1] for p in xy]
    return round((min(ys) + max(ys)) / 2, 7), round((min(xs) + max(xs)) / 2, 7)


def cell(lat, lon):
    return math.floor(lat / CELL), math.floor(lon / CELL)


def download(raw):
    raw.mkdir(parents=True, exist_ok=True)
    kinds = ' '.join(f'"{k}"' for k in KINDS)
    node = 'a <https://www.openstreetmap.org/node>'
    jobs= [(raw / f'place-{k}.tsv',
              f'SELECT ?s ?n ?w WHERE {{ ?s osmkey:place "{k}" ; osmkey:name ?n ; {node} ; '
              f'geo:hasGeometry/geo:asWKT ?w }}') for k in KINDS]
    jobs += [(raw / f'place-name_{l}.tsv',
              f'SELECT ?s ?v WHERE {{ VALUES ?k {{ {kinds} }} ?s osmkey:place ?k ; {node} ; '
              f'{KEY % ("name:" + l)} ?v }}') for l in ('ar', 'en')]
    # A place node tagged amenity=* is the mosque (or a shop...), not a town (OsmPlace.element).
    jobs += [(raw / 'place-amenity.tsv',
              f'SELECT ?s ?v WHERE {{ VALUES ?k {{ {kinds} }} ?s osmkey:place ?k ; {node} ; '
              f'{KEY % "amenity"} ?v }}')]
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(fetch, jobs))


def mosques(work):
    """Every mosque of OpenStreetMap, as Overpass elements: one per line (kept for the day)."""
    out = work / 'mosques.jsonl'
    if out.exists():
        return
    if not hasattr(signal, 'SIGALRM'):
        return fetch_mosques(out)

    def expired(*_):
        raise SystemExit('Overpass download exceeded 40 minutes. Keeping existing files.')

    previous = signal.signal(signal.SIGALRM, expired)
    try:
        signal.alarm(40 * 60)
        fetch_mosques(out)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def fetch_mosques(out):
    # Leave time in the 60-minute job for packing, uploading and checking every tile.
    # Busy servers may reject a large resource reservation before executing the query.
    for seconds, mib, wait in ((600, 1536, 120), (300, 512, 300), (300, 512, None)):
        query = (f'[out:json][timeout:{seconds}][maxsize:{mib * 1024**2}];'
                 'nwr["amenity"="place_of_worship"]["religion"="muslim"];out center tags;')
        log(f'Overpass request limits: {seconds}s, {mib} MiB')
        for server in OVERPASS:
            try:
                req = urllib.request.Request(
                    server, data=urllib.parse.urlencode({'data': query}).encode(),
                    headers={'User-Agent': AGENT, 'Accept-Encoding': 'gzip'})
                with urllib.request.urlopen(req, timeout=seconds + 60) as r:
                    b = r.read()
                    if r.headers.get('Content-Encoding') == 'gzip':
                        b = gzip.decompress(b)
                j = json.loads(b)
                if j.get('remark'):
                    raise ValueError(f"Overpass remark: {j['remark']}")
                n = 0
                lines = []
                for e in j['elements']:
                    at = e.get('center', e)
                    if 'lat' not in at:
                        continue
                    tags = {k: v for k, v in e['tags'].items() if k in TAGS or k == 'religion'}
                    lines.append(json.dumps({'type': e['type'], 'id': e['id'], 'lat': at['lat'],
                                             'lon': at['lon'], 'tags': tags}, ensure_ascii=False))
                    n += 1
                if n < MIN_MOSQUES:
                    raise ValueError(f'only {n} mosques')
                stamp = j['osm3s']['timestamp_osm_base']
                part = out.with_suffix('.part')
                part.write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
                part.replace(out)
                log(f'{n:,} mosques, as of {stamp}, from {server}')
                return
            except (OSError, ValueError, KeyError) as e:
                log(f'  {server}: {e}')
        if wait is None:
            sys.exit('no Overpass server gave the mosques')
        log(f'Retrying in {wait}s')
        time.sleep(wait)


def places(work):
    """The named places within about 10 km of a mosque, as elements: places.jsonl.gz."""
    raw = work / 'raw'
    download(raw)
    near = set()
    with open(work / 'mosques.jsonl', encoding='utf-8') as f:
        for line in f:
            e = json.loads(line)
            # One cell north or south, more east or west towards the poles. Two more all round,
            # for the mosques still to come.
            w = math.ceil(0.1 / max(0.05, math.cos(math.radians(e['lat']))) / CELL)
            y, x = cell(e['lat'], e['lon'])
            near.update((y + dy, x + dx) for dy in range(-3, 4) for dx in range(-w - 2, w + 3))
    found = {}
    for k in KINDS:
        for s, n, w in rows(raw / f'place-{k}.tsv'):
            at = centre(w)
            if at and cell(*at) in near:
                found[osm_id(s)] = (at, {'place': k, 'name': text(n)})
    for name, tag in (('name_ar', 'name:ar'), ('name_en', 'name:en'), ('amenity', 'amenity')):
        for s, v in rows(raw / f'place-{name}.tsv'):
            p = found.get(osm_id(s))
            if p:
                p[1].setdefault(tag, text(v))
    with gzip.GzipFile(work / 'places.jsonl.gz', 'wb', 9, mtime=0) as f:
        for i in sorted(found):
            (lat, lon), tags = found[i]
            kind, num = i.split('/')
            f.write((json.dumps({'type': kind, 'id': int(num), 'lat': lat, 'lon': lon,
                                 'tags': tags}, ensure_ascii=False) + '\n').encode())
    log(f'{len(found):,} places, {(work / "places.jsonl.gz").stat().st_size / 1e6:.1f} MB')


def collect(work):
    """The mosques, then the places, in one file: what pack reads (and the app's pack_test)."""
    gz = work / 'places.jsonl.gz'
    if not gz.exists():
        gz.write_bytes(download_from(PLACES)(gz.name))
    with open(work / 'elements.jsonl', 'wb') as f:
        f.write((work / 'mosques.jsonl').read_bytes())
        with gzip.open(gz) as p:
            shutil.copyfileobj(p, f)


# --- One mosque, as the app makes it from a live search (OverpassClient.element, attachPlaces in
# lib/mosques/). tool/mosques/pack_test.dart in the app's repository compares the two. ---

def first(tags, *keys):
    return next((v for k in keys if (v := tags.get(k, '').strip())), '')


def yes_no(v):
    v = v.lower()
    return True if v in ('yes', 'designated', 'only', 'separate') else False if v == 'no' else None


def mosque(i, at, t):
    m = {'id': i, 'lat': at[0], 'lon': at[1]}
    for key, value in (
            ('name', first(t, 'name')), ('name_ar', first(t, 'name:ar')),
            ('name_en', first(t, 'name:en')), ('denomination', first(t, 'denomination')),
            ('street', first(t, 'addr:street', 'addr:place')),
            ('housenumber', first(t, 'addr:housenumber')),
            ('city', first(t, 'addr:city', 'addr:village', 'addr:town', 'addr:suburb')),
            ('city_ar', first(t, 'addr:city:ar')), ('city_en', first(t, 'addr:city:en')),
            ('postcode', first(t, 'addr:postcode')),
            ('phone', first(t, 'phone', 'contact:phone', 'phone:mobile', 'contact:mobile')),
            ('website', first(t, 'website', 'contact:website', 'url')),
            ('opening_hours', first(t, 'opening_hours')),
            ('wheelchair', yes_no(first(t, 'wheelchair'))),
            ('women', yes_no(first(t, 'female', 'women', 'women_section', 'female_section',
                                   'women:prayer')))):
        if value not in ('', None):
            m[key] = value
    return m


def distance_km(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 6371.0088 * 2 * math.asin(math.sqrt(min(1.0, max(0.0, h))))


FOLD = {ord(c): to for group, to in {
    'àáâãäåāăąǎạả': 'a', 'çćĉċč': 'c', 'ďđḍ': 'd', 'èéêëēĕėęěẹ': 'e', 'ĝğġģ': 'g',
    'ĥħḥḫ': 'h', 'ìíîïĩīĭįıǐị': 'i', 'ĵ': 'j', 'ķ': 'k', 'ĺļľŀł': 'l', 'ñńņňṇ': 'n',
    'òóôõöøōŏőǒọ': 'o', 'ŕŗř': 'r', 'śŝşšṣ': 's', 'ţťŧṭ': 't', 'ùúûüũūŭůűųǔụ': 'u',
    'ŵẉ': 'w', 'ýÿŷỳ': 'y', 'źżžẓ': 'z', 'أإآٱ': 'ا', 'ة': 'ه', 'ى': 'ي', 'ؤ': 'و',
    'ئ': 'ي', 'ءـ': '', 'ß': 'ss'}.items() for c in group}
VOWELS = set('aeiouyhwاوي')
HEBREW = re.compile('[\u0590-\u05ff\ufb1d-\ufb4f]')


def fold(s):
    out = []
    for ch in s.lower():
        r = ord(ch)
        if 0x064B <= r <= 0x065F or r == 0x0670 or 0x0300 <= r <= 0x036F \
                or r in (0x27, 0x2019, 0x2018, 0x02BF, 0x02BE, 0x60):
            continue
        if r in FOLD:
            out.append(FOLD[r])
        else:
            out.append(ch if 0x30 <= r <= 0x39 or 0x61 <= r <= 0x7A or r >= 0xC0 else ' ')
    return ' '.join(''.join(out).split())


def skeleton(folded):
    words = folded.split()
    if len(words) > 1 and words[0] in ('al', 'el', 'ال'):
        words = words[1:]
    s = ''.join(words)
    if s.startswith('ال') and len(s) > 4:
        s = s[2:]
    return ''.join(c for i, c in enumerate(s) if (i == 0 or s[i - 1] != c) and c not in VOWELS)


@functools.lru_cache(200_000)
def keys(names):
    full = {fold(s) for s in names} - {''}
    return full, {k for k in map(skeleton, full) if len(k) >= 3}


def attach(m, places):
    """The town: the place named like its addr:city within 10 km, else the nearest one."""
    names = tuple(m[k] for k in ('city', 'city_ar', 'city_en') if k in m)
    lat, lon = m['lat'], m['lon']
    best, best_km = None, math.inf
    if names:
        full, loose = keys(names)
        for p in places:
            pf, pl = keys(p['names'])
            exact = not full.isdisjoint(pf)
            if not exact and loose.isdisjoint(pl):
                continue
            km = distance_km(lat, lon, p['lat'], p['lon'])
            if km <= 10 and km < best_km and (exact or km <= 6):
                best, best_km = p, km
    else:
        for town, reach in ((True, 2.0), (False, 1.0)):
            for p in places:
                if p['town'] != town or abs(p['lat'] - lat) > 0.02 or p['hebrew']:
                    continue
                km = distance_km(lat, lon, p['lat'], p['lon'])
                if km <= reach and km < best_km:
                    best, best_km = p, km
            if best:
                break
    if best:
        for key, value in zip(('place', 'place_ar', 'place_en'), best['three']):
            if value:
                m[key] = value


def pack(work, date):
    out = work / 'files'
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    by_cell, places = {}, {}
    count = 0
    with open(work / 'elements.jsonl', encoding='utf-8') as f:
        for line in f:
            e = json.loads(line)
            at, t = (e['lat'], e['lon']), e['tags']
            if t.get('religion', '').lower() == 'muslim':
                count += 1
                by_cell.setdefault(cell(*at), []).append(mosque(f"{e['type']}/{e['id']}", at, t))
            elif t.get('place') in KINDS and first(t, 'name') and not first(t, 'amenity'):
                three = tuple(first(t, k) for k in ('name', 'name:ar', 'name:en'))
                places.setdefault(cell(*at), []).append({
                    'lat': at[0], 'lon': at[1], 'three': three,
                    'names': tuple(s for s in three if s),
                    'town': t['place'] in ('city', 'town', 'village'),
                    'hebrew': bool(HEBREW.search(three[0]))})
    tiles = {}
    for (y, x), group in by_cell.items():
        wide = math.ceil(0.1 / max(0.05, math.cos(math.radians(y * CELL))) / CELL)
        near = [p for dy in (-1, 0, 1) for dx in range(-wide, wide + 1)
                for p in places.get((y + dy, x + dx), ())]
        for m in group:
            attach(m, near)
            # Its own area's file, and those it is within the margin of.
            d_lat = MARGIN_KM / 111
            d_lon = d_lat / max(0.05, math.cos(math.radians(m['lat'])))
            for name in {tile_of(m['lat'] + a, m['lon'] + b)
                         for a in (-d_lat, 0, d_lat) for b in (-d_lon, 0, d_lon)}:
                tiles.setdefault(name, []).append(m)
    index = {}
    for name in sorted(tiles):
        body = {'tile': name, 'date': date, 'mosques': sorted(tiles[name], key=lambda m: m['id'])}
        b = gzip.compress(json.dumps(body, ensure_ascii=False, separators=(',', ':'))
                          .encode(), 9, mtime=0)
        (out / f'{name}.json.gz').write_bytes(b)
        index[name] = [len(b), hashlib.sha256(b).hexdigest()]
    (out / 'index.json').write_text(json.dumps({
        'format': 'qc-mosques', 'date': date, 'build': f'mosques-{date}',
        'source': '© OpenStreetMap contributors, ODbL 1.0', 'mosques': count, 'tiles': index,
    }, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')


def check(work, get):
    """Every file the index names is there, whole, and holds what the index says."""
    index = json.loads(get('index.json'))
    assert index['format'] == 'qc-mosques'
    names = list(index['tiles'])

    def one(name):
        size, sha = index['tiles'][name]
        b = get(f'{name}.json.gz')
        if len(b) != size or hashlib.sha256(b).hexdigest() != sha:
            sys.exit(f'{name}: not the file the index names')
        t = json.loads(gzip.decompress(b))
        return sum(1 for m in t['mosques'] if t['tile'] == tile_of(m['lat'], m['lon']))

    with ThreadPoolExecutor(8) as pool:
        own = sum(pool.map(one, names))
    if own != index['mosques']:
        sys.exit(f'{own} mosques in the files, {index["mosques"]} in the index')
    total = sum(v[0] for v in index['tiles'].values())
    log(f'{len(names)} files, {total / 1e6:.1f} MB, largest '
        f'{max(v[0] for v in index["tiles"].values()) / 1e3:.0f} kB, {own:,} mosques, '
        f'{index["date"]}: OK')
    return index


def tile_of(lat, lon):
    """MosqueFiles.tileOf (lib/mosques/mosque_files.dart)."""
    return f'{math.floor(lat / DEGREES) * DEGREES}_{math.floor(lon / DEGREES) * DEGREES}'


def gh(*args, ok=False):
    r = subprocess.run([shutil.which('gh') or 'gh', *args, '-R', GH_REPO], text=True,
                       encoding='utf-8', stdout=subprocess.PIPE, check=not ok)
    return r.stdout if r.returncode == 0 else None


def download_from(tag):
    def get(name):
        for wait in (3, 10, 30, None):
            try:
                url = f'{DOWNLOAD}{tag}/{name}?t={time.time_ns()}'
                with urllib.request.urlopen(url, timeout=60) as r:
                    return r.read()
            except OSError:
                if wait is None:
                    raise
                time.sleep(wait)
    return get


NOTES = ('Mosque files of Quran Companion (Nearby mosques), by area. Data © OpenStreetMap '
         'contributors, available under the Open Database License (ODbL 1.0): '
         'https://www.openstreetmap.org/copyright')


def publish(work):
    out = work / 'files'
    index = json.loads((out / 'index.json').read_text(encoding='utf-8'))
    tag = index['build']
    files = sorted(map(str, out.glob('*.json.gz')))
    if len(files) > 990:
        sys.exit('GitHub takes 1,000 files a release')
    if gh('release', 'view', LATEST, ok=True):
        now = json.loads(download_from(LATEST)('index.json'))
        if index['mosques'] < 0.98 * now['mosques']:
            sys.exit(f'{index["mosques"]} mosques, {now["mosques"]} in the build in use: not whole')
    else:
        gh('release', 'create', LATEST, '--latest=false', '--title',
           'Mosques from OpenStreetMap: the build in use', '--notes', NOTES)
    if not gh('release', 'view', tag, ok=True):
        gh('release', 'create', tag, '--latest=false', '--title',
           f'Mosques from OpenStreetMap, {index["date"]}', '--notes', NOTES)
    for i in range(0, len(files), 100):
        gh('release', 'upload', tag, '--clobber', *files[i:i + 100])
    gh('release', 'upload', tag, '--clobber', str(out / 'index.json'))
    log('uploaded; reading it back')
    check(work, download_from(tag))
    gh('release', 'upload', LATEST, '--clobber', str(out / 'index.json'))
    if json.loads(download_from(LATEST)('index.json'))['build'] != tag:
        sys.exit(f'{LATEST} does not name {tag}')
    log(f'{LATEST} names {tag}')
    builds = sorted(r['tagName'] for r in json.loads(
        gh('release', 'list', '--limit', '500', '--json', 'tagName'))
        if re.fullmatch(r'mosques-\d{4}-\d\d-\d\d', r['tagName']))
    for old in builds[:-KEEP_BUILDS]:
        gh('release', 'delete', old, '--yes', '--cleanup-tag')
        log(f'{old}: deleted')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--work', type=Path, required=True)
    ap.add_argument('--places', action='store_true', help='make the town names instead')
    ap.add_argument('--publish', action='store_true')
    args = ap.parse_args()
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    work = args.work.resolve() / today
    work.mkdir(parents=True, exist_ok=True)
    mosques(work)
    if args.places:
        places(work)
        if args.publish:
            if not gh('release', 'view', PLACES, ok=True):
                gh('release', 'create', PLACES, '--latest=false', '--title',
                   'Town names around the mosques, for the mosque files', '--notes', NOTES)
            gh('release', 'upload', PLACES, '--clobber', str(work / 'places.jsonl.gz'))
        return
    collect(work)
    pack(work, today)
    check(work, lambda name: (work / 'files' / name).read_bytes())
    if args.publish:
        publish(work)


if __name__ == '__main__':
    main()
