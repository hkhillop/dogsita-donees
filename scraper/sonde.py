#!/usr/bin/env python3
"""
Reconnaissance d'un site (avant d'écrire son programme) : règles robots, plan du site,
et structure de 2 fiches produits. Quelques pages seulement, une à la fois, 3 s entre deux.
Affiche un rapport (pas de données produits enregistrées).

Usage : python scraper/sonde.py www.fressnapf.de [mot_url_produit ...]
"""
import gzip, json, re, sys, time, urllib.request

UA = 'DogsitaBot/1.0 (+https://dogsita.fr ; base de compositions pour chiens ; une requete a la fois)'
KEYWORDS = ['composici', 'anal&iacute;tic', 'analític', 'nutritional', 'zusammensetzung', 'analytische bestandteile', 'composition', 'constituants analytiques', 'composizione',
            'componenti analitici', 'composición', 'componentes analíticos', 'ingredients', 'analytical constituents',
            'typical analysis', 'gtin', 'ean']


def get(url):
    time.sleep(3)
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept-Encoding': 'gzip', 'Accept': '*/*'})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            data = r.read()
            if r.headers.get('Content-Encoding') == 'gzip' or url.endswith('.gz'):
                try: data = gzip.decompress(data)
                except Exception: pass
            return r.status, data.decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        body = e.read()[:3000].decode('utf-8', 'replace')
        return e.code, body
    except Exception as e:
        return None, str(e)


def blocked(text):
    t = text.lower()
    return any(k in t for k in ['just a moment', 'cf-chl', 'captcha', 'access denied', 'datadome', 'perimeterx', 'incapsula', 'akamai'])


def main():
    domain = sys.argv[1]
    args = sys.argv[2:]
    forced = [a for a in args if a.startswith('http')]
    hints = [h.lower() for h in args if not h.startswith('http')] or ['hund', 'chien', 'cane', 'perro', 'dog']
    base = f'https://{domain}'
    print(f'===== {domain} =====')
    st, robots = get(base + '/robots.txt')
    print(f'robots.txt : {st}, bloqué={blocked(robots)}')
    print('\n'.join(l for l in robots.splitlines()
                    if re.match(r'\s*(user-agent|disallow|allow|crawl-delay|sitemap)', l, re.I))[:3000])
    for extra in ('/agents.md', '/llms.txt'):
        st, t = get(base + extra)
        if st == 200 and not t.lstrip().lower().startswith('<!doctype'):
            print(f'--- {extra} ---\n{t[:1500]}')
    sitemaps = re.findall(r'(?im)^\s*sitemap:\s*(\S+)', robots) or [base + '/sitemap.xml']
    product_urls, seen = [], 0
    queue = forced or list(sitemaps)[:5]
    if forced: print('(plan imposé, robots lu ci-dessus)')
    while queue and seen < 8:
        sm = queue.pop(0); seen += 1
        st, t = get(sm)
        locs = re.findall(r'<loc>\s*([^<\s]+)\s*</loc>', t)
        print(f'plan {sm} : {st}, {len(locs)} liens, bloqué={blocked(t)}')
        if '<sitemapindex' in t:
            subs = sorted(locs, key=lambda u: (not re.search(r'product|produkt|prodotti|producto|artikel|p-', u, re.I), u))
            print('  sous-plans :', ', '.join(subs[:25]))
            queue = subs[:6] + queue
        else:
            dogs = [u for u in locs if any(h in u.lower() for h in hints)]
            print(f'  dont {len(dogs)} avec un mot « chien » ; exemples :', *dogs[:5], sep='\n    ')
            product_urls += dogs
    # 2 fiches : on prend des URL qui ressemblent à des fiches (longues, avec un numéro)
    cands = [u for u in product_urls if re.search(r'\d{4,}', u)] or product_urls
    for u in cands[:2]:
        st, page = get(u)
        print(f'--- fiche {u} : {st}, {len(page)} caractères, bloqué={blocked(page)}')
        lds = re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page, re.S)
        types = []
        for b in lds:
            try:
                d = json.loads(b); items = d if isinstance(d, list) else d.get('@graph', [d])
                for it in items:
                    if isinstance(it, dict):
                        types.append(it.get('@type'))
                        if it.get('@type') in ('Product', 'ProductGroup'):
                            print('  JSON-LD Product, clés :', sorted(it.keys()))
            except Exception: pass
        print('  JSON-LD types :', types)
        import html as H
        page = H.unescape(page); low = page.lower()
        for k in KEYWORDS:
            i = low.find(k)
            if i >= 0:
                snippet = re.sub(r'<[^>]+>', ' ', page[i:i + 400]); snippet = re.sub(r'\s+', ' ', snippet)
                print(f'  « {k} » ({low.count(k)}x) : {snippet[:300]}')
        print('  __NEXT_DATA__' if '__NEXT_DATA__' in page else '', 'window.__' if 'window.__' in page else '')


if __name__ == '__main__':
    main()
