"""Maakt de lijst met winkels en andere plekken voor BromNav uit OpenStreetMap.
Gebruik: python maak_plekken.py plekken.osm.pbf doelbestand
Per regel: soort, lengtegraad, breedtegraad (x 100.000), naam, straat, plaats; gescheiden door tabs."""
import sys, gzip
import numpy as np
import osmium

WINKEL = {'supermarket': 's', 'motorcycle': 'm', 'motorcycle_repair': 'm', 'scooter': 'm', 'doityourself': 'b', 'hardware': 'b',
          'hairdresser': 'k', 'car_repair': 'g', 'tyres': 'g', 'bicycle': 'f', 'bakery': 'd', 'pastry': 'd'}
VOORZIENING = {'fuel': 't', 'restaurant': 'e', 'fast_food': 'e', 'cafe': 'e', 'atm': 'p', 'bank': 'p', 'pharmacy': 'a', 'hospital': 'z'}
OVERIG = {
    'amenity': {'bar', 'pub', 'ice_cream', 'food_court', 'cinema', 'theatre', 'library', 'school', 'college', 'university', 'kindergarten',
                'doctors', 'dentist', 'clinic', 'veterinary', 'police', 'fire_station', 'townhall', 'post_office', 'community_centre',
                'place_of_worship', 'marketplace', 'car_wash', 'vehicle_inspection', 'driving_school', 'nightclub', 'arts_centre',
                'events_venue', 'courthouse', 'recycling', 'social_facility', 'animal_shelter', 'casino', 'crematorium', 'ferry_terminal'},
    'leisure': {'park', 'sports_centre', 'sports_hall', 'stadium', 'swimming_pool', 'fitness_centre', 'marina', 'water_park', 'golf_course',
                'nature_reserve', 'bowling_alley', 'amusement_arcade', 'playground', 'beach_resort', 'ice_rink'},
    'tourism': {'hotel', 'hostel', 'motel', 'guest_house', 'museum', 'attraction', 'zoo', 'theme_park', 'camp_site', 'caravan_site', 'viewpoint', 'gallery'},
}
ZONDER_NAAM = {'s': 'Supermarkt', 't': 'Tankstation', 'p': 'Pinautomaat', 'a': 'Apotheek'}      # ook nuttig als er geen naam bij staat
PLAATS = {'city': 5, 'town': 2.5, 'village': 1.2, 'hamlet': .6}                                  # grotere plaats telt van verder weg mee


def soort(t):
    v = t.get('shop')
    if v and v not in ('no', 'vacant'): return WINKEL.get(v, 'w')
    v = t.get('amenity')
    if v in VOORZIENING: return VOORZIENING[v]
    if t.get('railway') == 'station' and t.get('station') not in ('subway', 'light_rail', 'miniature'): return 'r'
    if any(t.get(k) in w for k, w in OVERIG.items()) or t.get('craft') or t.get('healthcare') or t.get('office'): return 'o'
    return None


def schoon(s): return ' '.join((s or '').split())


class Relaties(osmium.SimpleHandler):
    """Grote gebouwen bestaan soms uit meer lijnen; hun plek is die van de eerste buitenrand."""
    def __init__(s): super().__init__(); s.via = {}
    def relation(s, r):
        g = gegevens(r.tags)
        if g:
            w = next((m.ref for m in r.members if m.type == 'w' and m.role in ('outer', '')), None)
            if w: s.via.setdefault(w, []).append(g)


def gegevens(t):
    c = soort(t)
    if not c: return None
    naam = schoon(t.get('name') or t.get('brand') or t.get('operator')) or ZONDER_NAAM.get(c)
    if not naam: return None
    straat = schoon(f"{t.get('addr:street') or ''} {t.get('addr:housenumber') or ''}") if t.get('addr:street') else ''
    return c, naam, straat, schoon(t.get('addr:city'))


class Plekken(osmium.SimpleHandler):
    def __init__(s, via): super().__init__(); s.via = via; s.lijst = []; s.plaatsen = []
    def node(s, n):
        if not n.tags: return
        if n.tags.get('place') in PLAATS and n.tags.get('name'):
            s.plaatsen.append((n.location.lon, n.location.lat, PLAATS[n.tags['place']], schoon(n.tags['name'])))
        g = gegevens(n.tags)
        if g: s.lijst.append((*g, n.location.lon, n.location.lat))
    def way(s, w):
        g = gegevens(w.tags); alle = ([g] if g else []) + s.via.get(w.id, [])
        if not alle: return
        p = [(n.lon, n.lat) for n in w.nodes if n.location.valid()]
        if not p: return
        x = (min(a for a, _ in p) + max(a for a, _ in p)) / 2; y = (min(b for _, b in p) + max(b for _, b in p)) / 2
        for g in alle: s.lijst.append((*g, x, y))


def main(pbf, doel, minimaal=1000):
    r = Relaties(); r.apply_file(pbf)
    h = Plekken(r.via); h.apply_file(pbf, locations=True)
    if len(h.lijst) < int(minimaal): sys.exit('Te weinig plekken gevonden, er ging iets mis.')
    P = np.array([(x * .616, y, g) for x, y, g, _ in h.plaatsen]).reshape(-1, 3)
    uit = set()
    for c, naam, straat, plaats, x, y in h.lijst:
        if not plaats and len(P):
            plaats = h.plaatsen[int(np.argmin(np.hypot(P[:, 0] - x * .616, P[:, 1] - y) / P[:, 2]))][3]
        uit.add((round(y, 2), round(x, 2), f'{c}\t{round(x * 1e5)}\t{round(y * 1e5)}\t{naam}\t{straat}\t{plaats}'))
    g = gzip.compress('\n'.join(r for *_, r in sorted(uit)).encode(), 9, mtime=0)
    open(doel, 'wb').write(g)
    print(f'{len(uit)} plekken, {len(g) / 1e6:.1f} MB')


if __name__ == '__main__': main(*sys.argv[1:4])
