#!/usr/bin/env python3
"""Book850 PoC builder: chapters/*.md -> static site with full SEO/AIO stack.
Includes the SPIRAL VALIDATOR: chapter N may only use words 1..N + additions.
Build FAILS on any constraint violation (грабли-prevention from day one)."""
import json, re, html, os, sys, datetime, shutil, struct, zlib
from email.utils import format_datetime

BASE = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(BASE, 'site', 'public')
# config.json: {domain, indexnow_key} — shared with publish_next.py
_cfg = os.path.join(BASE, 'config.json')
CFG = json.load(open(_cfg, encoding='utf-8')) if os.path.exists(_cfg) else {}
DOMAIN = CFG.get('domain', 'https://book850.example.org').rstrip('/')
IN_KEY = CFG.get('indexnow_key', '')
# AdSense (2026-11-01): one switch in config.json -> "adsense": {"client": "ca-pub-…",
# "slot_a": "…", "slot_b": "…"}. Empty client = the site ships with NO ad code at all
# (clean while the AdSense review has not passed). The moment the id arrives we fill
# config.json, rebuild, and three things appear: (1) adsbygoogle script +
# google-adsense-account meta in <head>, (2) responsive ad units at the reserved
# slots A (after the story) and B (before Continue), (3) ads.txt in the site root.
# No other file ever needs editing — pre-mortem: no hardcoded ids in templates.
ADS = CFG.get('adsense') or {}
ADS_CLIENT = (ADS.get('client') or '').strip()
ADS_SLOT_A = (ADS.get('slot_a') or '').strip()
ADS_SLOT_B = (ADS.get('slot_b') or '').strip()
def _flag(key, env_key, default=False):
    raw = os.environ.get(env_key)
    if raw is not None and raw.strip() != '':
        return raw.strip().lower() in ('1', 'true', 'yes', 'on')
    return bool(CFG.get(key, default))
AADS_ENABLED = _flag('aads_enabled', 'AADS_ENABLED', True)
AADS_UNIT_ID = str(CFG.get('aads_unit_id') or '2464774').strip()
INFOLINKS_ENABLED = _flag('infolinks_enabled', 'INFOLINKS_ENABLED', False)
INFOLINKS_PID = int(CFG.get('infolinks_pid') or 3450404)
INFOLINKS_WSID = int(CFG.get('infolinks_wsid') or 0)
SPONSORED_WORDS = {str(w).strip().lower() for w in (CFG.get('sponsored_words') or []) if str(w).strip()}
# BL#52 (08.11): the adsbygoogle/gtag <script async src> tags are GONE from
# <head> — both srcs are injected on idle by _THIRD_PARTY_LOADER instead.
# The queue patterns (window.adsbygoogle.push, dataLayer+gtag config) already
# work pre-load, so units/analytics still fire — just after the page is
# interactive. PageSpeed: removes ~hundreds of KB of third-party JS from TBT.
ADS_HEAD = (f'<meta name="google-adsense-account" content="{ADS_CLIENT}">\n') if ADS_CLIENT else ''
# Google tag gtag.js / GA4 (2026-11-02, replaced GTM-58RV2C6 at owner request):
# config.json -> "ga4_id": "G-…". Empty = no tag code ships at all (same philosophy
# as adsense). Canonical gtag.js snippet in <head>; no <noscript> part (that is
# GTM-only, GA4 needs none).
GA_ID = (CFG.get('ga4_id') or '').strip()
_GA_SNIPPET = ('<!-- Google tag (gtag.js) — src loaded on idle, see _THIRD_PARTY_LOADER -->\n'
               '<script>\n'
               '  window.dataLayer = window.dataLayer || [];\n'
               '  function gtag(){dataLayer.push(arguments);}\n'
               "  gtag('js', new Date());\n"
               '\n'
               "  gtag('config', '__GA_ID__');\n"
               '</script>')
GA_HEAD = (_GA_SNIPPET.replace('__GA_ID__', GA_ID)) if GA_ID else ''
# Consent Mode v2 (2026-11-12, kraser 08:43Z «cookie-минимум как policies.google.com»;
# BACKLOG #72 = зеркало eli5 62dba67): всё denied по умолчанию — никаких analytics/
# ad-куков до явного согласия. Блок обязателен ПЕРЕД GA_HEAD/config в <head>.
CONSENT_HEAD = ('<!-- Consent Mode v2: denied by default (cookie minimum) -->\n'
                '<script>\n'
                '  window.dataLayer = window.dataLayer || [];\n'
                '  function gtag(){dataLayer.push(arguments);}\n'
                "  gtag('consent', 'default', {analytics_storage: 'denied', ad_storage: 'denied',"
                " ad_user_data: 'denied', ad_personalization: 'denied', wait_for_update: 500});\n"
                '</script>\n')
# Минимальная cookie-пилюля (fixed bottom-left, одна строка, 2 кнопки,
# localStorage 'ck' — тот же паттерн, что eli5_build_pages.py).
_CK_CSS = ('#ck{position:fixed;left:10px;bottom:10px;z-index:9;background:var(--card);'
           'border:1px solid var(--border);border-radius:999px;padding:.4rem .8rem;font-size:13px;'
           'line-height:1.45;max-width:min(92vw,470px);box-shadow:0 2px 10px rgba(0,0,0,.12)}'
           '#ck button{border:0;border-radius:999px;padding:.25rem .65rem;font:600 12px/1.3 inherit;'
           'background:var(--accent);color:#fff;cursor:pointer;margin-left:.3rem}'
           '#ck #ck-no{background:transparent;color:var(--accent);border:1px solid var(--border)}')
_CK_HTML = ('<div id="ck" hidden role="region" aria-label="Cookie notice">Anonymous traffic analytics. '
            '<button id="ck-ok" type="button">OK</button>'
            '<button id="ck-no" type="button">Essential only</button></div>\n'
            '<script>(function(){var b=document.getElementById("ck");'
            'function save(v){try{localStorage.setItem("ck",v)}catch(e){}b.hidden=true}'
            'var s=null;try{s=localStorage.getItem("ck")}catch(e){}'
            'if(s==="ok"&&window.gtag){gtag("consent","update",{analytics_storage:"granted"})}'
            'if(b){b.hidden=!!s;'
            'document.getElementById("ck-ok").onclick=function(){save("ok");'
            'if(window.gtag){gtag("consent","update",{analytics_storage:"granted"})}};'
            'document.getElementById("ck-no").onclick=function(){save("no")}}})()</script>\n')
# One loader for BOTH third-party srcs (BL#52): nothing network/main-thread
# heavy before idle. requestIdleCallback with a 4s cap, setTimeout fallback.
_TP_URLS = ([f'https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client={ADS_CLIENT}']
            if ADS_CLIENT else []) + \
           ([f'https://www.googletagmanager.com/gtag/js?id={GA_ID}'] if GA_ID else [])
_THIRD_PARTY_LOADER = (
    '<!-- adsense+gtag off the critical path (BL#52): srcs injected on idle -->\n'
    '<script>(function(){var u=' + json.dumps(_TP_URLS) + ';'
    'function go(){for(var k=0;k<u.length;k++){var s=document.createElement("script");'
    's.async=true;s.src=u[k];document.head.appendChild(s);}}'
    'if("requestIdleCallback" in window){requestIdleCallback(go,{timeout:4000})}'
    'else{setTimeout(go,2500)}})()</script>') if _TP_URLS else ''
AUTHOR = 'KraSer'
TODAY = datetime.date.today().isoformat()          # real build/deploy date
WARNINGS = []

# ---------- canon ----------
canon = json.load(open(os.path.join(BASE, 'words.json'), encoding='utf-8'))
WORDS = [w['word'] for w in canon['order']]          # 0-based index; WORDS[0] = word #1
CATS = [w['category'] for w in canon['order']]

ADDITIONS = {'i','you','he','she','it','we','they','me','him','her','us','them',
             'a','the'} | {str(n) for n in range(0,101)} | {
             'one','two','three','four','five','six','seven','eight','nine','ten'}

# Irregular forms per base verb (only applied when base is already allowed).
# Extended 2026-10-30 for chapters 4..16 (operations).
IRREG = {'come':['comes','coming','came'],
         'get':['gets','getting','got','gotten'],
         'give':['gives','giving','gave','given'],
         'go':['goes','going','went','gone'],
         'keep':['keeps','keeping','kept'],
         'let':['lets','letting'],
         'make':['makes','making','made'],
         'put':['puts','putting'],
         'seem':['seems','seeming'],
         'take':['takes','taking','took','taken'],
         'be':['is','am','are','was','were','being','been'],
         'do':['does','doing','did','done'],
         'have':['has','having','had'],
         'say':['says','saying','said'],
         'see':['sees','seeing','saw','seen'],
         'send':['sends','sending','sent']}

# Pre-mortem rule: a chapter page must carry >= MIN_WORDS words
# (story + word-card + FAQ), otherwise it is thin content.
MIN_WORDS = 300
PEDAGOGICAL_ALLOWLIST = frozenset({
    'chapter', 'word', 'meaning', 'example', 'question', 'answer',
    'past', 'present', 'future', 'plural', 'singular', 'verb',
    'noun', 'adjective', 'opposites', 'basic', 'english', 'lesson',
})
PEDAGOGICAL_MAX_CHAPTER = 250

def bases_up_to(n):  # words #1..#n (1-based)
    return set(WORDS[:n])

def token_base(tok, allowed_bases):
    """Return base word if tok is a form of an allowed base, else None."""
    if tok in ADDITIONS: return tok
    if tok in allowed_bases: return tok
    # irregular forms first (went, made, was, is, kept, took...) — suffix
    # rules cannot derive these; forms map only if the base is already allowed
    for b, forms in IRREG.items():
        if b in allowed_bases and tok in forms: return b
    cands = []
    if tok.endswith('ies'): cands.append(tok[:-3]+'y')
    if tok.endswith('es'): cands.append(tok[:-2])
    if tok.endswith('s'): cands.append(tok[:-1])
    if tok.endswith('ing'):
        r = tok[:-3]; cands += [r, r+'e', r[:-1] if r[-1:-1] or (len(r)>1 and r[-1]==r[-2]) else r]
        if len(r) > 1 and r[-1] == r[-2]: cands.append(r[:-1])
    if tok.endswith('ed'):
        r = tok[:-2]; cands += [r, r+'e']
        if len(r) > 1 and r[-1] == r[-2]: cands.append(r[:-1])
    for c in cands:
        if c in allowed_bases: return c
    return None

def strip_tags(s):
    s = re.sub(r'<!--.*?-->', '', s, flags=re.DOTALL)
    s = re.sub(r'<[^>]+>', ' ', s)
    s = html.unescape(s)
    return s

def validate_chapter(num, word, story_text):
    """Chapter N: only words #1..#N + additions; must introduce word #N."""
    tokens = re.findall(r"[a-zA-Z]+", strip_tags(story_text).lower())
    allowed = bases_up_to(num)
    bad = []
    for t in tokens:
        if token_base(t, allowed) is None:
            bad.append(t)
    intro = token_base(word, allowed) is not None and word in allowed
    used_intro = any(token_base(t, allowed) == word for t in tokens)
    ok = not bad and used_intro
    return ok, bad, len(tokens), used_intro

def page_words(body, faq):
    """Word count of a chapter page: story + FAQ (incl. word-card definition)."""
    parts = [body]
    for q, a in (faq or []):
        parts += [q, a]
    return len(re.findall(r"[a-zA-Z]+", strip_tags(' '.join(parts))))

# In-text internal links (2026-10-31): the FIRST occurrence of every
# already-published word in the story becomes a link to its word page.
# SEO: keyword-rich internal anchors + crawl paths; readers: jump to the
# word they want to re-read. Entities (&mdash;) are never touched, the
# chapter's own word is never self-linked, and the cap keeps density
# natural (~1 link per 25 words of story).
MAX_STORY_LINKS = 12

def linkify_story(text, num):
    """Wrap first occurrences of published words (#1..#num-1) in <a> links."""
    targets = {m['word']: n for n, m in CHAPTERS.items()
               if m.get('type') == 'chapter' and n < num}
    used, out, last = set(), [], 0
    for mo in re.finditer(r"&(?:[a-zA-Z]+|#\d+);|[A-Za-z]+(?:'[A-Za-z]+)?", text):
        if mo.group().startswith('&'):        # HTML entity — copy untouched
            continue
        tok = mo.group()
        base = token_base(tok.lower(), bases_up_to(num - 1))
        if base and base in targets and base not in used and len(used) < MAX_STORY_LINKS:
            used.add(base)
            out.append(text[last:mo.start()] +
                       f'<a href="{chap_path(targets[base])}">{tok}</a>')
            last = mo.end()
    out.append(text[last:])
    return ''.join(out)

# ---------- chapters ----------
def parse_md(path):
    """Frontmatter v2: key: value lines; faq-q/faq-a pairs; '---' ends the header.
    Fallback: header ends at the first blank line (legacy chapter-00)."""
    meta, faq = {}, []
    lines = open(path, encoding='utf-8').read().splitlines()
    i = 0
    header_end = None
    for i, ln in enumerate(lines):
        if ln.strip() == '---':
            header_end = i; break
        if ln.strip() == '':
            header_end = i; break
        k, _, v = ln.partition(':'); k = k.strip()
        if k == 'faq-q': faq.append([v.strip(), ''])
        elif k == 'faq-a':
            if faq: faq[-1][1] = v.strip()
        else: meta[k] = v.strip()
    meta['body'] = '\n'.join(lines[header_end+1:])
    meta['faq'] = faq
    return meta

CHAPTERS = {}
for f in sorted(os.listdir(os.path.join(BASE, 'chapters'))):
    if f.endswith('.md'):
        m = parse_md(os.path.join(BASE, 'chapters', f))
        CHAPTERS[int(m['number'])] = m

# Pretty URLs (2026-11-01): a chapter's canonical path IS its word — /go/,
# /come/, /get/ … The word is unique forever (spiral: one word per chapter),
# carries the exact keyword in the URL and reads like the project feels.
# The manifesto + word directory lives at /words/. Chapter numbers survive in
# titles, breadcrumbs and JSON-LD names. Old /chapter/N/ URLs are gone by
# design — the site is 1 day old, nothing indexed yet, zero redirect debt.
# NB: 'about' and 'page' are REAL Ogden words -> they will become chapter
# slugs some day, so they must stay OUTSIDE the reserved list.
RESERVED_SLUGS = {'words', 'expanded', 'chapter', 'assets', 'static', 'feed', 'search',
                  'contact', 'privacy', 'terms', 'tag', 'author', 'admin',
                  'api', 'blog', 'post', 'login', 'signup'}

def chap_path(n):
    """Canonical site path of chapter n: /<word>/ for chapters, /words/ for 0."""
    m = CHAPTERS.get(n) or {}
    if n == 0 or m.get('type') != 'chapter':
        return '/words/' if n == 0 else f'/chapter/{n}/'
    w = (m.get('word') or '').strip().lower()
    if not re.fullmatch(r'[a-z][a-z0-9-]*', w):
        print(f'BUILD ABORT: chapter {n}: word {w!r} is not a safe URL slug'); sys.exit(1)
    if w in RESERVED_SLUGS:
        print(f'BUILD ABORT: chapter {n}: slug {w!r} collides with a reserved path'); sys.exit(1)
    return f'/{w}/'

# Slug uniqueness is structural (spiral) — but data bugs must abort loudly.
_slug_seen = {}
for _n, _m in sorted(CHAPTERS.items()):
    if _m.get('type') == 'chapter':
        _w = (_m.get('word') or '').strip().lower()
        if _w in _slug_seen:
            print(f'BUILD ABORT: word {_w!r} used by chapters {_slug_seen[_w]} and {_n} — slugs must be unique'); sys.exit(1)
        _slug_seen[_w] = _n
del _slug_seen

# ---------- validate all ----------
print('== SPIRAL VALIDATOR ==')
CHAPTER_METRICS = {}
all_ok = True
for num in sorted(CHAPTERS):
    m = CHAPTERS[num]
    if m.get('type') != 'chapter':
        # chapter 0: prologue must be additions-only
        prologue = m['body'].split('<!--in-constraint-->')[-1]
        toks = re.findall(r"[a-zA-Z]+", strip_tags(prologue).lower())
        bad = [t for t in toks if token_base(t, set()) is None]
        ok = not bad
        print(f'  ch0 prologue: {"PASS" if ok else "FAIL"} {bad if bad else ""}')
        all_ok &= ok
        continue
    ok, bad, ntok, intro = validate_chapter(num, m['word'], m['body'])
    nwords = page_words(m['body'], m['faq'])
    wok = nwords >= MIN_WORDS
    CHAPTER_METRICS[num] = {
        'chapter_num': num,
        'total_words': len(WORDS),
        'spiral_token_count': ntok,
        'oov_count': len(bad),
        'unique_oov': list(dict.fromkeys(bad)),
        'used_intro': intro,
    }
    print(f'  ch{num} "{m["word"]}": {"PASS" if ok else "FAIL"} | tokens={ntok} | page_words={nwords}{"" if wok else f" <{MIN_WORDS}!"} | introduces "{m["word"]}": {intro} | violations: {bad if bad else "none"}')
    all_ok &= ok and intro and wok
if not all_ok:
    print('VALIDATION FAILED — build aborted'); sys.exit(1)
print('== ALL PASS ==\n')

# ---------- HTML template ----------
# Theme system (2026-11-01): CSS custom properties + prefers-color-scheme +
# a manual toggle in the crumbs row. Stored in localStorage('b850-theme').
# TWO themes since 2026-11-06 (kraser 14:16Z: «может только 2 оставить, эту
# белую не надо» — согласен, белая дублировала светлую «Бумагу»): «Бумага»
# (sepia) is the DEFAULT — it replaces the old white light theme as the day
# palette, white is deleted; dark is the night option. Unset follows the OS
# (light-OS -> Бумага, dark-OS -> dark), an explicit data-theme wins over
# the OS. The dark palette lives ONCE in _DARK_VARS and is injected into
# BOTH the media-query branch and the explicit data-theme branch: the two
# can never drift apart.
# Dark palette 2.0 (2026-11-06, kraser ok «твой выбор ок»): «Тёплый вечер» —
# warm dark plum canvas, ivory text, amber accent + rose secondary, soft
# top glow instead of a flat void. Fixes the gloomy cold-monochrome feel
# (old: blue-gray everything, one accent, flat canvas). Same dual-branch
# pattern for the glow/card extras (_DARK_EXTRAS) — no drift, ever.
_DARK_VARS = ('--bg-base:#0B1220;--bg-surface:#131D31;--bg-elevated:#1A2640;'
              '--text-main:#F1F5F9;--text-muted:#94A3B8;--border:#253552;--accent:#60A5FA;'
              '--accent-2:#38BDF8;--badge-bg:rgba(96,165,250,.15);'
              '--bg:var(--bg-base);--text:#F1F5F9;--head:#F8FAFC;--muted:var(--text-muted);'
              '--card:var(--bg-surface);--todo:#64748B;--acc2:var(--accent-2)')
_DARK_GLOW = ('background-image:radial-gradient(820px 280px at 18% -70px,'
              'rgba(96,165,250,.12),transparent 72%),'
              'radial-gradient(620px 240px at 92% -50px,'
              'rgba(56,189,248,.09),transparent 72%)')
_SEPIA_VARS = ('--bg-base:#f4ecd8;--bg-surface:#ede1c6;--bg-elevated:#e6d7b6;'
               '--text-main:#4b3d28;--text-muted:#6f6244;--border:#dccfae;--accent:#945322;'
               '--accent-2:#7a4218;--badge-bg:rgba(148,83,34,.12);'
               '--bg:#f4ecd8;--text:#4b3d28;--head:#3b2f1e;--muted:#6f6244;--card:#ede1c6;--todo:#786a42;--acc2:#7a4218')
_DARK_EXTRAS = (
 f':root:not([data-theme=sepia]) body{{{_DARK_GLOW}}}'
 ':root:not([data-theme=sepia]) .card{border-left-color:var(--accent)}'
 ':root[data-theme=dark] body{' + _DARK_GLOW + '}'
 ':root[data-theme=dark] .card{border-left-color:var(--accent)}')
CSS = (f':root{{{_DARK_VARS};color-scheme:dark}}'
 f':root[data-theme=sepia]{{{_SEPIA_VARS};color-scheme:light}}'
 f':root[data-theme=dark]{{{_DARK_VARS};color-scheme:dark}}'
 '*{box-sizing:border-box}'
 'body{margin:0;font:17px/1.7 Georgia,serif;color:var(--text);background:var(--bg)}'
 + _DARK_EXTRAS +
 'main{max-width:780px;margin:0 auto;padding:24px 20px 64px}'
 'a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}'
 'article a,.faq a,footer a{text-decoration:underline dotted;text-underline-offset:4px}'
 '.crumbs{display:flex;align-items:center;justify-content:space-between;gap:12px;'
 'font:14px/1.4 Arial,sans-serif;color:var(--muted);margin-bottom:20px;background:var(--card);border:1px solid var(--border);border-radius:10px;padding:10px 14px}'
 'h1{font:700 30px/1.25 Arial,sans-serif;margin:0 0 6px;color:var(--head)}'
 'h2{font:700 21px/1.3 Arial,sans-serif;margin:34px 0 10px;color:var(--head)}'
 '.story{font-size:19px;line-height:2.0;white-space:pre-wrap}'
 '.story p{margin:0.9em 0;white-space:normal}'
 '.card{background:var(--card);border:1px solid var(--border);border-left:4px solid var(--accent);padding:14px 18px;border-radius:10px;margin:20px 0}'
 '.card strong{font-family:Arial,sans-serif}'
 '.badge{display:inline-block;background:var(--badge-bg);color:var(--accent);border:1px solid rgba(96,165,250,.32);border-radius:999px;padding:3px 10px;font:700 12px/1.4 Arial,sans-serif;letter-spacing:.05em;text-transform:uppercase;margin-bottom:8px}'
 '.spiral-badge{display:inline-flex;flex-wrap:wrap;align-items:center;gap:6px;background:var(--badge-bg);color:var(--accent);border:1px solid rgba(96,165,250,.32);border-radius:999px;padding:4px 12px;font:700 12px/1.4 Arial,sans-serif;letter-spacing:.03em;margin:6px 0 14px}'
 '.continuity-strip{display:flex;flex-wrap:wrap;gap:8px 18px;justify-content:space-between;align-items:center;font:14px/1.45 Arial,sans-serif;margin:14px 0 20px}'
 '.continuity-strip strong{color:var(--head)}'
 '.progress{font:700 13px/1.4 Arial,sans-serif;letter-spacing:1px;color:var(--accent);text-transform:uppercase}'
 'table{border-collapse:collapse;width:100%;margin:14px 0;font-size:16px}'
 'th,td{border:1px solid var(--border);padding:8px 10px;text-align:left}'
 'th{background:var(--card);font-family:Arial,sans-serif}'
 '.faq-item{border-top:1px solid var(--border);padding:12px 0}'
 '.faq-item h3{font:700 17px/1.4 Arial,sans-serif;margin:0 0 6px;color:var(--head)}.faq-item p{margin:0}'
 'footer{margin-top:48px;border-top:1px solid var(--border);padding-top:18px;font:14px/1.6 Arial,sans-serif;color:var(--muted)}'
 '.ad-slot{margin:24px 0}'
 '.word-controls{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:20px 0 14px;font:14px/1.4 Arial,sans-serif}'
 '#word-q{flex:1 1 240px;padding:10px 14px;border-radius:10px;border:1px solid var(--border);background:var(--card);color:var(--text);font:15px/1.4 Arial,sans-serif}'
 '#word-q:focus{outline:2px solid var(--accent);border-color:var(--accent)}'
 '.word-filters{display:flex;gap:6px;flex-wrap:wrap}'
 '.wf{padding:7px 12px;border-radius:999px;border:1px solid var(--border);background:var(--card);color:var(--muted);cursor:pointer;font:600 13px/1.2 Arial,sans-serif}'
 '.wf.active,.wf:hover{background:var(--badge-bg);color:var(--accent);border-color:var(--accent)}'
 '.word-count{color:var(--muted);font-size:13px}'
 '.word-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(132px,1fr));gap:8px;margin-top:8px;font:14px/1.3 Arial,sans-serif}'
 '.word-chip{display:flex;align-items:center;gap:6px;padding:8px 10px;border-radius:8px;border:1px solid var(--border);background:var(--card);text-decoration:none !important;min-width:0}'
 '.word-chip .wn{font-size:11px;color:var(--muted);flex:none}'
 '.word-chip .ww{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}'
 '.word-chip.done{border-color:rgba(96,165,250,.45);color:var(--head);font-weight:700}'
 '.word-chip.done:hover{border-color:var(--accent);background:var(--badge-bg)}'
 '.word-chip.todo{color:var(--todo);opacity:.78}'
 '.dir a{color:var(--accent)}.dir .todo{color:var(--todo)}'
 '.dir a.done{font-weight:700;color:var(--head)}'
 'article ul{margin:14px 0;padding-left:24px}article li{margin:5px 0}'
 '.short-toggle{margin:14px 0 0}'
 '.short-toggle summary{font:600 14px/1.4 Arial,sans-serif;color:var(--accent);cursor:pointer}'
 '.video-short{aspect-ratio:16/9;width:100%;margin:14px auto 0}'
 '.video-short.vertical{width:min(100%,270px);aspect-ratio:9/16}'
 '.video iframe,.video-short iframe{display:block;width:100%;height:100%;border:0;border-radius:10px;background:#000}'
 '.yt-facade{position:relative;width:100%;height:100%;background:#000 center/cover no-repeat;border-radius:10px;cursor:pointer}'
 '.yt-facade:focus-visible{outline:3px solid var(--accent);outline-offset:2px}'
 '.yt-play{position:absolute;inset:0;margin:auto;width:66px;height:46px;border-radius:12px;background:rgba(23,18,30,.82);display:flex;align-items:center;justify-content:center}'
 '.yt-play:before{content:"";border-style:solid;border-width:9px 0 9px 16px;border-color:transparent transparent transparent #fff;margin-left:3px}'
 '#video-course{margin:20px 0 28px}'
 '#video-course .pl{font:15px/1.9 Arial,sans-serif}'
 '#video-course .pl a{color:var(--accent);font-weight:700}'
 '#video-course .pl-meta{color:var(--muted)}'
 '#theme-btn{flex:none;display:inline-flex;align-items:center;justify-content:center;'
 'width:30px;height:30px;padding:0;border:1px solid var(--border);border-radius:50%;'
 'background:var(--bg);color:var(--muted);cursor:pointer}'
 '#theme-btn:hover{color:var(--accent);border-color:var(--accent)}'
 '#theme-btn svg{width:15px;height:15px;stroke:currentColor;fill:none;'
 'stroke-width:2;stroke-linecap:round;stroke-linejoin:round}'
 '#theme-btn .moon{display:none}#theme-btn .book{display:inline}'
 '[data-theme=sepia] #theme-btn .moon{display:inline}[data-theme=sepia] #theme-btn .book{display:none}'
 '.visual-mnemonic{margin:20px 0;padding:14px 16px;background:var(--card);border:1px solid var(--border);border-radius:12px;text-align:center}'
 '.visual-mnemonic img{display:block;max-width:min(100%,360px);height:auto;margin:0 auto 10px;border-radius:10px;border:1px solid var(--border);background:var(--bg)}'
 '.visual-mnemonic figcaption{font:14px/1.5 Arial,sans-serif;color:var(--muted)}'
 '.mnemonic-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(118px,1fr));gap:10px;margin:12px 0}'
 '.mnemonic-tile{display:block;padding:8px;background:var(--bg);border:1px solid var(--border);border-radius:10px;text-align:center;font:600 13px/1.3 Arial,sans-serif;text-decoration:none !important;color:var(--head)}'
 '.mnemonic-tile:hover{border-color:var(--accent)}'
 '.mnemonic-tile img{display:block;width:100%;aspect-ratio:1/1;object-fit:cover;border-radius:8px;margin-bottom:6px}')
_THEME_BTN = ('<button id="theme-btn" type="button" aria-label="Switch color theme" title="Dark / paper theme">'
 '<svg class="moon" viewBox="0 0 24 24" aria-hidden="true">'
 '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>'
 '<svg class="book" viewBox="0 0 24 24" aria-hidden="true">'
 '<path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/>'
 '<path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/></svg></button>')
_THEME_HEAD_JS = ('<script>try{var t=localStorage.getItem("b850-theme")||"dark";'
 'if(t==="dark"||t==="sepia")document.documentElement.setAttribute("data-theme",t);'
 'var mc={dark:"#0B1220",sepia:"#f4ecd8"}[t];'
 'if(mc){var m=document.querySelector("meta[name=theme-color]");if(m)m.setAttribute("content",mc)}}catch(e){}</script>')
# YouTube facade loader (BL#52): one delegated click/keydown handler for ALL
# .yt-facade divs — swaps the poster for a real nocookie iframe on demand.
_YT_JS = ('<script>(function(){'
 'function arm(f){var v=f.getAttribute("data-vid"),t=f.getAttribute("data-title")||"";'
 'var i=document.createElement("iframe");'
 'i.src="https://www.youtube-nocookie.com/embed/"+v+"?autoplay=1";i.title=t;'
 'i.allow="autoplay; encrypted-media; picture-in-picture";i.allowFullscreen=true;'
 'i.style.cssText="width:100%;height:100%;border:0;border-radius:10px";'
 'f.replaceWith(i);}'
 'document.addEventListener("click",function(e){'
 'var f=e.target&&e.target.closest?e.target.closest(".yt-facade"):null;if(f)arm(f);});'
 'document.addEventListener("keydown",function(e){'
 'if(e.key!=="Enter"&&e.key!==" ")return;'
 'var f=e.target&&e.target.closest?e.target.closest(".yt-facade"):null;'
 'if(f){e.preventDefault();arm(f);}});})();</script>')
_THEME_JS = ('<script>(function(){var b=document.getElementById("theme-btn");if(!b)return;'
 'var ord=["dark","sepia"],mc={dark:"#0B1220",sepia:"#f4ecd8"};'
 'function eff(){var t=document.documentElement.getAttribute("data-theme");return t||"dark";}'
 'function set(t){document.documentElement.setAttribute("data-theme",t);'
 'var m=document.querySelector("meta[name=theme-color]");if(m)m.setAttribute("content",mc[t]);'
 'try{localStorage.setItem("b850-theme",t)}catch(e){}}'
 'b.addEventListener("click",function(){set(ord[(ord.indexOf(eff())+1)%ord.length])})})();</script>')

def md_html(text):
    """Tiny Markdown subset for the manifesto (2026-11-01). Until today the
    front-door /words page printed raw '##' and '-' source — a real defect
    everyone learned to ignore. Covered: '## ' headings, '- ' lists (with
    two-space continuation lines), blank-line paragraphs. Entities and inline
    tags (<em>, <a>) pass through untouched. Render-time only: m0['body']
    stays raw for the spiral validator."""
    out, para, lst = [], [], []
    def flush_p():
        if para: out.append('<p>' + ' '.join(para) + '</p>'); para.clear()
    def flush_l():
        if lst: out.append('<ul>' + ''.join(f'<li>{x}</li>' for x in lst) + '</ul>'); lst.clear()
    for ln in text.splitlines():
        s = ln.strip()
        if not s:
            flush_p(); flush_l()
        elif s.startswith('## '):
            flush_p(); flush_l(); out.append('<h2>' + s[3:] + '</h2>')
        elif s.startswith('- '):
            flush_p(); lst.append(s[2:])
        elif ln[:2] == '  ' and lst:            # wrapped continuation of a list item
            lst[-1] += ' ' + s
        else:
            flush_l(); para.append(s)
    flush_p(); flush_l()
    return '\n'.join(out)

def dir_html():
    # Only PUBLISHED chapters get links; future words are plain text
    # (no href -> no 404 farm for the crawler).
    published = {n for n, m in CHAPTERS.items() if m.get('type') == 'chapter'}
    out, seen = [], set()
    for i, w in enumerate(WORDS, 1):
        if w in seen: continue
        seen.add(w)
        cat_lbl = html.escape(CATS[i-1].replace('_', ' '), quote=True)
        esc_w = html.escape(w, quote=True)
        if i in published:
            out.append(
                f'<a class="done word-chip" data-num="{i}" data-word="{esc_w}" data-status="published" '
                f'title="Chapter {i}: {esc_w} ({cat_lbl})" href="{chap_path(i)}">'
                f'<span class="wn">#{i}</span><span class="ww">{w}</span></a>'
            )
        else:
            out.append(
                f'<span class="todo word-chip" data-num="{i}" data-word="{esc_w}" data-status="upcoming" '
                f'title="Word {i}: {esc_w} ({cat_lbl}) — upcoming">'
                f'<span class="wn">#{i}</span><span class="ww">{w}</span></span>'
            )
    return '<div class="dir word-grid">' + '\n'.join(out) + '</div>'

_WORDS_SEARCH_JS = """<script>(function(){
var q=document.getElementById('word-q'),btns=document.querySelectorAll('.wf'),
chips=document.querySelectorAll('.word-chip'),cnt=document.getElementById('word-count'),
empty=document.getElementById('word-empty'),mode='all';
function apply(){
  var needle=(q?q.value:'').trim().toLowerCase(),shown=0;
  chips.forEach(function(el){
    var w=(el.getAttribute('data-word')||'').toLowerCase(),
        n=(el.getAttribute('data-num')||''),
        st=(el.getAttribute('data-status')||'');
    var ok=(mode==='all'||st===mode)&&(!needle||w.indexOf(needle)!==-1||n===needle);
    el.style.display=ok?'':'none';
    if(ok)shown++;
  });
  if(cnt)cnt.textContent=shown+' of '+chips.length+' words';
  if(empty)empty.hidden=shown>0;
}
if(q)q.addEventListener('input',apply);
btns.forEach(function(b){b.addEventListener('click',function(){
  btns.forEach(function(x){x.classList.remove('active');});
  b.classList.add('active');mode=b.getAttribute('data-filter')||'all';apply();
});});
apply();
})();</script>"""

# The channel's playlists = the book's five volumes 1:1 (both follow Ogden's
# categories). Linking them from the hub (2026-11-01, per kraser's 'прикрутить
# плейлисты для рекламы') is the site-side half of the promo loop: a reader can
# switch to audio/video for ANY volume, and every playlist points back at the
# matching chapters via video descriptions (see HQ promo pack). No video
# counts here on purpose — they change as kraser uploads; spans are evergreen.
PLAYLISTS = [
    ('Operations', 'words 1–100', 'PLAF_m1QwGc__c5gEDn5nWpCdJN9BPuOig'),
    ('Things — General', 'words 101–500', 'PLAF_m1QwGc__dXClYMxv4j9jwrzpx4t1P'),
    ('Things — Picturable', 'words 501–700', 'PLAF_m1QwGc_-hMMzGwCywzy9Ch-rQc2Tx'),
    ('Qualities — General', 'words 701–800', 'PLAF_m1QwGc_-4wqj9AT0qm0UaLwwBDje5'),
    ('Qualities — Opposites', 'words 801–850', 'PLAF_m1QwGc_890m8GDcExtNJTd0onsxJt'),
]

def playlist_html():
    rows = [f'<a href="https://www.youtube.com/playlist?list={pid}" target="_blank" rel="noopener">{name}</a>'
            f'<span class="pl-meta"> — {span}</span>' for name, span, pid in PLAYLISTS]
    return ('<div class="card" id="video-course"><strong>The video course</strong> — every word of the book has '
            'a full lesson and a 60-second short on YouTube:<br><span class="pl">'
            + '<br>'.join(rows) + '</span></div>')

def aads_slot(show_ads=True):
    if not (show_ads and AADS_ENABLED):
        return ''
    uid = html.escape(AADS_UNIT_ID, quote=True)
    return (
        '\n<aside class="ad-slot ad-aads" aria-label="Sponsored placement">\n'
        '<div id="frame" style="width: 100%;margin: auto;position: relative; z-index: 99998;">\n'
        f'  <iframe data-aa="{uid}" src="//acceptable.a-ads.com/{uid}/?size=Adaptive"\n'
        '          style="border:0; padding:0; width:70%; height:auto; overflow:hidden;display: block;margin: auto" title="Advertisement"></iframe>\n'
        '</div>\n'
        '</aside>'
    )


def infolinks_block(show_ads=True):
    if not (show_ads and INFOLINKS_ENABLED):
        return ''
    return (
        '\n<script type="text/javascript">\n'
        f'var infolinks_pid = {INFOLINKS_PID};\n'
        f'var infolinks_wsid = {INFOLINKS_WSID};\n'
        '</script>\n'
        '<script type="text/javascript" src="//resources.infolinks.com/js/infolinks_main.js"></script>'
    )


_PWA_HEAD_LINKS_HTML = (
    '<link rel="manifest" href="/manifest.json">\n'
    '<link rel="icon" type="image/svg+xml" href="/assets/icon.svg">\n'
    '<link rel="apple-touch-icon" href="/assets/icon-192.png">'
)

_PWA_SW_REGISTER_HTML = (
    "<script>if('serviceWorker'in navigator){window.addEventListener('load',function(){"
    "navigator.serviceWorker.register('/sw.js',{scope:'/',updateViaCache:'none'}).catch(function(){});"
    "});}</script>"
)

_BE850_PWA_SPEC = {
    'cache_name': 'be850-static-v1',
    'name': 'Book850 — Basic English 850',
    'short_name': 'Book850',
    'description': "A novel written word by word using Ogden's 850 Basic English words.",
    'lang': 'en',
    'theme_color': '#0B1220',
    'background_color': '#0B1220',
    'card_hex': '#131D31',
    'border_hex': '#253552',
    'accent_hex': '#60A5FA',
    'accent2_hex': '#38BDF8',
    'bg_rgb': (11, 18, 32),
    'card_rgb': (19, 29, 49),
    'border_rgb': (37, 53, 82),
    'accent_rgb': (96, 165, 250),
    'accent2_rgb': (56, 189, 248),
    'monogram': '850',
    'og_asset': '/og.png',
}


def _encode_rgb_png(rows, width, height):
    raw = b''.join(rows)

    def _chunk(ctype, data):
        body = ctype + data
        return struct.pack('>I', len(data)) + body + struct.pack('>I', zlib.crc32(body) & 0xFFFFFFFF)

    ihdr = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)
    return (
        b'\x89PNG\r\n\x1a\n'
        + _chunk(b'IHDR', ihdr)
        + _chunk(b'IDAT', zlib.compress(raw, level=6))
        + _chunk(b'IEND', b'')
    )


def _write_pwa_icon_png(path, size, spec):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    bg = bytes(spec['bg_rgb'])
    card = bytes(spec['card_rgb'])
    border = bytes(spec['border_rgb'])
    accent = bytes(spec['accent_rgb'])
    accent2 = bytes(spec['accent2_rgb'])
    ink = bytes((241, 245, 249))

    pad = int(size * 0.22)
    inner_w = size - (2 * pad)
    bdr = max(2, size // 64)
    card_in = inner_w - (2 * bdr)
    accent_h = max(6, size // 16)
    accent_w = int(card_in * 0.70)
    bar_h = max(4, size // 32)
    bar_x = max(6, int(card_in * 0.14))

    def _bar_row(color, width_frac):
        bar_w = max(8, min(card_in - bar_x, int(card_in * width_frac)))
        right_w = card_in - bar_x - bar_w
        return (
            b'\x00'
            + bg * pad
            + border * bdr
            + card * bar_x
            + color * bar_w
            + card * right_w
            + border * bdr
            + bg * pad
        )

    bg_row = b'\x00' + bg * size
    border_row = b'\x00' + bg * pad + border * inner_w + bg * pad
    accent_row = (
        b'\x00'
        + bg * pad
        + border * bdr
        + accent * accent_w
        + accent2 * (card_in - accent_w)
        + border * bdr
        + bg * pad
    )
    card_row = b'\x00' + bg * pad + border * bdr + card * card_in + border * bdr + bg * pad
    bar1_row = _bar_row(accent, 0.56)
    bar2_row = _bar_row(ink, 0.68)
    bar3_row = _bar_row(accent2, 0.42)

    body_top = pad + bdr + accent_h
    body_bottom = size - pad - bdr
    body_h = body_bottom - body_top
    b1_start = body_top + int(body_h * 0.24)
    b2_start = body_top + int(body_h * 0.46)
    b3_start = body_top + int(body_h * 0.68)

    rows = []
    for y in range(size):
        if y < pad or y >= size - pad:
            rows.append(bg_row)
        elif y < pad + bdr or y >= body_bottom:
            rows.append(border_row)
        elif y < body_top:
            rows.append(accent_row)
        elif b1_start <= y < b1_start + bar_h:
            rows.append(bar1_row)
        elif b2_start <= y < b2_start + bar_h:
            rows.append(bar2_row)
        elif b3_start <= y < b3_start + bar_h:
            rows.append(bar3_row)
        else:
            rows.append(card_row)

    with open(path, 'wb') as fh:
        fh.write(_encode_rgb_png(rows, size, size))


def render_pwa_icon_svg(spec):
    monogram = str(spec['monogram'])
    mono_esc = html.escape(monogram)
    font_size = 168 if len(monogram) == 1 else (128 if len(monogram) == 2 else 108)
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512" role="img" '
        f'aria-label="{html.escape(str(spec["short_name"]), quote=True)}">\n'
        f'  <rect width="512" height="512" fill="{spec["background_color"]}"/>\n'
        f'  <rect x="96" y="96" width="320" height="320" rx="48" fill="{spec["card_hex"]}" '
        f'stroke="{spec["border_hex"]}" stroke-width="8"/>\n'
        f'  <rect x="136" y="132" width="168" height="16" rx="8" fill="{spec["accent_hex"]}"/>\n'
        f'  <rect x="312" y="132" width="64" height="16" rx="8" fill="{spec["accent2_hex"]}"/>\n'
        f'  <text x="256" y="294" text-anchor="middle" dominant-baseline="middle" '
        f'font-family="system-ui,-apple-system,Segoe UI,Roboto,sans-serif" font-weight="800" '
        f'font-size="{font_size}" fill="#F1F5F9">{mono_esc}</text>\n'
        '</svg>\n'
    )


def render_pwa_manifest_json():
    spec = _BE850_PWA_SPEC
    manifest = {
        'name': spec['name'],
        'short_name': spec['short_name'],
        'description': spec['description'],
        'id': '/',
        'start_url': '/',
        'scope': '/',
        'display': 'standalone',
        'orientation': 'any',
        'lang': spec['lang'],
        'theme_color': spec['theme_color'],
        'background_color': spec['background_color'],
        'icons': [
            {
                'src': '/assets/icon-192.png',
                'sizes': '192x192',
                'type': 'image/png',
                'purpose': 'any',
            },
            {
                'src': '/assets/icon-512.png',
                'sizes': '512x512',
                'type': 'image/png',
                'purpose': 'any',
            },
            {
                'src': '/assets/icon-512.png',
                'sizes': '512x512',
                'type': 'image/png',
                'purpose': 'maskable',
            },
            {
                'src': '/assets/icon.svg',
                'sizes': 'any',
                'type': 'image/svg+xml',
                'purpose': 'any',
            },
        ],
    }
    return json.dumps(manifest, indent=2, ensure_ascii=False) + '\n'


def render_pwa_service_worker_js():
    spec = _BE850_PWA_SPEC
    short_name = spec['short_name']
    precache_urls = ['/assets/icon-192.png', '/assets/icon-512.png', '/assets/icon.svg']
    if spec.get('og_asset'):
        precache_urls.append(spec['og_asset'])
    offline_html = (
        '<!DOCTYPE html>'
        f'<html lang="{html.escape(spec["lang"], quote=True)}">'
        '<head>'
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<meta name="theme-color" content="{spec["theme_color"]}">'
        f'<title>Offline | {html.escape(short_name)}</title>'
        '<style>'
        f'body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:1.5rem;'
        f"font:16px/1.6 -apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;"
        f'background:{spec["background_color"]};color:#F1F5F9}}'
        f'.card{{max-width:28rem;background:{spec["card_hex"]};border:1px solid {spec["border_hex"]};'
        f'border-radius:14px;padding:1.5rem 1.75rem}}'
        f'h1{{margin:0 0 .5rem;font-size:1.35rem;color:{spec["accent_hex"]}}}'
        'p{margin:.5rem 0 1rem;color:#94A3B8}'
        f'a{{display:inline-block;background:{spec["accent_hex"]};color:{spec["background_color"]};'
        'text-decoration:none;font-weight:700;padding:.48rem 1rem;border-radius:999px}'
        '</style>'
        '</head>'
        '<body>'
        '<main class="card">'
        f'<h1>You are offline — {html.escape(short_name)}</h1>'
        '<p>Live pages and JSON snapshots stay network-first so stale data never sticks. Reconnect and try again.</p>'
        '<a href="/">Retry</a>'
        '</main>'
        '</body>'
        '</html>'
    )
    return '\n'.join([
        f'// Lightweight read-only Service Worker for {short_name} (static assets only; strict network-first HTML & JSON).',
        f'const STATIC_CACHE = {json.dumps(spec["cache_name"], ensure_ascii=False)};',
        f'const SITE_SHORT_NAME = {json.dumps(short_name, ensure_ascii=False)};',
        f'const STATIC_PRECACHE = {json.dumps(precache_urls, ensure_ascii=False)};',
        f'const OFFLINE_HTML = {json.dumps(offline_html, ensure_ascii=False)};',
        r'const STATIC_EXT_RE = /\.(?:png|svg|ico|webp|jpe?g|css|woff2?)$/i;',
        '',
        'function isJsonOrFeed(url, req) {',
        "  const accept = (req.headers && req.headers.get('accept')) || '';",
        '  return (',
        "    url.pathname === '/network_snapshot.json' ||",
        "    url.pathname.endsWith('.json') ||",
        "    url.pathname.endsWith('.xml') ||",
        "    url.pathname === '/llms.txt' ||",
        "    url.pathname === '/robots.txt' ||",
        "    accept.includes('application/json')",
        '  );',
        '}',
        '',
        'function isHtmlRequest(url, req) {',
        "  const accept = (req.headers && req.headers.get('accept')) || '';",
        '  return (',
        "    req.mode === 'navigate' ||",
        "    accept.includes('text/html') ||",
        "    url.pathname.endsWith('/') ||",
        "    url.pathname.endsWith('.html')",
        '  );',
        '}',
        '',
        'function isStaticAsset(pathname) {',
        "  if (pathname === '/sw.js' || pathname === '/manifest.json') {",
        '    return false;',
        '  }',
        '  return STATIC_EXT_RE.test(pathname);',
        '}',
        '',
        "self.addEventListener('install', (event) => {",
        '  event.waitUntil(',
        '    caches',
        '      .open(STATIC_CACHE)',
        '      .then((cache) => Promise.all(STATIC_PRECACHE.map((u) => cache.add(u).catch(() => null))))',
        '      .then(() => self.skipWaiting())',
        '  );',
        '});',
        '',
        "self.addEventListener('activate', (event) => {",
        '  event.waitUntil(',
        '    caches',
        '      .keys()',
        '      .then((keys) => Promise.all(keys.filter((k) => k !== STATIC_CACHE).map((k) => caches.delete(k))))',
        '      .then(() => self.clients.claim())',
        '  );',
        '});',
        '',
        "self.addEventListener('fetch', (event) => {",
        '  const req = event.request;',
        "  if (req.method !== 'GET') {",
        '    return;',
        '  }',
        '  const url = new URL(req.url);',
        "  if (url.origin !== self.location.origin || url.pathname === '/sw.js') {",
        '    return;',
        '  }',
        '',
        '  if (isJsonOrFeed(url, req)) {',
        "    const accept = (req.headers && req.headers.get('accept')) || '';",
        "    const isJson = url.pathname.endsWith('.json') || accept.includes('application/json');",
        "    const netReq = req.mode === 'navigate'",
        '      ? fetch(req)',
        "      : fetch(req.url, { cache: 'no-cache', credentials: 'same-origin' });",
        '    event.respondWith(',
        '      netReq.catch(() => {',
        '        if (isJson) {',
        '          return new Response(',
        '            JSON.stringify({',
        '              offline: true,',
        "              error: 'Network unavailable; live JSON snapshots are network-first so stale data never sticks.',",
        '              path: url.pathname',
        '            }),',
        '            {',
        '              status: 503,',
        "              statusText: 'Service Unavailable',",
        "              headers: { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' }",
        '            }',
        '          );',
        '        }',
        "        return new Response('Offline: ' + SITE_SHORT_NAME + ' feed unavailable.', {",
        '          status: 503,',
        "          statusText: 'Service Unavailable',",
        "          headers: { 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store' }",
        '        });',
        '      })',
        '    );',
        '    return;',
        '  }',
        '',
        '  if (isHtmlRequest(url, req)) {',
        "    const netReq = req.mode === 'navigate'",
        '      ? fetch(req)',
        "      : fetch(req.url, { cache: 'no-cache', credentials: 'same-origin' });",
        '    event.respondWith(',
        '      netReq.catch(() => new Response(OFFLINE_HTML, {',
        '        status: 503,',
        "        statusText: 'Service Unavailable',",
        "        headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' }",
        '      }))',
        '    );',
        '    return;',
        '  }',
        '',
        '  if (isStaticAsset(url.pathname)) {',
        '    event.respondWith(',
        '      caches.open(STATIC_CACHE).then((cache) =>',
        '        cache.match(req).then((cached) => {',
        '          if (cached) {',
        '            return cached;',
        '          }',
        '          return fetch(req)',
        '            .then((res) => {',
        "              if (res && res.ok && res.type === 'basic') {",
        '                cache.put(req, res.clone());',
        '              }',
        '              return res;',
        '            })',
        "            .catch(() => new Response('', {",
        '              status: 503,',
        "              statusText: 'Service Unavailable',",
        "              headers: { 'Cache-Control': 'no-store' }",
        '            }));',
        '        })',
        '      )',
        '    );',
        '  }',
        '});',
        '',
    ])


def write_pwa_assets(site_dir):
    assets_dir = os.path.join(site_dir, 'assets')
    os.makedirs(assets_dir, exist_ok=True)
    with open(os.path.join(site_dir, 'manifest.json'), 'w', encoding='utf-8') as fh:
        fh.write(render_pwa_manifest_json())
    with open(os.path.join(site_dir, 'sw.js'), 'w', encoding='utf-8') as fh:
        fh.write(render_pwa_service_worker_js())
    _write_pwa_icon_png(os.path.join(assets_dir, 'icon-192.png'), 192, _BE850_PWA_SPEC)
    _write_pwa_icon_png(os.path.join(assets_dir, 'icon-512.png'), 512, _BE850_PWA_SPEC)
    with open(os.path.join(assets_dir, 'icon.svg'), 'w', encoding='utf-8') as fh:
        fh.write(render_pwa_icon_svg(_BE850_PWA_SPEC))


def page(title, desc, canonical, crumbs, jsonld, content, extra='', show_ads=True):
    aads_html = aads_slot(show_ads=show_ads)
    il_html = infolinks_block(show_ads=show_ads)
    return f'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{CONSENT_HEAD}{GA_HEAD}
<title>{html.escape(title)}</title>
<meta name="description" content="{html.escape(desc)}">
<link rel="canonical" href="{canonical}">
<meta property="og:type" content="article">
<meta property="og:title" content="{html.escape(title)}">
<meta property="og:description" content="{html.escape(desc)}">
<meta property="og:url" content="{canonical}">
<meta property="og:site_name" content="Book850">
<meta property="og:locale" content="en_US">
<meta property="og:image" content="{DOMAIN}/og.png">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:image" content="{DOMAIN}/og.png">
<link rel="alternate" type="application/rss+xml" title="Book850" href="{DOMAIN}/rss.xml">
<meta name="color-scheme" content="dark light">
<meta name="theme-color" content="#0B1220">
{_PWA_HEAD_LINKS_HTML}
{_THEME_HEAD_JS}
<link rel="preconnect" href="https://i.ytimg.com">
{ADS_HEAD if show_ads else ''}
{_THIRD_PARTY_LOADER if show_ads else ''}
<style>{CSS}{_CK_CSS}</style>
{jsonld}
</head>
<body>
<main>
<nav class="crumbs"><span>{crumbs}</span>{_THEME_BTN}</nav>
{content}{aads_html}
<footer>
<p>Book850 &mdash; a novel that teaches itself English, one word per chapter, 850 words total (KraSer &middot; Latvia).</p>
<p><a href="/words/">Start here</a> &middot; <a href="/expanded/">Volume II</a> &middot; <a href="{chap_path(1) if 1 in CHAPTERS else '/words/'}">Chapter 1</a> &middot; <a href="https://www.sok.lv/">sok.lv</a> &middot; <a href="https://eli5.sok.lv/">eli5</a> &middot; <a href="https://neural.sok.lv/">neural</a> &middot; <a href="https://arcana.sok.lv/">arcana</a> &middot; <a href="https://lv.sok.lv/">lv</a> &middot; <a href="https://story.sok.lv/">story</a> &middot; <a href="https://skychapter.sok.lv/">skychapter</a> &middot; <a href="https://vita.sok.lv/">vita</a> &middot; <a href="https://papersky.sok.lv/">papersky</a> &middot; <a href="https://www.sok.lv/live/">Live</a> &middot; <a href="{DOMAIN}/rss.xml">RSS</a> &middot; <a href="https://web.tribute.tg/d/IUB" target="_blank" rel="noopener noreferrer">Support</a> &middot; <a href="https://www.sok.lv/privacy/">Privacy</a></p>
</footer>
</main>
{_CK_HTML}
{extra}
{_THEME_JS}
{_YT_JS}{il_html}
{_PWA_SW_REGISTER_HTML}
</body>
</html>'''

def ld(obj): return '<script type="application/ld+json">\n' + json.dumps(obj, ensure_ascii=False) + '\n</script>'

def ad_unit(slot):
    """Responsive AdSense unit for a reserved slot; '' while unconfigured."""
    if not (ADS_CLIENT and slot):
        return ''
    return (f'<ins class="adsbygoogle" style="display:block" data-ad-client="{ADS_CLIENT}" '
            f'data-ad-slot="{slot}" data-ad-format="auto" data-full-width-responsive="true"></ins>\n'
            f'<script>(adsbygoogle = window.adsbygoogle || []).push({{}});</script>')

def iframe_html(vid, title):
    """Click-to-load YouTube facade (BL#52, 08.11; also the eli5 fix pattern,
    BL#51): ships a poster div + CSS play button — ZERO YouTube JS/CSS/iframe
    bytes until the reader asks for playback (the old loading=lazy iframe
    still pulled ~594KB of embed JS and hit TBT on every chapter page).
    hqdefault is 4:3-letterboxed; center/cover in the 16:9 wrapper crops the
    bars. Keyboard: role=button + Enter/Space handler in _YT_JS. The
    youtube-nocookie embed domain also removes the third-party-cookie noise
    flagged by PageSpeed Best Practices."""
    t = html.escape(title, quote=True)
    return (f'<div class="yt-facade" data-vid="{vid}" data-title="{t}" role="button" tabindex="0" '
            f'aria-label="Play video: {t}" '
            f'style="background-image:url(https://i.ytimg.com/vi/{vid}/hqdefault.jpg)">'
            f'<span class="yt-play" aria-hidden="true"></span></div>')

def real_iframe(vid, title):
    """Crawlable primary player (GSC fix 11.11, dm-ход kraser 'нужен фикс
    везде'): the PRIMARY video of a page must be real HTML (<iframe>) in the
    served DOM — a click-facade keeps the player out of Googlebot's reach and
    the page fails the 'watch page' test (54 eli5 pages, Nov crawl). Real
    lazy nocookie iframe, no autoplay; the click-to-load facade stays ONLY
    for secondary embeds (quick lesson inside <details>)."""
    t = html.escape(title, quote=True)
    return (f'<iframe src="https://www.youtube-nocookie.com/embed/{vid}" title="{t}" loading="lazy" '
            f'allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; '
            f'picture-in-picture; web-share" allowfullscreen></iframe>')

_pl_path = os.path.join(BASE, 'playlists_map.json')
_pl_data = json.load(open(_pl_path, encoding='utf-8')) if os.path.isfile(_pl_path) else {'playlists': [], 'by_video': {}}
_pl_list = _pl_data.get('playlists') or []
_pl_by_vid = _pl_data.get('by_video') or {}

_pin_path = os.path.join(BASE, 'pin_map.json')
_pin_data = json.load(open(_pin_path, encoding='utf-8')) if os.path.isfile(_pin_path) else {}
_pin_by_word = _pin_data.get('by_word') or {}
_pin_board_url = _pin_data.get('board_url') or 'https://www.pinterest.com/kraserge/basic-english/'
_PIN_CYR_RE = re.compile(r'[\u0400-\u04FF]')


def visual_mnemonic_for(w, num):
    rec = _pin_by_word.get(str(w).strip().lower())
    if not isinstance(rec, dict) or not rec.get('pin_url'):
        return ''
    pin_url = html.escape(str(rec['pin_url']).strip(), quote=True)
    pin_img = str(rec.get('pin_image_url') or '').strip()
    raw_title = str(rec.get('pin_title') or '').strip()
    if _PIN_CYR_RE.search(raw_title) or not raw_title:
        raw_title = f'Visual mnemonic for the Basic English word "{w}"'
    esc_alt = html.escape(raw_title, quote=True)
    img_html = ''
    if pin_img and pin_img.startswith('https://i.pinimg.com/'):
        esc_img = html.escape(pin_img, quote=True)
        img_html = (
            f'<a href="{pin_url}" target="_blank" rel="noopener noreferrer">'
            f'<img src="{esc_img}" alt="{esc_alt}" loading="lazy" decoding="async"></a>'
        )
    return (
        f'<figure class="visual-mnemonic">{img_html}'
        f'<figcaption><strong>Visual Mnemonic:</strong> <em>{html.escape(w)}</em> (Word {num}/850) &mdash; '
        f'<a href="{pin_url}" target="_blank" rel="noopener noreferrer">Open pin on Pinterest &rarr;</a>'
        '</figcaption></figure>'
    )


def _words_mnemonic_block():
    tiles = []
    for n in sorted(num for num in CHAPTERS if CHAPTERS[num].get('type') == 'chapter'):
        w = CHAPTERS[n]['word']
        rec = _pin_by_word.get(str(w).strip().lower())
        if isinstance(rec, dict) and str(rec.get('pin_image_url') or '').startswith('https://i.pinimg.com/'):
            esc_img = html.escape(str(rec['pin_image_url']), quote=True)
            tiles.append(
                f'<a class="mnemonic-tile" href="{chap_path(n)}">'
                f'<img src="{esc_img}" alt="Visual mnemonic for {html.escape(w)}" loading="lazy" decoding="async">'
                f'<span>#{n} {html.escape(w)}</span></a>'
            )
            if len(tiles) >= 6:
                break
    if not tiles:
        return ''
    esc_board = html.escape(_pin_board_url, quote=True)
    return (
        '<section class="card" id="visual-mnemonics">'
        '<strong>Visual Mnemonic Deck</strong> &mdash; every word from #1 to #850 has a visual cue card on Pinterest '
        '(<a href="' + esc_board + '" target="_blank" rel="noopener noreferrer">Basic English Board &rarr;</a>):'
        '<div class="mnemonic-grid">' + ''.join(tiles) + '</div></section>'
    )


def video_block_for(w, m):
    """Dual video (2026-11-01, per kraser's 'дуально и шортс и полное'):
    full lesson 16:9 as the primary embed + the quick lesson in a collapsed
    <details> — user picks 'quick or detailed' WITHOUT a second article (one
    chapter = one word = one URL stays intact; two articles would fork the
    spiral and halve every page's ranking signals). Quick video ALONE -> it
    becomes the primary embed. Reality check (2026-11-01, FULL channel scrape,
    1700+ videos paginated): each word has BOTH formats — a ~1-min quick
    lesson that IS a true vertical Short (/shorts/ redirect verified) and a
    4-6 min full lesson (fulls uploaded Jan 2026, shorts Aug 2026). The
    toggle embed therefore defaults to the 9:16 vertical player; a
    horizontal short may set 'short_shape: horizontal' for 16:9."""
    vid = (m.get('video') or '').strip()
    sid = (m.get('short') or '').strip()
    vcls = 'video-short' if (m.get('short_shape') or '').strip() == 'horizontal' else 'video-short vertical'
    out = ''
    if vid:
        out += ('<div class="video" style="margin:24px 0 8px;aspect-ratio:16/9;width:100%">'
                + real_iframe(vid, f'{w} — Basic English lesson') + '</div>'
                f'<p class="note" style="font:14px/1.5 Arial,sans-serif;color:var(--muted)">'
                f'Watch the video lesson for the word <strong>{w}</strong> from the Basic English channel.</p>')
    st = (m.get('short_title') or '').strip() or f'{w} in 60 seconds'
    if sid and vid:
        out += (f'<details class="short-toggle"><summary>In a hurry? Watch the quick lesson — {html.escape(st)}</summary>'
                f'<div class="{vcls}">' + iframe_html(sid, f'{w} — quick lesson') + '</div></details>')
    elif sid:
        out += (f'<div class="{vcls}">' + real_iframe(sid, f'{w} — quick lesson') + '</div>'
                f'<p class="note" style="font:14px/1.5 Arial,sans-serif;color:var(--muted)">'
                f'The quick version: <strong>{w}</strong> in about a minute.</p>')
    pl_hits = (_pl_by_vid.get(vid) if vid else None) or (_pl_by_vid.get(sid) if sid else None) or []
    if pl_hits:
        p0 = pl_hits[0]
        pl_title = html.escape(str(p0.get('title') or 'Basic English Playlist'), quote=True)
        pl_watch = html.escape(str(p0.get('watch_in_playlist_url') or p0.get('url') or ''), quote=True)
        pl_series = html.escape(str(p0.get('url') or pl_watch), quote=True)
        if pl_watch:
            out += (
                '<p class="note playlist-pill" style="font:14px/1.5 Arial,sans-serif;color:var(--muted)">'
                f'<strong>Watch in Playlist:</strong> <a href="{pl_watch}" target="_blank" rel="noopener">{pl_title}</a>'
                f' &middot; <a href="{pl_series}" target="_blank" rel="noopener">Full series &rarr;</a></p>'
            )
    # No video data -> no slot at all (rule: "данных нет — слоты пустые,
    # невидимый слот, БЕЗ фейков"). A literal placeholder comment here leaks
    # "VIDEO SLOT" into the page source and fails watchdog audit check #10
    # (first hit: ch12 "do", 2026-11-03 02:20 tick).
    return out

# Clean build (2026-11-01): wipe the output dir first. Pre-mortem: a stale
# artifact from an older config (e.g. ads.txt after the AdSense id was removed,
# or a chapter page that no longer exists) must never leak into a deploy.
# site/ is pure build output and gitignored — safe to drop.
if os.path.isdir(SITE):
    shutil.rmtree(SITE)
os.makedirs(SITE, exist_ok=True)

_kr_vid_map_path = os.path.join(BASE, 'kraser_video_map.json')
_KR_VID_MAP = json.load(open(_kr_vid_map_path, encoding='utf-8')) if os.path.isfile(_kr_vid_map_path) else {}


def kraser_block_for(key='_hub'):
    items = _KR_VID_MAP.get(str(key or '_hub').strip().lower()) or _KR_VID_MAP.get('_hub') or []
    if not items:
        return ''
    v0 = items[0]
    vid0 = str(v0.get('video_id') or '').strip()
    tit0 = html.escape(str(v0.get('title') or '@kraser Linguistics Companion'), quote=True)
    if not vid0 or not tit0:
        return ''
    wurl0 = html.escape(str(v0.get('watch_in_playlist_url') or v0.get('url') or f'https://www.youtube.com/watch?v={vid0}'), quote=True)
    pl_tit0 = str(v0.get('playlist_title') or 'Linguistics').strip()
    pl_url0 = html.escape(str(v0.get('playlist_url') or 'https://www.youtube.com/playlist?list=PLLJavad060kI'), quote=True)
    more = ''.join(
        f'<li><a href="{html.escape(str(it.get("watch_in_playlist_url") or it.get("url") or ""), quote=True)}" target="_blank" rel="noopener noreferrer">{html.escape(str(it.get("title") or ""))}</a></li>'
        for it in items[1:3]
        if it.get('video_id') and it.get('title')
    )
    more_html = f'<ul style="margin:8px 0 0;padding-left:20px">{more}</ul>' if more else ''
    return (
        '\n<aside class="card kraser-video" aria-label="Watch on @kraser">'
        '<h3>@kraser Linguistics &amp; Vocabulary Companion</h3>'
        f'<p><strong><a href="{wurl0}" target="_blank" rel="noopener noreferrer">{tit0}</a></strong>'
        f' &middot; Watch in Playlist: <a href="{pl_url0}" target="_blank" rel="noopener noreferrer">{html.escape(pl_tit0)} &rarr;</a></p>'
        f'<details style="margin:8px 0"><summary style="cursor:pointer;font-weight:600">Play @kraser explainer</summary>'
        f'<div class="video" style="margin:10px 0;aspect-ratio:16/9;width:100%">{iframe_html(vid0, tit0)}</div></details>'
        f'{more_html}</aside>'
    )

# ---------- chapter 0 (manifesto + directory) ----------
_pub_nums = sorted(n for n in CHAPTERS if CHAPTERS[n].get('type') == 'chapter')
_pub_count = len(_pub_nums)
_total_words = len(WORDS) or 850
_upcoming_count = max(0, _total_words - _pub_count)
_latest_num = _pub_nums[-1] if _pub_nums else 0
_latest_word = CHAPTERS[_latest_num]['word'] if _latest_num else ''
m0 = CHAPTERS[0]
ch0_content = f'''
<article>
<div class="progress">Book850 &middot; {_pub_count}/{_total_words} chapters published &middot; Chapter 0</div>
<h1>{m0['title']}</h1>
{md_html(linkify_story(m0['body'], 999))}
{playlist_html()}
<p class="note" id="book-progress"><strong>Progress:</strong> {_pub_count}/{_total_words} chapters published''' + (
    f' &middot; latest: <a href="{chap_path(_latest_num)}">Chapter {_latest_num}: {html.escape(_latest_word)}</a>'
    if _latest_num else ''
) + f''' &middot; {_upcoming_count} upcoming.</p>
<div class="word-controls">
  <input id="word-q" type="search" placeholder="Search 850 Basic English words (e.g. light, open, time)..." aria-label="Search 850 words" autocomplete="off">
  <div class="word-filters" role="group" aria-label="Filter words">
    <button type="button" class="wf active" data-filter="all">All ({_total_words})</button>
    <button type="button" class="wf" data-filter="published">Published ({_pub_count})</button>
    <button type="button" class="wf" data-filter="upcoming">Upcoming ({_upcoming_count})</button>
  </div>
  <span id="word-count" class="word-count">{_pub_count}/{_total_words} published</span>
</div>
<div id="directory">{dir_html()}</div>
<p id="word-empty" class="note" hidden>No matching word found in Ogden&rsquo;s 850 Basic English list.</p>
{_words_mnemonic_block()}
{kraser_block_for('_hub')}
</article>'''
ch0_ld = ld({"@context":"https://schema.org","@type":"Book","name":"Book850",
 "description":"A novel that teaches itself English: chapter N introduces word N of Ogden's Basic English 850 and uses only words 1..N.",
 "inLanguage":"en","numberOfPages":850,"author":{"@type":"Person","name":AUTHOR},
 "publisher":{"@type":"Person","name":AUTHOR},"image":f"{DOMAIN}/og.png",
 "url":f"{DOMAIN}/words/"}) + ld({"@context":"https://schema.org","@type":"BreadcrumbList",
 "itemListElement":[{"@type":"ListItem","position":1,"name":"Book850","item":f"{DOMAIN}/"}]})
_pub0 = sorted(n for n in CHAPTERS if CHAPTERS[n].get('type') == 'chapter')
ch0_ld += ld({"@context":"https://schema.org","@type":"ItemList","name":"Book850 chapters",
 "numberOfItems":len(_pub0), "itemListElement":[
   {"@type":"ListItem","position":i+1,"name":f"Chapter {n}: {CHAPTERS[n]['word']}",
    "url":f"{DOMAIN}{chap_path(n)}"} for i, n in enumerate(_pub0)]})
os.makedirs(os.path.join(SITE,'words'), exist_ok=True)
open(os.path.join(SITE,'words','index.html'),'w',encoding='utf-8').write(
    page('Book850 — The Book That Teaches Itself',
         'A novel that teaches English with Ogden\'s 850 words. Chapter N introduces word N. Start with one word.',
         f'{DOMAIN}/words/', '<a href="/">Book850</a> &rsaquo; Words',
         ch0_ld, ch0_content, extra=_WORDS_SEARCH_JS))
print('wrote words/')

# ---------- expanded / volume II (videos beyond the 850 canonical words) ----------
_exp_path = os.path.join(BASE, 'expanded_catalog.json')
_exp_data = json.load(open(_exp_path, encoding='utf-8')) if os.path.isfile(_exp_path) else {'items': [], 'videos': [], 'shorts': []}
_rel_map_path = os.path.join(BASE, 'related_map.json')
_REL_MAP = json.load(open(_rel_map_path, encoding='utf-8')) if os.path.isfile(_rel_map_path) else {}


def related_block_for(word):
    items = _REL_MAP.get(str(word or '').strip().lower()) or []
    if not items:
        return ''
    lis = ''.join(
        '<li>'
        f'<strong><a href="{html.escape(str(it["url"]), quote=True)}">{html.escape(str(it["label"]))}</a>:</strong> '
        f'<a href="{html.escape(str(it["url"]), quote=True)}">{html.escape(str(it["title"]))}</a>'
        + (f' &mdash; <span style="color:var(--muted)">{html.escape(str(it["desc"]))}</span>' if it.get('desc') else '')
        + '</li>'
        for it in items
    )
    return f'\n<aside class="card related-network" aria-label="Related across sok.lv"><h3>Related across sok.lv</h3><ul>{lis}</ul></aside>'
_exp_videos = _exp_data.get('videos') or []
_exp_shorts = _exp_data.get('shorts') or []
_exp_all = _exp_data.get('items') or (_exp_videos + _exp_shorts)

_exp_pl_items = _exp_data.get('playlists') or _pl_list
_exp_pl_rows = ' &middot; '.join(
    f'<a href="{html.escape(pl["url"], quote=True)}" target="_blank" rel="noopener">'
    f'{html.escape(pl["title"])} ({int(pl.get("item_count") or 0)})</a>'
    for pl in _exp_pl_items if pl.get('title') and pl.get('url')
)
_exp_playlists_card = (
    f'<div class="card playlist-card"><strong>Watch in Playlist ({len(_exp_pl_items)} @BasicEnglish40 series):</strong> '
    f'{_exp_pl_rows}</div>'
) if _exp_pl_rows else ''

def _exp_pl_suffix(item):
    pls = item.get('playlists') or _pl_by_vid.get(item.get('video_id') or '') or []
    if not pls:
        return ''
    p0 = pls[0]
    wu = html.escape(p0.get('watch_in_playlist_url') or p0.get('url') or '', quote=True)
    pt = html.escape(p0.get('title') or 'Playlist', quote=True)
    return f' &middot; Watch in Playlist: <a href="{wu}" target="_blank" rel="noopener">{pt}</a>'

_exp_vid_cards = '\n'.join(
    f'<div class="card"><h3>{html.escape(v["title"])}</h3>'
    f'<div class="video" style="margin:12px 0;aspect-ratio:16/9;width:100%">{iframe_html(v["video_id"], v["title"])}</div>'
    f'<p class="note"><a href="{html.escape(v["url"], quote=True)}" target="_blank" rel="noopener">Watch on YouTube</a>{_exp_pl_suffix(v)}</p></div>'
    for v in _exp_videos[:24]
) or '<p>Full Volume II episodes sync automatically from @BasicEnglish40.</p>'

_exp_short_rows = '\n'.join(
    f'<li><a href="{html.escape(it["url"], quote=True)}" target="_blank" rel="noopener">{html.escape(it["title"])}</a> '
    f'<span style="color:var(--muted);font-size:13px">({html.escape(it.get("kind") or "video")})</span>{_exp_pl_suffix(it)}</li>'
    for it in _exp_all
)
_exp_content = f'''
<article>
<div class="progress">Volume II &middot; Expanded Catalog &middot; {len(_exp_all)} @BasicEnglish40 lessons</div>
<h1>Book850 Expanded &mdash; Volume II</h1>
<p>Beyond the canonical 850 Ogden core words (<a href="/words/">the core 850-word spiral &amp; sponsorship grid</a>), @BasicEnglish40 publishes extended lessons on compound derivations, prefixes like <em>over-</em>, and everyday English contrasts.</p>
<div class="card"><strong>Canonical 850 spiral intact:</strong> Every single word from #1 to #850 remains untouched at <a href="/words/">/words/</a>. This Volume II catalog tracks additional YouTube lessons automatically without altering chapter word counts.</div>
{_exp_playlists_card}
<h2>Volume II Full Lessons ({len(_exp_videos)})</h2>
{_exp_vid_cards}
<h2>Full Volume II Index ({len(_exp_all)} items)</h2>
<p><input id="vol2-q" type="search" placeholder="Filter Volume II lessons..." aria-label="Filter Volume II lessons" style="width:100%;padding:10px 12px;border:1px solid var(--border);border-radius:8px;background:var(--card);color:var(--text);font:15px Arial,sans-serif"></p>
<ul id="vol2-list">{_exp_short_rows}</ul>
{kraser_block_for('_hub')}
<p><a href="/words/">&larr; Back to the 850-word directory</a></p>
</article>
<script>(function(){{var i=document.getElementById("vol2-q"),l=document.getElementById("vol2-list");if(!i||!l)return;i.addEventListener("input",function(){{var q=i.value.trim().toLowerCase(),ls=l.getElementsByTagName("li");for(var k=0;k<ls.length;k++){{ls[k].style.display=ls[k].textContent.toLowerCase().indexOf(q)!==-1?"":"none";}}}});}})();</script>'''

_exp_ld = (
    ld({"@context":"https://schema.org","@type":"CollectionPage","name":"Book850 Expanded — Volume II",
        "description":f"{len(_exp_all)} @BasicEnglish40 lessons beyond Ogden's 850 core words.",
        "url":f"{DOMAIN}/expanded/","inLanguage":"en","image":f"{DOMAIN}/og.png",
        "publisher":{"@type":"Person","name":AUTHOR}})
    + ld({"@context":"https://schema.org","@type":"BreadcrumbList",
          "itemListElement":[
              {"@type":"ListItem","position":1,"name":"Book850","item":f"{DOMAIN}/"},
              {"@type":"ListItem","position":2,"name":"Words","item":f"{DOMAIN}/words/"},
              {"@type":"ListItem","position":3,"name":"Expanded (Volume II)","item":f"{DOMAIN}/expanded/"}]})
    + ld({"@context":"https://schema.org","@type":"ItemList","name":"Book850 Volume II lessons",
          "numberOfItems":len(_exp_all[:50]),
          "itemListElement":[{"@type":"ListItem","position":idx+1,"name":it["title"],"url":it["url"]} for idx, it in enumerate(_exp_all[:50])]})
)
os.makedirs(os.path.join(SITE,'expanded'), exist_ok=True)
open(os.path.join(SITE,'expanded','index.html'),'w',encoding='utf-8').write(
    page('Book850 Expanded — Volume II Beyond the 850 Words',
         f'Volume II catalog of {len(_exp_all)} @BasicEnglish40 lessons covering compounds, prefixes, and contrasts beyond the 850 core words.',
         f'{DOMAIN}/expanded/', '<a href="/">Book850</a> &rsaquo; <a href="/words/">Words</a> &rsaquo; Volume II',
         _exp_ld, _exp_content))
print(f'wrote expanded/ ({len(_exp_all)} items)')

# ---------- chapters 1..N ----------
# FAQ now lives in each chapter's frontmatter (faq-q/faq-a lines);
# video: <youtube-id> in frontmatter fills the embed, no key -> invisible slot.
# VideoObject JSON-LD is emitted per video with real scraped dates (video_date/
# short_date from the 2026-11-01 channel scrape); a video without a date gets
# NO markup (pre-mortem: never fabricate uploadDate) — only a build warning.

def iso_dt(d):
    """'YYYY-MM-DD' -> full ISO-8601 datetime with explicit UTC offset.
    GSC's rich-result validator flags date-only uploadDate with two warnings
    ('invalid date/time value', 'no timezone specified') — full datetime
    clears both. Datetime-shaped or empty input passes through unchanged;
    the midnight-UTC boundary is the honest reading of a date scraped
    without time-of-day."""
    d = (d or '').strip()
    if d and re.match(r'^\d{4}-\d{2}-\d{2}$', d):
        return f'{d}T00:00:00+00:00'
    return d

for num in sorted(n for n in CHAPTERS if CHAPTERS[n].get('type') == 'chapter'):
    m = CHAPTERS[num]
    w = m['word']; cat = CATS[num-1]
    # story html: paragraphs = blocks separated by blank lines.
    # linkify the WHOLE body first so 'used' spans blocks (one link per
    # word per page, not per paragraph), then split into <p> blocks.
    blocks = [b.strip() for b in linkify_story(m['body'], num).split('\n\n') if b.strip()]
    story_html = '\n'.join('<p>' + b.replace('\n','<br>') + '</p>' for b in blocks)
    faq = m['faq']
    if not faq:
        print(f'chapter {num}: no FAQ in frontmatter — build aborted'); sys.exit(1)
    faq_html = '\n'.join(f'<div class="faq-item"><h3>{q}</h3><p>{a}</p></div>' for q,a in faq)
    faq_ld = ld({"@context":"https://schema.org","@type":"FAQPage","mainEntity":[
        {"@type":"Question","name":q,"acceptedAnswer":{"@type":"Answer","text":re.sub('<[^>]+>','',a)}} for q,a in faq]})
    card_ld = ld({"@context":"https://schema.org","@type":"DefinedTerm","name":w,
      "description":faq[0][1],"inDefinedTermSet":{"@type":"DefinedTermSet","name":"Basic English 850 (Ogden)"},
      "termCode":f"be850-{num:03d}"})
    crumb_ld = ld({"@context":"https://schema.org","@type":"BreadcrumbList","itemListElement":[
        {"@type":"ListItem","position":1,"name":"Book850","item":f"{DOMAIN}/"},
        {"@type":"ListItem","position":2,"name":f"Chapter {num}: {w}"}]})
    # Article: datePublished = real stamp from publish wave (published: in frontmatter)
    pub = (m.get('published') or TODAY).strip()
    art_ld = ld({"@context":"https://schema.org","@type":"Article",
      "headline":f"{w} — Chapter {num} of Book850",
      "description":f"Chapter {num} of Book850 introduces the word \"{w}\" — word {num} of Ogden's Basic English 850. The story uses only words 1–{num}.",
      "image":[f"{DOMAIN}/og.png"],
      "author":{"@type":"Person","name":AUTHOR},
      "publisher":{"@type":"Person","name":AUTHOR},
      "datePublished":pub, "dateModified":TODAY,
      "mainEntityOfPage":f"{DOMAIN}{chap_path(num)}",
      "inLanguage":"en",
      "isPartOf":{"@type":"Book","name":"Book850","url":f"{DOMAIN}/words/"}})
    jsonld = crumb_ld + faq_ld + card_ld + art_ld
    # VideoObject only with REAL Studio data (pre-mortem: no fake dates)
    vt = (m.get('video_title') or '').strip()
    vdur = (m.get('video_duration') or '').strip()
    vdate = (m.get('video_date') or '').strip()
    vid = (m.get('video') or '').strip()
    if vid and vt and vdur and vdate:
        jsonld += ld({"@context":"https://schema.org","@type":"VideoObject",
          "@id":f"{DOMAIN}{chap_path(num)}#video-{vid}",
          "name":vt, "description":f"Full Basic English video lesson for the word \"{w}\" (word {num} of 850): meaning, grammar patterns and spoken examples.",
          "thumbnailUrl":[f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"],
          "uploadDate":iso_dt(vdate), "duration":vdur,
          "contentUrl":f"https://www.youtube.com/watch?v={vid}",
          "embedUrl":f"https://www.youtube-nocookie.com/embed/{vid}",
          "publisher":{"@type":"Person","name":"BasicEnglish40"}})
    elif vid and not vdate:
        WARNINGS.append(f'ch{num}: VideoObject skipped — need video_date from Studio (title/duration known: {vt!r} {vdur!r})')
    # Short (dual video): its own VideoObject on the SAME page — Google accepts
    # several video objects per URL; both formats become eligible for video
    # results without any second article.
    sid = (m.get('short') or '').strip()
    st = (m.get('short_title') or '').strip()
    sdur = (m.get('short_duration') or '').strip()
    sdate = (m.get('short_date') or '').strip()
    if sid and st and sdur and sdate:
        jsonld += ld({"@context":"https://schema.org","@type":"VideoObject",
          "@id":f"{DOMAIN}{chap_path(num)}#short-{sid}",
          "name":st, "description":f"Quick vertical video lesson for the word \"{w}\" (word {num} of 850): the key rule in about a minute.",
          "thumbnailUrl":[f"https://i.ytimg.com/vi/{sid}/hqdefault.jpg"],
          "uploadDate":iso_dt(sdate), "duration":sdur,
          "contentUrl":f"https://www.youtube.com/shorts/{sid}",
          "embedUrl":f"https://www.youtube-nocookie.com/embed/{sid}",
          "publisher":{"@type":"Person","name":"BasicEnglish40"}})
    elif sid and not sdate:
        WARNINGS.append(f'ch{num}: quick-lesson VideoObject skipped — need short_date (title/duration known: {st!r} {sdur!r})')
    prev_next = ''
    if num > 1 and (num - 1) in CHAPTERS:
        prev_next += (f'<p><a href="{chap_path(num-1)}">&larr; Previous word: '
                      f'{CHAPTERS[num-1]["word"]} (Chapter {num-1})</a></p>')
    if (num + 1) in CHAPTERS and CHAPTERS[num+1].get('type') == 'chapter':
        prev_next += (f'<p><a href="{chap_path(num+1)}">Next word: '
                      f'{CHAPTERS[num+1]["word"]} (Chapter {num+1}) &rarr;</a></p>')
    else:
        prev_next += (f'<p style="font:15px/1.6 Arial,sans-serif;color:var(--muted)">'
                      f'Chapter {num+1} &mdash; word {num+1} of 850 &mdash; comes next.</p>')
    metrics = CHAPTER_METRICS.get(num, {})
    total_w = int(metrics.get('total_words') or len(WORDS) or 850)
    m_oov = int(metrics.get('oov_count') or 0)
    m_tok = int(metrics.get('spiral_token_count') or 0)
    spiral_badge = (
        f'<div class="spiral-badge" data-chapter="{num}" data-total="{total_w}" '
        f'data-oov="{m_oov}" data-tokens="{m_tok}">'
        f'SPIRAL: {num} / {total_w} words &middot; {m_oov} extra (OOV) words &middot; {m_tok} story words'
        f'</div>'
    )
    if num > 1 and (num - 1) in CHAPTERS:
        cont_prev = f'<span><strong>Previously:</strong> <a href="{chap_path(num-1)}">Ch {num-1}: {html.escape(CHAPTERS[num-1]["word"])}</a></span>'
    else:
        cont_prev = '<span><strong>Previously:</strong> <a href="/words/">Prologue &amp; 850 Grid</a></span>'
    cont_today = f'<span><strong>Today:</strong> Ch {num} &mdash; {html.escape(w)} ({num}/{total_w})</span>'
    if (num + 1) in CHAPTERS and CHAPTERS[num+1].get('type') == 'chapter':
        cont_next = f'<span><strong>Next:</strong> <a href="{chap_path(num+1)}">Ch {num+1}: {html.escape(CHAPTERS[num+1]["word"])}</a></span>'
    elif num < len(WORDS):
        cont_next = f'<span><strong>Next:</strong> Ch {num+1}: {html.escape(WORDS[num])} (upcoming)</span>'
    else:
        cont_next = f'<span><strong>Next:</strong> Book complete ({total_w}/{total_w})</span>'
    continuity_strip = (
        '<nav class="card continuity-strip" aria-label="Chapter continuity">'
        + cont_prev + cont_today + cont_next
        + '</nav>'
    )
    video_block = video_block_for(w, m)
    mnemonic_block = visual_mnemonic_for(w, num)
    related_block = related_block_for(w)
    is_sponsored = bool(
        (m.get('sponsor') or '').strip()
        or (m.get('sponsored') or '').strip().lower() in ('1', 'true', 'yes')
        or str(w).strip().lower() in SPONSORED_WORDS
    )
    ad_a = (ad_unit(ADS_SLOT_A) or '<!-- AD SLOT A: reserved (config.json -> adsense.client) -->') if not is_sponsored else ''
    ad_b = (ad_unit(ADS_SLOT_B) or '<!-- AD SLOT B: reserved (config.json -> adsense.client) -->') if not is_sponsored else ''
    content = f'''
<article>
<div class="progress">Chapter {num} &middot; Word {num} of 850 &middot; {cat}</div>
<h1>{m['title']}</h1>
{spiral_badge}
{continuity_strip}
{video_block}
<div class="story">{story_html}</div>

{ad_a}

<h2>The word of today: {w}</h2>
<div class="card"><strong>{w}</strong> &mdash; {cat.replace('_',' ')}. {faq[0][1]}
<br><br><strong>See it in the story:</strong> every sentence of Chapter {num} is built from words 1&ndash;{num}.
</div>
{mnemonic_block}

<h2>FAQ</h2>
{faq_html}

{ad_b}

<h2>Continue</h2>
{prev_next}
{kraser_block_for(w)}
{related_block}
</article>'''
    d = os.path.join(SITE, chap_path(num).strip('/')); os.makedirs(d, exist_ok=True)
    open(os.path.join(d,'index.html'),'w',encoding='utf-8').write(
        page(f'{w} — Chapter {num} of 850 | Book850',
             f'Chapter {num} of Book850 introduces the word "{w}" — word {num} of Ogden\'s Basic English 850. The story uses only words 1–{num}.',
             f'{DOMAIN}{chap_path(num)}', f'<a href="/words/">Book850</a> &rsaquo; Chapter {num}',
             jsonld, content, show_ads=(not is_sponsored)))
    print(f'wrote {chap_path(num)} ({w})')

# ---------- root cover ----------
# Title videos (kraser, 2026-11-01): two channel videos ABOUT the method itself
# (not tied to one word) -> they live on the cover. Metadata scraped for real:
# dates from rendered dateText (watch page / search), full duration from the
# search-badge render (6:21), short duration from /shorts page leak
# (lengthSeconds 64). Same pre-mortem as chapter videos: no real date -> no markup.
TITLE_VIDEO = dict(video='xNnrVmNyRxw',
                   video_title='Speak English with Only 850 Words! (The Simple Guide)',
                   video_duration='PT6M21S', video_date='2026-01-14')
TITLE_SHORT = dict(short='xTIzWfP28-g',
                   short_title='How to Speak Fluent English with ONLY 850 Words! 🤯 (The Word Builder Secret)',
                   short_duration='PT1M04S', short_date='2026-08-24')
cover = page('Book850 — The Book That Teaches Itself',
 'The book begins with one word. 850 chapters. 850 words. One story. Basic English by Ogden.',
 f'{DOMAIN}/', 'Book850',
 ld({"@context":"https://schema.org","@type":"WebSite","name":"Book850","url":DOMAIN,
     "description":"A novel that teaches itself English: 850 chapters, one new Ogden word per chapter.",
     "inLanguage":"en","image":f"{DOMAIN}/og.png",
     "publisher":{"@type":"Person","name":AUTHOR}}),
 f'''<article>
<div class="progress">{_pub_count}/{_total_words} chapters published &middot; 850 words &middot; one story</div>
<h1>The book begins with one word.</h1>
<p style="font-size:19px">A novel that teaches you English as you read it:
chapter N gives you word N and uses only the words you already know.
By the last page you own all 850 words of Basic English &mdash; and the hero remembers who he is.</p>
<p><a href="{chap_path(0)}" style="font:700 18px Arial">Open Chapter 0 &rarr;</a> &nbsp; <a href="{chap_path(1) if 1 in CHAPTERS else '/words/'}">or jump straight into Chapter 1: Come</a>''' + (
     f' &nbsp; <a href="{chap_path(_latest_num)}">Latest: Chapter {_latest_num} ({html.escape(_latest_word)}) &rarr;</a>'
     if _latest_num > 1 else ''
 ) + f''' &nbsp; <a href="/expanded/">Volume II ({len(_exp_all)} extra lessons)</a></p>
<a class="kraser-yt-preview" href="https://www.youtube.com/watch?v={TITLE_VIDEO['video']}" target="_blank" rel="noopener noreferrer" aria-label="Watch on YouTube: {html.escape(TITLE_VIDEO['video_title'], quote=True)}" style="position:relative;display:block;margin:16px 0 8px;aspect-ratio:16/9;width:100%;overflow:hidden;border-radius:10px;background:#0b1220"><img src="https://i.ytimg.com/vi/{TITLE_VIDEO['video']}/hqdefault.jpg" alt="Watch on YouTube: {html.escape(TITLE_VIDEO['video_title'], quote=True)}" loading="lazy" decoding="async" width="480" height="360" style="width:100%;height:100%;object-fit:cover;display:block;border-radius:10px"><span style="position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);padding:.48rem .95rem;border-radius:999px;background:rgba(11,18,32,.86);border:1px solid rgba(255,255,255,.28);color:#f8fafc;font-weight:700;font-size:.9rem;letter-spacing:.01em;white-space:nowrap">&#9654; Watch on YouTube</span></a>
<details class="short-toggle"><summary>In a hurry? Watch the quick version &mdash; {html.escape(TITLE_SHORT['short_title'])}</summary><a class="kraser-yt-preview" href="https://www.youtube.com/shorts/{TITLE_SHORT['short']}" target="_blank" rel="noopener noreferrer" aria-label="Watch Short on YouTube: {html.escape(TITLE_SHORT['short_title'], quote=True)}" style="position:relative;display:block;margin:10px auto;max-width:320px;aspect-ratio:9/16;overflow:hidden;border-radius:10px;background:#0b1220"><img src="https://i.ytimg.com/vi/{TITLE_SHORT['short']}/hqdefault.jpg" alt="Watch Short on YouTube: {html.escape(TITLE_SHORT['short_title'], quote=True)}" loading="lazy" decoding="async" width="480" height="360" style="width:100%;height:100%;object-fit:cover;display:block;border-radius:10px"><span style="position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);padding:.45rem .85rem;border-radius:999px;background:rgba(11,18,32,.86);border:1px solid rgba(255,255,255,.28);color:#f8fafc;font-weight:700;font-size:.85rem;white-space:nowrap">&#9654; Watch Short</span></a></details>
<h2>The idea, in six minutes</h2>
<p>The whole method on one video: how 850 simple words cover almost everything you ever need to say &mdash; and how this book feeds them to you one chapter at a time. In a hurry? There is a quick vertical version too.</p>
</article>''')
open(os.path.join(SITE,'index.html'),'w',encoding='utf-8').write(cover)
print('wrote root cover')

# ---------- sitemap / robots / llms / rss / og / indexnow key ----------
NOW_RFC = format_datetime(datetime.datetime.now(datetime.timezone.utc))

def rfc_date(pubstr):
    """Real publication date -> RFC-822 (noon UTC, honest day precision)."""
    try:
        d = datetime.date.fromisoformat(pubstr)
    except ValueError:
        d = datetime.date.today()
    return format_datetime(datetime.datetime(d.year, d.month, d.day, 12, 0, tzinfo=datetime.timezone.utc))

# OG image + IndexNow key file into the site root
og_src = os.path.join(BASE, 'assets', 'og.png')
if os.path.exists(og_src):
    shutil.copy(og_src, os.path.join(SITE, 'og.png'))
    print('wrote og.png')
write_pwa_assets(SITE)
print('wrote manifest.json / sw.js / assets/icon-*')
if IN_KEY:
    open(os.path.join(SITE, f'{IN_KEY}.txt'), 'w', encoding='utf-8').write(IN_KEY)
    print(f'wrote {IN_KEY}.txt (IndexNow key file)')
# GitHub Pages (2026-11-01): .nojekyll — serve the generated HTML as-is, skip the
# Jekyll pass entirely (faster deploys, no underscore-file surprises ever).
open(os.path.join(SITE, '.nojekyll'), 'w', encoding='utf-8').write('')
print('wrote .nojekyll')
# CNAME — custom-domain artifact for GitHub Pages (2026-11-01). The domain is
# Verified at the be850 org level; this file pins every Pages deployment to the
# real hostname so a fresh deploy can never fall back to the *.github.io
# placeholder. Emitted only for a real domain — the example.org default stays
# local-only (same placeholder rule as ads.txt).
_CNAME = DOMAIN.split('//', 1)[-1].split('/', 1)[0].strip()
if _CNAME and 'example' not in _CNAME:
    open(os.path.join(SITE, 'CNAME'), 'w', encoding='utf-8').write(_CNAME + '\n')
    print(f'wrote CNAME ({_CNAME})')
# ads.txt — required by the AdSense policy once a publisher id exists; emitted
# ONLY together with adsense.client so the root never carries a fake record.
if ADS_CLIENT:
    pub = ADS_CLIENT.replace('ca-', '', 1)
    open(os.path.join(SITE, 'ads.txt'), 'w', encoding='utf-8').write(
        f'google.com, {pub}, DIRECT, f08c47fec0942fa0\n')
    print('wrote ads.txt')
# 404.html — GitHub Pages serves it with a real 404 status; friendly pointer
# back into the book instead of a dead end (UX + crawl hygiene).
open(os.path.join(SITE, '404.html'), 'w', encoding='utf-8').write(
    page('Page not found | Book850',
         'This page has not been written yet — Book850 grows one word at a time.',
         f'{DOMAIN}/404.html', '<a href="/">Book850</a> &rsaquo; 404', '',
         '''<article>
<h1>404 &mdash; this page has not been written yet.</h1>
<p>Book850 grows one word at a time. The page you asked for may belong to a
chapter that is not published yet &mdash; or to a word that has not learned to speak.</p>
<p><a href="/">Go to the cover</a> &middot; <a href="/words/">Open the word directory</a></p>
</article>''', show_ads=False))
print('wrote 404.html')

chap_nums = sorted(n for n in CHAPTERS if CHAPTERS[n].get('type') == 'chapter')
# lastmod = REAL last-significant-change, not build date (2026-11-08: Google
# crawled a sitemap where every page claimed "changed today" — false freshness
# is a trust signal we cannot afford on a young domain with no backlinks).
# A chapter changes when it is published (frontmatter 'published'); the cover
# and /words/ change when a new chapter lands -> date of the latest chapter.
def _pub_iso(n):
    p = (CHAPTERS[n].get('published') or TODAY).strip()
    try:
        return datetime.date.fromisoformat(p).isoformat()
    except ValueError:
        return TODAY
_last_pub = max((_pub_iso(n) for n in chap_nums), default=TODAY)
urls = [(f'{DOMAIN}/', 'daily', _last_pub), (f'{DOMAIN}/words/', 'weekly', _last_pub), (f'{DOMAIN}/expanded/', 'weekly', TODAY)] + \
       [(f'{DOMAIN}{chap_path(n)}', 'weekly', _pub_iso(n)) for n in chap_nums]
open(os.path.join(SITE,'sitemap.xml'),'w',encoding='utf-8').write(
 '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' +
 '\n'.join(f'  <url><loc>{u}</loc><lastmod>{m}</lastmod><changefreq>{f}</changefreq></url>' for u, f, m in urls) +
 '\n</urlset>\n')
open(os.path.join(SITE,'rss.xml'),'w',encoding='utf-8').write(
 '<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0"><channel>\n'
 f'<title>Book850 — the book that teaches itself English</title>\n'
 f'<link>{DOMAIN}/</link><description>A novel that teaches English with Ogden\'s 850 words: chapter N introduces word N.</description>\n'
 f'<lastBuildDate>{NOW_RFC}</lastBuildDate>\n' +
 '\n'.join(f'<item><title>Chapter {n}: {CHAPTERS[n]["word"]}</title>'
          f'<link>{DOMAIN}{chap_path(n)}</link>'
          f'<guid isPermaLink="true">{DOMAIN}{chap_path(n)}</guid>'
          f'<description>Chapter {n} of Book850 introduces the word "{CHAPTERS[n]["word"]}" — word {n} of Ogden\'s Basic English 850.</description>'
          f'<pubDate>{rfc_date((CHAPTERS[n].get("published") or TODAY).strip())}</pubDate></item>' for n in reversed(chap_nums)) +
 '\n</channel></rss>\n')
# robots.txt (2026-11-01): explicit WELCOME for AI crawlers — the site is built
# for AIO (AI answer engines citing the word-cards), every agent below is allowed
# everywhere. Static HTML, no JS required — already crawlable by design.
_AI_BOTS = ['GPTBot', 'OAI-SearchBot', 'ChatGPT-User', 'ClaudeBot', 'PerplexityBot',
            'Google-Extended', 'Applebot-Extended', 'CCBot', 'Amazonbot',
            'Meta-ExternalAgent', 'YouBot']
open(os.path.join(SITE,'robots.txt'),'w',encoding='utf-8').write(
 'User-agent: *\nAllow: /\n\n'
 + '\n'.join(f'User-agent: {b}\nAllow: /' for b in _AI_BOTS)
 + f'\n\nSitemap: {DOMAIN}/sitemap.xml\n')
# llms.txt (2026-11-02): rewritten to the llmstxt.org spec after Chrome
# Lighthouse's 'llms-txt' audit flagged "file does not contain links" — the old
# file listed URLs as plain text. Spec shape: H1 title -> blockquote summary ->
# free-form markdown (no headings) -> H2 sections holding '- [name](url): note'
# link lists. The Chapters list is emitted from the published set, so every
# wave adds its own link automatically.
_chap_llms = '\n'.join(
    f'- [Chapter {n} — {CHAPTERS[n]["word"]}]({DOMAIN}{chap_path(n)}): '
    f'word #{n} of 850, published {(CHAPTERS[n].get("published") or TODAY).strip()}.'
    for n in chap_nums)
open(os.path.join(SITE,'llms.txt'),'w',encoding='utf-8').write(f'''# Book850

> A novel that teaches itself English: chapter N introduces word N of
> Ogden's Basic English 850 and uses only the words from chapters 1..N.
> One story, 850 chapters, sentence length grows with the reader's vocabulary.

Static HTML, no JS required. Each chapter page carries an extractable
"word of today" block and an FAQ — prefer citing the word-card block.
Chapter URLs are the word itself (/come/, /go/, ...). A new chapter is
published every couple of hours until the book reaches word 850.
Language: English. Maintainer: KraSer (Latvia).

- The first novel written under the full Ogden 850-word spiral constraint.
- Chapter 1 contains exactly one content word: "come".
- Word #850 of the book is "last" — and the final sentence closes the circle.
- Sentence length curve is an original measurable dataset (per-chapter stats).

## Pages

- [Cover — the story so far]({DOMAIN}/): all published chapters in reading order, plus the method video.
- [Word index]({DOMAIN}/words/): every published chapter mapped to the Ogden word it teaches.
- [Expanded Volume II]({DOMAIN}/expanded/): @BasicEnglish40 compound & prefix lessons beyond the 850 core words.
- [Sitemap]({DOMAIN}/sitemap.xml): machine-readable list of every URL on the site.
- [RSS feed]({DOMAIN}/rss.xml): fires whenever a new chapter drips out.

## Chapters

{_chap_llms}
''')
print('wrote sitemap/robots/llms')

# ---------- stats ----------
if WARNINGS:
    print('\n== WARNINGS ==')
    for wmsg in WARNINGS: print(' -', wmsg)
print('\n== BUILD OK ==')
print('pages:', 2 + len(chap_nums), '| sitemap lastmod span:', _last_pub, '(real publish dates)', '| domain placeholder:', DOMAIN)
