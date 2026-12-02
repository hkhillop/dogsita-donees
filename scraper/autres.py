#!/usr/bin/env python3
"""
Récupération des aliments pour chiens sur les autres sites (hors Zooplus).
Mêmes règles que pour Zooplus : une seule requête à la fois par site, 2 à 3 s entre deux pages,
robots.txt respecté, User-Agent DogsitaBot, arrêt si le site refuse. Pas de photos.

Sites :
  fressnapf  www.fressnapf.de (Allemagne)      maxizoo  www.maxizoo.fr (France, même groupe)
  kiwoko     www.kiwoko.com (Espagne ; même catalogue que Tiendanimal)
(Pets at Home retiré : pas de codes-barres. Arcaplanet retiré : bloque les robots.)

Usage : python scraper/autres.py fressnapf [--limit 20]
Sortie : data/eu/<site>.jsonl (une ligne par produit, reprise possible)
"""
import argparse, html, json, os, random, re, sys, time, urllib.robotparser
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from zooplus import get, parse_analysis, analysis_section, UA, DELAY  # noqa: E402

SITES = {
    'fressnapf': {'domain': 'www.fressnapf.de', 'country': 'de', 'sitemaps': ['https://www.fressnapf.de/sitemap-product.xml'],
                  'extra': r'snack|leckerli|kau|knochen|ohr|pansen|dental|zahn|nahrungserg|ergaenzung|ergänzung|gelenk|vitamin|mineral|oel|öl|pulver|tablette|probiot|lachsöl|barf',
                  'dog': r'hund|welpe', 'food': r'futter|snack|leckerli|kau|nahrungserg|barf|diaet|diät|zahnpflege-?sticks|menue|menü|pastete|vet'},
    'maxizoo': {'domain': 'www.maxizoo.fr', 'country': 'fr', 'sitemaps': ['https://www.maxizoo.fr/sitemap-product.xml'],
                'extra': r'friandise|snack|os-|mastication|dental|dentaire|complement|vitamine|huile|poudre|comprime|articulation|probiot|barf|biscuit|baton|oreille',
                'dog': r'chien|chiot', 'food': r'croquette|patee|pâtée|friandise|nourriture|aliment|snack|os-a-macher|complement|barf|menu|terrine|mousse|bouchee|sachet|boite|vet'},
    'kiwoko': {'domain': 'www.kiwoko.com', 'country': 'es', 'sitemaps': ['https://www.kiwoko.com/sitemap-products_0.xml', 'https://www.kiwoko.com/sitemap-products_1.xml'],
               'dog': r'/perros/', 'food': r'comida|pienso|snack|premio|golosina|dieta|suplement|barf'},
}

COMPO_HEADERS = r'(zusammensetzung|composition|composición|composicion|ingredientes|ingredients|composizione)'
STOP_HEADERS = r'(analytische bestandteile|constituants analytiques|componentes anal[ií]ticos|analytical constituents|typical analysis|' \
               r'zusatzstoffe|ernährungsphysiologische|additifs|aditivos|additives|nutritional additives|fütterungsempfehlung|' \
               r'recommandation|recomendaci|feeding guide|instructions|about the brand|instrucciones)'


def sitemap_urls(cfg):
    urls = []
    for sm in cfg['sitemaps']:
        time.sleep(random.uniform(*DELAY))
        t = get(sm) or ''
        for u in re.findall(r'<loc>\s*([^<\s]+)\s*</loc>', t):
            low = html.unescape(u).lower()
            other = re.search(r'katze|kitten|chat-|chaton|gato|/gatos/|cat-|vogel|oiseau|fisch|poisson|nager|rongeur|lapin|kaninchen|pferd|cheval|reptil|aquar|terrar', low)
            if other: continue
            if re.search(cfg['dog'], low) and re.search(cfg['food'], low):
                urls.append(html.unescape(u))
            elif cfg.get('extra') and re.search(cfg['extra'], low):
                urls.append(html.unescape(u))   # friandise/complément sans le mot « chien » dans l'adresse : vérifié sur la page
    return list(dict.fromkeys(urls))


def plain(fragment):
    t = re.sub(r'(?i)<br\s*/?>|</p>|</li>|</tr>|</h\d>', '\n', fragment)
    t = re.sub(r'<[^>]+>', ' ', t)
    t = html.unescape(t).replace('\\r', ' ').replace('\\n', '\n').replace('\\t', ' ')
    t = re.sub(r'[ \t\r\xa0]+', ' ', t)
    return re.sub(r'\n\s*\n+', '\n', t).strip()


def composition_from(text):
    """La composition : le texte après un titre « Composition », jusqu'au titre suivant.
    On préfère un titre suivi de « : » (évite les phrases de présentation qui contiennent le mot)."""
    best, best_score = '', -1
    for m in re.finditer(COMPO_HEADERS + r'(\s*:)?\s*', text, re.I):
        rest = text[m.end():m.end() + 2500]
        stop = re.search(STOP_HEADERS, rest, re.I)
        comp = rest[:stop.start()] if stop else rest[:1500]
        comp = re.sub(r'^\s*(ingredientes|ingredients)\s*:?\s*', '', comp.strip(), flags=re.I).strip(' :.-\n')
        if len(comp) > 25 and comp.count(',') >= 2 and '":"' not in comp[:80]:
            score = (2 if m.group(2) else 0) + (1 if re.search(r'\d\s*%', comp[:300]) else 0) \
                + (2 if not re.match(r'ingredient', m.group(1), re.I) else 0) - (3 if re.search(r'\b(our|their|every|benefits|recipes?)\b', comp[:200], re.I) else 0)
            if score > best_score: best, best_score = comp[:2000], score
    return best


def parse(page, url, cfg):
    name = brand = None; gtins = set(); desc = ''
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page, re.S):
        try: data = json.loads(block)
        except Exception:
            try: data = json.loads(html.unescape(block))
            except Exception: continue
        items = data if isinstance(data, list) else data.get('@graph', [data]) if isinstance(data, dict) else []
        for it in items:
            if not isinstance(it, dict) or it.get('@type') not in ('Product', 'ProductGroup'): continue
            for node in [it] + [v for v in it.get('hasVariant', []) if isinstance(v, dict)]:
                for k in ('gtin13', 'gtin', 'gtin12', 'gtin8', 'gtin14'):
                    if node.get(k): gtins.add(str(node[k]).strip())
            name = name or it.get('name')
            b = it.get('brand'); brand = brand or (b.get('name') if isinstance(b, dict) else b)
            desc = desc or (it.get('description') or '')
    flat = page.replace('\\"', '"')
    gtins |= set(re.findall(r'"(?:gtin1[234]|ean)"\s*:\s*"(\d{8,14})"', flat))
    if not name:
        m = re.search(r'<meta property="og:title" content="([^"]+)"', page) or re.search(r'<title>([^<]+)</title>', page)
        name = html.unescape(m.group(1)).split('|')[0].strip() if m else None
    # Texte : d'abord la description structurée (Fressnapf/Maxi Zoo y mettent composition + analyse), puis la page
    body = page.split('<body', 1)[-1]
    body = re.sub(r'(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>', ' ', body)
    texts = [plain(desc), plain(body)]
    comps = [composition_from(t) for t in texts]
    composition = max(comps, key=lambda c: (bool(c), ('%' in c[:300]), -len(c) if c else 0))
    analysis = next((a for a in (parse_analysis(analysis_section(t)) for t in texts) if a), {})
    if not composition: return None
    if not re.search(cfg['dog'].replace('/', ''), url.lower()):
        about = ((name or '') + ' ' + (desc or '') + ' ' + texts[1][:4000]).lower()
        if not re.search(r'hund|chien|chiot|welpe|dog|perro', about) or re.search(r'f[üu]r katzen\b(?! und hund)|pour chats?\b(?! et chien)', (name or '').lower()):
            return None   # pas pour les chiens
    return {'url': url, 'name': name, 'brand': brand, 'gtins': sorted(g for g in gtins if g.isdigit()),
            'composition': composition, 'analysis': analysis, 'country': cfg['country'], 'source': cfg['domain']}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('site', choices=sorted(SITES))
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--max-minutes', type=int, default=340)
    a = ap.parse_args(); cfg = SITES[a.site]; start = time.time()
    out_path = f'data/eu/{a.site}.jsonl'; os.makedirs('data/eu', exist_ok=True)
    done = set()
    if os.path.exists(out_path):
        for line in open(out_path, encoding='utf-8'):
            try: done.add(json.loads(line)['url'])
            except Exception: pass
    seen_path = f'data/eu/{a.site}.vues.txt'   # fiches déjà ouvertes sans composition : on ne les rouvre pas
    if os.path.exists(seen_path): done |= set(open(seen_path, encoding='utf-8').read().split())
    rp = urllib.robotparser.RobotFileParser()   # lu avec notre User-Agent (certains sites refusent celui de Python)
    rp.parse((get(f'https://{cfg["domain"]}/robots.txt') or '').splitlines())
    urls = [u for u in sitemap_urls(cfg) if rp.can_fetch(UA, u)]
    todo = [u for u in urls if u not in done]
    if a.limit: todo = todo[:a.limit]
    print(f'{cfg["domain"]} : {len(urls)} fiches chiens/nourriture, {sum(u in done for u in urls)} déjà vues, {len(todo)} à récupérer maintenant.', flush=True)
    saved = 0
    with open(out_path, 'a', encoding='utf-8') as f, open(seen_path, 'a', encoding='utf-8') as fs:
        for i, u in enumerate(todo, 1):
            if (time.time() - start) / 60 > a.max_minutes:
                print('Temps maximum atteint : arrêt propre, relancer pour continuer.', flush=True); break
            time.sleep(random.uniform(*DELAY))
            page = get(u)
            p = parse(page, u, cfg) if page else None
            if p: f.write(json.dumps(p, ensure_ascii=False) + '\n'); f.flush(); saved += 1
            else: fs.write(u + '\n'); fs.flush()
            if i % 100 == 0: print(f'  {i}/{len(todo)} pages, {saved} produits avec composition', flush=True)
    print(f'Terminé : {saved} nouveaux produits dans {out_path}', flush=True)


if __name__ == '__main__':
    main()
