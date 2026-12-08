"""Cliente de páginas públicas da seção Tables do FearLess Revolution."""

import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from . import engine

BASE = 'https://fearlessrevolution.com/'
TABLES = BASE + 'viewforum.php?f=4'
MAX_TABLE = 20 * 1024 * 1024


class VerificationRequired(OSError):
    pass


class InvalidTable(ValueError):
    pass


def search_url(query):
    return BASE + 'search.php?' + urlencode({
        'keywords': query, 'fid[]': 4, 'sf': 'titleonly', 'sr': 'topics',
    }) if query else TABLES


def forum_url(url):
    parts = urlsplit(urljoin(BASE, url))
    if parts.scheme != 'https' or parts.netloc != 'fearlessrevolution.com':
        raise ValueError('Link fora do domínio do fórum.')
    return parts


def fetch(url, limit):
    return engine.fetch(forum_url(url).geturl(), limit)


class Links(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.links = []
        self.anchor = None
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.anchor = (dict(attrs), [])

    def handle_data(self, text):
        if self.anchor:
            self.anchor[1].append(text)

    def handle_endtag(self, tag):
        if tag == 'a' and self.anchor:
            attrs, text = self.anchor
            self.links.append((attrs, ' '.join(''.join(text).split())))
            self.anchor = None


def page(url, mode):
    html = fetch(url, 4 * 1024 * 1024).decode('utf-8', errors='replace')
    if 'cf-chl-' in html or '<title>Just a moment' in html:
        raise VerificationRequired('O fórum solicitou uma verificação. Abra a página no navegador.')
    return parse_page(html, url, mode)


def browse_filtered(url, query):
    """Procura em um lote pequeno de páginas, sem percorrer o fórum inteiro."""
    words = re.findall(r'[^\W_]+', query.casefold())
    results = {}
    seen = set()
    for _ in range(4):
        if not url or url in seen:
            break
        try:
            rows, next_url = page(url, 'topics')
        except OSError:
            if not seen:
                raise
            break
        seen.add(url)
        url = next_url
        for title, link in rows:
            normalized = ' '.join(re.findall(r'[^\W_]+', title.casefold()))
            if all(word in normalized for word in words):
                results[link] = title
    return [(title, link) for link, title in results.items()], url if url not in seen else None


def parse_page(html, url, mode):
    items, next_url = {}, None
    current = forum_url(url)
    for attrs, text in Links(html).links:
        href = attrs.get('href') or ''
        if not href:
            continue
        try:
            target = forum_url(urljoin(url, href))
        except ValueError:
            continue
        params = parse_qs(target.query)
        clean = target._replace(fragment='').geturl()
        if ('next' in (attrs.get('rel') or '').split()
                and target.path == current.path and clean != url):
            next_url = clean
        if mode == 'topics':
            tid = params.get('t', [''])[0]
            if (target.path == '/viewtopic.php' and tid.isdigit() and text
                    and 'topictitle' in (attrs.get('class') or '').split()
                    and params.get('f', ['4']) == ['4']):
                items[tid] = (text, BASE + f'viewtopic.php?f=4&t={tid}')
        elif target.path == '/download/file.php' and text.lower().endswith('.ct'):
            fid = params.get('id', [''])[0]
            if fid.isdigit():
                items[fid] = (text, clean)
    return list(items.values()), next_url


def table_bytes(url):
    data = fetch(url, MAX_TABLE)
    if b'cf-chl-' in data[:8192] or b'<title>Just a moment' in data[:8192]:
        raise VerificationRequired('O fórum solicitou uma verificação no download.')
    if data.startswith((b'\xff\xfe\x00\x00', b'\x00\x00\xfe\xff')):
        header = data[:4096].decode('utf-32', errors='replace')
    elif data.startswith((b'\xff\xfe', b'\xfe\xff')):
        header = data[:4096].decode('utf-16', errors='replace')
    else:
        header = data[:4096].decode('utf-8-sig', errors='replace')
    # Reconhece o cabeçalho, sem interpretar XML nem executar scripts da tabela.
    if not re.match(r'\s*(?:<\?xml[^?]*\?>\s*)?(?:<!--.*?-->\s*)*<CheatTable(?:\s|/?>)',
                    header, re.DOTALL):
        raise InvalidTable('O fórum não entregou um arquivo .CT reconhecível.')
    return data


def save_table(folder, name, data):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name[:-3]).strip(' .')[:80]
    if not stem or re.fullmatch(r'CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]|CONIN\$|CONOUT\$',
                                stem.partition('.')[0].rstrip(), re.IGNORECASE):
        stem = 'Tabela_' + stem
    for index in range(1, 10000):
        output = folder / (f'{stem}.CT' if index == 1 else f'{stem} ({index}).CT')
        try:
            handle = output.open('xb')
        except FileExistsError:
            continue
        try:
            with handle:
                handle.write(data)
        except OSError:
            output.unlink(missing_ok=True)
            raise
        return str(output)
    raise OSError('Não foi possível gerar um nome livre para a tabela.')
