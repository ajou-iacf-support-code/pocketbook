# -*- coding: utf-8 -*-
"""대학 좌표 만들기 (한 번만 실행)
data/univ_research.json 의 대학 주소를 OpenStreetMap(Nominatim)으로 위도·경도로 바꿔
data/univ_geo.json 에 저장합니다. 이미 좌표가 있는 대학은 건너뜁니다(새 대학만 추가).
Nominatim 이용 규칙에 따라 1초에 1건씩 조회합니다.
사용: python scripts/geocode.py            (없는 것만)
      python scripts/geocode.py --all      (전부 다시)
"""
import json, os, re, sys, time
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, 'data', 'univ_research.json')
OUT = os.path.join(ROOT, 'data', 'univ_geo.json')
UA = 'ajou-iacf-pocketbook/1.0 (+https://github.com/ajou-iacf-support-code/pocketbook)'
API = 'https://nominatim.openstreetmap.org/search'
S = requests.Session(); S.headers['User-Agent'] = UA
last = [0.0]

def q(params):
    wait = 1.1 - (time.time() - last[0])
    if wait > 0: time.sleep(wait)
    p = dict(format='jsonv2', countrycodes='kr', limit=5, **{'accept-language': 'ko'}); p.update(params)
    for t in range(3):
        try:
            r = S.get(API, params=p, timeout=30); last[0] = time.time()
            if r.status_code == 200: return r.json()
            print('  HTTP', r.status_code); time.sleep(5 * (t + 1))
        except Exception as e:
            last[0] = time.time(); print('  ERR', e); time.sleep(5 * (t + 1))
    return []

def city_of(addr):
    # '경기도 수원시 영통구 월드컵로 206' -> '수원'
    parts = addr.split()
    for w in parts[1:3]:
        m = re.match(r'^(.+?)(시|군)$', w)
        if m and len(m.group(1)) >= 1: return m.group(1)
    if len(parts) > 1: return re.sub(r'(구|군|시)$', '', parts[1])
    return ''

def ok(res, addr):
    c = city_of(addr)
    return (not c) or (c in res.get('display_name', ''))

def pick(results, addr, prefer_univ=False):
    good = [r for r in results if ok(r, addr)]
    if prefer_univ:
        u = [r for r in good if r.get('type') in ('university', 'college') or r.get('category') == 'amenity']
        if u: return u[0]
    return good[0] if good else None

def strip_no(addr):  # 번지 제거 -> 도로까지
    return re.sub(r'\s+[\d\-]+(번길\s*[\d\-]+)?$', '', addr).strip()

def area(addr):
    p = addr.split()
    return ' '.join(p[:3]) if len(p) >= 3 else addr

def geocode(s):
    addr, name = s.get('addr', ''), s.get('q') or s['k']
    main = '_' not in s['k'] and not s.get('was')   # 본교(이름 검색이 가장 정확)
    tries = []
    if main: tries.append(('name', {'q': name}, True))
    if addr:
        tries += [('addr', {'q': addr}, False)]
        if not main: tries.append(('name', {'q': f'{name} {city_of(addr)}'}, True))
        tries += [('road', {'q': strip_no(addr)}, False), ('area', {'q': area(addr)}, False)]
    for how, params, pu in tries:
        r = pick(q(params), addr, pu)
        if r: return [round(float(r['lat']), 5), round(float(r['lon']), 5), how]
    return None

def main():
    data = json.load(open(SRC, encoding='utf-8'))
    geo = {}
    if os.path.exists(OUT) and '--all' not in sys.argv:
        geo = json.load(open(OUT, encoding='utf-8')).get('geo', {})
    todo = [s for s in data['schools'] if s['k'] not in geo]
    print(f'대학 {len(data["schools"])}곳 중 {len(todo)}곳 조회')
    miss = []
    for i, s in enumerate(todo, 1):
        g = geocode(s)
        if g: geo[s['k']] = g
        else: miss.append(s['k'])
        print(f'[{i}/{len(todo)}] {s["k"]}: {g}')
        if i % 20 == 0: save(geo, miss)
    save(geo, miss)
    print('완료. 위치를 못 찾은 대학:', miss or '없음')

def save(geo, miss):
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'updated': time.strftime('%Y-%m-%d'), 'source': 'OpenStreetMap Nominatim',
               'missing': miss, 'geo': geo}, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=0)

if __name__ == '__main__':
    main()
