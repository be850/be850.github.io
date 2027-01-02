#!/usr/bin/env python3
"""Book850 post-wave audit (2026-11-01, per kraser: 'после каждого поста главы — анализ').

Two modes, one checklist:
  --artifact site/public        CI mode: audit built files right after deploy (deterministic)
  --live https://be850.sok.lv   HQ mode: audit the real site (CDN/domain/deploy truth)

Audited for the LAST PUBLISHED chapter (state.json -> last_chapter, or --ch N):
  1. page 200 (live: 3 attempts x 20s — CDN propagation)
  2. canonical == {domain}/{word}/
  3. h1 title present
  4. "The word of today: {word}" block
  5. full-lesson iframe (embed/{video}) when video: set
  6. quick-lesson: <details> toggle when short+video, plain embed when short-only
  7. VideoObject count == expected (full needs video+title+duration+date; short ditto)
  8. FAQPage JSON-LD present
  9. prev/next navigation (prev chapter link / 'comes next' stub)
 10. no leftover VIDEO SLOT placeholder
 11. sitemap.xml contains the chapter URL
 12. rss.xml contains the chapter link
 13. /words/ hub links the chapter
 14. OG tags (og:title, og:image, og:url)
 15. IndexNow key file answers 200
 16. PWA HTML wiring (<link rel="manifest"> + sw.js registration)
 17. PWA /manifest.json (standalone, start_url=/, icons) + icon files
 18. PWA /sw.js (network_snapshot.json, offline fallback, no forbidden tokens)
 19. /robots.txt present and references Sitemap: {domain}/sitemap.xml
Exit 1 on any FAIL; WARNs (network-bound checks) never fail the run.
"""
import json, os, re, subprocess, sys, time
import xml.etree.ElementTree as ET

BASE = os.path.dirname(os.path.abspath(__file__))
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'}


def parse_md(path):
    meta = {}
    for ln in open(path, encoding='utf-8').read().splitlines():
        if ln.strip() == '':
            break
        k, _, v = ln.partition(':')
        meta[k.strip()] = v.strip()
    return meta


def _cf_challenge(body):
    """Cloudflare challenge markers (page body, not headers)."""
    return ('Just a moment' in body or 'challenge-platform' in body
            or 'challenges.cloudflare.com' in body)


def fetch(url, tries=3, wait=20):
    """Live fetch via curl subprocess.

    2026-11-06 22:30Z: python-urllib TLS fingerprint (JA3) started getting
    Cloudflare challenges served as 404 pages, while curl with the same UA
    passes fine -> hard FAIL 'page -> 404' on a perfectly healthy site.
    curl transport is the fix; challenge detection kept (403/404/503 + markers).
    """
    last = None
    for i in range(tries):
        try:
            p = subprocess.run(
                ['curl', '-s', '-A', UA['User-Agent'], '--max-time', '25',
                 '-w', '\n__STATUS__%{http_code}', url],
                capture_output=True, text=True, timeout=30)
            out = p.stdout
            if '__STATUS__' in out:
                body, _, code = out.rpartition('\n__STATUS__')
                code = int(code.strip() or 0)
            else:
                body, code = out, 0
            if code and not _cf_challenge(body):
                return code, body
            if code in (403, 404, 503) and _cf_challenge(body):
                last = 'CF_CHALLENGE'
            elif code:
                return code, body          # real HTTP answer, no challenge
            else:
                last = f'curl exit {p.returncode}: {p.stderr[:80]}'
            if i + 1 < tries:
                time.sleep(wait)
        except Exception as e:
            last = e
            if i + 1 < tries:
                time.sleep(wait)
    return None, f'FETCH ERROR: {last}'


class Audit:
    def __init__(self, mode, root):
        self.mode = mode          # 'artifact' | 'live'
        self.root = root.rstrip('/')
        self.results = []         # (status, name, detail)

    def get(self, path):
        """path like '/go/' or 'sitemap.xml' — returns (status, text)"""
        if self.mode == 'artifact':
            fn = os.path.join(self.root, path.lstrip('/'))
            if path == '/':
                fn = os.path.join(self.root, 'index.html')
            if os.path.isdir(fn):
                fn = os.path.join(fn, 'index.html')
            if os.path.isfile(fn):
                return 200, open(fn, encoding='utf-8').read()
            return 404, ''
        return fetch(self.root + path)

    def exists(self, path):
        """Check file/URL existence without decoding binary assets as UTF-8."""
        if self.mode == 'artifact':
            fn = os.path.join(self.root, path.lstrip('/'))
            return 200 if (os.path.isfile(fn) and os.path.getsize(fn) > 0) else 404
        url = self.root + path
        try:
            p = subprocess.run(
                ['curl', '-s', '-o', '/dev/null', '-A', UA['User-Agent'],
                 '--max-time', '25', '-w', '%{http_code}', url],
                capture_output=True, text=True, timeout=30)
            code = int((p.stdout or '').strip() or 0)
            return code if code else None
        except Exception:
            return None

    def check(self, name, ok, detail=''):
        self.results.append(('OK' if ok else 'FAIL', name, detail))
        return ok

    def warn(self, name, detail=''):
        self.results.append(('WARN', name, detail))


def video_objects(html_text):
    out = []
    for m in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html_text, re.DOTALL):
        try:
            d = json.loads(m)
        except Exception:
            continue
        items = d if isinstance(d, list) else [d]
        for it in items:
            if isinstance(it, dict) and it.get('@type') == 'VideoObject':
                out.append(it)
    return out


def audit(ch, cfg, A, base=None):
    base = base or BASE
    chp = os.path.join(base, 'chapters', f'chapter-{ch:02d}.md')
    if not os.path.isfile(chp):
        chp = os.path.join(base, 'chapters', f'chapter-{ch}.md')
    meta = parse_md(chp)
    w = meta['word']
    dom = cfg['domain'].rstrip('/')
    page_path = (meta.get('url') or f'/{w}/')

    st, html_text = A.get(page_path)
    page_detail = '' if st == 200 else 'chapter page not reachable' + (
        f' ({str(html_text)[:60]})' if html_text else '')
    if not A.check(f'page {page_path} -> {st}', st == 200, page_detail):
        return A
    # 2 canonical
    A.check('canonical', f'href="{dom}{page_path}"' in html_text or f"href='{dom}{page_path}'" in html_text)
    # 3 h1
    A.check('h1 present', re.search(r'<h1[^>]*>.{0,200}</h1>', html_text, re.DOTALL) is not None)
    # 4 word block
    A.check('word-of-today block', f'The word of today: {w}' in html_text)
    # 5 full embed
    # 5 full embed (11.11: real lazy nocookie iframe is the PRIMARY player —
    # GSC «Video isn't on a watch page» fix; facade must NOT be the full embed)
    vid = (meta.get('video') or '').strip()
    if vid:
        A.check(f'full embed {vid}', f'youtube-nocookie.com/embed/{vid}' in html_text)
        A.check('full embed is real iframe', bool(re.search(
            r'<iframe[^>]+youtube-nocookie\.com/embed/%s[^>]+>' % re.escape(vid), html_text)))
    # 6 short lesson (2026-11-08: mirror build_poc.py — the <details> toggle
    # renders ONLY for short+video pairs; short-only chapters get a plain
    # quick-lesson iframe (elif branch), so demanding <details> there was a
    # false FAIL on all 57 sweep chapters ch12-68, first hit ch62 'because')
    sid = (meta.get('short') or '').strip()
    if sid and vid:
        # 25.11 (#85): legacy chapters (pre-toggle template) rendered the
        # quick-lesson as a plain embed — hard-FAILing them on 'short toggle'
        # audited history instead of the build. Missing short still FAILs.
        if '<details class="short-toggle">' in html_text:
            A.check(f'short toggle {sid}', True)
            m = re.search(r'<details class="short-toggle">.*?</details>', html_text, re.DOTALL)
            # 11.11: short embed renders as a click-facade div (data-vid), legacy
            # builds may still carry a real iframe (/embed/) — accept both
            A.check('short inside details', bool(m and (f'data-vid="{sid}"' in m.group(0)
                                                         or f'/embed/{sid}' in m.group(0))))
        elif f'/embed/{sid}' in html_text:
            A.warn(f'short toggle {sid}', 'legacy plain-embed template (no <details>)')
        else:
            A.check(f'short toggle {sid}', False, 'no toggle and no embed')
            A.check('short inside details', False, 'no toggle and no embed')
    elif sid:
        A.check(f'short quick-lesson {sid}', f'/embed/{sid}' in html_text)
    # 7 VideoObjects
    vos = video_objects(html_text)
    expect = 0
    if vid and meta.get('video_title') and meta.get('video_duration') and meta.get('video_date'):
        expect += 1
    if sid and meta.get('short_title') and meta.get('short_duration') and meta.get('short_date'):
        expect += 1
    A.check(f'VideoObject count == {expect}', len(vos) == expect, f'found {len(vos)}')
    for vo in vos:
        if not vo.get('uploadDate') or not vo.get('duration'):
            A.check('VideoObject fields complete', False, str(vo.get('name'))[:60])
    # 8 FAQ
    A.check('FAQPage JSON-LD', '"FAQPage"' in html_text)
    # 9 nav
    if ch > 1:
        A.check('prev nav', 'Previous word' in html_text)
    else:
        A.check('next nav/stub', ('Next word' in html_text) or ('comes next' in html_text))
    A.check('continuity-strip present', 'class="card continuity-strip"' in html_text)
    A.check('spiral-badge present', 'class="spiral-badge"' in html_text and f'SPIRAL: {ch} / 850' in html_text)
    # 10 placeholder
    A.check('no VIDEO SLOT placeholder', 'VIDEO SLOT' not in html_text)
    # 14 OG
    A.check('og:title', 'property="og:title"' in html_text)
    A.check('og:image', 'property="og:image"' in html_text)
    A.check('og:url', 'property="og:url"' in html_text)

    # 11 sitemap
    st, sm = A.get('/sitemap.xml')
    if st == 200:
        try:
            ET.fromstring(sm)
            A.check('sitemap valid XML', True)
        except ET.ParseError as exc:
            A.check('sitemap valid XML', False, str(exc))
        A.check('sitemap has chapter', f'{dom}{page_path}' in sm)
    elif A.mode == 'artifact':
        A.check('sitemap.xml present', False, f'status {st}')
    else:
        A.warn('sitemap reachable', f'status {st}')
    # 12 rss
    st, rss = A.get('/rss.xml')
    if st == 200:
        try:
            ET.fromstring(rss)
            A.check('rss valid XML', True)
        except ET.ParseError as exc:
            A.check('rss valid XML', False, str(exc))
        A.check('rss has chapter', page_path in rss)
    elif A.mode == 'artifact':
        A.check('rss.xml present', False, f'status {st}')
    else:
        A.warn('rss reachable', f'status {st}')
    # 13 hub
    st, hub = A.get('/words/')
    if st == 200:
        A.check('hub links chapter', f'href="{page_path}"' in hub)
    else:
        A.warn('hub reachable', f'status {st}')
    # 15 indexnow key file
    key = cfg.get('indexnow_key', '')
    if key:
        st, _ = A.get(f'/{key}.txt')
        if A.mode == 'live':
            if st == 200:
                A.check('indexnow key file', True)
            else:
                A.warn('indexnow key file', f'status {st}')
        else:
            A.check('indexnow key file', st == 200)
    # 16 PWA HTML wiring
    A.check('pwa manifest link', '<link rel="manifest" href="/manifest.json">' in html_text)
    A.check('pwa sw register', "navigator.serviceWorker.register('/sw.js'" in html_text)
    # 17 PWA manifest.json + icons
    st, m_txt = A.get('/manifest.json')
    if st == 200:
        A.check('manifest.json present', True)
        try:
            manifest = json.loads(m_txt)
            icons = manifest.get('icons') or []
            sizes = {str(ic.get('sizes') or '') for ic in icons if isinstance(ic, dict)}
            srcs = {str(ic.get('src') or '') for ic in icons if isinstance(ic, dict)}
            m_ok = (
                manifest.get('display') == 'standalone'
                and manifest.get('start_url') == '/'
                and '192x192' in sizes
                and '512x512' in sizes
                and '/assets/icon.svg' in srcs
            )
            A.check('manifest.json valid contract', m_ok,
                    '' if m_ok else f"display={manifest.get('display')} start_url={manifest.get('start_url')} sizes={sorted(sizes)}")
        except Exception as exc:
            A.check('manifest.json valid contract', False, str(exc))
    elif A.mode == 'artifact':
        A.check('manifest.json present', False, f'status {st}')
    else:
        A.warn('manifest.json reachable', f'status {st}')
    for icon_path in ('/assets/icon-192.png', '/assets/icon-512.png', '/assets/icon.svg'):
        ist = A.exists(icon_path)
        if A.mode == 'artifact':
            A.check(f'pwa icon {icon_path}', ist == 200, '' if ist == 200 else f'status {ist}')
        elif ist == 200:
            A.check(f'pwa icon {icon_path}', True)
        else:
            A.warn(f'pwa icon {icon_path}', f'status {ist}')
    # 18 PWA sw.js
    st, sw_txt = A.get('/sw.js')
    if st == 200:
        A.check('sw.js present', True)
        sw_low = sw_txt.lower()
        forbidden = [tok for tok in ('workbox', 'pushmanager', 'notification', 'syncmanager', 'periodicsync', 'backgroundsync') if tok in sw_low]
        sw_ok = ('network_snapshot.json' in sw_txt) and ('You are offline' in sw_txt) and not forbidden
        A.check('sw.js valid contract', sw_ok,
                '' if sw_ok else f"forbidden={forbidden} has_snap={'network_snapshot.json' in sw_txt} has_offline={'You are offline' in sw_txt}")
    elif A.mode == 'artifact':
        A.check('sw.js present', False, f'status {st}')
    else:
        A.warn('sw.js reachable', f'status {st}')
    # 19 robots.txt
    st, robots_txt = A.get('/robots.txt')
    if st == 200:
        A.check('robots.txt present', True)
        A.check('robots.txt sitemap directive', f'Sitemap: {dom}/sitemap.xml' in robots_txt)
    elif A.mode == 'artifact':
        A.check('robots.txt present', False, f'status {st}')
    else:
        A.warn('robots.txt reachable', f'status {st}')
    return A


def main():
    args = sys.argv[1:]
    mode, root, only_ch = None, None, None
    if '--artifact' in args:
        mode = 'artifact'; root = args[args.index('--artifact') + 1]
    if '--live' in args:
        mode = 'live'; root = args[args.index('--live') + 1]
    if '--ch' in args:
        only_ch = int(args[args.index('--ch') + 1])
    if not mode:
        print(__doc__); sys.exit(2)
    cfg = json.load(open(os.path.join(BASE, 'config.json'), encoding='utf-8'))
    # 25.11 (#85): a CWD/root copy reads its own stale state.json (ch71 while the
    # clone was ch78+). The live truth is the book850_gh clone — resolve
    # state/config/chapters from it first, fall back to the script's own dir.
    state_path = os.path.join(BASE, 'state.json')
    for cand in (os.path.join(BASE, 'book850_gh', 'state.json'),
                 os.path.join(os.path.dirname(BASE), 'book850_gh', 'state.json')):
        if os.path.isfile(cand):
            state_path = cand
            break
    tree = os.path.dirname(state_path)          # clone tree: state/chapters/config
    cfg_path = os.path.join(tree, 'config.json')
    if os.path.isfile(cfg_path):
        cfg = json.load(open(cfg_path, encoding='utf-8'))
    state = json.load(open(state_path, encoding='utf-8'))
    ch = only_ch or int(state['last_chapter'])
    print(f'-- state: {state_path} -> last_chapter {ch}')
    A = audit(ch, cfg, Audit(mode, root), base=tree)
    fails = [r for r in A.results if r[0] == 'FAIL']
    warns = [r for r in A.results if r[0] == 'WARN']
    cf_block = any(r[0] == 'FAIL' and 'CF_CHALLENGE' in (r[2] or '') for r in A.results)
    if cf_block:
        print(f'== AUDIT ch{ch} ({mode}) == DEFERRED (Cloudflare challenge: auditor IP blocked, NOT a chapter failure)')
        for s, n, d in A.results:
            mark = {'OK': ' ok ', 'FAIL': 'FAIL', 'WARN': 'WARN'}[s]
            print(f' [{mark}] {n}' + (f' — {d}' if d else ''))
        sys.exit(2)
    print(f'== AUDIT ch{ch} ({mode}) == ' + ('PASS' if not fails else 'FAIL'))
    for s, n, d in A.results:
        mark = {'OK': ' ok ', 'FAIL': 'FAIL', 'WARN': 'WARN'}[s]
        print(f' [{mark}] {n}' + (f' — {d}' if d else ''))
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
