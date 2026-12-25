"""Maakt het wegennet voor BromNav uit OpenStreetMap, met de Nederlandse regels voor de bromfiets (geel kenteken).
Gebruik: python maak_wegen.py kaart.osm.pbf doelmap"""
import sys, os, math, gzip, json, re, datetime
from array import array
from collections import defaultdict
import numpy as np
import osmium

STAP_LAT, STAP_LON = 0.1, 0.15          # grootte van een kaarttegel in graden
AUTOWEGEN = {'motorway', 'trunk', 'primary', 'secondary', 'tertiary'}
WEGEN = AUTOWEGEN | {'unclassified', 'residential', 'living_street', 'service', 'track', 'road', 'busway'}
PADEN = {'cycleway', 'path', 'footway', 'pedestrian', 'bridleway'}
SOORT = {'motorway': 0, 'trunk': 1, 'primary': 2, 'secondary': 3, 'tertiary': 4, 'unclassified': 5, 'road': 5,
         'residential': 6, 'living_street': 7, 'service': 8, 'busway': 8, 'track': 9, 'ferry': 11}   # 10 = bromfietspad
JA = {'yes', 'designated', 'permissive', 'official'}
BESTEMMING = {'destination', 'residents', 'customers', 'delivery', 'permit'}
NEE = {'no', 'use_sidepath', 'private', 'agricultural', 'forestry', 'agricultural;forestry', 'emergency', 'psv', 'bus', 'military'}
# vlaggen
HEEN, TERUG, ROTONDE, BEST, ONVERHARD, SNEL, NAAST = 1, 2, 4, 8, 16, 32, 64
AUTO_HEEN, AUTO_TERUG = 128, 256        # rijrichting van verboden wegen, alleen om afslagen op rotondes te tellen


def snelheid(t):
    for k in ('maxspeed:moped', 'maxspeed', 'maxspeed:forward', 'maxspeed:backward', 'maxspeed:type', 'zone:traffic', 'source:maxspeed'):
        v = t.get(k)
        if not v: continue
        m = re.match(r'\d+', v)
        if m: return min(int(m.group()), 130)
        s = {'nl:urban': 50, 'nl:rural': 80, 'nl:trunk': 100, 'nl:motorway': 100, 'nl:zone30': 30, 'walk': 15, 'nl:living_street': 15}.get(v.lower())
        if s: return s
    return 0


def beoordeel(t):
    """-> None (niet nodig) of (soort, vlaggen, limiet). Zonder HEEN/TERUG is de weg verboden voor de brommer."""
    h = t.get('highway'); veer = t.get('route') == 'ferry'
    if not h and not veer: return None
    if t.get('area') == 'yes' or h in ('construction', 'proposed'): return None
    moped = t.get('moped'); bord = (t.get('traffic_sign') or '').replace(' ', '')
    if veer:
        mag = moped in JA or (moped is None and (t.get('motor_vehicle') in JA or t.get('motorcar') in JA) and t.get('access') not in NEE)
        return (11, HEEN | TERUG, 0) if mag else None
    link = h.endswith('_link'); basis = h[:-5] if link else h
    if basis not in WEGEN and basis not in PADEN: return None
    lim = snelheid(t); vl = 0
    if basis in PADEN:
        # Alleen een echt bromfietspad (G12a) of een pad dat uitdrukkelijk open is voor brommers
        if not (moped in JA or moped in BESTEMMING or (moped is None and re.search(r'G12a', bord))): return None
        mag, soort = True, 10
        zone = ' '.join(filter(None, (t.get('zone:traffic'), t.get('maxspeed:type'), t.get('source:maxspeed')))).lower()
        if lim == 0 or 'nl:' in zone and not t.get('maxspeed'):
            lim = 30 if 'urban' in zone else 40 if 'rural' in zone else 0
        lim = min(lim, 40)
        if moped in BESTEMMING: vl |= BEST
    else:
        soort = SOORT[basis]
        if moped is not None: mag = moped not in NEE
        else:
            mag = True
            for k in ('motor_vehicle', 'vehicle', 'access'):
                v = t.get(k)
                if v is None: continue
                if v in NEE: mag = False
                elif v in BESTEMMING: vl |= BEST
                break
            # Geen autosnelweg, geen autoweg
            if basis == 'motorway' or t.get('motorroad') == 'yes': mag = False
            if re.search(r'C9|C13|C15|G3\b|G1\b', bord): mag = False
            # 70+ waar ook de fiets niet mag: daar hoort een brommer op het pad ernaast
            if lim >= 70 and t.get('bicycle') in ('no', 'use_sidepath'): mag = False
            if basis == 'trunk' and moped is None and t.get('bicycle') not in JA: mag = False
            if basis == 'busway' or (basis == 'service' and t.get('service') == 'bus'): mag = False
        if moped is not None and (basis == 'motorway' or t.get('motorroad') == 'yes'): mag = False
        if moped in BESTEMMING: vl |= BEST
        if mag and lim >= 70 and moped not in JA and soort <= 4: vl |= SNEL     # doorgaande 70/80-weg: alleen in nood
        if not mag and basis in ('service', 'track', 'busway'): return None
    if t.get('surface') in ('unpaved', 'dirt', 'sand', 'grass', 'ground', 'earth', 'mud', 'gravel', 'fine_gravel', 'woodchips') or \
       t.get('tracktype') in ('grade3', 'grade4', 'grade5') or (basis == 'track' and 'surface' not in t and t.get('tracktype') != 'grade1'):
        vl |= ONVERHARD
    rond = t.get('junction') in ('roundabout', 'circular')
    if rond: vl |= ROTONDE
    if not mag: vl |= {'yes': 128, '-1': 256}.get(t.get('oneway') or ('yes' if rond or basis == 'motorway' else 'no'), 384)
    if mag:
        een = t.get('oneway:moped') or t.get('oneway:mofa') if moped in JA or t.get('oneway:moped') else None
        een = een or t.get('oneway') or ('yes' if rond else 'no')
        vl |= {'yes': HEEN, 'true': HEEN, '1': HEEN, '-1': TERUG, 'reverse': TERUG}.get(een, HEEN | TERUG)
        if t.get('moped:forward') in NEE: vl &= ~HEEN
        if t.get('moped:backward') in NEE: vl &= ~TERUG
        if t.get('moped:forward') in JA: vl |= HEEN
        if t.get('moped:backward') in JA: vl |= TERUG
    return soort, vl, lim


class Eerste(osmium.SimpleHandler):
    """Telt knooppunten en verzamelt afslagverboden."""
    def __init__(s):
        super().__init__(); s.knopen = array('q'); s.eind = array('q'); s.verbod = []; s.dicht = set()
    def node(s, n):
        t = n.tags
        if not t: return
        m = t.get('moped')
        if m in NEE or (m is None and t.get('barrier') in ('gate', 'lift_gate', 'swing_gate', 'block', 'bus_trap', 'sump_buster', 'debris', 'fence', 'jersey_barrier')
                        and (t.get('barrier') in ('bus_trap', 'sump_buster', 'debris', 'fence', 'jersey_barrier') or
                             (t.get('motor_vehicle') or t.get('vehicle') or t.get('access')) in NEE)):
            s.dicht.add(n.id)
    def way(s, w):
        if len(w.nodes) < 2 or beoordeel(w.tags) is None: return
        r = [n.ref for n in w.nodes]; s.knopen.extend(r); s.eind.append(r[0]); s.eind.append(r[-1])
    def relation(s, r):
        t = r.tags
        if not (t.get('type') or '').startswith('restriction'): return
        soort = t.get('restriction:moped') or t.get('restriction')
        if not soort or 'moped' in (t.get('except') or '') or 'mofa' in (t.get('except') or ''): return
        van = [m.ref for m in r.members if m.role == 'from' and m.type == 'w']; naar = [m.ref for m in r.members if m.role == 'to' and m.type == 'w']
        via = [m.ref for m in r.members if m.role == 'via' and m.type == 'n']
        if len(via) == 1 and van and naar:
            for a in van:
                for b in naar: s.verbod.append((via[0], a, b, 1 if soort.startswith('only') else 0))


def varint(b, v):
    v = (v << 1) ^ (v >> 63)
    while v > 127: b.append(v & 127 | 128); v >>= 7
    b.append(v)


class Tegel:
    __slots__ = ('buf', 'n', 'namen', 'lijst', 'x', 'y', 'verbod')
    def __init__(s): s.buf = bytearray(); s.n = 0; s.namen = {}; s.lijst = []; s.x = s.y = 0; s.verbod = []


def vak(x, y): return (math.floor(x / 1e6 / STAP_LON + 1e-9), math.floor(y / 1e6 / STAP_LAT + 1e-9))
def cel(x, y): return (int(x // 300) << 32) | int(y // 180)        # ongeveer 20 x 20 meter


def punten_langs(p, stap=15):
    for (x1, y1), (x2, y2) in zip(p, p[1:]):
        n = max(1, int(math.hypot((x2 - x1) * .068, (y2 - y1) * .111) / stap))
        for i in range(n): yield x1 + (x2 - x1) * i / n, y1 + (y2 - y1) * i / n


class Paden(osmium.SimpleHandler):
    """Onthoudt waar bromfietspaden liggen."""
    def __init__(s): super().__init__(); s.cellen = set()
    def way(s, w):
        if w.tags.get('highway') not in PADEN: return
        b = beoordeel(w.tags)
        if b is None: return
        p = [(n.lon * 1e6, n.lat * 1e6) for n in w.nodes if n.location.valid()]
        for x, y in punten_langs(p): s.cellen.add(cel(x, y))


class Tweede(osmium.SimpleHandler):
    def __init__(s, kruis, eerste, cellen):
        super().__init__(); s.kruis = kruis; s.dicht = eerste.dicht; s.cellen = cellen; s.tegels = defaultdict(Tegel); s.aantal = 0
        s.via = {v[0] for v in eerste.verbod}; s.plek = {}
    def way(s, w):
        b = beoordeel(w.tags)
        if b is None: return
        soort, vl, lim = b; t = w.tags
        N = [(n.ref, round(n.lon * 1e6), round(n.lat * 1e6)) for n in w.nodes if n.location.valid()]
        if len(N) < 2: return
        ids = np.fromiter((n[0] for n in N), dtype=np.int64, count=len(N))
        i = np.searchsorted(s.kruis, ids); i[i == len(s.kruis)] = 0
        kr = s.kruis[i] == ids; kr[0] = kr[-1] = True
        naam = t.get('name') or ''; ref = t.get('ref') or ''
        if ref and soort <= 4: naam = f'{naam} ({ref})' if naam else ref
        deel = [N[0]]
        for k in range(1, len(N)):
            deel.append(N[k])
            if not kr[k]: continue
            s.schrijf(w.id, deel, soort, vl, lim, naam, t.get('bicycle')); deel = [N[k]]
    def schrijf(s, wid, deel, soort, vl, lim, naam, fiets):
        for r, x, y in (deel[0], deel[-1]):
            if r in s.via: s.plek[r] = (x, y)
        if any(r in s.dicht for r, _, _ in deel): vl &= ~(HEEN | TERUG)
        p = [deel[0][1:]]
        for q in deel[1:]:
            if q[1:] != p[-1]: p.append(q[1:])
        if len(p) < 2: return
        if vl & 3 and soort < 9 and (vl & SNEL or lim >= 70 or fiets in ('no', 'use_sidepath')):
            raak = tot = 0
            for x, y in punten_langs(p):
                tot += 1
                raak += any(cel(x + dx, y + dy) in s.cellen for dx in (-300, 0, 300) for dy in (-180, 0, 180))
            if raak > .6 * tot: vl |= NAAST | (SNEL if lim >= 70 else 0)
        # Vakken van begin en eind; lange stukken (veerpont) komen in beide
        for v in {vak(*p[0]), vak(*p[-1])}:
            T = s.tegels[v]
            ni = T.namen.get(naam)
            if ni is None: ni = T.namen[naam] = len(T.lijst); T.lijst.append(naam)
            b = T.buf
            for z in (vl, soort, lim, ni, wid, len(p)): varint(b, z)
            for x, y in p: varint(b, x - T.x); varint(b, y - T.y); T.x, T.y = x, y
            T.n += 1
        s.aantal += 1


def main(pbf, doel):
    os.makedirs(doel, exist_ok=True)
    e = Eerste(); e.apply_file(pbf); print('knopen', len(e.knopen), flush=True)
    u, c = np.unique(np.frombuffer(e.knopen, dtype=np.int64), return_counts=True)
    kruis = np.union1d(u[c > 1], np.unique(np.frombuffer(e.eind, dtype=np.int64))); del u, c; e.knopen = None
    pad = Paden(); pad.apply_file(pbf, locations=True); print('bromfietspad-cellen', len(pad.cellen), flush=True)
    h = Tweede(kruis, e, pad.cellen); h.apply_file(pbf, locations=True)
    for v, a, b, only in e.verbod:
        if v in h.plek:
            x, y = h.plek[v]; T = h.tegels.get(vak(x, y))
            if T: T.verbod.append((x, y, a, b, only))
    tot = 0; namen = []
    for (x, y), T in h.tegels.items():
        n = '\n'.join(s.replace('\n', ' ') for s in T.lijst).encode()
        b = bytearray(); varint(b, len(n)); b += n; varint(b, T.n); b += T.buf; varint(b, len(T.verbod))
        for r in T.verbod:
            for z in r: varint(b, z)
        g = gzip.compress(bytes(b), 9, mtime=0); tot += len(g); namen.append(f'{x}_{y}')
        open(f'{doel}/{x}_{y}.bin', 'wb').write(g)
    if h.aantal < 100: sys.exit('Te weinig wegen gevonden, er ging iets mis.')
    json.dump({'datum': datetime.date.today().isoformat(), 'stapLat': STAP_LAT, 'stapLon': STAP_LON, 'tegels': sorted(namen)}, open(f'{doel}/info.json', 'w'))
    print(f'{h.aantal} wegdelen, {len(namen)} tegels, {tot / 1e6:.1f} MB')


if __name__ == '__main__': main(*sys.argv[1:3])
