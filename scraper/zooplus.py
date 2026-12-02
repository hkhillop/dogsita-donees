#!/usr/bin/env python3
"""
Récupération des aliments pour chiens Zooplus (un pays à la fois), en une seule passe.

Récupère pour chaque produit : nom, marque, code(s)-barres, composition, analyse
nutritionnelle (quand elle existe). Pas de photos.

Règles respectées (robots.txt + agents.md de Zooplus) :
  - une seule requête à la fois, jamais en parallèle ;
  - pause de 2 à 3 s entre deux pages, pause plus longue si le site ralentit ;
  - un User-Agent qui identifie clairement le robot ;
  - si le site répond « trop de requêtes » ou refuse l'accès de façon répétée, on s'arrête.

Usage :  python scraper/zooplus.py de --shard 0 --shards 3
Sortie : data/eu/zooplus-<pays>.part<shard>.jsonl  (une ligne JSON par produit, reprise possible)
"""
import argparse, gzip, html, json, os, random, re, sys, time, urllib.request, urllib.robotparser
from html.parser import HTMLParser

DOMAINS = {
    'de': 'www.zooplus.de', 'it': 'www.zooplus.it', 'es': 'www.zooplus.es', 'uk': 'www.zooplus.co.uk',
    'nl': 'www.zooplus.nl', 'pl': 'www.zooplus.pl', 'pt': 'www.zooplus.pt', 'be': 'www.zooplus.be',
    'at': 'www.zooplus.at',
}
# Premier niveau d'URL « chiens » selon la langue
DOG_SEGMENTS = {'hunde', 'hund', 'tienda_perros', 'perros_tienda', 'cani', 'cane', 'perros', 'perro', 'dogs', 'dog', 'honden', 'hond', 'psy', 'pies', 'caes', 'cao', 'chiens', 'chien'}
# Mots qui signalent de la nourriture (aliment, friandise, complément) dans l'URL
FOOD_WORDS = ['futter', 'snack', 'leckerli', 'kau', 'nahrungserg', 'food', 'treat', 'chew', 'supplement', 'cibo', 'crocchett',
              'umido', 'integrator', 'comida', 'pienso', 'premio', 'snacks', 'suplement', 'voer', 'snoep', 'karma', 'przysmak',
              'alimenta', 'racao', 'racoes', 'petisco', 'biscott', 'nourriture', 'croquette', 'patee', 'friandise', 'barf', 'dieta', 'diaet', 'diet']

UA = 'DogsitaBot/1.0 (+https://dogsita.fr ; base de compositions pour chiens ; une requete a la fois)'
DELAY = (2.0, 3.0)


def get(url, tries=4):
    wait = 10
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept-Encoding': 'gzip', 'Accept-Language': 'de,en;q=0.5'})
            with urllib.request.urlopen(req, timeout=40) as r:
                data = r.read()
                if r.headers.get('Content-Encoding') == 'gzip':
                    data = gzip.decompress(data)
                return data.decode('utf-8', 'replace')
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code in (403, 429, 503):
                print(f'  ! {e.code} sur {url} — pause {wait}s', flush=True)
                time.sleep(wait); wait *= 3
                continue
            print(f'  ! HTTP {e.code} sur {url}', flush=True); return None
        except Exception as e:
            print(f'  ! {e} sur {url}', flush=True); time.sleep(wait); wait *= 2
    raise RuntimeError(f'Le site refuse les requêtes ({url}) : arrêt pour respecter ses limites.')


def sitemap_urls(domain):
    """Toutes les fiches produits du plan du site, filtrées sur la nourriture pour chiens."""
    index = get(f'https://{domain}/sitemap.xml') or ''
    subs = [u for u in re.findall(r'<loc>([^<]+)</loc>', index) if '/details/' in u]
    urls = []
    for s in subs:
        time.sleep(random.uniform(*DELAY))
        urls += re.findall(r'<loc>([^<]+)</loc>', get(s) or '')
    out = []
    for u in urls:
        parts = u.split('/shop/', 1)[-1].lower().split('/')
        if parts and parts[0] in DOG_SEGMENTS and any(w in '/'.join(parts[1:-1]) for w in FOOD_WORDS):
            out.append(u)
        elif len(parts) == 2 and parts[0] == 'p':   # Belgique : /shop/p/<numéro>, tri fait sur la fiche
            out.append(u)
    return sorted(set(out))


class Panels(HTMLParser):
    """Récupère le texte des onglets de la fiche (composition, analyse…) : <div id="xxx-panel">."""
    def __init__(self):
        super().__init__(); self.panels = {}; self.stack = []; self.cur = None; self.depth = 0
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self.cur is None and tag == 'div' and (a.get('id') or '').endswith('-panel'):
            self.cur = a['id'][:-6]; self.depth = 0; self.panels[self.cur] = []
        if self.cur is not None and tag == 'div': self.depth += 1
        if self.cur is not None and tag in ('br', 'p', 'li', 'tr'): self.panels[self.cur].append('\n')
        if self.cur is not None and tag == 'td': self.panels[self.cur].append(' ')
    def handle_endtag(self, tag):
        if self.cur is not None and tag == 'div':
            self.depth -= 1
            if self.depth == 0: self.cur = None
    def handle_data(self, d):
        if self.cur is not None: self.panels[self.cur].append(d)


ANALYSIS_KEYS = {
    'protein': r'(rohprotein|protein|proteine|proteina|proteína|protéines?|proteïne|eiwit|białko|proteína bruta|crude protein)',
    'fat': r'(rohfett|fettgehalt|fett|grass[ei]|materi[ae] grass[ae]|grasa|matières grasses|mati[eè]re grasse|ruw vet|vetgehalte|vet|tłuszcz|gordura|mat[ée]ria gorda|crude fat|fat content|oils and fats|\bfat)',
    'fiber': r'(rohfaser|faser|fibra|fibre|fiber|cellulose|celstof|vezel|włókno|crude fibre|crude fiber)',
    'ash': r'(rohasche|asche|ceneri|ceniza|cendres|ruwe as|popiół|cinza|crude ash|\bash|materia inorg[aá]nica|mat[ée]ria mineral|materie minerali|sostanze minerali|mati[eè]res? min[ée]rales?)',
    'moisture': r'(feuchtigkeit|feuchte|umidità|humedad|humidité|vocht|wilgotność|humidade|moisture)',
}


ANALYSIS_HEADERS = r'(analytische bestandteile|composants analytiques|constituants analytiques|valeurs analytiques|analyse moyenne|analyse nutritionnelle|apports analytiques|inhaltsstoffe|analytical constituents|typical analysis|componenti analitici|costituenti analitici|valori analitici|componentes anal[ií]ticos|constituants analytiques|analytische bestanddelen|sk[łl]adniki analityczne|constituintes anal[ií]ticos|analytische bestandteile)'


def analysis_section(text):
    """Le texte qui suit un vrai titre « analyse » (évite de lire « protéine de pois 1 % » dans la composition).
    S'il y a plusieurs titres (ex. un rappel en haut de fiche), on garde celui qui donne le plus de valeurs."""
    best = ''
    for m in re.finditer(ANALYSIS_HEADERS, text or '', re.I):
        part = text[m.end():m.end() + 600]
        if len(parse_analysis(part)) > len(parse_analysis(best)): best = part
    return best


def parse_analysis(text):
    out = {}
    for key, rx in ANALYSIS_KEYS.items():
        m = re.search(rx + r'[^0-9%]{0,25}?(\d+(?:[.,]\d+)?)\s*%', text, re.I)
        if m:
            try: out[key] = float(m.group(2).replace(',', '.'))
            except ValueError: pass
    return out


def parse_product(page, url):
    gtins, name, brand = set(), None, None
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page, re.S):
        try: data = json.loads(html.unescape(block))
        except Exception: continue
        items = data if isinstance(data, list) else [data]
        for it in items:
            for node in ([it] + list(it.get('hasVariant', []) if isinstance(it, dict) else [])):
                if not isinstance(node, dict): continue
                if node.get('@type') in ('Product', 'ProductGroup'):
                    name = name or node.get('name')
                    b = node.get('brand'); brand = brand or (b.get('name') if isinstance(b, dict) else b)
                for k in ('gtin13', 'gtin', 'gtin12', 'gtin8', 'gtin14'):
                    if node.get(k): gtins.add(str(node[k]).strip())
    # Données produit parfois rangées dans du JSON « échappé » : on les lit aussi
    flat = page.replace('\\"', '"')
    gtins |= set(re.findall(r'"gtin1[234]"\s*:\s*"(\d{8,14})"', flat))
    if not name:
        m = re.search(r'<meta property="og:title" content="([^"]+)"', page) or re.search(r'<title>([^<]+)</title>', page)
        name = re.split(r'[✓✔►|]', html.unescape(m.group(1)))[0].strip() if m else None
    if not brand:
        m = re.search(r'"brand"\s*:\s*\{[^{}]*"name"\s*:\s*"([^"]+)"', flat) or re.search(r'"brand(?:Name)?"\s*:\s*"([^"]+)"', flat)
        brand = html.unescape(m.group(1)) if m else None
    attributes = {}
    for k, v in re.findall(r'"@type":"PropertyValue","name":"([^"]+)","value":(\[[^\]]*\]|"[^"]*")', flat):
        try: attributes[k.replace(' assortment', '')] = json.loads(v)
        except Exception: pass
    p = Panels(); p.feed(page)
    panels = {k: re.sub(r'[ \t]+', ' ', ''.join(v)).strip() for k, v in p.panels.items()}
    composition = panels.get('ingredients', '')
    analysis_text = ' '.join(v for k, v in panels.items() if 'analyt' in k or 'constituent' in k or 'nutri' in k)
    # Parfois l'analyse est écrite à la suite de la composition ou dans la description
    analysis = (parse_analysis(analysis_text) if analysis_text else {}) \
        or parse_analysis(analysis_section(composition)) or parse_analysis(analysis_section(panels.get('description', '')))
    if not analysis:   # sinon : n'importe quel onglet qui contient un vrai titre « analyse »
        for v in panels.values():
            analysis = parse_analysis(analysis_section(v))
            if analysis: break
    if not composition: return None
    if attributes.get('animal_types') not in (None, 'dog') and 'dog' not in str(attributes.get('animal_types')): return None
    if '/shop/p/' in url:   # adresse sans rubrique (Belgique) : on vérifie sur la fiche que c'est pour chien et que ça se mange
        pt = str(attributes.get('product_type') or '')
        if 'dog' not in str(attributes.get('animal_types')) or not (pt in ('food', 'treat') or pt.startswith('supplement')): return None
    return {'url': url, 'name': name, 'brand': brand, 'gtins': sorted(gtins), 'composition': composition, 'attributes': attributes,
            'analysis': analysis, 'analysis_text': analysis_text[:1500] or None, 'panels': sorted(panels)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('country', choices=sorted(DOMAINS))
    ap.add_argument('--shard', type=int, default=0); ap.add_argument('--shards', type=int, default=1)
    ap.add_argument('--limit', type=int, default=0, help='pour un essai rapide')
    ap.add_argument('--max-minutes', type=int, default=340, help='arrêt propre avant la limite de 6 h de GitHub')
    a = ap.parse_args()
    domain = DOMAINS[a.country]
    rp = urllib.robotparser.RobotFileParser(f'https://{domain}/robots.txt'); rp.read()

    out_path = f'data/eu/zooplus-{a.country}.part{a.shard}.jsonl'
    os.makedirs('data/eu', exist_ok=True)
    done = set()
    if os.path.exists(out_path):
        for line in open(out_path, encoding='utf-8'):
            try: done.add(json.loads(line)['url'])
            except Exception: pass

    print(f'Plan du site de {domain}…', flush=True)
    urls = sitemap_urls(domain)
    urls = [u for i, u in enumerate(urls) if i % a.shards == a.shard]
    if a.limit: urls = urls[:a.limit]
    todo = [u for u in urls if u not in done and rp.can_fetch(UA, u)]
    print(f'{len(urls)} fiches dans cette part, {len(done)} déjà faites, {len(todo)} à récupérer.', flush=True)

    start = time.time(); saved = 0
    with open(out_path, 'a', encoding='utf-8') as f:
        for i, u in enumerate(todo, 1):
            if (time.time() - start) / 60 > a.max_minutes:
                print('Temps maximum atteint : arrêt propre, relancer pour continuer.', flush=True); break
            time.sleep(random.uniform(*DELAY))
            page = get(u)
            if not page: continue
            prod = parse_product(page, u)
            if prod:
                prod['country'] = a.country; prod['source'] = domain
                f.write(json.dumps(prod, ensure_ascii=False) + '\n'); f.flush(); saved += 1
            if i % 100 == 0:
                print(f'  {i}/{len(todo)} pages, {saved} produits avec composition', flush=True)
    print(f'Terminé : {saved} nouveaux produits dans {out_path}', flush=True)


if __name__ == '__main__':
    sys.exit(main())
