#!/usr/bin/env python3
"""Static site generator for tanitxr.org, replaces the WordPress/Elementor/JetEngine site.

Edit content in this file, then run:  python3 build.py
Output goes to docs/ (GitHub Pages serves main:/docs).

Data sources (scraped from the old WordPress site 2026-09-08):
  wp-data/*.json , posts, pages, people, opportunities, media, terms
  media/         , downloaded media library (web-sized)
  profiles/      , volunteer profile submissions (JSON), merged into Our People
"""
import json
import os, tempfile
import posixpath
import re
import hashlib
import shutil
import subprocess
import sys
import unicodedata
import urllib.request
import html as htmod

HERE = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(HERE, "docs")
IMG_OUT = os.path.join(DOCS, "assets", "img")
PDF_OUT = os.path.join(DOCS, "assets", "pdf")
MEDIA = os.path.join(HERE, "media")
MEDIA_EXTRA = os.path.join(HERE, "media", "extra")

SITE_NAME = "TANIT XR"
TAGLINE = "Preserving Tunisia's endangered heritage in 3D, AR and VR"
EMAIL = "info@tanitxr.org"
PHONE = "+1 407-562-7793"
DONATE_URL = "https://donors.tuesday.app/campaign/CMLPDTO"
# the donation form itself, already set to the TanitXR campaign: one step shorter than the campaign page
DONATE_FORM = "https://donors.tuesday.app/donate/TUESNPJXJA6?campaign=CMLPDTO"
DONATE_URL_SUPPORT = DONATE_FORM
# the Tuesday donation form itself, one click past the campaign page (it ignores any amount in the link)
DONATE_FORM_URL = "https://donors.tuesday.app/donate/TUESNPJXJA6?campaign=CMLPDTO"
VOLUNTEER_FORM_URL = "https://docs.google.com/forms/d/e/1FAIpQLSegO7smO5VyQSpSSaamKni4RPD4q_yDytd5TCK3jOH6LTML6w/viewform"
INSTAGRAM = "https://www.instagram.com/tanitxr/"
LINKEDIN = "https://www.linkedin.com/company/tanit-xr/"
FACEBOOK = "https://www.facebook.com/profile.php?id=61580920450463"
SKETCHFAB = "https://sketchfab.com/TanitXR"
FORM_ENDPOINT = "https://formsubmit.co/" + EMAIL
# Kit (newsletter), account tanit-xr.kit.com, form "tanitxr.org sign-up" (uid f2587d8800). Tag IDs: fill in once
# Ines creates the tags in Kit (Subscribers → Tags; the id is in the tag's URL). Empty = checkbox hidden.
KIT_FORM_ID = "9912073"
KIT_TAGS = {"opportunities": "23332230", "news": "23332232"}
# Profile submissions: FormSubmit (email) by default. After deploying the Cloudflare
# worker (see worker/README.md), set this to the worker URL for instant publishing.
PROFILE_ENDPOINT = FORM_ENDPOINT

# Opportunities board extras
# The featured listing is configured in ref/opportunity_updates.json ("featured": {slug: photo});
# the weekly board-check task curates it. If the configured item has closed, the build
# auto-picks the best open one. Photos fall back by type to these images:
# impact numbers (ref/stats.json, refreshed by the weekly task)
_stats = json.load(open(os.path.join(HERE, "ref", "stats.json")))

def stat(key):
    """Render a stat as an animated count-up target, floored to a friendly number."""
    n = _stats[key]
    if n >= 1000:
        disp, suffix = n // 1000, "k+"
    else:
        disp, suffix = (n // 5) * 5 if n >= 20 else n, "+"
    return f'<span class="cnt" data-n="{disp}" data-s="{suffix}">{disp}{suffix}</span>'


FEATURED_DEFAULT_PHOTOS = {
    "Open Call": "e55b902d5e35430eb6bc4b1d4d477134.jpeg",
    "Award": "e55b902d5e35430eb6bc4b1d4d477134.jpeg",
    "Grant": "acd421bb938b40a798640f0895cb290d.jpeg",
    "Residency": "ac789b797d4e4528aab59e898676a6f3.jpeg",
    "_default": "el-jem.jpg",
}
# Cloudflare worker URL for reactions/click/view counting (see worker/README.md).
# Empty = reactions and counters stay hidden.
REACTIONS_ENDPOINT = ""

# languages: English at the root, French under fr/, Arabic (RTL) under ar/
LANG = "en"
LANG_DIRS = {"en": "", "fr": "fr/", "ar": "ar/"}
LANG_NAMES = {"en": "EN", "fr": "FR", "ar": "ع"}
SITEMAP = []  # pretty page paths collected while building

# ---------------------------------------------------------------- utilities

def fix_mojibake(s):
    """Old site stored UTF-8 read as Mac Roman ('‚Äì' etc.). Undo where possible."""
    if not s:
        return s
    repl = {
        "‚Äì": "–", "‚Äì": "–", "‚Äî": "—", "‚Ä¶": "…",
        "‚Äú": "“", "‚Äù": "”", "‚Äô": "’", "‚Äò": "‘", "‚Ä¢": "• ",
        "Salammb√´": "Salammbô", "Salammb‚àö¬¥": "Salammbô", "√¥": "ô", "√®": "è",
        "√©": "é", "√†": "à", "√ß": "ç", "√Æ": "î", "√¢": "â",
        " ‚ ": " – ",
        "üîé": "", "üìç": "", "üè∫": "", "‚ú®": "", "ü§ù": "",
    }
    for k, v in repl.items():
        s = s.replace(k, v)
    if any(ch in s for ch in ("‚", "Ä", "√", "‚àö")):
        try:
            s = s.encode("mac_roman").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return s


def slugify(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return s[:60]


def esc(s):
    return htmod.escape(s or "", quote=True)


def load(name):
    with open(os.path.join(HERE, "wp-data", name)) as f:
        return json.load(f)


# ---------------------------------------------------------------- images

WEBP_DIRS = ("alyssa", "nura")   # artwork with transparency: WebP keeps the alpha at a quarter the weight
_media_files = {}
for fn in (os.listdir(MEDIA) if os.path.isdir(MEDIA) else []):
    _media_files[fn.lower()] = os.path.join(MEDIA, fn)
for _sub in ("extra", "drive", "alyssa", "nura", "thumbs"):
    _d = os.path.join(MEDIA, _sub)
    if os.path.isdir(_d):
        for fn in os.listdir(_d):
            _media_files.setdefault(fn.lower(), os.path.join(_d, fn))

_img_cache = {}

# basenames that exist more than once in the old media library (flat downloads clobbered
# each other), for these, a dated copy is fetched from the exact URL instead
_dupe_names = set()
_seen_names = set()
for _m in json.load(open(os.path.join(HERE, "wp-data", "media.json"))):
    _b = os.path.basename(_m.get("source_url", "")).lower()
    (_dupe_names if _b in _seen_names else _seen_names).add(_b)


def _source_for(url):
    """Local file for a wp-content URL (downloads once into media/extra if missing)."""
    base = os.path.basename(url.split("?")[0])
    dated = re.search(r"/uploads/(\d{4})/(\d{2})/([^/?]+)$", url.split("?")[0])
    if dated and dated.group(3).lower() in _dupe_names:
        base = f"{dated.group(1)}-{dated.group(2)}-{dated.group(3)}"
    if base.lower() in _media_files:
        return _media_files[base.lower()]
    os.makedirs(MEDIA_EXTRA, exist_ok=True)
    dest = os.path.join(MEDIA_EXTRA, base)
    if not os.path.exists(dest):
        clean = url.replace("&amp;", "&")
        if clean.startswith("https://i0.wp.com/"):
            clean = "https://" + clean[len("https://i0.wp.com/"):].split("?")[0]
        print(f"  fetching missing image {base}")
        req = urllib.request.Request(clean, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
            f.write(r.read())
    _media_files[base.lower()] = dest
    return dest


def _src_size(path):
    """(width, height) of an image, through sips; (0, 0) if it cannot be read."""
    r = subprocess.run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", path],
                       capture_output=True, text=True)
    w = re.search(r"pixelWidth:\s*(\d+)", r.stdout or "")
    h = re.search(r"pixelHeight:\s*(\d+)", r.stdout or "")
    return (int(w.group(1)), int(h.group(1))) if (w and h) else (0, 0)


def _already_made(url_or_name, max_px, as_jpeg):
    """The processed file for this image, if it is already in docs/assets/img.

    Worked out from the name alone, without touching the source library: the output is named
    after the slugified stem and the size, and the extension is one of a small set. The webp
    variant is checked too, because transparent artwork is written as webp."""
    base = os.path.basename(str(url_or_name).split("?")[0])
    stem, ext = os.path.splitext(base)
    ext = ext.lower()
    if not stem:
        return None
    guesses = []
    if as_jpeg is None:
        guesses.append(".jpg" if ext in (".jpg", ".jpeg", ".webp") else
                       (ext if ext in (".png", ".svg", ".gif") else ".jpg"))
    else:
        guesses.append(".jpg" if as_jpeg else (ext if ext in (".png", ".svg", ".gif") else ".jpg"))
    if ext in (".png", ".jpg", ".jpeg", ".webp") and as_jpeg is not False and as_jpeg != "jpeg":
        guesses.insert(0, ".webp")     # photos are written as WebP since 2026-09-25
    for g in guesses:
        name = f"{slugify(stem)}-{max_px}{g}"
        if os.path.exists(os.path.join(IMG_OUT, name)):
            return f"assets/img/{name}"
    return None


def _upright(src):
    """The photo with its EXIF rotation applied to the pixels, or the photo itself when it
    needs none. Uses the system Python, which has Pillow; the build's own may not."""
    if not src.lower().endswith((".jpg", ".jpeg", ".png")):
        return src
    code = ("import sys\nfrom PIL import Image, ImageOps\n"
            "im=Image.open(sys.argv[1]); o=im.getexif().get(274,1)\n"
            "if o==1: sys.exit(3)\n"
            "ImageOps.exif_transpose(im).save(sys.argv[2], quality=95)\n")
    tmp = os.path.join(tempfile.gettempdir(), "tanitxr-upright-" + os.path.basename(src))
    r = subprocess.run(["/usr/bin/python3", "-c", code, src, tmp], capture_output=True, text=True)
    if r.returncode == 0 and os.path.exists(tmp):
        return tmp
    if r.returncode not in (0, 3):
        print(f"  !! could not read the rotation of {os.path.basename(src)}: {r.stderr.strip()[-100:]}")
    return src


def img(url_or_name, max_px=1600, as_jpeg=None, quality=72):
    """Process an image into docs/assets/img, return relative site path.

    Photos and artwork are written as WebP (a third of the weight of the JPEGs and a
    quarter of the PNGs they replace, alpha kept). as_jpeg="jpeg" forces a real JPEG, which
    the social cards need because link previews on WhatsApp and LinkedIn do not read WebP."""
    key = (url_or_name, max_px, as_jpeg)
    if key in _img_cache:
        return _img_cache[key]
    # If this image has already been processed, the answer is on disk and the original is not
    # needed at all. That is what lets a build run somewhere other than the laptop holding the
    # 2 GB source library: nothing new, nothing to fetch.
    _done = _already_made(url_or_name, max_px, as_jpeg)
    if _done:
        _img_cache[key] = _done
        return _done
    src = _source_for(url_or_name)
    base = os.path.basename(src)
    stem, ext = os.path.splitext(base)
    ext = ext.lower()
    if as_jpeg is None:
        as_jpeg = ext in (".jpg", ".jpeg", ".webp")
    out_ext = ".jpg" if as_jpeg else (ext if ext in (".png", ".svg", ".gif") else ".jpg")
    # transparent artwork (media/alyssa) ships as WebP with alpha: a quarter of the PNG weight
    # photos (as_jpeg None or True) become WebP; as_jpeg=False keeps the format for logos and
    # icons, except the transparent artwork dirs, which were WebP already
    webp = (shutil.which("cwebp") and ext in (".png", ".jpg", ".jpeg", ".webp")
            and as_jpeg != "jpeg"
            and (as_jpeg is not False or os.path.basename(os.path.dirname(src)) in WEBP_DIRS))
    if webp:
        out_ext = ".webp"
    out_name = f"{slugify(stem)}-{max_px}{out_ext}"
    out_path = os.path.join(IMG_OUT, out_name)
    rel = f"assets/img/{out_name}"
    if not os.path.exists(out_path):
        # Laura, Oct 2026: phone photos carry their rotation as a tag, and cwebp neither turns
        # the pixels nor keeps the tag, so portraits came out on their side. Turn them first.
        src = _upright(src)
        if ext == ".svg":
            shutil.copy(src, out_path)
        elif webp:
            w, h = _src_size(src)
            fit = ([] if (w and h and max(w, h) <= max_px) else      # never upscale
                   ["-resize", str(max_px), "0"] if w >= h else ["-resize", "0", str(max_px)])
            r = subprocess.run(["cwebp", "-quiet", "-q", "80", "-metadata", "none"] + fit
                               + [src, "-o", out_path], capture_output=True, text=True)
            if r.returncode != 0:
                print(f"  !! cwebp failed for {base}: {r.stderr.strip()[:120]}")
        else:
            cmd = ["sips", "-Z", str(max_px)]
            if as_jpeg:
                cmd += ["-s", "format", "jpeg", "-s", "formatOptions", str(quality)]
            cmd += [src, "--out", out_path]
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode != 0:
                print(f"  !! sips failed for {base}: {r.stderr.strip()[:120]}")
                shutil.copy(src, out_path)
    _img_cache[key] = rel
    return rel


# ---------------------------------------------------------------- css

CSS = """
:root{
  --gold:#ffcd05; --gold-dark:#f7b500; --gold-text:#8a6200; --ink:#111518; --ink-soft:#1b2126;
  --gray:#687279; --mist:#edeff2; --cloud:#f9fafb; --paper:#ffffff;
  --serif:'Yeseva One',Georgia,serif; --sans:'Roboto',-apple-system,'Helvetica Neue',Arial,sans-serif;
  --slab:'Roboto Slab',Georgia,serif;
}
*{margin:0;padding:0;box-sizing:border-box}
html{scroll-behavior:smooth}
body{font-family:var(--sans);color:var(--ink);background:var(--paper);line-height:1.7;font-size:17px}
img{max-width:100%;height:auto;display:block}
a{color:inherit}
h1,h2,h3{font-family:var(--serif);font-weight:400;line-height:1.15}
.wrap{max-width:1180px;margin:0 auto;padding:0 24px}
.btn{display:inline-block;padding:13px 30px;border-radius:4px;font-family:var(--sans);font-weight:500;
  font-size:15px;text-decoration:none;letter-spacing:.02em;transition:.2s;border:none;cursor:pointer}
.btn-gold{background:var(--gold);color:var(--ink)}
.btn-gold:hover{background:var(--gold-dark)}
.btn-dark{background:var(--ink-soft);color:#fff;border:1px solid #3a4249}
.btn-dark:hover{background:#2a3138}
.btn-line{background:transparent;color:var(--ink);border:2px solid var(--ink)}
.btn-line:hover{background:var(--ink);color:#fff}
.btn-line-light{background:transparent;color:#fff;border:2px solid rgba(255,255,255,.7)}
.btn-line-light:hover{background:#fff;color:var(--ink)}
.eyebrow{font-size:13px;letter-spacing:.22em;text-transform:uppercase;color:var(--gold-text);font-weight:700;margin-bottom:14px}
.center{text-align:center}

/* header, nav split around a centered logo, like the original site */
header.site{position:fixed;top:0;left:0;right:0;z-index:60;transition:background .25s,box-shadow .25s;padding:0}
header.site .bar{position:relative;display:grid;grid-template-columns:minmax(0,1fr) auto minmax(0,1fr);align-items:center;
  gap:54px;padding:12px 32px}
header.site .logo{display:flex;justify-content:center;text-decoration:none}
header.site .logo img{height:92px;width:auto;transition:height .25s}
header.site.scrolled .logo img,header.site.solid .logo img{height:68px}
.hside{display:flex;align-items:center;gap:26px;width:100%;min-width:0}
/* both link groups sit the same distance from the logo; socials pin to the far left, donate/langs to the far right */
.hl{justify-content:flex-end}
.hl .socials{margin-inline-end:0}
.hl .sx-open{margin-inline-end:auto}
.hr{justify-content:flex-start}
.hcta{display:flex;align-items:center;gap:16px;margin-inline-start:auto}
.hlinks{display:flex;align-items:center;gap:44px}
.hlinks a{color:rgba(255,255,255,.92);text-decoration:none;font-size:16px;font-weight:500;white-space:nowrap}
.hlinks a:hover,.hlinks a.on{color:var(--gold)}
header.site .socials{display:flex;gap:12px}
header.site .socials a{color:rgba(255,255,255,.8)}
header.site .socials svg{width:17px;height:17px;fill:currentColor}
header.site .donate{background:var(--gold);color:var(--ink)!important;padding:9px 20px;border-radius:4px;
  font-weight:700;text-decoration:none;font-size:15px;white-space:nowrap}
header.site .donate:hover{background:var(--gold-dark);color:var(--ink)}
header.site.solid,header.site.scrolled{background:#fff;box-shadow:0 1px 14px rgba(17,21,24,.09)}
header.site.solid .hlinks a,header.site.scrolled .hlinks a{color:var(--ink)}
header.site.solid .hlinks a:hover,header.site.scrolled .hlinks a:hover,
header.site.solid .hlinks a.on,header.site.scrolled .hlinks a.on{color:var(--gold-text)}
header.site.solid .socials a,header.site.scrolled .socials a{color:var(--gray)}
@media(max-width:1470px){header.site .socials{display:none}}
@media(max-width:1600px){.hlinks{gap:24px}.hlinks a{font-size:15px}.hcta{gap:10px}header.site .bar{gap:34px}
  header.site .donate{padding:8px 16px}header.site .logo img{height:80px}
  header.site.scrolled .logo img,header.site.solid .logo img{height:62px}}
@media(max-width:1345px){.hlinks{gap:16px}.hlinks a{font-size:14.5px}.hside{gap:16px}.hcta{gap:8px}
  header.site .bar{gap:22px}}
#mobnav{display:none}
.drop{position:relative}
.drop>a::after{content:" ▾";font-size:11px}
.drop .menu{position:absolute;top:100%;left:-14px;background:#fff;min-width:250px;border-radius:6px;
  box-shadow:0 10px 34px rgba(17,21,24,.16);padding:10px 0;display:none}
.drop:hover .menu,.drop:focus-within .menu{display:block}
.drop .menu a{display:block;padding:9px 20px;color:var(--ink)!important;font-size:14.5px}
.drop .menu a:hover{background:var(--cloud);color:var(--gold-text)!important}
.langs{display:flex;gap:4px;font-size:12.5px;font-weight:700;align-items:center}
.langs a{color:inherit;text-decoration:none;opacity:.75;padding:3px 7px;border-radius:4px}
.langs a:hover{opacity:1}
.langs a.on{background:var(--gold);color:var(--ink)!important;opacity:1}
header.site.solid .langs a,header.site.scrolled .langs a{color:var(--ink)}
[dir=rtl] .quote{border-left:none;border-right:4px solid var(--gold)}
[dir=rtl] .drop .menu{left:auto;right:-14px}
[dir=rtl] .faq summary::after{right:auto;left:22px}
[dir=rtl] .page-hero .crumb a{margin-left:0}
#nav-toggle{display:none;background:none;border:none;cursor:pointer;padding:6px}
#nav-toggle span{display:block;width:24px;height:2px;margin:5px 0;background:#fff;transition:.2s}
header.site.solid #nav-toggle span,header.site.scrolled #nav-toggle span{background:var(--ink)}
@media(max-width:1240px){
  .hside{display:none}
  header.site .bar{grid-template-columns:auto 1fr auto;padding:10px 18px}
  header.site .logo{justify-content:flex-start}
  header.site .logo img{height:50px}
  #mobnav{display:flex;position:fixed;top:0;right:-320px;width:300px;height:100vh;background:var(--ink);
    flex-direction:column;align-items:flex-start;padding:80px 30px 30px;gap:4px;transition:right .25s;overflow-y:auto}
  #mobnav.open{right:0}
  [dir=rtl] #mobnav{right:auto;left:-320px;transition:left .25s}
  [dir=rtl] #mobnav.open{left:0}
  #mobnav .langs{margin-top:10px}
  #mobnav .langs a{color:#fff!important}
  #mobnav .langs a.on{color:var(--ink)!important}
  #mobnav a{color:#fff!important;padding:9px 0;font-size:17px;text-decoration:none}
  #mobnav .donate{padding:10px 22px;margin-top:12px;background:var(--gold);color:var(--ink)!important}
  #mobnav .drop .menu{position:static;display:block;background:none;box-shadow:none;padding:0 0 0 16px;min-width:0}
  #mobnav .drop .menu a{color:rgba(255,255,255,.75)!important;padding:7px 0}
  #mobnav .drop>a::after{content:""}
  #nav-toggle{display:block;z-index:70;position:relative;grid-column:3;justify-self:end}
}

/* hero */
.hero{position:relative;min-height:92vh;display:flex;align-items:center;justify-content:center;
  text-align:center;color:#fff;background:var(--ink)}
.hero .bg{position:absolute;inset:0;background-size:cover;background-position:center;opacity:.55}
.hero .in{position:relative;max-width:880px;padding:140px 24px 90px}
/* homepage hero: side-lit on wide screens, evenly darkened + centered when narrower */
/* the photo url() must stay in the page's inline style: a url() inside a custom property resolves
   relative to this stylesheet (assets/), so only the scrim gradients live here */
.hero .bg.hero-photo{opacity:1;background-position:right center;
  --scrim:linear-gradient(97deg,#0b0e11 0%,#0b0e11 32%,rgba(11,14,17,.82) 52%,rgba(11,14,17,.22) 82%,rgba(11,14,17,.55) 100%),
    linear-gradient(180deg,rgba(11,14,17,.55),rgba(11,14,17,0) 30%,rgba(11,14,17,0) 55%,rgba(11,14,17,.85))}
@media(max-width:1450px){
  .hero .bg.hero-photo{background-position:center;
    --scrim:linear-gradient(rgba(11,14,17,.8),rgba(11,14,17,.62) 55%,rgba(11,14,17,.86))}
}
.hm-herovid{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.hm26-pill{display:inline-flex;align-items:center;gap:10px;margin-bottom:18px;padding:7px 16px 7px 7px;border-radius:999px;background:rgba(10,14,18,.72);border:1px solid rgba(255,205,5,.7);color:#fff;font-size:15px;font-weight:500;text-decoration:none;backdrop-filter:blur(4px)}
.hm26-pill b{background:#ffcd05;color:#111;border-radius:999px;padding:3px 11px;font-size:12px;letter-spacing:.08em;text-transform:uppercase}
.hm26-pill:hover{background:rgba(10,14,18,.9);color:#ffcd05}
.hm26-band{background:#0e1216;padding:54px 0}
.hm26-in{display:grid;grid-template-columns:1.15fr 1fr;gap:44px;align-items:center}
.hm26-pic img{display:block;width:100%;border-radius:14px;box-shadow:0 18px 44px rgba(0,0,0,.5);transition:transform .25s}
.hm26-pic:hover img{transform:scale(1.015)}
.hm26-txt .sec-title{color:#fff;margin-top:6px}.hm26-txt .sec-sub{color:#d5d9dd}
@media(max-width:820px){.hm26-in{grid-template-columns:1fr;gap:22px}.hm26-band{padding:34px 0}.hm26-txt{text-align:center}.hm26-pill{font-size:13.5px}}
.hm-heroscrim{position:absolute;inset:0;background:linear-gradient(rgba(11,14,17,.6),rgba(11,14,17,.3) 45%,rgba(11,14,17,.74))}.hm-hero h1,.hm-hero p{text-shadow:0 2px 18px rgba(0,0,0,.55)}
.hm-herocredit{display:block;margin-top:22px;font-size:12.5px;letter-spacing:.04em;color:rgba(255,255,255,.7)}
.hero h1{font-size:clamp(44px,7.5vw,84px);margin-bottom:26px}
.hero p{font-size:17px;color:rgba(255,255,255,.88);max-width:720px;margin:0 auto 34px}
.hero .ctas{display:flex;gap:16px;justify-content:center;flex-wrap:wrap}

/* page hero */
.page-hero{background:var(--ink);color:#fff;padding:190px 0 66px;position:relative}
.page-hero .bg{position:absolute;inset:0;background-size:cover;background-position:center;opacity:.34}
.page-hero .wrap{position:relative}
.page-hero h1{font-size:clamp(34px,5vw,54px)}
.page-hero .crumb{margin-top:12px;font-size:14px;color:rgba(255,255,255,.65)}
.page-hero .crumb a{color:var(--gold);text-decoration:none}

section.pad{padding:80px 0}
section.pad-sm{padding:56px 0}
.sec-title{font-size:clamp(28px,4vw,42px);margin-bottom:16px}
.sec-sub{color:var(--gray);max-width:760px;margin:0 auto 40px}

/* pillars */
.pillars{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:26px}
.pillar{background:var(--cloud);border:1px solid var(--mist);border-radius:10px;padding:34px 30px;
  display:flex;flex-direction:column;transition:.2s}
.pillar:hover{transform:translateY(-4px);box-shadow:0 14px 34px rgba(17,21,24,.10)}
.pillar img{width:86px;height:86px;object-fit:contain;margin-bottom:20px}
.pillar h3{font-size:22px;margin-bottom:12px}
.pillar p{color:var(--gray);font-size:15.5px;flex:1}
.pillar a{margin-top:18px;color:var(--gold-text);font-weight:700;text-decoration:none;font-size:15px}
.pillar a:hover{text-decoration:underline}

/* cards */
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:26px}
.art-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:22px}
.art-grid figure{margin:0;background:var(--cloud);border:1px solid var(--mist);border-radius:14px;padding:18px;aspect-ratio:1/1;display:flex;align-items:center;justify-content:center;transition:.3s}
.art-grid figure:hover{transform:translateY(-4px);box-shadow:0 12px 30px rgba(0,0,0,.08)}
.art-grid img{width:100%;height:100%;object-fit:contain}
.sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}
/* the badge for finishing an article or an object's page, same look as Nura's */
#read-toast{position:fixed;left:50%;bottom:26px;transform:translateX(-50%) translateY(10px);
  z-index:70;display:flex;align-items:center;gap:12px;background:rgba(46,33,24,.96);color:#fdf8f0;
  border-radius:12px;padding:13px 16px;box-shadow:0 18px 44px rgba(40,26,14,.35);
  max-width:min(460px,calc(100vw - 28px));opacity:0;transition:opacity .35s,transform .35s}
#read-toast.on{opacity:1;transform:translateX(-50%) translateY(0)}
#read-toast[hidden]{display:none}
#read-toast .rt-icon{width:34px;height:34px;border-radius:50%;background:var(--gold);color:#241a10;
  display:flex;align-items:center;justify-content:center;font-size:17px;flex:0 0 auto}
#read-toast b{font-size:11px;letter-spacing:.16em;text-transform:uppercase;color:var(--gold)}
#read-toast p{margin:2px 0 0;font-size:14.5px;font-family:var(--serif);line-height:1.25}
#read-toast .rt-go{color:#fdf8f0;font-size:12.5px;white-space:nowrap;border:1px solid rgba(253,248,240,.35);
  border-radius:999px;padding:7px 13px;text-decoration:none}
#read-toast .rt-go:hover{background:var(--gold);border-color:var(--gold);color:#241a10}
#rt-close{border:0;background:none;color:rgba(253,248,240,.6);font-size:19px;cursor:pointer;
  line-height:1;margin-inline-start:auto;padding:4px}
@media(prefers-reduced-motion:reduce){#read-toast{transition:none}}
@media(max-width:560px){#read-toast{inset-inline:14px;inset-inline-start:14px;transform:none;
    max-width:none;bottom:calc(14px + env(safe-area-inset-bottom,0px))}
  #read-toast.on{transform:none}
  #read-toast .rt-go{display:none}}
.hp{position:absolute!important;left:-9999px;width:1px;height:1px;opacity:0;pointer-events:none}
.past-events{max-width:860px;margin:0 auto;display:grid;gap:2px}
.past-ev{display:grid;grid-template-columns:170px 1fr;gap:20px;padding:22px 0;border-top:1px solid var(--mist)}
.past-ev:last-child{border-bottom:1px solid var(--mist)}
.past-when{color:var(--gray);font-size:14px;padding-top:2px}
.past-ev b{font-family:var(--serif);font-size:19px;font-weight:400;display:block}
.past-where{color:var(--gray);font-size:13.5px;margin-top:3px}
.past-ev p{color:var(--gray);font-size:14.5px;margin:8px 0 0;line-height:1.7}
.past-links a{color:var(--gold-text)}
@media(max-width:680px){.past-ev{grid-template-columns:1fr;gap:6px}}
.art-spot{margin:0 auto 22px;width:60vw}.art-spot img{width:100%;height:auto;display:block}
.art-spot figcaption{font-size:12px;color:var(--gray);margin-top:6px;text-align:center}.art-spot figcaption a{color:var(--gray)}
.card .ph img.contain{object-fit:contain;padding:12px;background:var(--cloud)}
.card{background:#fff;border:1px solid var(--mist);border-radius:10px;overflow:hidden;
  text-decoration:none;display:flex;flex-direction:column;transition:.2s}
.card:hover{transform:translateY(-4px);box-shadow:0 16px 36px rgba(17,21,24,.12)}
.card .ph{aspect-ratio:4/3;overflow:hidden;background:var(--mist)}
.card .ph img{width:100%;height:100%;object-fit:cover;transition:.35s}
.card:hover .ph img{transform:scale(1.05)}
.card .tx{padding:20px 22px 22px}
.card h3{font-size:19px;margin-bottom:8px}
.card h3 a{color:inherit;text-decoration:none}
.card h3 a:hover{color:var(--gold-text)}
.card .meta{font-size:13px;color:var(--gray)}
/* in-place 3D viewer: the ▶ button swaps the thumbnail for the Sketchfab iframe (site.js) */
.card .ph{position:relative}
.card .ph a{display:block;height:100%}
.card .ph.blank{display:flex;align-items:center;justify-content:center;background:var(--ink)}
/* height:auto and the rest undo `.card .ph a{display:block;height:100%}` above, which is for
   the thumbnail's link. Without it this one stretches into a yellow column down the card. */
.card .ph a.play,.card .play{position:absolute;right:12px;bottom:12px;background:var(--gold);color:var(--ink);
  border:0;border-radius:4px;padding:8px 13px;font:700 13px var(--sans);cursor:pointer;
  box-shadow:0 4px 14px rgba(0,0,0,.25);display:inline-block;width:auto;height:auto;
  line-height:1.2;text-decoration:none}
.card .play:hover{background:var(--gold-dark)}
.card .ph.live{aspect-ratio:4/3;background:#000}
.card .ph.live iframe{width:100%;height:100%;border:0;display:block}
.card:hover .ph.live{transform:none}
.prose .btn-gold,.prose .btn-gold:hover{color:var(--ink)}

/* homepage v2: recognition strip, community mosaic, press cards, funding transparency */
.strip{display:flex;flex-wrap:wrap;justify-content:center;gap:12px 14px;align-items:center}
.strip .badge{display:inline-flex;align-items:center;gap:9px;font-size:14px;font-weight:700;color:var(--ink);text-decoration:none;
  border:1px solid var(--mist);border-radius:30px;padding:9px 16px;background:#fff;transition:.2s}
.strip .badge:hover{border-color:var(--gold);box-shadow:0 6px 18px rgba(17,21,24,.08)}
.strip .badge span{color:var(--gray);font-weight:400}
.logos{display:flex;flex-wrap:wrap;justify-content:center;gap:26px 22px;align-items:flex-start;margin-top:26px}
.logos a{display:flex;flex-direction:column;align-items:center;gap:10px;text-decoration:none;color:var(--gray);font-size:12.5px;width:148px;text-align:center}
.logos img,.logos .wordmark{height:44px;display:flex;align-items:center;justify-content:center}
.logos img{width:auto;max-width:148px;object-fit:contain;filter:grayscale(1) brightness(.25);opacity:.8;transition:.25s}
.logos .wordmark{font-family:var(--serif);font-size:17px;line-height:1.15;color:#2c343b;opacity:.85;text-align:center;max-width:148px}
.logos a:hover img{filter:none;opacity:1}
.logos a:hover .cap{color:var(--ink)}
.cream{background:#fbf6ed}
.stats.light b{color:var(--gold-text)}.stats.light>div>span{color:var(--gray)}
/* the original site's impact band: big gold serif numbers over a site photo */
.band.photo .bg{opacity:.55;background-position:center 35%}
.band.photo::after{content:"";position:absolute;inset:0;background:rgba(11,14,17,.42)}
.band.photo .wrap{z-index:1}
.statsband{padding:110px 0}
.stats.big{gap:30px 20px}
.stats.big b{font-size:clamp(56px,6.5vw,96px);line-height:1;margin-bottom:14px}
.stats.big>div>span{font-family:var(--serif);font-size:clamp(20px,2vw,28px);text-transform:none;letter-spacing:0;color:#fff}
@media(max-width:700px){.statsband{padding:70px 0}}
.plinks{display:flex;flex-wrap:wrap;gap:12px}
.plinks a{width:44px;height:44px;border:1px solid var(--mist);border-radius:50%;display:flex;align-items:center;justify-content:center;color:var(--ink);transition:.2s}
.plinks a:hover{background:var(--gold);border-color:var(--gold)}
.plinks svg{width:19px;height:19px;fill:currentColor}
.mosaic{display:grid;grid-template-columns:repeat(3,1fr);grid-auto-rows:170px;gap:12px}
.mosaic img{width:100%;height:100%;object-fit:cover;border-radius:10px;display:block}
.mosaic img:first-child{grid-column:span 2;grid-row:span 2}
@media(max-width:700px){.mosaic{grid-template-columns:1fr 1fr;grid-auto-rows:140px}}
.acts{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:16px;margin-top:30px}
.act{background:#fff;border:1px solid var(--mist);border-radius:10px;padding:22px 22px 20px}
.act .ic{font-size:26px;margin-bottom:10px}
.act b{display:block;font-size:17px;margin-bottom:6px;font-family:var(--serif);font-weight:400}
.act p{color:var(--gray);font-size:14.5px}
.press{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:20px}
.press a,.press div.item{display:block;background:#fff;border:1px solid var(--mist);border-radius:10px;padding:22px;text-decoration:none;color:var(--ink);transition:.2s}
.press a:hover{transform:translateY(-3px);box-shadow:0 12px 30px rgba(17,21,24,.1)}
.press .k{font-size:12px;letter-spacing:.18em;text-transform:uppercase;color:var(--gold-text);font-weight:700}
.press h3{font-size:18px;margin:8px 0 6px}
.press p{color:var(--gray);font-size:14.5px}
.press a{overflow:hidden}
.press .pph{height:190px;margin:-22px -22px 16px;background:var(--cloud);overflow:hidden}
.press .pph img{width:100%;height:100%;object-fit:cover;display:block}
.press .pph:has(img.logo){background:#241a10}
.press .pph img.logo{object-fit:contain;padding:34px 44px;box-sizing:border-box}
.vid{width:100%;border-radius:12px;background:#000;display:block;aspect-ratio:16/9}
.shots.museum img{aspect-ratio:16/9}
.timeline{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:18px;margin-top:26px}
.timeline div{background:#fff;border:1px solid var(--mist);border-radius:10px;overflow:hidden}
.timeline img{width:100%;aspect-ratio:16/9;object-fit:cover;display:block}
.timeline b{display:block;padding:14px 16px 4px;font-family:var(--serif);font-weight:400;font-size:17px}
.timeline p{padding:0 16px 16px;color:var(--gray);font-size:14px}
.embed16{position:relative;padding-top:56.25%;border-radius:12px;overflow:hidden;background:#000}
.embed16 iframe{position:absolute;inset:0;width:100%;height:100%;border:0}
.money{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:16px;margin-top:28px}
.money div{background:rgba(255,255,255,.06);border:1px solid rgba(255,255,255,.14);border-radius:10px;padding:18px 20px}
.money b{display:block;font-family:var(--serif);font-size:30px;color:var(--gold);font-weight:400;margin-bottom:4px}
.money span{font-size:14.5px;color:rgba(255,255,255,.8)}
.steps{counter-reset:s;display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:18px;margin-top:26px}
.steps div{background:var(--cloud);border-radius:10px;padding:22px;position:relative}
.steps div::before{counter-increment:s;content:counter(s);font-family:var(--serif);font-size:34px;color:var(--gold-text);display:block;margin-bottom:6px}
/* split section (photo | cream panel), like the original "Why It Matters" */
.split{display:grid;grid-template-columns:1fr 1fr;min-height:560px}
.split .simg{background-size:cover;background-position:center;min-height:360px}
.split .stx{background:#fbf6ed;padding:96px 8vw 96px 64px}
.split .stx h3{font-size:26px;margin:34px 0 12px}
.split .stx p{color:var(--gray);font-size:16.5px;max-width:620px}
@media(max-width:900px){.split{grid-template-columns:1fr}.split .stx{padding:60px 24px}}
.infographic{margin:60px auto 0;max-width:1000px;border-radius:14px;overflow:hidden;box-shadow:0 14px 44px rgba(17,21,24,.12);background:#fff}
.infographic img{display:block;width:100%}
.stats.icons img{height:54px;width:auto;display:block;margin:0 auto 12px}
.shots{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px;margin:36px 0}
.shots img{width:100%;aspect-ratio:16/10;object-fit:cover;border-radius:10px}
/* archive index tiles */
.arch-3d{display:flex;align-items:center;justify-content:space-between;gap:26px;flex-wrap:wrap;
  background:linear-gradient(135deg,#fbf6ec,#efe3cf);border:1px solid rgba(74,53,43,.14);border-radius:14px;
  padding:26px 30px;margin:0 0 30px}
.arch-3d .btn{white-space:nowrap;font-size:17px;padding:15px 30px}
.arch-index{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:18px;margin:0 0 34px}
.ix{display:flex;gap:20px;align-items:center;padding:22px 26px;border-radius:12px;background:#fff;
  border:1px solid var(--mist);text-decoration:none;color:var(--ink);transition:.2s}
.ix:hover{transform:translateY(-3px);box-shadow:0 14px 34px rgba(17,21,24,.12)}
.ix b{font-family:var(--serif);font-size:44px;line-height:1;color:var(--gold-text);min-width:74px}
.ix span{font-size:14px;color:var(--gray);line-height:1.45}
.ix span strong{display:block;color:var(--ink);font-size:17px;margin-bottom:3px}
.ix.gold{background:var(--ink);color:#fff;border-color:var(--ink)}
.ix.gold span{color:rgba(255,255,255,.72)}.ix.gold span strong{color:#fff}.ix.gold b{color:var(--gold)}
.filters a.fbtn{text-decoration:none;display:inline-block}
/* the one pill that jumps somewhere instead of filtering in place */
.fbtn.jump{background:var(--gold);font-weight:700;color:#241a10}
.fbtn.jump:hover{background:var(--gold-dark);color:#fff}
.ix-go{display:inline-block;margin-top:8px;font-style:normal;font-weight:700;color:var(--gold)}
.chip{display:inline-block;background:var(--mist);border-radius:20px;padding:3px 12px;font-size:12.5px;
  color:var(--ink);margin:0 6px 6px 0}
.chip.gold{background:var(--gold);font-weight:700}

/* dark band */
.band{background:var(--ink);color:#fff;position:relative}
/* the dark sections keep the bright gold: the readable one is for text on white */
.band .eyebrow,.page-hero .eyebrow,.ix.gold .eyebrow,#mobnav .eyebrow,
.band a:not(.btn),.band .k,.band .role{color:var(--gold)}

.band .bg{position:absolute;inset:0;background-size:cover;background-position:center;opacity:.22}
.band .wrap{position:relative}
.band h2{color:#fff}
.band p{color:rgba(255,255,255,.82)}

/* stats */
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:30px;text-align:center}
.stats b{display:block;font-family:var(--serif);font-size:52px;color:var(--gold);font-weight:400}
.stats>div>span{font-size:15px;letter-spacing:.06em;text-transform:uppercase;color:rgba(255,255,255,.75)}

/* team */
.team{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:28px}
.member{text-align:center;text-decoration:none}
.member .ph{width:150px;height:150px;border-radius:50%;overflow:hidden;margin:0 auto 14px;
  background:var(--mist);border:4px solid var(--gold)}
.member .ph img{width:100%;height:100%;object-fit:cover}
.member .ph.blank{display:flex;align-items:center;justify-content:center;font-family:var(--serif);
  font-size:42px;color:var(--gray)}
.member h3{font-size:19px}
.member .role{color:var(--gold-text);font-size:14px;font-weight:700;margin:4px 0 8px}
.member .more{font-size:13.5px;color:var(--gray)}
.member:hover .more{color:var(--gold-text)}

/* quotes */
.quotes{display:grid;grid-template-columns:repeat(auto-fit,minmax(290px,1fr));gap:26px}
.quote{background:var(--cloud);border-left:4px solid var(--gold);border-radius:8px;padding:28px}
.quote p{font-family:var(--slab);font-size:15.5px;color:#333b41;font-style:italic}
.quote b{display:block;margin-top:16px;font-family:var(--sans);color:var(--ink)}
.quote b a{color:inherit;text-decoration:underline;text-decoration-color:var(--gold);text-underline-offset:3px}
.quote .qrole{display:block;font-size:13.5px;color:var(--gray);margin-top:2px}
/* the class drop page */
.dropgrid{display:grid;grid-template-columns:1.4fr 1fr;gap:40px;align-items:start}
.dropsteps{padding-inline-start:22px;font-size:17px;line-height:1.6}
.dropsteps li{margin-bottom:14px}
.dropsteps code{background:var(--mist);padding:2px 7px;border-radius:6px;font-size:15px}
.dropqr-box{background:#fff;border:1px solid var(--mist);border-radius:14px;padding:22px;text-align:center}
.dropqr{width:100%;max-width:300px;height:auto;display:block;margin:0 auto}
@media(max-width:760px){.dropgrid{grid-template-columns:1fr}.dropqr-box{order:-1}}
.shots.captioned figure{margin:0}
.shots.captioned figcaption{font-size:13.5px;color:var(--gray);margin-top:8px}

/* filters + board */
.filters{display:flex;flex-wrap:wrap;gap:10px;margin-bottom:34px}
.fbtn{background:var(--mist);border:none;border-radius:20px;padding:8px 18px;font-size:14px;
  cursor:pointer;font-family:var(--sans);transition:.15s}
.fbtn:hover{background:#dfe3e8}
.fbtn.on{background:var(--ink);color:var(--gold);font-weight:700}
.board-tools{display:flex;flex-wrap:wrap;gap:12px;margin-bottom:26px;align-items:center}
.board-tools[hidden]{display:none}
/* calm filter row: count · dropdown filters | search · sort */
.tb2{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:14px 24px;padding:12px 0;border-top:1px solid var(--mist);border-bottom:1px solid var(--mist);margin-bottom:18px}
.tb-left,.tb-right{display:flex;align-items:center;gap:6px 22px;flex-wrap:wrap}
.count{font-size:14px;color:var(--gray);margin-right:8px;white-space:nowrap}
.fdrop{position:relative}
.fdrop summary{list-style:none;cursor:pointer;font-weight:600;font-size:15px;padding:8px 2px;display:flex;gap:6px;align-items:center;color:var(--ink)}
.fdrop summary::-webkit-details-marker{display:none}
.fdrop .car{font-size:11px;color:var(--gray);transition:.15s}
.fdrop[open] .car{transform:rotate(180deg)}
.fdrop .panel{position:absolute;top:100%;left:-12px;z-index:30;background:#fff;border:1px solid var(--mist);box-shadow:0 14px 34px rgba(17,21,24,.12);padding:14px 18px;min-width:230px;display:grid;gap:10px;border-radius:6px}
[dir=rtl] .fdrop .panel{left:auto;right:-12px}
.fdrop .panel label{display:flex;gap:10px;align-items:center;font-size:14.5px;font-weight:400;margin:0;white-space:nowrap;cursor:pointer}
.fdrop .panel input{width:16px;height:16px;accent-color:var(--ink);margin:0}
.fdrop .panel .n{color:var(--gray);font-size:13px}
.search{position:relative;display:block;width:240px}
.search .ico{position:absolute;left:12px;top:50%;transform:translateY(-50%);width:16px;height:16px;color:var(--gray)}
.search .ico svg{width:16px;height:16px;fill:currentColor}
.search input{width:100%;padding:9px 12px 9px 36px;border:1px solid var(--mist);border-radius:4px;font-size:14.5px;background:#fff}
.search input:focus{outline:2px solid var(--gold)}
.sortsel{display:flex;align-items:center;gap:10px;font-size:14px;color:var(--gray);margin:0;font-weight:400}
.sortsel select{padding:9px 32px 9px 12px;border:1px solid var(--ink);border-radius:4px;background:#fff;font:600 14.5px var(--sans);color:var(--ink)}
.soonbtn{border:1.5px solid var(--gold-dark);background:#fff;color:var(--ink);border-radius:4px;padding:8px 14px;font:600 14px var(--sans);cursor:pointer;white-space:nowrap}
.soonbtn.on{background:var(--gold);border-color:var(--gold)}
.quick{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:0 0 14px}
.qlabel{font-size:13px;color:var(--gray);margin-right:4px}
.qbtn{border:1px solid var(--ink);background:#fff;color:var(--ink);border-radius:3px;padding:7px 13px;font:500 13.5px var(--sans);cursor:pointer}
.qbtn.on{background:var(--ink);color:#fff}
.active{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:-4px 0 18px}
.achip{display:inline-flex;align-items:center;gap:6px;border:1px solid var(--mist);border-radius:4px;padding:5px 8px 5px 10px;font-size:13.5px;background:#fff}
.achip button{border:0;background:none;cursor:pointer;color:var(--gray);font-size:16px;line-height:1;padding:0 2px}
.clearf{border:0;background:none;color:var(--gold-text);font:700 13px var(--sans);cursor:pointer;text-decoration:underline}
@media(max-width:760px){.search{width:100%}.tb-right{width:100%}}
.board-tools select,.board-tools input[type=search]{padding:10px 14px;border:1px solid var(--mist);
  border-radius:6px;font-family:var(--sans);font-size:14.5px;background:#fff;color:var(--ink)}
#featured .opp{grid-column:1/-1;display:grid;grid-template-columns:1.5fr 1fr;gap:0;padding:0;
  border:2px solid var(--gold);overflow:hidden;margin-bottom:22px;background:#fffdf4}
#featured .opp .fx{padding:30px 34px;display:flex;flex-direction:column}
#featured .opp .fp{min-height:260px;background-size:cover;background-position:center}
#featured .opp h3{font-size:26px}
#featured .opp .desc{-webkit-line-clamp:unset}
.chip.feat{background:var(--ink);color:var(--gold);font-weight:700}
@media(max-width:760px){#featured .opp{grid-template-columns:1fr}#featured .opp .fp{min-height:180px}}
.reacts{display:flex;gap:10px;margin-top:14px;flex-wrap:wrap}
.reacts button{background:var(--mist);border:none;border-radius:20px;padding:6px 14px;font-size:13px;
  cursor:pointer;font-family:var(--sans);transition:.15s}
.reacts button:hover{background:#dfe3e8}
.reacts button.on{background:var(--gold);font-weight:700}
/* the foot of a card: the apply button, and the share circle at the far end (Explore style) */
.opp-foot{display:flex;align-items:center;gap:10px;margin-top:auto;padding-top:16px}
.opp-foot .btn{margin-top:0}
.shr{margin-inline-start:auto;width:40px;height:40px;padding:0;border-radius:50%;border:1px solid rgba(17,21,24,.22);
  background:#fff;color:var(--ink);display:flex;align-items:center;justify-content:center;cursor:pointer;transition:.2s;flex:0 0 auto}
.shr svg{width:17px;height:17px;fill:currentColor}
.shr:hover,.shr:focus-visible{background:var(--ink);border-color:var(--ink);color:var(--gold)}
/* the share sheet, same bones as the one on Explore: a note you can edit, and round icons for where it goes */
#opp-share{position:fixed;inset:0;z-index:60;background:rgba(17,21,24,.62);display:flex;align-items:center;justify-content:center;padding:26px}
#opp-share[hidden]{display:none}
.os-card{position:relative;background:#fff;border-radius:14px;padding:26px 28px 22px;width:min(560px,100%);max-height:90vh;overflow-y:auto;
  box-shadow:0 30px 80px rgba(17,21,24,.4)}
#os-close{position:absolute;top:10px;inset-inline-end:14px;border:0;background:none;color:var(--gray);font-size:26px;line-height:1;cursor:pointer}
#os-close:hover{color:var(--ink)}
.os-card h3{font-size:24px;margin:4px 0 4px;padding-inline-end:28px}
.os-sub{margin:0 0 16px;color:var(--gray);font-size:14px}
.os-lab{display:block;font-size:12px;letter-spacing:.14em;text-transform:uppercase;color:var(--gold-text);font-weight:700;margin-bottom:6px}
.os-lab span{text-transform:none;letter-spacing:0;font-weight:400;color:var(--gray);margin-inline-start:6px}
#os-caption{display:block;width:100%;box-sizing:border-box;resize:vertical;font:inherit;font-size:14px;line-height:1.5;color:var(--ink);
  background:var(--cloud);border:1px solid var(--mist);border-radius:10px;padding:11px 13px;margin:0 0 16px}
#os-caption:focus{outline:2px solid var(--gold);outline-offset:1px}
.os-nets{display:flex;flex-wrap:wrap;gap:6px 2px}
.os-net{display:flex;flex-direction:column;align-items:center;gap:6px;width:82px;padding:8px 4px;border:0;background:none;
  color:var(--ink);font:inherit;font-size:12.5px;cursor:pointer;text-decoration:none;border-radius:12px;font-family:var(--sans)}
.os-net[hidden]{display:none}
.os-ic{width:50px;height:50px;border-radius:50%;display:flex;align-items:center;justify-content:center;
  background:#fff;border:1px solid rgba(17,21,24,.2);transition:.15s}
.os-ic svg{width:22px;height:22px;fill:var(--ink)}
.os-net:hover .os-ic,.os-net:focus-visible .os-ic{background:var(--ink);border-color:var(--ink)}
.os-net:hover .os-ic svg,.os-net:focus-visible .os-ic svg{fill:var(--gold)}
.os-net[data-net="native"] .os-ic{background:var(--gold);border-color:var(--gold)}
.os-note{font-size:13px;color:var(--gray);line-height:1.5;margin:10px 0 0;min-height:1.5em}
@media(max-width:620px){.os-card{padding:18px 18px 22px;border-radius:16px 16px 0 0;max-height:94vh}
  #opp-share{padding:0;align-items:flex-end}.os-nets{display:grid;grid-template-columns:repeat(4,1fr);gap:10px 0}.os-net{width:auto}.os-ic{width:46px;height:46px}}
#board,#closed{display:grid;grid-template-columns:repeat(auto-fill,minmax(360px,1fr));gap:20px;align-items:stretch}
.board-fallback{grid-column:1/-1;list-style:none;padding:0;margin:0;display:grid;gap:18px}
.board-fallback li{background:#fff;border:1px solid var(--mist);border-radius:10px;padding:20px 22px}
.board-fallback h3{font-size:18px;margin:0 0 4px}
.board-fallback a{color:var(--ink)}
.board-fallback .bf-meta{color:var(--gold-text);font-size:13px;margin:0 0 8px}
.board-fallback p{color:var(--gray);font-size:14.5px;margin:0;line-height:1.7}
#closed .opp.hid{display:none}
.closed-h{margin:44px 0 16px;font-size:20px;color:var(--gray);font-weight:400}
.subtop{background:var(--cloud);border:1px solid var(--mist);border-radius:12px;padding:18px 22px;margin:0 0 24px;display:grid;grid-template-columns:minmax(200px,.8fr) 1.6fr;gap:22px;align-items:center}
.subtop form.nice{max-width:none}
@media(max-width:760px){.subtop{grid-template-columns:1fr}}
.opp{border:1px solid var(--mist);border-radius:12px;padding:24px 26px;background:#fff;
  display:flex;flex-direction:column}
.opp:hover{box-shadow:0 8px 26px rgba(17,21,24,.08)}
.opp .top{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:8px}
.opp h3{font-size:20px;margin:4px 0 8px}
.opp .desc{color:#3c454c;font-size:15px;display:-webkit-box;-webkit-line-clamp:5;
  -webkit-box-orient:vertical;overflow:hidden}
.opp.x .desc{-webkit-line-clamp:unset}
.opp .more{background:none;border:none;color:var(--gold-text);font-weight:700;font-size:13.5px;
  cursor:pointer;padding:6px 0 0;text-align:left;font-family:var(--sans);width:max-content}
.opp .dl{font-weight:700;font-size:13.5px;color:var(--ink)}
.opp .dl.soon{color:#c0392b}
.opp .dl.closed{color:var(--gray)}
.opp .btn{margin-top:auto;align-self:flex-start}
.opp.closed{opacity:.55}
@media(max-width:760px){#board{grid-template-columns:1fr}}

/* prose pages */
.prose{max-width:820px;margin:0 auto}
.prose h2{font-size:30px;margin:44px 0 16px}
.prose h3{font-size:23px;margin:34px 0 12px}
.prose h4{font-size:18px;margin:26px 0 10px;font-family:var(--sans);font-weight:700}
.prose p{margin-bottom:18px}
.prose ul,.prose ol{margin:0 0 18px 26px}
.prose li{margin-bottom:8px}
.prose img{border-radius:10px;margin:26px 0}
.prose a{color:var(--gold-text)}
.prose blockquote{border-left:4px solid var(--gold);padding:6px 22px;margin:22px 0;color:var(--gray);font-style:italic}
.prose iframe{width:100%;aspect-ratio:16/9;border:0;border-radius:10px;margin:26px 0}

/* embed */
.embed{width:100%;aspect-ratio:16/10;border:0;border-radius:12px;background:var(--ink)}

/* forms */
form.nice{max-width:680px}
form.nice label{display:block;font-weight:700;font-size:14.5px;margin:20px 0 7px}
form.nice input,form.nice textarea,form.nice select{width:100%;padding:12px 14px;border:1px solid #d5dade;
  border-radius:6px;font-family:var(--sans);font-size:15.5px;background:#fff;color:var(--ink)}
form.nice input:focus,form.nice textarea:focus{outline:2px solid var(--gold)}
form.nice input[type=checkbox],form.nice input[type=radio]{width:auto;padding:0;margin:0;accent-color:var(--gold-dark);transform:scale(1.15)}
form.nice textarea{min-height:130px;resize:vertical}
form.nice .req::after{content:" *";color:#c0392b}
form.nice button{margin-top:26px}
form.nice .hint{font-size:13px;color:var(--gray);margin-top:5px}

/* faq */
.faq details{border:1px solid var(--mist);border-radius:8px;margin-bottom:12px;background:#fff}
.faq summary{padding:18px 22px;font-weight:700;cursor:pointer;font-size:16.5px;list-style:none;position:relative}
.faq summary::after{content:"+";position:absolute;right:22px;font-size:22px;color:var(--gold-text)}
.faq details[open] summary::after{content:"–"}
.faq .a{padding:0 22px 20px;color:#3c454c}

/* tiers */
.tiers{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:24px}
.sup-qr{display:flex;align-items:center;gap:22px;max-width:520px;margin:0 auto;padding:20px 24px;border:1px solid var(--mist);border-radius:12px;text-align:start}
.sup-qr-code{flex:0 0 132px;background:#fff;border-radius:8px;line-height:0;display:block}
.sup-qr-code svg{width:132px;height:132px;display:block}
.sup-qr b{display:block;font-family:var(--serif);font-size:20px;font-weight:400;margin-bottom:4px}
.sup-qr span{color:var(--gray);font-size:14.5px;line-height:1.5}
@media(max-width:700px){.sup-qr{gap:16px;padding:16px}.sup-qr-code{flex-basis:104px}.sup-qr-code svg{width:104px;height:104px}}
.tier{border:1px solid var(--mist);border-radius:12px;padding:30px 26px;background:var(--cloud)}
.tier b.amt{font-family:var(--serif);font-size:38px;display:block;color:var(--ink);font-weight:400}
.tier p{color:var(--gray);font-size:15px;margin-top:12px}

/* trending */
.trend{background:var(--cloud);border-top:1px solid var(--mist)}
.trend h3{font-size:22px;margin-bottom:22px}
.trend .row{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:18px}
.trend a{display:flex;gap:12px;align-items:center;text-decoration:none;font-size:14.5px;font-weight:500}
.trend a img{width:56px;height:56px;border-radius:8px;object-fit:cover;flex:none}
.trend a:hover{color:var(--gold-text)}
.sx-open{display:inline-flex;align-items:center;color:rgba(255,255,255,.9);padding:6px}
.sx-open:hover{color:var(--gold)}
header.site.solid .sx-open,header.site.scrolled .sx-open{color:var(--ink)}
header.site.solid .sx-open:hover,header.site.scrolled .sx-open:hover{color:var(--gold-text)}
.sx-open svg{width:19px;height:19px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round}
section.pad.sx-page{padding-top:190px}
@media(max-width:1240px){section.pad.sx-page{padding-top:120px}}
.sx-form input{width:100%;font:inherit;font-size:19px;padding:15px 20px;border:1.5px solid var(--mist);border-radius:10px;
  background:#fff;margin-top:22px}
.sx-form input:focus{outline:none;border-color:var(--gold)}
.sx-count{color:var(--gray);font-size:14px;margin:14px 0 6px;min-height:20px}
.sx-hit{display:block;padding:16px 0;border-bottom:1px solid var(--mist);text-decoration:none}
.sx-hit b{display:block;font-size:18px;margin:5px 0 4px}
.sx-hit:hover b{color:var(--gold-text)}
.sx-kind{font-size:11.5px;letter-spacing:.12em;text-transform:uppercase;font-weight:700;color:var(--gold-text)}
.sx-snip{display:block;color:var(--gray);font-size:14.5px;line-height:1.5}
.sx-hint{margin-top:26px;font-size:14.5px;color:var(--gray)}
.sx-hint a{color:var(--gold-text);font-weight:700}
.nws-jump{display:flex;flex-wrap:wrap;gap:10px;margin:0 0 38px}
.nws-jump a{display:inline-flex;align-items:center;gap:8px;border:1px solid var(--mist);border-radius:24px;
  padding:8px 18px;font-size:14.5px;font-weight:700;text-decoration:none;background:#fff}
.nws-jump a:hover{border-color:var(--gold);color:var(--gold-text)}
.nws-jump a b{font-weight:500;color:var(--gray);font-size:13px}
.nws-sec{scroll-margin-top:110px}
.trend .trend-all{margin-top:20px;font-size:14.5px}
.trend .trend-all a{display:inline;font-weight:700;color:var(--gold-text)}

/* partners */
.partners{display:flex;flex-wrap:wrap;gap:38px;align-items:center;justify-content:center}
.partners img{height:64px;width:auto;object-fit:contain;filter:grayscale(1);opacity:.7;transition:.2s}
.partners img:hover{filter:none;opacity:1}

/* footer */
footer.site{background:var(--ink);color:rgba(255,255,255,.78);padding:70px 0 30px;font-size:15px}
footer.site .cols{display:grid;grid-template-columns:2fr 1fr 1fr 1.3fr;gap:44px}
footer.site h4{color:#fff;font-family:var(--serif);font-size:19px;margin-bottom:16px;font-weight:400}
footer.site a{color:rgba(255,255,255,.78);text-decoration:none;display:block;margin-bottom:9px}
footer.site a:hover{color:var(--gold)}
footer.site .fsoc{display:flex;gap:14px;margin-top:16px}
footer.site .fsoc a{margin:0}
footer.site .fsoc svg{width:20px;height:20px;fill:currentColor}
footer.site .base{border-top:1px solid rgba(255,255,255,.14);margin-top:52px;padding-top:24px;
  display:flex;justify-content:space-between;flex-wrap:wrap;gap:10px;font-size:13.5px;color:rgba(255,255,255,.5)}
footer.site .base a{display:inline;color:rgba(255,255,255,.5)}
@media(max-width:900px){footer.site .cols{grid-template-columns:1fr 1fr}}
@media(max-width:560px){footer.site .cols{grid-template-columns:1fr}}
.events{display:grid;gap:18px;max-width:900px;margin:0 auto}
.ev{display:grid;grid-template-columns:86px 1fr;gap:22px;background:var(--paper);
  border:1px solid #e6e1d6;border-radius:10px;padding:24px 26px;text-align:start}
.ev-date{text-align:center;border-inline-end:1px solid #e6e1d6;padding-inline-end:18px}
.ev-date b{display:block;font-family:var(--serif);font-size:42px;line-height:1;color:var(--ink)}
.ev-date span{display:block;font-size:12.5px;letter-spacing:.2em;text-transform:uppercase;
  color:var(--gray);margin-top:6px}
.ev-when{font-size:12.5px;letter-spacing:.14em;text-transform:uppercase;color:var(--gold-text);
  font-weight:700}
.ev h3{font-family:var(--serif);font-size:24px;font-weight:400;margin:6px 0 4px;line-height:1.2}
.ev-where{color:var(--gray);font-size:14.5px;margin-bottom:10px}
.ev p{margin:0;color:#3c454c;font-size:15.5px}
.ev-links{margin-top:14px!important}
@media(max-width:600px){.ev{grid-template-columns:1fr;gap:10px}
  .ev-date{border:0;padding:0;text-align:start;display:flex;gap:10px;align-items:baseline}}
.collection-band{background:linear-gradient(180deg,#fbf6ec 0%,#f3e9d9 100%)}
.cb-art img.cb-inset{position:absolute;inset:auto 4% 5% auto;width:40%;height:auto;object-fit:cover;aspect-ratio:8/5;
  border-radius:10px;border:4px solid #fdf8f0;box-shadow:0 14px 34px rgba(60,40,26,.25)}
.cb-feats{list-style:none;padding:0;margin:0 0 22px;display:flex;flex-wrap:wrap;gap:8px}
.cb-feats li{border:1px solid rgba(74,53,43,.22);border-radius:999px;padding:6px 13px;font-size:13px;color:#4a3527;background:rgba(253,248,240,.7)}
.cb-grid{display:grid;grid-template-columns:1.05fr .95fr;gap:52px;align-items:center}
.cb-art{position:relative;display:block;border-radius:6px;overflow:hidden;aspect-ratio:4/3;
  background:#e6dbc6;text-decoration:none}
.cb-art img{width:100%;height:100%;object-fit:cover;transition:transform .6s ease}
.cb-art:hover img{transform:scale(1.04)}
.cb-ring{position:absolute;left:50%;top:50%;width:44%;aspect-ratio:1;
  transform:translate(-50%,-50%);border:1.6px dashed rgba(255,255,255,.75);border-radius:50%;
  animation:cbspin 11s linear infinite;pointer-events:none}
@keyframes cbspin{to{transform:translate(-50%,-50%) rotate(360deg)}}
.cb-tag{position:absolute;left:50%;bottom:16px;transform:translateX(-50%);
  background:rgba(20,17,13,.72);color:#fdf8f0;font-size:11.5px;letter-spacing:.2em;
  text-transform:uppercase;padding:7px 16px;border-radius:999px}
@media(max-width:900px){.cb-grid{grid-template-columns:1fr;gap:28px}}
@media(prefers-reduced-motion:reduce){.cb-ring{animation:none}}
.notice{background:#fff8e1;border:1px solid var(--gold);border-radius:8px;padding:14px 18px;font-size:14.5px;margin:18px 0}

/* ---------------- galleries: a dark exhibition over the same scans ---------------- */
body.gal{background:#14110d}
.gal-wrap{max-width:1240px;margin:0 auto;padding:0 26px}
.gal-sec{background:#14110d;color:#f3ece0}

/* entrance */
.gal-door{position:relative;min-height:88vh;display:flex;align-items:center;overflow:hidden;background:#14110d}
.gal-door .tiles{position:absolute;inset:-6% -2%;display:grid;
  grid-template-columns:repeat(8,1fr);gap:8px;opacity:.5;filter:saturate(.35) contrast(1.05)}
.gal-door .tiles img{width:100%;height:100%;object-fit:cover;border-radius:3px;aspect-ratio:1}
.gal-door .veil{position:absolute;inset:0;background:
  radial-gradient(ellipse at 50% 45%,rgba(20,17,13,.72) 0%,rgba(20,17,13,.93) 46%,#14110d 78%)}
.gal-door .inner{position:relative;width:100%;text-align:center;padding:120px 0 80px}
.gal-door .eyebrow{color:var(--gold);letter-spacing:.24em;text-transform:uppercase;font-size:12.5px;font-weight:700}
.gal-door h1{font-family:var(--serif);color:#fdf8f0;font-size:clamp(42px,6.4vw,82px);line-height:1.04;
  margin:20px auto 22px;max-width:15ch;letter-spacing:-.01em}
.gal-door p{color:rgba(243,236,224,.76);max-width:62ch;margin:0 auto;font-size:18px}
.gal-figs{display:flex;justify-content:center;gap:0;flex-wrap:wrap;margin:44px auto 0;max-width:760px}
.gal-figs div{padding:0 32px;border-inline-start:1px solid rgba(255,205,5,.28)}
.gal-figs div:first-child{border:0}
.gal-figs b{display:block;font-family:var(--serif);color:var(--gold);font-size:34px;line-height:1}
.gal-figs span{display:block;color:rgba(243,236,224,.6);font-size:13px;letter-spacing:.09em;
  text-transform:uppercase;margin-top:7px}
.gal-scroll{display:inline-block;margin-top:46px;color:rgba(243,236,224,.75);text-decoration:none;
  border:1px solid rgba(243,236,224,.3);border-radius:999px;padding:13px 28px;font-size:14.5px;
  letter-spacing:.06em;transition:.25s}
.gal-scroll:hover{background:var(--gold);border-color:var(--gold);color:#14110d}

/* hall directory */
.gal-dir{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:16px;
  padding:78px 0 10px}
.gal-dir a{position:relative;display:block;border-radius:6px;overflow:hidden;text-decoration:none;
  aspect-ratio:3/4;background:#1d1811}
.gal-dir img{width:100%;height:100%;object-fit:cover;opacity:.52;transition:.45s}
.gal-dir a:hover img{opacity:.78;transform:scale(1.05)}
.gal-dir .cap{position:absolute;inset:auto 0 0 0;padding:20px 18px;
  background:linear-gradient(transparent,rgba(20,17,13,.93) 62%)}
.gal-dir .rn{color:var(--gold);font-size:12px;letter-spacing:.2em;font-weight:700}
.gal-dir h3{font-family:var(--serif);color:#fdf8f0;font-size:21px;margin:5px 0 3px;font-weight:400}
.gal-dir .n{color:rgba(243,236,224,.62);font-size:13px}

/* a hall */
.hall{padding:92px 0;border-top:1px solid rgba(243,236,224,.1)}
.hall .hd{display:flex;gap:26px;align-items:baseline;flex-wrap:wrap;margin-bottom:14px}
.hall .rn{font-family:var(--serif);color:var(--gold);font-size:40px;line-height:1}
.hall h2{font-family:var(--serif);color:#fdf8f0;font-size:clamp(30px,4vw,46px);font-weight:400;margin:0}
.hall .per{color:rgba(243,236,224,.55);font-size:13.5px;letter-spacing:.14em;text-transform:uppercase}
.hall .intro{color:rgba(243,236,224,.78);max-width:68ch;font-size:17.5px;margin-bottom:44px}

/* feature object: viewer + wall label */
.feat{display:grid;grid-template-columns:1.55fr 1fr;gap:30px;align-items:start;margin-bottom:46px}
.feat .stage{position:relative;border-radius:6px;overflow:hidden;background:#000;aspect-ratio:16/10}
.feat .stage img{width:100%;height:100%;object-fit:cover;opacity:.9}
.feat .stage iframe{width:100%;height:100%;border:0;display:block}
.feat .stage.live img,.feat .stage.live .go{display:none}
.feat .go{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;
  background:rgba(20,17,13,.32);border:0;cursor:pointer;color:#fdf8f0;font:inherit;font-size:15px;
  letter-spacing:.05em;transition:.25s}
.feat .go span{background:var(--gold);color:#14110d;font-weight:700;padding:14px 26px;border-radius:999px}
.feat .go:hover{background:rgba(20,17,13,.1)}
.label{border:1px solid rgba(243,236,224,.18);border-radius:6px;padding:26px 24px;background:#1a160f}
.label .k{color:var(--gold);font-size:11.5px;letter-spacing:.2em;text-transform:uppercase;font-weight:700}
.label h3{font-family:var(--serif);color:#fdf8f0;font-size:25px;font-weight:400;margin:9px 0 14px;line-height:1.2}
.label dl{display:grid;grid-template-columns:auto 1fr;gap:7px 16px;font-size:14px;margin-bottom:16px}
.label dt{color:rgba(243,236,224,.5);white-space:nowrap}
.label dd{color:rgba(243,236,224,.9)}
.label dd a{color:var(--gold);text-decoration:none;font-weight:600}
.label dd a:hover{text-decoration:underline}
.label p{color:rgba(243,236,224,.72);font-size:14.5px;line-height:1.65}
.label .more{display:inline-block;margin-top:16px;color:var(--gold);text-decoration:none;
  font-size:14px;font-weight:600;border-bottom:1px solid rgba(255,205,5,.4);padding-bottom:2px}

/* plinths */
.plinths{display:grid;grid-template-columns:repeat(auto-fill,minmax(178px,1fr));gap:14px}
.plinth{background:#1a160f;border:1px solid rgba(243,236,224,.11);border-radius:5px;overflow:hidden;
  cursor:pointer;text-align:start;padding:0;color:inherit;font:inherit;transition:.25s;display:block;width:100%}
.plinth:hover{border-color:rgba(255,205,5,.55);transform:translateY(-3px)}
.plinth .ph{position:relative;aspect-ratio:1;background:#0d0b08}
.plinth .ph img{width:100%;height:100%;object-fit:cover;opacity:.88;transition:.3s}
.plinth:hover .ph img{opacity:1}
.plinth .gr{position:absolute;top:8px;inset-inline-end:8px;background:rgba(20,17,13,.82);color:var(--gold);
  font-size:10.5px;letter-spacing:.06em;padding:4px 8px;border-radius:3px;font-weight:700}
.plinth .tx{padding:12px 13px 14px}
.plinth b{display:block;font-family:var(--serif);font-weight:400;color:#fdf8f0;font-size:15px;line-height:1.28}
.plinth span{display:block;color:rgba(243,236,224,.5);font-size:12.5px;margin-top:5px}

/* object overlay */
.gov{position:fixed;inset:0;z-index:300;background:rgba(10,8,6,.96);display:none;
  padding:26px;overflow-y:auto}
.gov.on{display:block}
.gov .box{max-width:1180px;margin:0 auto;display:grid;grid-template-columns:1.6fr 1fr;gap:26px;
  align-items:start;padding-top:44px}
.gov .stage{background:#000;border-radius:6px;overflow:hidden;aspect-ratio:16/10}
.gov .stage iframe{width:100%;height:100%;border:0;display:block}
.gov .x{position:fixed;top:18px;inset-inline-end:22px;background:none;border:1px solid rgba(243,236,224,.3);
  color:#f3ece0;width:42px;height:42px;border-radius:50%;cursor:pointer;font-size:19px;line-height:1}
.gov .x:hover{background:var(--gold);color:#14110d;border-color:var(--gold)}
.gov .arrows{position:fixed;bottom:22px;left:50%;transform:translateX(-50%);display:flex;gap:10px}
.gov .arrows button{background:rgba(26,22,15,.9);border:1px solid rgba(243,236,224,.24);color:#f3ece0;
  border-radius:999px;padding:11px 22px;cursor:pointer;font:inherit;font-size:14px}
.gov .arrows button:hover{background:var(--gold);color:#14110d;border-color:var(--gold)}
@media(max-width:900px){
  .feat,.gov .box{grid-template-columns:1fr}
  .gal-figs div{padding:0 20px}
  .gov{padding:16px}
  .gov .box{padding-top:56px}
}
@media(max-width:560px){
  .gal-door .tiles{grid-template-columns:repeat(5,1fr)}
  .gal-figs div{border:0;padding:12px 18px}
  .plinths{grid-template-columns:repeat(auto-fill,minmax(140px,1fr))}
}

/* ---------------- The Collection: one artifact at a time, drag to turn ---------------- */
#walk-stage{position:fixed;inset:0;z-index:0;cursor:grab;touch-action:pan-y;
  background:radial-gradient(125% 95% at 50% 34%,#fdf8ef 0%,#f2e9da 46%,#e2d4bd 100%)}
#walk-stage.grabbing{cursor:grabbing}
#walk-stage.on-object{cursor:ew-resize}
/* the headset button only appears where WebXR exists */
#vr-button{position:fixed!important;bottom:26px!important;left:50%!important;
  transform:translateX(-50%)!important;background:rgba(74,53,43,.92)!important;
  color:#fdf8f0!important;border:1px solid rgba(74,53,43,.4)!important;border-radius:999px!important;
  padding:12px 26px!important;font:inherit!important;font-size:13.5px!important;
  letter-spacing:.12em!important;width:auto!important;z-index:6!important;
  transition:opacity .9s ease}
#vr-button:hover{background:var(--gold)!important;color:#241a10!important}
/* the passthrough button on a headset, stacked above See it in VR */
#ar-fixed{position:fixed;bottom:78px;left:50%;transform:translateX(-50%);background:rgba(253,248,240,.92);
  color:#4a3527;border:1px solid rgba(74,53,43,.4);border-radius:999px;padding:12px 26px;font:inherit;
  font-size:13.5px;letter-spacing:.12em;z-index:6;cursor:pointer}
#ar-fixed:hover{background:var(--gold);color:#241a10}
body.in-xr #ar-fixed,body.in-room #ar-fixed{display:none}
body.in-xr #walk-label,body.in-xr #saved-chip,body.in-xr #scan-entry,body.in-xr #nura-bubble,
body.in-xr #nura-dot,body.in-xr #rotate-cue,body.in-xr #vol-cameo{display:none}
#walk-canvas{width:100%;height:100%;display:block}
body.walk-fallback #walk-stage,body.walk-fallback #walk-label{display:none}
/* Nothing in here said you could scroll. The side arrows read as sideways and are hidden on
   a phone altogether, so somebody could turn the first object and leave thinking that was all
   sixty nine of them. This shows up once, a few seconds in, and goes for good on first scroll. */
#scroll-cue{position:fixed;left:50%;bottom:26px;transform:translateX(-50%);
  z-index:5;display:flex;flex-direction:column;align-items:center;gap:7px;pointer-events:none;
  opacity:0;transition:opacity .6s}
#scroll-cue.in{opacity:1}
#scroll-cue[hidden]{display:none}
#scroll-cue span{font-size:12.5px;letter-spacing:.14em;text-transform:uppercase;color:#8a735c}
/* on a phone it is a pill like the drag ring's, and says what the finger should do */
#scroll-cue .sc-phone{display:none}
@media(max-width:760px){#scroll-cue .sc-desk{display:none}
  #scroll-cue .sc-phone{display:inline-block;font-size:11px;letter-spacing:.18em;color:#7a6450;
    white-space:nowrap;background:rgba(253,248,240,.72);border-radius:999px;padding:6px 14px}}
#scroll-cue svg{width:26px;height:15px;fill:none;stroke:#a35f3f;stroke-width:2.6;
  stroke-linecap:round;stroke-linejoin:round;animation:sdrift 2.2s ease-in-out infinite}
@keyframes sdrift{0%,100%{transform:translateY(-3px);opacity:.55}50%{transform:translateY(3px);opacity:1}}
body.in-xr #scroll-cue,body.in-room #scroll-cue,body.demoing #scroll-cue,
body.at-end #scroll-cue,body.in-place #scroll-cue,body.walk-fallback #scroll-cue{display:none}
@media(max-width:760px){
  /* the label is a sheet across the bottom on a phone, so the cue sits under the object */
  #scroll-cue{bottom:auto;top:62%}
  #scroll-cue span{font-size:11.5px}
}
@media(prefers-reduced-motion:reduce){#scroll-cue svg{animation:none}}
/* a ring with two arrows around the object: the signal that it turns */
#rotate-cue{position:fixed;left:50%;top:58%;transform:translate(-50%,-50%);
  z-index:3;pointer-events:none;width:min(40vmin,280px);opacity:0;transition:opacity .6s ease;
  text-align:center}
#rotate-cue.show{opacity:.9}
#rotate-cue.gone{opacity:0}
#rotate-cue svg{width:100%;height:auto;display:block;overflow:visible}
.rc-ring{fill:none;stroke:#8a6a4d;stroke-width:2;stroke-dasharray:7 11;opacity:.5}
.rc-arrow{fill:none;stroke:#a35f3f;stroke-width:5;stroke-linecap:round}
.rc-head{fill:#a35f3f}
.rc-arrow,.rc-head{animation:rcpulse 2.4s ease-in-out infinite}
.rc-label{display:inline-block;margin-top:10px;color:#7a6450;font-size:11.5px;
  letter-spacing:.22em;text-transform:uppercase;background:rgba(253,248,240,.72);
  border-radius:999px;padding:6px 16px}
@keyframes rcpulse{0%,100%{opacity:.45}50%{opacity:1}}
@media(prefers-reduced-motion:reduce){.rc-ring,.rc-arrow,.rc-head{animation:none}}

/* the map: every object in a strip along the bottom, the current one marked */
#map-toggle{position:fixed;top:96px;inset-inline-start:190px;z-index:5;display:flex;
  align-items:center;gap:7px;border:1px solid rgba(74,53,43,.2);background:rgba(253,248,240,.92);
  color:#4a3527;border-radius:999px;padding:9px 16px;font:inherit;font-size:13.5px;cursor:pointer;
  box-shadow:0 8px 22px rgba(60,40,26,.1)}
#map-toggle svg{width:15px;height:15px;fill:#a35f3f}
#sound-toggle{position:fixed;top:96px;inset-inline-start:274px;z-index:5;display:flex;
  align-items:center;justify-content:center;width:38px;height:38px;border:1px solid rgba(74,53,43,.2);
  background:rgba(253,248,240,.92);color:#4a3527;border-radius:999px;padding:0;font:inherit;
  font-size:0;cursor:pointer;box-shadow:0 8px 22px rgba(60,40,26,.1)}
#sound-toggle svg{width:16px;height:16px;fill:#a35f3f}
#sound-toggle .off-ic,#sound-toggle.off .on-ic{display:none}
#sound-toggle.off .off-ic{display:block}
#sound-toggle.off{color:#8a735c}#sound-toggle.off svg{fill:#8a735c}
#sound-toggle:hover{background:#4a3527;color:#fdf8f0;border-color:#4a3527}
#sound-toggle:hover svg{fill:var(--gold)}
body.walk-fallback #sound-toggle,body.demoing #sound-toggle,body.in-room #sound-toggle,
body.in-xr #sound-toggle{display:none}
.wf-stats{display:block;color:#a35f3f;font-size:12.5px;margin:-8px 0 14px}
.tour-ends{display:flex;flex-wrap:wrap;gap:8px;margin-top:6px}
.tour-ends .wf-btn{font-size:13px;padding:8px 14px;text-decoration:none}
body.touring #vol-cameo{display:none}
#more-toggle{display:none;position:fixed;top:78px;inset-inline-start:12px;z-index:6;width:38px;height:38px;
  border-radius:50%;border:1px solid rgba(74,53,43,.2);background:rgba(253,248,240,.92);cursor:pointer;
  flex-direction:column;align-items:center;justify-content:center;gap:4px;padding:0}
#more-toggle span{display:block;width:4px;height:4px;border-radius:50%;background:#4a3527}
#more-toggle[aria-expanded="true"]{background:#4a3527}#more-toggle[aria-expanded="true"] span{background:#fdf8f0}
#more-sheet{position:fixed;top:124px;inset-inline-start:12px;z-index:6;display:flex;flex-direction:column;gap:6px;
  background:rgba(253,248,240,.97);border:1px solid rgba(74,53,43,.16);border-radius:14px;padding:8px;
  box-shadow:0 12px 30px rgba(60,40,26,.14);min-width:200px}
#more-sheet[hidden]{display:none}
#more-sheet button{border:0;background:none;text-align:start;padding:9px 12px;border-radius:9px;font:inherit;
  font-size:14px;color:#4a3527;cursor:pointer}
#more-sheet button:hover{background:rgba(74,53,43,.08)}
#more-sheet .ms-track.on{background:#4a3527;color:#fdf8f0}
#more-sheet .ms-act{border-top:1px solid rgba(74,53,43,.1);border-radius:0}
#more-sheet .ms-act:first-of-type{margin-top:4px}
#ar-button[hidden]{display:none}
body.wf-on-splat #ar-button{display:none}
body.in-ar #vr-button{display:none}
.music-credit{font-size:12px;color:#8a735c;margin-top:18px}.music-credit a{color:inherit}
.wf-stats[hidden]{display:none}
#map-toggle:hover,#map-toggle.on{background:#4a3527;color:#fdf8f0;border-color:#4a3527}
#map-toggle:hover svg,#map-toggle.on svg{fill:var(--gold)}
#filmstrip{position:fixed;inset-inline:0;bottom:0;z-index:6;display:flex;gap:6px;align-items:flex-end;
  padding:14px 18px 12px;overflow-x:auto;background:linear-gradient(transparent,rgba(253,248,240,.96) 40%);
  scrollbar-width:thin}
#filmstrip[hidden]{display:none}
.fs-room{flex:0 0 auto;writing-mode:vertical-rl;transform:rotate(180deg);font-size:10.5px;
  letter-spacing:.12em;text-transform:uppercase;color:#8a735c;padding:4px 0;margin:0 6px 0 10px;
  max-height:74px;overflow:hidden;white-space:nowrap}
.fs-item{flex:0 0 auto;width:56px;height:56px;border-radius:6px;border:2px solid transparent;
  padding:0;background:#efe6d6;cursor:pointer;overflow:hidden;opacity:.55;transition:.2s}
.fs-item img{width:100%;height:100%;object-fit:cover;display:block}
.fs-item.seen{opacity:.9}
.fs-item:hover{opacity:1;transform:translateY(-3px)}
.fs-item.on{opacity:1;border-color:var(--gold);transform:translateY(-4px) scale(1.08)}
@media(max-width:760px){.fs-room{display:none}}   /* Bety: the vertical labels sat on top of the thumbnails */
body.walk-fallback #map-toggle,body.demoing #map-toggle,body.in-room #map-toggle,
body.in-xr #map-toggle,body.in-room #filmstrip{display:none}
@media(max-width:760px){#map-toggle{top:126px;inset-inline-start:auto;inset-inline-end:12px;
  padding:7px 12px;font-size:12.5px}#sound-toggle{top:126px;inset-inline-start:auto;inset-inline-end:92px;width:34px;height:34px}#track-switch{inset-inline-start:12px;transform:none}}

/* until the first model arrives, the stage breathes instead of sitting empty */
#walk-stage:before{content:"";position:absolute;left:50%;top:46%;width:34vmin;
  height:34vmin;transform:translate(-50%,-50%);border-radius:50%;
  background:radial-gradient(circle,rgba(163,95,63,.14),transparent 70%);
  animation:breathe 1.8s ease-in-out infinite;transition:opacity .6s}
body.first-loaded #walk-stage:before{opacity:0;animation:none}
@keyframes breathe{0%,100%{transform:translate(-50%,-50%) scale(.9);opacity:.6}
  50%{transform:translate(-50%,-50%) scale(1.05);opacity:1}}

/* each object settles into the centre rather than stopping wherever the wheel did */
.wst{scroll-snap-align:center}

/* the speaker glows when it is her own recorded voice, not the browser's */
.nb-speak.real{border-color:var(--gold);color:#a35f3f;box-shadow:0 0 0 3px rgba(255,205,5,.25)}

/* the label stays put; only its text changes as you scroll */
#walk-label{position:fixed;inset:0;z-index:4;pointer-events:none}
#walk-label>*{pointer-events:auto}
.wf-round{position:fixed;top:50%;transform:translateY(-50%);width:44px;height:44px;
  border-radius:50%;border:1px solid rgba(74,53,43,.2);background:rgba(253,248,240,.86);
  color:#4a3527;font-size:22px;line-height:1;cursor:pointer;display:flex;align-items:center;
  justify-content:center;transition:.2s}
.wf-round:hover{background:#4a3527;color:#fdf8f0;border-color:#4a3527}
.wf-l{inset-inline-start:26px}
.wf-r{inset-inline-end:26px}
.wf-panel{position:fixed;z-index:5;inset-inline-start:34px;bottom:34px;max-width:min(430px,calc(100vw - 68px))}
.wf-id{color:#8a735c;font-size:11px;letter-spacing:.14em;text-transform:uppercase}
#walk-label h2{font-family:var(--serif);font-size:clamp(26px,3.6vw,40px);color:#2e2118;
  font-weight:400;margin:7px 0 15px;line-height:1.1}
.wf-row{display:flex;gap:9px;align-items:center;flex-wrap:wrap}
.wf-row2{margin-top:9px}
.wf-btn{border:1px solid rgba(74,53,43,.28);background:rgba(253,248,240,.88);color:#4a3527;
  border-radius:999px;padding:9px 16px;font:inherit;font-size:13.5px;cursor:pointer;transition:.2s}
.wf-btn:hover{background:#fff}
.wf-btn.on{border-color:#a35f3f;color:#a35f3f}
.wf-btn.solid{background:#4a3527;color:#fdf8f0;border-color:#4a3527}
.wf-btn.solid:hover{background:#2e2118}
.wf-link{color:#a35f3f;text-decoration:none;font-size:13.5px;font-weight:700;
  border-bottom:1px solid rgba(163,95,63,.4);padding-bottom:2px}
.wf-btn.icon{width:40px;height:40px;padding:0;display:flex;align-items:center;
  justify-content:center;border-radius:50%}
.wf-btn.icon svg{width:17px;height:17px;fill:currentColor}
.wf-btn.gold{background:var(--gold);border-color:var(--gold);color:#241a10;font-weight:700;
  text-decoration:none}
.wf-btn.gold:hover{background:var(--gold-dark);border-color:var(--gold-dark)}
.wf-by{color:#7d6a58;font-size:13px;margin:-8px 0 14px}
/* where it was scanned: one map tile with a pin, linking out to the map */
.wf-map{display:flex;align-items:center;gap:9px;text-decoration:none;color:#4a3527;
  border:1px solid rgba(74,53,43,.18);border-radius:10px;padding:4px 10px 4px 4px;
  background:rgba(253,248,240,.9)}
.wf-map[hidden]{display:none}
.wf-map:hover{border-color:#a35f3f}
.wf-map-tile{position:relative;width:64px;height:44px;border-radius:6px;overflow:hidden;
  background:#e6dbc6;flex:0 0 auto}
.wf-map-tile img{position:absolute;width:256px;height:256px;max-width:none;display:block}
.wf-pin{position:absolute;width:10px;height:10px;border-radius:50%;background:var(--gold);
  border:2px solid #241a10;transform:translate(-50%,-50%);box-shadow:0 0 0 3px rgba(255,205,5,.35)}
.wf-map-txt b{display:block;font-size:12.5px;line-height:1.2}
.wf-map-txt small{display:block;font-size:9.5px;color:#8a735c;letter-spacing:.02em}

/* the rotate affordance stays put, it just dims once you have used it */
#walk-hint{display:flex;align-items:center;gap:8px}
#walk-hint svg{width:15px;height:15px;fill:currentColor}
#walk-hint.gone{opacity:.4}

/* what you saved, and how to get it back */
#saved-chip{position:fixed;top:96px;inset-inline-end:26px;z-index:5;display:flex;align-items:center;
  gap:7px;border:1px solid rgba(74,53,43,.2);background:rgba(253,248,240,.92);color:#4a3527;
  border-radius:999px;padding:9px 16px;font:inherit;font-size:13.5px;cursor:pointer;
  box-shadow:0 8px 22px rgba(60,40,26,.1)}
#saved-chip svg{width:15px;height:15px;fill:#a35f3f}
#saved-chip b{font-weight:700}
#saved-chip .sc-prog{color:#8a735c;font-size:12px}
#scan-entry{position:fixed;top:96px;inset-inline-start:26px;z-index:5;display:flex;
  align-items:center;gap:7px;border:1px solid rgba(74,53,43,.2);background:rgba(253,248,240,.92);
  color:#4a3527;border-radius:999px;padding:9px 16px;font:inherit;font-size:13.5px;cursor:pointer;
  box-shadow:0 8px 22px rgba(60,40,26,.1)}
#scan-entry svg{width:15px;height:15px;fill:#a35f3f}
#scan-entry:hover{background:#4a3527;color:#fdf8f0;border-color:#4a3527}
#scan-entry:hover svg{fill:var(--gold)}
body.walk-fallback #scan-entry,body.demoing #scan-entry{display:none}
.nb-offer{background:var(--gold);border-color:var(--gold);color:#241a10;font-weight:700}
/* a gallery room: every piece by one maker, together, and you pick one */
.room-open{display:inline-block;margin:12px 0 0;border:1px solid rgba(74,53,43,.25);
  background:var(--gold);color:#241a10;border-radius:999px;padding:9px 18px;font:inherit;
  font-size:13px;font-weight:700;cursor:pointer}
.room-open:hover{background:#4a3527;color:#fdf8f0;border-color:#4a3527}
#room-bar{position:fixed;top:0;inset-inline:0;z-index:7;display:flex;align-items:center;gap:14px;
  padding:14px 24px;background:rgba(253,248,240,.94);border-bottom:1px solid rgba(74,53,43,.14);
  backdrop-filter:blur(8px)}
#room-bar[hidden]{display:none}
#room-back{width:40px;height:40px;flex:0 0 auto;border-radius:50%;
  border:1px solid rgba(74,53,43,.22);background:#fff;color:#4a3527;font-size:22px;line-height:1;
  cursor:pointer}
#room-back:hover{background:#4a3527;color:#fdf8f0}
.fm-err{margin:14px 0 0;padding:12px 14px;border-radius:10px;font-size:14.5px;line-height:1.5;
  background:#f1f7ef;border:1px solid #cfe3c8;color:#2f5128}
.fm-err.bad{background:#fdf3ee;border-color:#e8c6b4;color:#7a3f22}
.fm-err a{color:inherit;font-weight:700}
/* the DC evening page: its own layout, every class prefixed so the global sheet is untouched */
.dcv-facts{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin:0 0 38px}
.dcv-fact{background:#fff;border:1px solid rgba(74,53,43,.14);border-radius:14px;padding:18px 18px 16px;
  box-shadow:0 10px 26px rgba(60,40,26,.06)}
.dcv-fact small{display:block;font-size:11.5px;letter-spacing:.16em;text-transform:uppercase;color:#8a6200;font-weight:700;margin-bottom:8px}
.dcv-fact b{display:block;font-family:var(--serif);font-size:26px;line-height:1.1;color:#2e2118;margin-bottom:6px}
.dcv-fact span{font-size:13.5px;line-height:1.4;color:#6d5a49}
.dcv-grid{display:grid;grid-template-columns:1.05fr .95fr;gap:44px;align-items:start}
.dcv-two{display:grid;gap:18px}
.dcv-flyer{grid-column:1/-1;max-width:520px;margin:0 auto 6px}
.dcv-fig.dcv-flyer img{max-height:none!important;object-fit:contain}
.dcv-fig{margin:0}
.dcv-fig img{width:100%;height:auto;max-height:440px;object-fit:cover;display:block;border-radius:16px;box-shadow:0 18px 44px rgba(40,26,14,.18)}
.dcv-fig figcaption{font-size:12.5px;color:#8a735c;margin-top:10px}
.dcv-band{background:var(--cloud)}
.dcv-cards{display:grid;grid-template-columns:repeat(3,1fr);gap:20px;margin-top:30px}
.dcv-card{background:#fff;border-radius:16px;padding:26px 24px;border:1px solid rgba(74,53,43,.12)}
.dcv-card h3{font-size:20px;margin:10px 0 10px}
.dcv-card p{font-size:15px;line-height:1.6;color:#4a3c30;margin:0}
.dcv-n{width:36px;height:36px;border-radius:50%;background:var(--gold);color:#2e2118;font-weight:700;
  display:flex;align-items:center;justify-content:center}
.dcv-speakers{display:grid;grid-template-columns:repeat(3,1fr);gap:20px;margin-top:30px}
.dcv-sp{background:#fff;border:1px solid rgba(74,53,43,.12);border-radius:16px;padding:26px 26px 22px}
.dcv-sp h3{font-size:24px;margin:0 0 2px}
.dcv-role{font-size:12.5px;letter-spacing:.12em;text-transform:uppercase;color:#8a6200;margin-bottom:12px}
.dcv-sp p{font-size:15px;line-height:1.6;color:#4a3c30;margin:0}
.dcv-host{margin-top:26px;color:#6d5a49}
.dcv-photos{display:grid;grid-template-columns:1fr;max-width:760px;margin:0 auto}
@media(max-width:900px){.dcv-facts{grid-template-columns:1fr 1fr}.dcv-grid,.dcv-cards,.dcv-speakers,.dcv-photos{grid-template-columns:1fr}
  .dcv-two{grid-template-columns:1fr 1fr;gap:12px}.dcv-fig img{max-height:260px}.dcv-fig figcaption{font-size:11.5px}}
@media(max-width:520px){.dcv-facts{grid-template-columns:1fr;gap:10px}.dcv-fact{padding:14px 16px}.dcv-fact b{font-size:22px}
  .dcv-two{grid-template-columns:1fr 1fr}.dcv-fig img{max-height:200px}}
#room-eyebrow{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#room-bar h2{font-family:var(--serif);font-size:22px;font-weight:400;color:#2e2118;margin:2px 0 0}
#room-count{margin-inline-start:auto;color:#8a735c;font-size:12.5px;letter-spacing:.14em;
  text-transform:uppercase}
/* the person named under an object is a way into their gallery, so it has to look like one.
   Underlined rather than coloured: the credit line sits on a warm panel where our gold fails
   contrast at this size. */
.wf-who{border:0;background:none;padding:0;font:inherit;color:inherit;cursor:pointer;
  text-decoration:underline;text-decoration-thickness:1px;text-underline-offset:2px;
  text-decoration-color:rgba(74,53,43,.42)}
.wf-who:hover,.wf-who:focus-visible{color:#8a6200;text-decoration-color:currentColor}
/* who you are standing with, at the door of their gallery. Their own words from their profile */
.room-who-wrap{min-width:0}
#room-who{display:flex;align-items:baseline;gap:10px;margin-top:2px}
#room-who[hidden]{display:none}
#room-line{color:#5d4c3c;font-size:13.5px;line-height:1.4;overflow:hidden;flex:1 1 auto;
  display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;min-width:0}
/* three lines, because one volunteer's own opening sentence runs to 169 characters and
   cutting somebody's sentence in half to save a few pixels is not a trade worth making */
#room-prof{flex:0 0 auto;color:#8a6200;font-size:13px;white-space:nowrap}
@media(max-width:900px){#room-line{display:none}}
@media(max-width:760px){#room-who{gap:8px;margin-top:1px}#room-prof{font-size:12px}}
body.in-room #walk-scroll,body.in-room #track-switch,body.in-room #rotate-cue,
body.in-room #scan-entry,body.in-room #nura-bubble,body.in-room #nura-dot{display:none}
body.in-room{overflow:hidden}
body.in-room header.site{display:none}
body.in-room:not(.room-focus) #walk-label{display:none}
body.in-room #vr-button,body.in-room #saved-chip{display:none}
/* ?embed=1: the Collection living inside somebody else's article. The site around it goes,
   so the frame holds the object and nothing that would carry a reader out of their page. */
#embed-out{display:none}
body.embed header.site,body.embed footer.site,body.embed #mobnav,
body.embed #scan-entry{display:none!important}
body.embed{overscroll-behavior:contain}          /* the frame must not scroll the article */
body.embed #embed-out{display:block;position:fixed;bottom:12px;inset-inline-end:12px;z-index:8;
  background:rgba(253,248,240,.94);border:1px solid rgba(74,53,43,.18);border-radius:999px;
  padding:7px 14px;font-size:12.5px;color:#8a6200;text-decoration:none;
  box-shadow:0 6px 18px rgba(60,40,26,.12)}
body.embed #embed-out:hover{background:#fff;color:#4a3527}
/* the side arrows are the way through the collection in a frame, where scrolling belongs to
   the article, so they stay on a phone too */
body.embed #wf-prev,body.embed #wf-next{display:flex!important}
/* one voice at a time on a phone: while Nura is talking, nothing else lands on the screen */
@media(max-width:760px){body.nura-talking #vol-cameo,body.nura-talking #scroll-cue,body.nura-talking #badge-toast{display:none!important}}
#walk-stage.can-pick{cursor:pointer}
#room-hint{font-size:12.5px;color:#8a735c;margin-inline-start:auto;text-align:end;max-width:280px}
@media(max-width:760px){#room-hint{display:none}}
@media(max-width:760px){#room-bar{padding:10px 14px}#room-bar h2{font-size:17px}
  #room-count{display:none}}

/* the share sheet: the picture, the caption, and where it can go */
#share-sheet{position:fixed;inset:0;z-index:9;background:rgba(28,20,14,.72);display:flex;
  align-items:center;justify-content:center;padding:26px}
#share-sheet[hidden]{display:none}
.ss-card{position:relative;background:#fdf9f2;border-radius:12px;padding:24px;
  width:min(720px,100%);max-height:90vh;overflow-y:auto;
  box-shadow:0 30px 80px rgba(30,18,8,.45)}
#ss-close{position:absolute;top:10px;inset-inline-end:12px;border:0;background:none;
  color:#a3907a;font-size:24px;line-height:1;cursor:pointer}
#ss-close:hover{color:#4a3527}
.ss-head h3{font-family:var(--serif);font-size:26px;font-weight:400;color:#2e2118;margin:6px 0 4px}
.ss-sub{margin:0 0 18px;color:#7d6a58;font-size:14px}
.ss-body{display:grid;grid-template-columns:240px 1fr;gap:24px;align-items:start}
#ss-preview{width:100%;aspect-ratio:1;object-fit:cover;border-radius:10px;background:#efe6d6;
  border:1px solid rgba(74,53,43,.14);display:block}
.ss-mini{display:block;width:100%;margin-top:10px;border:1px solid rgba(74,53,43,.22);background:#fff;
  color:#4a3527;border-radius:999px;padding:9px 12px;font:inherit;font-size:13px;cursor:pointer}
.ss-mini:hover{background:#4a3527;color:#fdf8f0}
.ss-lab{display:block;font-size:12px;letter-spacing:.14em;text-transform:uppercase;color:#a35f3f;font-weight:700;margin-bottom:6px}
.ss-lab span{text-transform:none;letter-spacing:0;font-weight:400;color:#8a735c;margin-inline-start:6px}
#ss-caption{display:block;width:100%;box-sizing:border-box;resize:vertical;font:inherit;font-size:14px;line-height:1.5;
  color:#3a2b20;background:rgba(74,53,43,.05);border:1px solid rgba(74,53,43,.14);border-radius:10px;padding:11px 13px;margin:0 0 16px}
#ss-caption:focus{outline:2px solid var(--gold);outline-offset:1px}
.ss-nets{display:flex;flex-wrap:wrap;gap:6px 4px}
.ss-net{display:flex;flex-direction:column;align-items:center;gap:6px;width:84px;padding:8px 4px;border:0;background:none;
  color:#4a3527;font:inherit;font-size:12.5px;cursor:pointer;text-decoration:none;border-radius:12px}
.ss-net[hidden]{display:none}
.ss-ic{width:50px;height:50px;border-radius:50%;display:flex;align-items:center;justify-content:center;
  background:#fff;border:1px solid rgba(74,53,43,.2);transition:.15s}
.ss-ic svg{width:22px;height:22px;fill:#4a3527}
.ss-net:hover .ss-ic,.ss-net:focus-visible .ss-ic{background:#4a3527;border-color:#4a3527}
.ss-net:hover .ss-ic svg,.ss-net:focus-visible .ss-ic svg{fill:#fdf8f0}
.ss-net[data-net="native"] .ss-ic{background:var(--gold);border-color:var(--gold)}
.ss-net[data-net="native"] .ss-ic svg{fill:#241a10}
.ss-note{font-size:13px;color:#8a735c;line-height:1.5;margin:10px 0 0;min-height:1.5em}
@media(max-width:620px){.ss-body{grid-template-columns:1fr;gap:16px}.ss-left{display:flex;gap:12px;align-items:center}
  #ss-preview{width:104px;height:104px;flex:0 0 auto}.ss-mini{width:auto;margin:0}
  .ss-card{padding:18px;border-radius:16px 16px 0 0;align-self:flex-end;max-height:94vh}
  #share-sheet{padding:0;align-items:flex-end}.ss-nets{display:grid;grid-template-columns:repeat(4,1fr);gap:10px 0}.ss-net{width:auto}.ss-ic{width:46px;height:46px}}

/* the volunteer who worked on this object, introduced once each */
#vol-cameo{position:fixed;inset-inline-end:26px;bottom:34px;z-index:6;display:flex;gap:12px;
  align-items:center;width:min(300px,80vw);background:rgba(253,249,242,.97);
  border:1px solid rgba(74,53,43,.16);border-radius:14px;padding:13px 15px;
  box-shadow:0 16px 40px rgba(60,40,26,.2);animation:vcin .5s ease}
#vol-cameo[hidden]{display:none}
@keyframes vcin{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
#vc-photo{width:52px;height:52px;border-radius:50%;object-fit:cover;flex:0 0 auto;
  background:#e6dbc6;border:2px solid var(--gold)}
#vc-line{margin:0;font-size:14px;line-height:1.4;color:#2e2118;font-family:var(--serif)}
#vc-who{display:block;font-size:12px;color:#8a735c;font-weight:600;margin-top:2px}
.vc-room{display:block;margin-top:9px;border:0;background:var(--gold);color:#241a10;
  border-radius:999px;padding:8px 14px;font:inherit;font-size:12.5px;font-weight:700;
  cursor:pointer;width:fit-content}
.vc-room:hover{filter:brightness(.94)}
.vc-room[hidden]{display:none}
#vc-link{display:inline-block;margin-top:8px;font-size:12px;color:#8a735c;font-weight:600;
  text-decoration:none;border-bottom:1px solid rgba(138,115,92,.4)}
#vc-link:after{content:" \2197"}
#vc-link:hover{color:#4a3527;border-bottom-color:#4a3527}
#vc-close{position:absolute;top:5px;inset-inline-end:8px;border:0;background:none;color:#a3907a;
  font-size:18px;line-height:1;cursor:pointer}
#vc-close:hover{color:#4a3527}
body.walk-fallback #vol-cameo,body.demoing #vol-cameo{display:none}
body.demoing #walk-label,body.demoing #saved-chip,body.demoing #more-toggle,body.demoing #more-sheet,
body.demoing #track-switch,body.demoing #nura-bubble,body.demoing #nura-dot,body.demoing #rotate-cue{display:none}
@media(max-width:760px){#vol-cameo{inset-inline-end:14px;bottom:92px;width:min(280px,88vw)}}
@media(max-width:760px){#scan-entry{top:78px;inset-inline-start:12px;
  padding:7px 12px;font-size:12.5px}}
#saved-chip:hover{background:#fff}
body.walk-fallback #saved-chip,body.walk-fallback #saved-tray{display:none}
#saved-tray{position:fixed;top:146px;inset-inline-end:26px;z-index:6;width:min(320px,86vw);
  background:rgba(253,249,242,.98);border:1px solid rgba(74,53,43,.16);border-radius:10px;
  box-shadow:0 22px 56px rgba(60,40,26,.2);padding:14px}
#saved-tray[hidden]{display:none}
.st-head{display:flex;align-items:center;justify-content:space-between;margin-bottom:10px}
.st-head h3{font-family:var(--serif);font-size:19px;font-weight:400;color:#2e2118;margin:0}
.st-prog{margin:-4px 0 10px;font-size:12.5px;color:#8a735c}.st-prog[hidden]{display:none}
#saved-close{border:0;background:none;color:#a3907a;font-size:21px;line-height:1;cursor:pointer}
#saved-close:hover{color:#4a3527}
#saved-list{max-height:46vh;overflow-y:auto;display:grid;gap:8px}
#saved-list .si{display:flex;gap:10px;align-items:center;border:0;background:none;padding:6px;
  border-radius:6px;cursor:pointer;text-align:start;width:100%;font:inherit}
#saved-list .si:hover{background:rgba(163,95,63,.08)}
#saved-list .si img{width:46px;height:46px;object-fit:cover;border-radius:4px;flex:0 0 auto;
  background:#e6dbc6}
#saved-list .si b{display:block;font-weight:600;font-size:13.5px;color:#2e2118;line-height:1.3}
#saved-list .si span{display:block;font-size:11.5px;color:#8a735c;margin-top:2px}
#saved-list p{font-size:13px;color:#8a735c;margin:6px 2px}
.st-tabs{display:flex;gap:6px;margin-bottom:10px}
.st-tab{flex:1;border:1px solid rgba(74,53,43,.18);background:none;color:#7d6a58;
  border-radius:999px;padding:6px 10px;font:inherit;font-size:12.5px;cursor:pointer}
.st-tab.on{background:#4a3527;color:#fdf8f0;border-color:#4a3527}
#badge-list{display:grid;gap:8px;max-height:46vh;overflow-y:auto}
#badge-list[hidden]{display:none}
.bd{display:flex;gap:10px;align-items:flex-start;padding:8px;border-radius:6px;
  background:rgba(163,95,63,.05)}
.bd.locked{opacity:.5;background:none}
.bd .bi{flex:0 0 auto;width:34px;height:34px;border-radius:50%;display:flex;align-items:center;
  justify-content:center;font-size:17px;background:var(--gold);color:#241a10}
.bd.locked .bi{background:rgba(74,53,43,.12);color:#8a735c}
.bd b{display:block;font-size:13.5px;color:#2e2118}
.bd span{display:block;font-size:11.5px;color:#8a735c;margin-top:2px}
#badge-toast{position:fixed;left:50%;bottom:34px;transform:translateX(-50%);
  z-index:7;display:flex;align-items:center;gap:12px;background:rgba(46,33,24,.96);
  color:#fdf8f0;border-radius:12px;padding:13px 16px;box-shadow:0 18px 44px rgba(40,26,14,.35)}
#badge-toast[hidden]{display:none}
#badge-toast .bt-icon{width:34px;height:34px;border-radius:50%;background:var(--gold);
  color:#241a10;display:flex;align-items:center;justify-content:center;font-size:18px}
#badge-toast b{font-size:11px;letter-spacing:.16em;text-transform:uppercase;color:var(--gold)}
#badge-toast p{margin:2px 0 0;font-size:14.5px;font-family:var(--serif)}
#badge-toast .wf-btn{background:none;border-color:rgba(253,248,240,.35);color:#fdf8f0;
  padding:7px 14px;font-size:12.5px;white-space:nowrap}
#badge-toast .wf-btn:hover{background:var(--gold);border-color:var(--gold);color:#241a10}
#bt-close{border:0;background:none;color:rgba(253,248,240,.6);font-size:19px;cursor:pointer}
.st-foot{display:flex;gap:8px;margin-top:12px}
.st-foot .wf-btn{flex:1;padding:9px 10px;font-size:13px}
@media(max-width:760px){
  #saved-chip{top:78px;inset-inline-end:12px;padding:7px 12px;font-size:12.5px}
  #saved-tray{top:126px;inset-inline-end:12px}}

/* Nura stays quiet: a pulsing dot says she has something, the bubble opens on click */
#nura-dot{position:fixed;z-index:5;transform:translate(-50%,-50%);width:26px;height:26px;
  border-radius:50%;border:0;padding:0;cursor:pointer;background:transparent;opacity:0;
  transition:opacity .4s;pointer-events:none}
#nura-dot.in{opacity:1;pointer-events:auto}
#nura-dot span{display:block;width:11px;height:11px;margin:7px;border-radius:50%;
  background:var(--gold);box-shadow:0 0 0 0 rgba(255,205,5,.65);animation:ndot 1.9s infinite}
@keyframes ndot{0%{box-shadow:0 0 0 0 rgba(255,205,5,.6)}
  70%{box-shadow:0 0 0 13px rgba(255,205,5,0)}100%{box-shadow:0 0 0 0 rgba(255,205,5,0)}}
#nura-bubble{position:fixed;z-index:5;transform:translate(-50%,-100%);width:min(340px,76vw);
  background:rgba(253,249,242,.97);border:1px solid rgba(74,53,43,.16);border-radius:16px;
  padding:14px 16px 12px;box-shadow:0 16px 40px rgba(60,40,26,.2)}
#nura-bubble[hidden]{display:none}
#nura-bubble:after{content:"";position:absolute;bottom:-7px;left:var(--tail,30px);width:13px;
  height:13px;background:inherit;border-inline-end:1px solid rgba(74,53,43,.16);
  border-bottom:1px solid rgba(74,53,43,.16);transform:rotate(45deg)}
#nura-close{position:absolute;top:6px;inset-inline-end:8px;border:0;background:none;
  color:#a3907a;font-size:19px;line-height:1;cursor:pointer;padding:2px 4px}
#nura-close:hover{color:#4a3527}
#nura-text{margin:0 22px 0 0;font-size:17px;line-height:1.45;color:#241a10;
  font-family:var(--serif);overflow-wrap:anywhere;hyphens:auto}
#nura-long{margin-top:9px;font-size:13px;line-height:1.55;color:#5d4c3c;
  border-top:1px solid rgba(74,53,43,.12);padding-top:9px}
#nura-long[hidden]{display:none}
.nb-row{display:flex;align-items:center;gap:8px;margin-top:11px}
.nb-more{flex:1;border:1px solid rgba(74,53,43,.22);background:#fff;color:#4a3527;
  border-radius:999px;padding:7px 12px;font:inherit;font-size:12.5px;cursor:pointer}
.nb-more:hover{background:#4a3527;color:#fdf8f0;border-color:#4a3527}
.nb-speak{flex:0 0 auto;width:30px;height:30px;border-radius:50%;cursor:pointer;
  border:1px solid rgba(74,53,43,.22);background:#fff;color:#7d6a58;display:flex;
  align-items:center;justify-content:center;padding:0}
.nb-speak svg{width:15px;height:15px;fill:currentColor}
.nb-speak:hover,.nb-speak.on{background:var(--gold);border-color:var(--gold);color:#241a10}
body.walk-fallback #nura-bubble,body.walk-fallback #nura-dot{display:none}
@media(max-width:760px){#nura-text{font-size:15px}}

#walk-scroll{position:relative;z-index:2;pointer-events:none}
#walk-scroll a,#walk-scroll .wcard,#walk-scroll .room-open{pointer-events:auto}
.wst{height:105vh;height:105dvh}
#scan-panel{position:fixed;inset-inline-start:34px;top:50%;transform:translateY(-50%);z-index:6;
  max-width:min(400px,calc(100vw - 68px))}
#scan-panel[hidden]{display:none}
#scan-panel .wcard{animation:vcin .5s ease}
/* the demo takes the stage: the object label and the cues step aside */
body.demoing #walk-label,body.demoing #saved-chip,body.demoing #rotate-cue,
body.demoing #nura-bubble,body.demoing #nura-dot{opacity:0;pointer-events:none;
  transition:opacity .4s}
.wsr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.wst-intro,.wst-end{min-height:100vh;min-height:100dvh;display:flex;align-items:center;
  justify-content:center;padding:80px 26px;text-align:center}
.warea{height:68vh;height:68dvh;display:flex;align-items:center;justify-content:center;
  text-align:center;padding:0 26px}
.warea>div{opacity:0;transform:translateY(14px);transition:opacity .7s,transform .7s;
  background:rgba(253,248,240,.78);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);
  padding:22px 34px 20px;border-radius:20px;box-shadow:0 12px 40px rgba(60,40,26,.08);max-width:min(640px,88vw)}
.warea.on>div{opacity:1;transform:none}
.warea h2{font-family:var(--serif);font-size:clamp(28px,4.4vw,48px);color:#2e2118;font-weight:400;
  margin:9px 0 5px;line-height:1.08}
.warea .wn{color:#8a735c;font-size:12px;letter-spacing:.16em;text-transform:uppercase}
.wch{color:#a35f3f;font-size:11.5px;letter-spacing:.22em;text-transform:uppercase;font-weight:700}
.wcard{max-width:392px;background:rgba(253,249,242,.92);backdrop-filter:blur(10px);
  border:1px solid rgba(74,53,43,.12);border-radius:4px;padding:22px 24px 20px;
  box-shadow:0 20px 56px rgba(60,40,26,.14)}
.wcard.wide{max-width:640px;padding:34px 34px 32px}
.wcard h1{font-family:var(--serif);font-size:clamp(40px,6vw,68px);color:#2e2118;margin:14px 0 18px;
  line-height:1.04;font-weight:400}
.wcard h2{font-family:var(--serif);font-size:clamp(26px,3.3vw,36px);color:#2e2118;margin:0 0 12px;
  line-height:1.14;font-weight:400}
.wcard p{color:#463628;font-size:16px;line-height:1.7}
.wcard p.lead{font-size:18.5px;color:#3a2c20}
.wcard p.tiny{font-size:13px;color:#7d6a58;line-height:1.55;margin-top:10px}
/* the experience is live from the first frame: no gate, no landing page */
#track-switch{position:fixed;top:96px;left:50%;transform:translateX(-50%);z-index:5;
  display:flex;gap:4px;background:rgba(253,248,240,.9);border:1px solid rgba(74,53,43,.16);
  border-radius:999px;padding:4px;box-shadow:0 8px 22px rgba(60,40,26,.1)}
.tsw{border:0;background:none;color:#7d6a58;border-radius:999px;padding:8px 16px;font:inherit;
  font-size:13px;cursor:pointer;display:flex;gap:7px;align-items:center;white-space:nowrap}
.tsw b{color:#a35f3f;font-weight:700}
.tsw.on{background:#4a3527;color:#fdf8f0}
.tsw.on b{color:var(--gold)}
body.walk-fallback #track-switch,body.demoing #track-switch,body.in-xr #track-switch{display:none}
/* phones: one row of icons at the top, the switch alone beneath it, a compact label, and
   the object higher and larger with Nura tucked top right (see homeCamera in walk.js) */
@media(max-width:760px){
  body #scan-entry{top:78px;inset-inline-start:12px;width:38px;height:38px;padding:0;justify-content:center;font-size:0;gap:0}
  body #scan-entry svg{width:17px;height:17px}
  body #map-toggle{top:78px;inset-inline-end:auto;inset-inline-start:58px;width:38px;height:38px;padding:0;justify-content:center;font-size:0;gap:0}
  body #map-toggle svg{width:16px;height:16px}
  body #sound-toggle{top:80px;inset-inline-end:auto;inset-inline-start:104px;width:34px;height:34px}
  body #saved-chip{top:78px;inset-inline-end:12px;padding:7px 11px;font-size:12.5px}
  body #track-switch{top:128px;left:50%;transform:translateX(-50%);font-size:12px;padding:3px}
  .tsw{padding:7px 11px;font-size:11.5px}
  .wf-panel{inset-inline-start:14px;inset-inline-end:14px;bottom:calc(12px + env(safe-area-inset-bottom));max-width:none}
  .wf-panel #wf-id{font-size:10.5px;letter-spacing:.12em}
  .wf-panel #wf-title{font-size:23px;line-height:1.1;margin:2px 0 3px}
  .wf-panel .wf-by{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin:0 0 9px;font-size:12.5px}
  .wf-panel .wf-stats{margin:-4px 0 8px}
  .wf-btn{padding:8px 12px;font-size:12.5px}
  .wf-btn.gold{padding:8px 14px}
  .wf-row{gap:7px}
  .wf-map-txt{display:none}.wf-map{padding:3px}.wf-map-tile{width:44px;height:38px}
  #rotate-cue{transform:translate(-50%,-50%) scale(.8)}
  /* the scan card becomes a short sheet at the bottom, so Nura's circle stays in view */
  body #scan-panel{inset-inline:0;top:auto;bottom:0;transform:none;max-width:none}
  body #scan-panel .wcard{border-radius:18px 18px 0 0;padding:14px 18px 16px;max-height:38vh;overflow:auto}
  body #scan-panel h2{font-size:20px;margin:2px 0 6px}
  body #scan-panel p{font-size:13.5px;line-height:1.45;margin:0 0 8px}
  body #scan-panel p.tiny{display:none}
  body #scan-panel .btn{padding:8px 14px;font-size:13px}
  /* phones: the object first. Four top buttons fold into one, the label keeps three actions.
     The track switch stays out on its own: half the Collection is the volunteer-made models,
     and folded into the "more" sheet nobody on a phone ever found them. */
  body #scan-entry,body #map-toggle,body #sound-toggle{display:none}
  body #track-switch{display:flex;top:78px;bottom:auto;left:50%;
    transform:translateX(-50%);z-index:6;padding:3px}
  /* only the track you are not on: one pill saying where it takes you, which is all the room
     a phone has between the menu button and the saved count */
  body .tsw.on{display:none}
  .tsw{padding:8px 12px;font-size:11.5px}
  body #more-toggle{display:flex}
  body #wf-map{display:none}   /* the AR button stays in the row on phones: under the dots nobody found it */
  .wf-row2{margin-top:2px}
  body #vol-cameo{top:182px;bottom:auto;inset-inline-start:12px;inset-inline-end:12px;width:auto;
    padding:8px 12px;gap:10px;align-items:center;border-radius:14px}
  body #vol-cameo img{width:38px;height:38px}
  body #vol-cameo p{font-size:13.5px;margin:0}
  body #vol-cameo b{display:block;font-size:11.5px;margin-top:1px}
  body #vc-link{display:none}
  body #vol-cameo .vc-room{margin:2px 0 0;font-size:12.5px}
  .warea>div{padding:16px 20px 14px}
  /* the object's label is a sheet across the bottom here, so a story block centred in the screen
     landed right on top of it. Sit the story above the sheet and let the section grow instead. */
  .warea{height:auto;min-height:68dvh;align-items:flex-start;
    padding-top:calc(96px + env(safe-area-inset-top,0px));
    padding-bottom:calc(252px + env(safe-area-inset-bottom,0px))}
}

/* the label stays put; only its text changes as you scroll */
#walk-label{position:fixed;inset:0;z-index:4;pointer-events:none}
#walk-label>*{pointer-events:auto}
.wf-round{position:fixed;top:50%;transform:translateY(-50%);width:44px;height:44px;
  border-radius:50%;border:1px solid rgba(74,53,43,.2);background:rgba(253,248,240,.86);
  color:#4a3527;font-size:22px;line-height:1;cursor:pointer;display:flex;align-items:center;
  justify-content:center;transition:.2s}
.wf-round:hover{background:#4a3527;color:#fdf8f0;border-color:#4a3527}
.wf-l{inset-inline-start:26px}
.wf-r{inset-inline-end:26px}
.wf-panel{position:fixed;z-index:5;inset-inline-start:34px;bottom:34px;max-width:min(430px,calc(100vw - 68px))}
.wf-id{color:#8a735c;font-size:11px;letter-spacing:.14em;text-transform:uppercase}
#walk-label h2{font-family:var(--serif);font-size:clamp(26px,3.6vw,40px);color:#2e2118;
  font-weight:400;margin:7px 0 15px;line-height:1.1}
.wf-row{display:flex;gap:9px;align-items:center;flex-wrap:wrap}
.wf-row2{margin-top:9px}
.wf-btn{border:1px solid rgba(74,53,43,.28);background:rgba(253,248,240,.88);color:#4a3527;
  border-radius:999px;padding:9px 16px;font:inherit;font-size:13.5px;cursor:pointer;transition:.2s}
.wf-btn:hover{background:#fff}
.wf-btn.on{border-color:#a35f3f;color:#a35f3f}
.wf-btn.solid{background:#4a3527;color:#fdf8f0;border-color:#4a3527}
.wf-btn.solid:hover{background:#2e2118}
.wf-link{color:#a35f3f;text-decoration:none;font-size:13.5px;font-weight:700;
  border-bottom:1px solid rgba(163,95,63,.4);padding-bottom:2px}
.wf-btn.icon{width:40px;height:40px;padding:0;display:flex;align-items:center;
  justify-content:center;border-radius:50%}
.wf-btn.icon svg{width:17px;height:17px;fill:currentColor}
.wf-btn.gold{background:var(--gold);border-color:var(--gold);color:#241a10;font-weight:700;
  text-decoration:none}
.wf-btn.gold:hover{background:var(--gold-dark);border-color:var(--gold-dark)}
.wf-by{color:#7d6a58;font-size:13px;margin:-8px 0 14px}

/* the rotate affordance stays put, it just dims once you have used it */
#walk-hint{display:flex;align-items:center;gap:8px}
#walk-hint svg{width:15px;height:15px;fill:currentColor}
#walk-hint.gone{opacity:.4}

/* what you saved, and how to get it back */
#saved-chip{position:fixed;top:96px;inset-inline-end:26px;z-index:5;display:flex;align-items:center;
  gap:7px;border:1px solid rgba(74,53,43,.2);background:rgba(253,248,240,.92);color:#4a3527;
  border-radius:999px;padding:9px 16px;font:inherit;font-size:13.5px;cursor:pointer;
  box-shadow:0 8px 22px rgba(60,40,26,.1)}
#saved-chip svg{width:15px;height:15px;fill:#a35f3f}
#saved-chip b{font-weight:700}
#saved-chip .sc-prog{color:#8a735c;font-size:12px}
#scan-entry{position:fixed;top:96px;inset-inline-start:26px;z-index:5;display:flex;
  align-items:center;gap:7px;border:1px solid rgba(74,53,43,.2);background:rgba(253,248,240,.92);
  color:#4a3527;border-radius:999px;padding:9px 16px;font:inherit;font-size:13.5px;cursor:pointer;
  box-shadow:0 8px 22px rgba(60,40,26,.1)}
#scan-entry svg{width:15px;height:15px;fill:#a35f3f}
#scan-entry:hover{background:#4a3527;color:#fdf8f0;border-color:#4a3527}
#scan-entry:hover svg{fill:var(--gold)}
body.walk-fallback #scan-entry,body.demoing #scan-entry{display:none}
.nb-offer{background:var(--gold);border-color:var(--gold);color:#241a10;font-weight:700}
/* the volunteer who worked on this object, introduced once each */
#vol-cameo{position:fixed;inset-inline-end:26px;bottom:34px;z-index:6;display:flex;gap:12px;
  align-items:center;width:min(300px,80vw);background:rgba(253,249,242,.97);
  border:1px solid rgba(74,53,43,.16);border-radius:14px;padding:13px 15px;
  box-shadow:0 16px 40px rgba(60,40,26,.2);animation:vcin .5s ease}
#vol-cameo[hidden]{display:none}
@keyframes vcin{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
#vc-photo{width:52px;height:52px;border-radius:50%;object-fit:cover;flex:0 0 auto;
  background:#e6dbc6;border:2px solid var(--gold)}
#vc-line{margin:0;font-size:14px;line-height:1.4;color:#2e2118;font-family:var(--serif)}
#vc-who{display:block;font-size:12px;color:#8a735c;font-weight:600;margin-top:2px}
#vc-link{display:inline-block;margin-top:4px;font-size:12.5px;color:#a35f3f;font-weight:700;
  text-decoration:none;border-bottom:1px solid rgba(163,95,63,.4)}
#vc-close{position:absolute;top:5px;inset-inline-end:8px;border:0;background:none;color:#a3907a;
  font-size:18px;line-height:1;cursor:pointer}
#vc-close:hover{color:#4a3527}
body.walk-fallback #vol-cameo,body.demoing #vol-cameo{display:none}
body.demoing #walk-label,body.demoing #saved-chip,body.demoing #more-toggle,body.demoing #more-sheet,
body.demoing #track-switch,body.demoing #nura-bubble,body.demoing #nura-dot,body.demoing #rotate-cue{display:none}
@media(max-width:760px){#vol-cameo{inset-inline-end:14px;bottom:92px;width:min(280px,88vw)}}
@media(max-width:760px){#scan-entry{top:78px;inset-inline-start:12px;
  padding:7px 12px;font-size:12.5px}}
#saved-chip:hover{background:#fff}
body.walk-fallback #saved-chip,body.walk-fallback #saved-tray{display:none}
#saved-tray{position:fixed;top:146px;inset-inline-end:26px;z-index:6;width:min(320px,86vw);
  background:rgba(253,249,242,.98);border:1px solid rgba(74,53,43,.16);border-radius:10px;
  box-shadow:0 22px 56px rgba(60,40,26,.2);padding:14px}
#saved-tray[hidden]{display:none}
.st-head{display:flex;align-items:center;justify-content:space-between;margin-bottom:10px}
.st-head h3{font-family:var(--serif);font-size:19px;font-weight:400;color:#2e2118;margin:0}
#saved-close{border:0;background:none;color:#a3907a;font-size:21px;line-height:1;cursor:pointer}
#saved-close:hover{color:#4a3527}
#saved-list{max-height:46vh;overflow-y:auto;display:grid;gap:8px}
#saved-list .si{display:flex;gap:10px;align-items:center;border:0;background:none;padding:6px;
  border-radius:6px;cursor:pointer;text-align:start;width:100%;font:inherit}
#saved-list .si:hover{background:rgba(163,95,63,.08)}
#saved-list .si img{width:46px;height:46px;object-fit:cover;border-radius:4px;flex:0 0 auto;
  background:#e6dbc6}
#saved-list .si b{display:block;font-weight:600;font-size:13.5px;color:#2e2118;line-height:1.3}
#saved-list .si span{display:block;font-size:11.5px;color:#8a735c;margin-top:2px}
#saved-list p{font-size:13px;color:#8a735c;margin:6px 2px}
.st-tabs{display:flex;gap:6px;margin-bottom:10px}
.st-tab{flex:1;border:1px solid rgba(74,53,43,.18);background:none;color:#7d6a58;
  border-radius:999px;padding:6px 10px;font:inherit;font-size:12.5px;cursor:pointer}
.st-tab.on{background:#4a3527;color:#fdf8f0;border-color:#4a3527}
#badge-list{display:grid;gap:8px;max-height:46vh;overflow-y:auto}
#badge-list[hidden]{display:none}
.bd{display:flex;gap:10px;align-items:flex-start;padding:8px;border-radius:6px;
  background:rgba(163,95,63,.05)}
.bd.locked{opacity:.5;background:none}
.bd .bi{flex:0 0 auto;width:34px;height:34px;border-radius:50%;display:flex;align-items:center;
  justify-content:center;font-size:17px;background:var(--gold);color:#241a10}
.bd.locked .bi{background:rgba(74,53,43,.12);color:#8a735c}
.bd b{display:block;font-size:13.5px;color:#2e2118}
.bd span{display:block;font-size:11.5px;color:#8a735c;margin-top:2px}
#badge-toast{position:fixed;left:50%;bottom:34px;transform:translateX(-50%);
  z-index:7;display:flex;align-items:center;gap:12px;background:rgba(46,33,24,.96);
  color:#fdf8f0;border-radius:12px;padding:13px 16px;box-shadow:0 18px 44px rgba(40,26,14,.35)}
#badge-toast[hidden]{display:none}
#badge-toast .bt-icon{width:34px;height:34px;border-radius:50%;background:var(--gold);
  color:#241a10;display:flex;align-items:center;justify-content:center;font-size:18px}
#badge-toast b{font-size:11px;letter-spacing:.16em;text-transform:uppercase;color:var(--gold)}
#badge-toast p{margin:2px 0 0;font-size:14.5px;font-family:var(--serif)}
#badge-toast .wf-btn{background:none;border-color:rgba(253,248,240,.35);color:#fdf8f0;
  padding:7px 14px;font-size:12.5px}
#badge-toast .wf-btn:hover{background:var(--gold);border-color:var(--gold);color:#241a10}
#bt-close{border:0;background:none;color:rgba(253,248,240,.6);font-size:19px;cursor:pointer}
.st-foot{display:flex;gap:8px;margin-top:12px}
.st-foot .wf-btn{flex:1;padding:9px 10px;font-size:13px}
@media(max-width:760px){
  #saved-chip{top:78px;inset-inline-end:12px;padding:7px 12px;font-size:12.5px}
  #saved-tray{top:126px;inset-inline-end:12px}}

/* Nura stays quiet: a pulsing dot says she has something, the bubble opens on click */
#nura-dot{position:fixed;z-index:5;transform:translate(-50%,-50%);width:26px;height:26px;
  border-radius:50%;border:0;padding:0;cursor:pointer;background:transparent;opacity:0;
  transition:opacity .4s;pointer-events:none}
#nura-dot.in{opacity:1;pointer-events:auto}
#nura-dot span{display:block;width:11px;height:11px;margin:7px;border-radius:50%;
  background:var(--gold);box-shadow:0 0 0 0 rgba(255,205,5,.65);animation:ndot 1.9s infinite}
@keyframes ndot{0%{box-shadow:0 0 0 0 rgba(255,205,5,.6)}
  70%{box-shadow:0 0 0 13px rgba(255,205,5,0)}100%{box-shadow:0 0 0 0 rgba(255,205,5,0)}}
#nura-bubble{position:fixed;z-index:5;transform:translate(-50%,-100%);width:min(340px,76vw);
  background:rgba(253,249,242,.97);border:1px solid rgba(74,53,43,.16);border-radius:16px;
  padding:14px 16px 12px;box-shadow:0 16px 40px rgba(60,40,26,.2)}
#nura-bubble[hidden]{display:none}
#nura-bubble:after{content:"";position:absolute;bottom:-7px;left:var(--tail,30px);width:13px;
  height:13px;background:inherit;border-inline-end:1px solid rgba(74,53,43,.16);
  border-bottom:1px solid rgba(74,53,43,.16);transform:rotate(45deg)}
#nura-close{position:absolute;top:6px;inset-inline-end:8px;border:0;background:none;
  color:#a3907a;font-size:19px;line-height:1;cursor:pointer;padding:2px 4px}
#nura-close:hover{color:#4a3527}
#nura-text{margin:0 22px 0 0;font-size:17px;line-height:1.45;color:#241a10;
  font-family:var(--serif);overflow-wrap:anywhere;hyphens:auto}
#nura-long{margin-top:9px;font-size:13px;line-height:1.55;color:#5d4c3c;
  border-top:1px solid rgba(74,53,43,.12);padding-top:9px}
#nura-long[hidden]{display:none}
.nb-row{display:flex;align-items:center;gap:8px;margin-top:11px}
.nb-more{flex:1;border:1px solid rgba(74,53,43,.22);background:#fff;color:#4a3527;
  border-radius:999px;padding:7px 12px;font:inherit;font-size:12.5px;cursor:pointer}
.nb-more:hover{background:#4a3527;color:#fdf8f0;border-color:#4a3527}
.nb-speak{flex:0 0 auto;width:30px;height:30px;border-radius:50%;cursor:pointer;
  border:1px solid rgba(74,53,43,.22);background:#fff;color:#7d6a58;display:flex;
  align-items:center;justify-content:center;padding:0}
.nb-speak svg{width:15px;height:15px;fill:currentColor}
.nb-speak:hover,.nb-speak.on{background:var(--gold);border-color:var(--gold);color:#241a10}
body.walk-fallback #nura-bubble,body.walk-fallback #nura-dot{display:none}
@media(max-width:760px){#nura-text{font-size:15px}}

#walk-scroll{position:relative;z-index:2;pointer-events:none}
#walk-scroll a,#walk-scroll .wcard,#walk-scroll .room-open{pointer-events:auto}
.wst{height:105vh;height:105dvh}
#scan-panel{position:fixed;inset-inline-start:34px;top:50%;transform:translateY(-50%);z-index:6;
  max-width:min(400px,calc(100vw - 68px))}
#scan-panel[hidden]{display:none}
#scan-panel .wcard{animation:vcin .5s ease}
/* the demo takes the stage: the object label and the cues step aside */
body.demoing #walk-label,body.demoing #saved-chip,body.demoing #rotate-cue,
body.demoing #nura-bubble,body.demoing #nura-dot{opacity:0;pointer-events:none;
  transition:opacity .4s}
.wsr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.wst-intro,.wst-end{min-height:100vh;min-height:100dvh;display:flex;align-items:center;
  justify-content:center;padding:80px 26px;text-align:center}
.warea{height:68vh;height:68dvh;display:flex;align-items:center;justify-content:center;
  text-align:center;padding:0 26px}
.warea>div{opacity:0;transform:translateY(14px);transition:opacity .7s,transform .7s;
  background:rgba(253,248,240,.78);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);
  padding:22px 34px 20px;border-radius:20px;box-shadow:0 12px 40px rgba(60,40,26,.08);max-width:min(640px,88vw)}
.warea.on>div{opacity:1;transform:none}
.warea h2{font-family:var(--serif);font-size:clamp(28px,4.4vw,48px);color:#2e2118;font-weight:400;
  margin:9px 0 5px;line-height:1.08}
.warea .wn{color:#8a735c;font-size:12px;letter-spacing:.16em;text-transform:uppercase}
.wch{color:#a35f3f;font-size:11.5px;letter-spacing:.22em;text-transform:uppercase;font-weight:700}
.wcard{max-width:392px;background:rgba(253,249,242,.92);backdrop-filter:blur(10px);
  border:1px solid rgba(74,53,43,.12);border-radius:4px;padding:22px 24px 20px;
  box-shadow:0 20px 56px rgba(60,40,26,.14)}
.wcard.wide{max-width:640px;padding:34px 34px 32px}
.wcard h1{font-family:var(--serif);font-size:clamp(40px,6vw,68px);color:#2e2118;margin:14px 0 18px;
  line-height:1.04;font-weight:400}
.wcard h2{font-family:var(--serif);font-size:clamp(26px,3.3vw,36px);color:#2e2118;margin:0 0 12px;
  line-height:1.14;font-weight:400}
.wcard p{color:#463628;font-size:16px;line-height:1.7}
.wcard p.lead{font-size:18.5px;color:#3a2c20}
.wcard p.tiny{font-size:13px;color:#7d6a58;line-height:1.55;margin-top:10px}
/* the stage starts dark and warms up once you are in */
.wmore{display:inline-block;color:#a35f3f;text-decoration:none;font-weight:700;font-size:14px;
  border-bottom:1px solid rgba(163,95,63,.4);padding-bottom:2px}
.wst-fallback{margin:0 auto;max-width:720px;padding:20px 0}
.wst-fallback iframe{width:100%;aspect-ratio:16/11;border:0;border-radius:4px;background:#000}
body.walk-fallback #walk-scroll{background:var(--paper);pointer-events:auto}
body.walk-fallback .wst{height:auto}
body.walk-fallback .wsr{position:static;width:auto;height:auto;clip:auto;
  font-family:var(--serif);font-size:20px;font-weight:400;padding:0 26px}
body.walk-fallback .warea{height:auto;padding:36px 26px}
body.walk-fallback .warea>div{opacity:1;transform:none}
@media(max-width:760px){
  .wf-panel{inset-inline-start:16px;bottom:20px;max-width:calc(100vw - 32px)}
  .wf-l{inset-inline-start:12px}.wf-r{inset-inline-end:12px}
  /* on a phone you scroll, so the side arrows only collide with the label */
  .wf-round{display:none}
  .wcard.wide{padding:26px 22px 24px}
}
@media(prefers-reduced-motion:reduce){.warea>div{transition:none;opacity:1;transform:none}}
/* Phones: the object's label is a sheet across the bottom, so a story block centred in the
   screen landed on top of it. Sit the story above the sheet and let the section grow. This
   comes last on purpose: the rules above are declared twice and the later copy wins. */
@media(max-width:760px){
  .warea{height:auto;min-height:68dvh;align-items:flex-start;
    padding-top:calc(96px + env(safe-area-inset-top,0px));
    padding-bottom:calc(252px + env(safe-area-inset-bottom,0px))}
}

/* ---- the scanning guide: one long document, reachable in pieces ----------------------
   Every panel is in the page whether the tabs work or not. Without JavaScript they simply
   stack, one after another, in the order of the document, so the guide still reads whole
   for a printout, a search engine or an assistant. */
.guide{margin-top:34px;scroll-margin-top:96px}  /* the header is sticky and was covering the tabs */
.gtabs{display:flex;gap:8px;overflow-x:auto;padding-bottom:12px;scrollbar-width:thin;
  border-bottom:1px solid var(--line, #e6e3dd);margin-bottom:8px;
  -webkit-overflow-scrolling:touch}
.gtab{flex:0 0 auto;font:inherit;font-size:14.5px;cursor:pointer;white-space:nowrap;
  border:1px solid rgba(74,53,43,.18);background:#fff;color:#4a3527;border-radius:999px;
  padding:9px 16px;transition:background .15s,color .15s,border-color .15s}
.gtab:hover{border-color:var(--gold-dark)}
.gtab[aria-selected="true"]{background:#241a10;border-color:#241a10;color:#fdf8f0}
.gtab:focus-visible{outline:2px solid var(--gold-dark);outline-offset:2px}
.guide[data-tabs] .gpanel{display:none}
.guide[data-tabs] .gpanel.on{display:block}
.gpanel{padding-top:10px}
.gpanel h2:first-child{margin-top:18px}
.gsteps{list-style:none;counter-reset:gstep;padding:0;margin:0}
.gsteps>li{counter-increment:gstep;position:relative;padding-inline-start:52px;
  padding-bottom:10px;margin-top:26px}
.gsteps>li:before{content:counter(gstep);position:absolute;inset-inline-start:0;top:2px;
  width:34px;height:34px;border-radius:50%;background:var(--gold);color:#241a10;
  font-family:var(--serif);font-size:17px;display:flex;align-items:center;justify-content:center}
.gsteps>li>h3{margin:4px 0 8px}
.gnote{background:#fdf6e6;border:1px solid rgba(185,143,0,.35);border-radius:12px;
  padding:14px 16px;margin-top:22px}
.gcheck{display:flex;gap:10px;align-items:flex-start;font-weight:400;margin:16px 0 4px;
  line-height:1.45}
.gcheck input{margin-top:4px;flex:0 0 auto}
@media(max-width:640px){
  .gtabs{margin-inline:-20px;padding-inline:20px}
  .gtab{font-size:14px;padding:8px 14px}
  .gsteps>li{padding-inline-start:44px}
  .gsteps>li:before{width:30px;height:30px;font-size:15px}
}
.gmove{display:flex;justify-content:space-between;gap:14px;margin-top:40px;padding-top:20px;
  border-top:1px solid var(--line,#e6e3dd)}
.gm{display:flex;flex-direction:column;gap:2px;text-decoration:none;max-width:47%;
  border:1px solid rgba(74,53,43,.18);border-radius:12px;padding:11px 16px;background:#fff}
.gm:hover{border-color:var(--gold-dark);background:#fdf9f2}
.gm span{font-size:11.5px;letter-spacing:.12em;text-transform:uppercase;color:var(--gray)}
.gm b{font-family:var(--serif);font-weight:400;font-size:16.5px;color:#241a10;line-height:1.2}
.gm.on{text-align:end;margin-inline-start:auto}
@media(max-width:640px){.gm{padding:10px 13px}.gm b{font-size:15px}}
@media print{.guide[data-tabs] .gpanel{display:block}.gtabs{display:none}.gmove{display:none}}
/* ---- submit a model: one form, three ways to send the thing ------------------------- */
@media(max-width:760px){
  body.heading-on #track-switch,body.heading-on #exp-views,body.heading-on #saved-chip,
  body.heading-on #sound-toggle{opacity:0;pointer-events:none;transition:opacity .3s}
  body #badge-toast{bottom:auto;top:176px;width:min(340px,calc(100vw - 28px))}
}
@media(min-width:761px) and (max-width:1100px){body #vol-cameo{bottom:auto;top:168px}}
body.has-vr #scroll-cue{bottom:96px}
body #walk-stage{touch-action:pan-y pinch-zoom}
#nura-bubble{left:50%;top:46%}
.nb-picks{display:flex;gap:8px;margin:10px 0 2px}
.nb-pick{flex:1;min-width:0;border:1px solid rgba(74,53,43,.18);background:#fff;border-radius:10px;padding:6px;
  font:inherit;font-size:11px;line-height:1.25;cursor:pointer;color:#4a3527;text-align:center}
.nb-pick img{width:100%;aspect-ratio:1;object-fit:cover;border-radius:6px;display:block;margin-bottom:5px;background:#f3ede2}
.nb-pick:hover,.nb-pick:focus-visible{border-color:#4a3527;outline:none}
body.classroom .wf-btn.gold,body.classroom .nb-offer[data-offer="donate"],body.classroom #vol-cameo{display:none}
.weekly-wrap{display:flex;gap:34px;align-items:center;max-width:900px;margin:0 auto}
.weekly-wrap img{width:180px;height:180px;object-fit:cover;border-radius:14px;background:#f3ede2;flex:0 0 auto}
@media(max-width:760px){.weekly-wrap{flex-direction:column;align-items:flex-start;gap:18px}}
table.impact{border-collapse:collapse;width:100%;font-size:15px}
table.impact th,table.impact td{text-align:left;padding:10px 12px;border-bottom:1px solid var(--mist);vertical-align:top}
table.impact th{font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--gray)}
table.impact td.n{font-family:var(--serif);font-size:24px;white-space:nowrap;font-variant-numeric:tabular-nums}
.tw{overflow-x:auto}
.ways{border:0;padding:0;margin:26px 0 6px}
.ways legend{font-weight:700;font-size:15px;padding:0;margin-bottom:10px}
.waybar{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px}
.way{font:inherit;font-size:14.5px;cursor:pointer;border:1px solid rgba(74,53,43,.18);
  background:#fff;color:#4a3527;border-radius:999px;padding:9px 16px}
.way:hover{border-color:var(--gold-dark)}
.way[aria-selected="true"]{background:#241a10;border-color:#241a10;color:#fdf8f0}
.way:focus-visible{outline:2px solid var(--gold-dark);outline-offset:2px}
.wayp{display:none}
.wayp.on{display:block}
/* the one question that decides which part of Explore a submission joins */
.kinds{margin-top:4px}
form.nice label.kpick{display:flex;gap:11px;align-items:flex-start;font-weight:400;
  border:1px solid var(--line,#e6e0d6);border-radius:12px;padding:13px 15px;margin:0 0 9px;
  cursor:pointer;background:#fff;transition:border-color .15s,background .15s}
.kpick:hover{border-color:var(--gold-dark)}
.kpick:has(input:checked){border-color:var(--gold-dark);background:#fdf6e6}
.kpick input{margin-top:4px;flex:0 0 auto;accent-color:var(--gold-dark)}
.kpick b{display:block;font-size:15.5px;font-weight:600}
.kpick small{display:block;color:var(--gray);font-size:13.5px;margin-top:2px;line-height:1.45}
#sm-wsrow{margin-top:12px}
#drop{border:2px dashed rgba(74,53,43,.3);border-radius:16px;background:#fdf9f2;cursor:pointer;
  padding:38px 20px;text-align:center;transition:border-color .15s,background .15s}
#drop:hover,#drop.over{border-color:var(--gold-dark);background:#fdf6e6}
#drop:focus-visible{outline:2px solid var(--gold-dark);outline-offset:3px}
#drop[hidden]{display:none}
.dz-big{margin:0;font-family:var(--serif);font-size:20px;color:#241a10}
.dz-small{margin:8px 0 0;font-size:14px;color:var(--gray)}
#drop-file{border:1px solid rgba(74,53,43,.18);border-radius:14px;padding:14px 16px;background:#fff}
.df-row{display:flex;align-items:center;gap:10px}
.df-row b{font-weight:500;overflow-wrap:anywhere}
.df-size{color:var(--gray);font-size:13.5px;white-space:nowrap;margin-inline-start:auto}
.df-x{border:0;background:none;color:#a3907a;font-size:20px;line-height:1;cursor:pointer;padding:0 2px}
.df-x:hover{color:#4a3527}
#df-bar{height:7px;border-radius:999px;background:#eee7dc;margin-top:12px;overflow:hidden}
#df-bar span{display:block;height:100%;width:0;background:var(--gold);transition:width .25s}
.df-say{margin:10px 0 0;font-size:14px;color:var(--gray);min-height:1.2em}
.df-say.bad{color:#a4442f}
.df-say.good{color:#1f7a54}
.df-note{margin:10px 0 0;font-size:13.5px;color:var(--gray)}
/* while the closing card is up, the object HUD gets out of its way */
body.at-end .wf-panel,body.at-end #track-switch,body.at-end #vol-cameo,body.at-end #saved-chip,
body.at-end #rotate-cue{opacity:0;pointer-events:none;transition:opacity .35s}
/* How many times this whole experience has been opened, at the top, the way a video shows
   its view count. Read live from the public counter, so it is the number right now. */
#exp-views{position:fixed;top:96px;inset-inline-end:26px;z-index:5;display:flex;
  align-items:baseline;gap:5px;background:rgba(253,248,240,.9);
  border:1px solid rgba(74,53,43,.16);border-radius:999px;padding:7px 14px;
  font-size:13px;color:#7d6a58;box-shadow:0 8px 22px rgba(60,40,26,.1);pointer-events:none}
#exp-views[hidden]{display:none}
#exp-views b{font-size:15px;color:#4a3527;font-weight:700;font-variant-numeric:tabular-nums}
body.in-xr #exp-views,body.in-room #exp-views,body.demoing #exp-views,
body.walk-fallback #exp-views,body.at-end #exp-views{opacity:0;pointer-events:none}
/* the loved chip moves down to sit under it */
body #saved-chip{top:146px}
#chip-row{display:contents}
@media(max-width:760px){
  #exp-views{top:78px;inset-inline-end:12px;padding:5px 11px;font-size:11.5px}
  #exp-views b{font-size:13px}
  body #saved-chip{top:120px}
}
/* Phones, after a UI designer's pass in October 2026: the page is for the objects, so the
   chrome around them shrinks. A lower header with the three dots beside the menu, the three
   chips on one line under it, Nura up in the corner (see the frame loop in walk.js) and the
   four actions on one line at the bottom. The heart on its own is the Love button. */
@media(max-width:760px){
  body:has(#walk-stage) header.site .bar{padding:6px 14px}
  body:has(#walk-stage) header.site .logo img{height:36px}
  body #more-toggle{top:8px;inset-inline-start:auto;inset-inline-end:54px;width:32px;height:32px;z-index:61;gap:3px}
  body #more-sheet{top:48px;inset-inline-start:auto;inset-inline-end:12px;z-index:61}
  /* the row of counts sits under the switch, not beside it: with a third track the switch is
     two pills wide and ran underneath the view count */
  body.wf-away .tsw[data-track="class"]{display:none}
  body #chip-row{display:flex;position:fixed;top:102px;inset-inline-start:12px;inset-inline-end:12px;z-index:5;
    gap:6px;align-items:center;justify-content:flex-end;pointer-events:none}
  body #chip-row>*{position:static;pointer-events:auto}
  body #exp-views{pointer-events:none}
  body #saved-chip{padding:6px 10px;gap:5px}
  body #saved-chip .sc-word,body #saved-chip .sc-prog{display:none}
  body #track-switch{top:54px;left:auto;right:auto;inset-inline-start:12px;transform:none}
  body #vol-cameo{top:196px}
  .wf-panel .wf-acts{display:flex;flex-wrap:wrap;gap:7px;align-items:center}
  .wf-panel .wf-row,.wf-panel .wf-row2{display:contents}
  .wf-panel #wf-save{padding:7px 11px;font-size:16px;line-height:1.1}
  .wf-word{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
  /* a line she would have said by herself waits as a "!" beside her until you tap it */
  #nura-dot.ask{width:32px;height:32px}
  #nura-dot.ask span{width:22px;height:22px;margin:5px;background:var(--gold);color:#241a10;
    font:700 15px/22px var(--sans);text-align:center}
  #nura-dot.ask span::before{content:"!"}
  /* a new badge shows on the heart chip and waits in the tray */
  body #saved-chip.new b{background:var(--gold);color:#241a10;border-radius:999px;padding:0 7px}
  /* the volunteer's photo in the credit line opens their room */
  .wf-ava{display:inline-block;vertical-align:middle;width:22px;height:22px;border-radius:50%;
    border:1.5px solid var(--gold);padding:0;margin-inline-end:6px;background:#e6dbc6;overflow:hidden;cursor:pointer}
  .wf-ava img{width:100%;height:100%;object-fit:cover;display:block}
  /* her bubble opens beside her, to her left, when she stands in the top corner */
  #nura-bubble.beside{transform:none;width:min(300px,calc(100vw - 104px))}
  #nura-bubble.beside:after{bottom:auto;top:16px;left:auto;right:-7px;transform:rotate(-45deg)}
}
/* the Collection's own numbers, at the end of the walk */
.wnums{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:18px 22px;
  margin-top:30px;padding-top:24px;border-top:1px solid rgba(74,53,43,.16)}
.wnums div{display:flex;flex-direction:column;gap:3px}
.wnums b{font-family:var(--serif);font-weight:400;font-size:30px;color:var(--gold-text);
  line-height:1}
.wnums span{font-size:13.5px;line-height:1.35;color:#5d4c3c}
.wnums-when{margin:16px 0 0;font-size:12px;color:#8a735c}
@media(max-width:560px){.wnums{gap:14px 16px}.wnums b{font-size:25px}.wnums span{font-size:12.5px}}
/* ---- Nura around the rest of the site ------------------------------------------------
   She is the companion from the Collection, dropping in on ordinary pages the way a chat
   widget would, except she wants nothing. Nothing is drawn until she has something to say,
   she says one thing per page at most, and two dismissals end her visit. Same warm paper
   as her bubble in the Collection, so she is recognisably the same person. */
#nura{position:fixed;inset-inline-end:16px;bottom:16px;z-index:60;
  display:flex;align-items:flex-end;gap:10px;flex-direction:row-reverse;
  padding-bottom:env(safe-area-inset-bottom,0px)}
#nura[hidden]{display:none}
#nura-tab{flex:0 0 auto;width:86px;height:111px;cursor:pointer;padding:0;border:0;
  background:none;position:relative;display:block;
  filter:drop-shadow(0 8px 12px rgba(60,40,26,.26));
  opacity:0;transform:translateY(10px) scale(.94);transition:opacity .45s,transform .45s}
#nura-tab:hover{transform:translateY(-2px)}
#nura.in #nura-tab{opacity:1;transform:none}
#nura-face{width:100%;height:100%;object-fit:contain;display:block;transition:opacity .5s}
#nura-live{position:absolute;inset:0;width:100%;height:100%;display:block}
#nura-live[hidden]{display:none}
#nura-tab:focus-visible{outline:2px solid var(--gold-dark);outline-offset:4px;border-radius:12px}
#nura-say{width:min(300px,calc(100vw - 132px));margin-bottom:52px;background:rgba(253,249,242,.98);
  border:1px solid rgba(74,53,43,.16);border-radius:16px;padding:14px 16px 13px;position:relative;
  box-shadow:0 16px 40px rgba(60,40,26,.2);
  opacity:0;transform:translateY(10px);transition:opacity .4s,transform .4s}
#nura.say #nura-say{opacity:1;transform:none}
#nura-say[hidden]{display:none}
#nura-say:after{content:"";position:absolute;bottom:14px;inset-inline-end:-7px;width:13px;height:13px;
  background:inherit;border-top:1px solid rgba(74,53,43,.16);
  border-inline-end:1px solid rgba(74,53,43,.16);transform:rotate(45deg)}
#nura-hush{position:absolute;top:5px;inset-inline-end:7px;border:0;background:none;color:#a3907a;
  font-size:18px;line-height:1;cursor:pointer;padding:2px 4px}
#nura-hush:hover{color:#4a3527}
#nura-words{margin:0 20px 0 0;font-size:15.5px;line-height:1.45;color:#241a10;
  font-family:var(--serif);overflow-wrap:anywhere}
#nura-do{display:inline-block;margin-top:11px;font-size:13px;text-decoration:none;
  background:var(--gold);color:#241a10;border-radius:999px;padding:7px 15px;font-weight:500}
#nura-do:hover{filter:brightness(.95)}
#nura-do[hidden]{display:none}
/* the reading badge lands across the bottom of a phone, so she waits her turn there */
@media(max-width:560px){
  #nura{inset-inline-end:10px;bottom:10px}
  #nura-tab{width:66px;height:85px}
  #nura-say{width:calc(100vw - 104px);font-size:15px;margin-bottom:34px}
}
@media(prefers-reduced-motion:reduce){
  #nura-tab,#nura-say{transition:none}
  #nura.in #nura-tab,#nura.say #nura-say{opacity:1;transform:none}
}
@media print{#nura{display:none}}
"""

JS = """
const SHEET = "{FORM_SHEET}";
// One place to record what people do, so the numbers exist when a grant asks for them.
// Works with whatever analytics is configured in ref/analytics.json, and does nothing if none is.
window.tx = function(name, props){
  try{
    // the thing that matters becomes part of the path (object slug, share network, badge, ask, gallery,
    // tour step, device), so counts exist per item as well as in total; GoatCounter drops everything else
    const KEYS = ['net', 'object', 'badge', 'ask', 'artist', 'room', 'step', 'person', 'from', 'device', 'on'];
    let dim = '';
    if (props) for (const k of KEYS) { if (props[k] !== undefined && props[k] !== null && props[k] !== '') { dim = String(props[k]); break; } }
    dim = dim.toLowerCase().normalize('NFD').replace(/[\\u0300-\\u036f]/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
    const path = name + (dim ? '/' + dim : '');
    if (window.counter && typeof counter.count === 'function') counter.count({path: path});
    if (window.goatcounter && goatcounter.count) goatcounter.count({path: path, event: true});
    if (typeof gtag === 'function') gtag('event', name, props || {});
  }catch(e){ /* never let counting break the page */ }
};
document.addEventListener('click', e => {
  const a = e.target.closest('a[href*="donors.tuesday.app"], a[href*="donate"]');
  if (a) { window.tx('donate_click', { from: location.pathname.split('/').filter(Boolean)[0] || 'home' }); return; }
  // every other link that leaves the site, by where it goes (press articles, LinkedIn, Instagram,
  // partner sites); the board's apply buttons are counted on their own, per call
  const o = e.target.closest('a[href^="http"]');
  if (o && !o.classList.contains('apply') && !o.closest('#opp-share, #share-sheet') && o.hostname && o.hostname !== location.hostname && !/goatcounter/.test(o.hostname))
    window.tx('out', { on: o.hostname.replace(/^www\./, '') });
});
const PAGE_OPENED = Date.now();
// Minutes spent on every other page, as 1, 3 and 10 minute milestones, counted only while the tab
// is in front. Explore and the board keep their own, finer timers (dwell, opp_dwell). Pages of one
// kind share a name (any archive object, any profile, any post), and fr/ar count with English.
(function(){
  const parts = location.pathname.split('/').filter(Boolean);
  if (parts[0] === 'fr' || parts[0] === 'ar') parts.shift();
  const first = (parts[0] || 'home').replace(/[.]html$/, '');
  if (first === 'explore' || first === 'walk' || first === 'opportunities') return;
  const KIND = { archive: 'archive-object', team: 'team-profile', news: 'news-post' };
  const page = parts.length > 1 && KIND[first] ? KIND[first] : first;
  const marks = [1, 3, 10];
  let active = 0, last = Date.now();
  const tick = setInterval(() => {
    const now = Date.now();
    if (document.visibilityState === 'visible') active += (now - last) / 1000;
    last = now;
    while (marks.length && active >= marks[0] * 60) window.tx('page_time', { on: page + ' ' + marks.shift() + ' min' });
    if (!marks.length) clearInterval(tick);
  }, 5000);
})();

// A badge for reaching the end of something worth finishing: an article, or an object's page.
// It marks finishing, never arriving, which is why there is none on the home page or a form.
// Earned badges live in this browser only, so treat them as a small pleasure, not a record.
(function () {
  const end = document.getElementById('read-end');
  const toast = document.getElementById('read-toast');
  if (!end || !toast) return;
  const KEY = 'tanitxr.read';
  const id = end.dataset.badge || 'read';
  const here = location.pathname;
  const read = () => { try { return JSON.parse(localStorage.getItem(KEY) || '{}'); } catch (e) { return {}; } };
  const write = (v) => { try { localStorage.setItem(KEY, JSON.stringify(v)); } catch (e) { /* private mode */ } };
  const MILESTONE = id === 'read-story' ? 3 : 10;

  let done = false;
  function earn() {
    if (done) return;
    if (document.hidden) {         // a page left open in another tab has not been read yet
      document.addEventListener('visibilitychange', () => setTimeout(earn, 1500), { once: true });
      return;
    }
    done = true;
    const state = read();
    const seen = Array.isArray(state[id]) ? state[id] : [];
    const first = seen.length === 0;
    if (seen.indexOf(here) === -1) seen.push(here);
    state[id] = seen;
    const hit = seen.length === MILESTONE;
    write(state);
    if (!first && !hit) return;                       // only the first, and the milestone
    if (hit) {
      toast.querySelector('.rt-first').hidden = true;
      toast.querySelector('.rt-more').hidden = false;
    }
    toast.hidden = false;
    void toast.offsetWidth;        // not requestAnimationFrame: it never runs in a background
    toast.classList.add('on');     // tab, which would award the badge and show nothing
    if (window.tx) tx('badge_earned', { badge: hit ? id + '-' + MILESTONE : id });
    setTimeout(hide, 11000);
  }
  function hide() {
    toast.classList.remove('on');
    setTimeout(() => { toast.hidden = true; }, 400);
  }
  const closer = document.getElementById('rt-close');
  if (closer) closer.addEventListener('click', hide);

  // Reaching the end counts only if enough time passed to have actually read it. A scroll check
  // rather than an observer, because the end marker sits above the footer and a jump to the
  // bottom of the page can pass straight over it without the observer ever firing.
  function look() {
    if (done) return;
    if (Date.now() - PAGE_OPENED < 20000) return;     // jumped to the bottom, or just landed
    const r = end.getBoundingClientRect();
    if (r.top <= window.innerHeight) {
      window.removeEventListener('scroll', look);
      earn();
    }
  }
  window.addEventListener('scroll', look, { passive: true });
  setTimeout(look, 20500);                            // already at the end and simply reading
})();
// Sending us a model: the file itself, a link to it, or a Sketchfab address.
// A scan is anything from under a megabyte to well over a hundred, and a web app can only
// accept about fifty in one request, so the file goes up in pieces against a resumable Drive
// session. The browser tries to send the pieces straight to Drive, which is fast; where the
// browser is not allowed to talk to Drive directly it sends them through our script instead,
// which is slower but always works. Either way nothing is held whole in memory.
(function () {
  const form = document.getElementById('send-model');
  if (!form) return;
  const CHUNK = 5 * 1024 * 1024;                  // a multiple of 256 KB, as Drive requires
  const MAX = 2 * 1024 * 1024 * 1024;
  const drop = document.getElementById('drop');
  const input = document.getElementById('dropin');
  const card = document.getElementById('drop-file');
  const bar = document.getElementById('df-bar');
  const fill = document.getElementById('df-fill');
  const say = document.getElementById('df-say');
  const out = document.getElementById('sm-say');
  const go = document.getElementById('sm-go');
  let chosen = null, sending = false;

  function which() {
    const on = form.querySelector('.way[aria-selected="true"]');
    return on ? on.dataset.way : 'file';
  }
  form.querySelectorAll('.way').forEach((b) => b.addEventListener('click', () => {
    form.querySelectorAll('.way').forEach((o) => o.setAttribute('aria-selected', String(o === b)));
    form.querySelectorAll('.wayp').forEach((p) => p.classList.toggle('on', p.dataset.way === b.dataset.way));
    tell(out, '', '');
  }));

  // Which part of Explore this belongs in decides which of the questions below matter: a piece
  // somebody modelled has no "where is it", and only a workshop scan needs naming a workshop.
  const wsrow = document.getElementById('sm-wsrow');
  const placerow = document.getElementById('sm-placerow');
  const placein = document.getElementById('sm-place');
  function kindChanged() {
    const picked = form.querySelector('input[name=kind]:checked');
    const k = picked ? picked.value : '';
    if (wsrow) wsrow.hidden = k !== 'workshop';
    const needPlace = k !== 'made';
    if (placerow) placerow.hidden = !needPlace;
    // a hidden field that is still required stops the form submitting with nothing to show why
    if (placein) placein.required = needPlace;
  }
  form.querySelectorAll('input[name=kind]').forEach((r) => r.addEventListener('change', kindChanged));
  // the link a workshop hands out carries its name: /drop?w=Washington and Lee
  try {
    const qw = new URLSearchParams(location.search).get('w');
    if (qw) {
      const r = form.querySelector('input[name=kind][value=workshop]');
      if (r) r.checked = true;
      const w = document.getElementById('sm-ws');
      if (w) w.value = qw;
    }
  } catch (e) { /* an old browser without URLSearchParams still gets the form */ }
  kindChanged();

  function tell(el, text, kind) {
    el.textContent = text;
    el.className = 'df-say' + (kind ? ' ' + kind : '');
  }
  function size(n) {
    return n > 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB';
  }

  function take(file) {
    if (!file) return;
    if (file.size > MAX) { tell(out, 'That file is over 2 GB. Send us a link to it instead.', 'bad'); return; }
    chosen = file;
    document.getElementById('df-name').textContent = file.name;
    document.getElementById('df-size').textContent = size(file.size);
    card.hidden = false;
    drop.hidden = true;
    tell(say, '', '');
  }
  drop.addEventListener('click', () => input.click());
  drop.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); input.click(); }
  });
  input.addEventListener('change', () => take(input.files[0]));
  ['dragenter', 'dragover'].forEach((n) => drop.addEventListener(n, (e) => {
    e.preventDefault(); drop.classList.add('over');
  }));
  ['dragleave', 'drop'].forEach((n) => drop.addEventListener(n, (e) => {
    e.preventDefault(); drop.classList.remove('over');
  }));
  drop.addEventListener('drop', (e) => {
    const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    take(f);
  });
  document.getElementById('df-drop').addEventListener('click', () => {
    if (sending) return;
    chosen = null; input.value = ''; card.hidden = true; drop.hidden = false;
    bar.hidden = true; fill.style.width = '0';
  });

  const b64 = (buf) => {
    let s = '';
    const b = new Uint8Array(buf);
    for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode.apply(null, b.subarray(i, i + 0x8000));
    return btoa(s);
  };
  async function ask(fields) {
    const body = new URLSearchParams(fields);
    const r = await fetch(SHEET, { method: 'POST', body: body });
    return r.json();
  }

  async function sendFile(file, meta) {
    const start = await ask(Object.assign({
      action: 'upload-start', name: file.name, size: file.size,
      mime: file.type || 'application/octet-stream', _js: '1', _t: String(Date.now() - PAGE_OPENED),
    }, meta));
    if (start.result !== 'ready') throw new Error(start.result || 'no session');

    let sent = 0, direct = start.direct;
    while (sent < file.size) {
      const end = Math.min(sent + CHUNK, file.size);
      const buf = await file.slice(sent, end).arrayBuffer();
      let done = null;

      if (direct) {
        // the quick way: the piece goes to Drive itself
        try {
          const r = await fetch(direct, {
            method: 'PUT',
            headers: { 'Content-Range': 'bytes ' + sent + '-' + (end - 1) + '/' + file.size },
            body: buf,
          });
          if (r.status === 308) { sent = end; tick(sent, file.size); continue; }
          if (r.status === 200 || r.status === 201) { done = await r.json(); }
          else { throw new Error('drive said ' + r.status); }
        } catch (e) {
          direct = null;                      // not allowed to talk to Drive: go the long way
          tell(say, 'Sending it through our server instead, this takes a little longer.', '');
          continue;
        }
      } else {
        const r = await ask({ action: 'upload-chunk', key: start.key, offset: sent, data: b64(buf) });
        if (r.result === 'more') { sent = r.received; tick(sent, file.size); continue; }
        if (r.result === 'saved') return r.url;
        throw new Error(r.detail || r.result || 'upload failed');
      }

      if (done) {
        const fin = await ask({ action: 'upload-done', key: start.key, fileId: done.id });
        if (fin.result !== 'saved') throw new Error(fin.result);
        tick(file.size, file.size);
        return fin.url;
      }
    }
    throw new Error('upload ended early');
  }
  function tick(sent, total) {
    bar.hidden = false;
    fill.style.width = Math.round((sent / total) * 100) + '%';
    tell(say, 'Sending, ' + Math.round((sent / total) * 100) + '% of ' + size(total) + '.', '');
  }

  form.addEventListener('submit', async (e) => {
    const way = which();
    if (way === 'link' || way === 'sketchfab') {
      const f = form.querySelector(way === 'link' ? '#sm-link' : '#sm-sf');
      if (!f.value.trim()) { e.preventDefault(); tell(out, 'Put the link in first.', 'bad'); f.focus(); }
      return;                                   // the ordinary form post handles these
    }
    e.preventDefault();
    if (sending) return;
    if (!chosen) { tell(out, 'Choose a file, or switch to pasting a link.', 'bad'); return; }
    if (!form.reportValidity()) return;
    sending = true;
    go.disabled = true;
    tell(out, '', '');
    try {
      const url = await sendFile(chosen, {
        who: form.name.value, email: form.email.value,
        about: [form.title.value, form.place.value, form.about.value, form.captured.value]
          .filter(Boolean).join(' | '),
        place: form.place.value,
      });
      tell(say, 'Sent. Thank you.', 'good');
      if (window.tx) tx('model_uploaded', { from: 'submit' });
      const nx = form.querySelector('input[name=_next]');
      location.href = nx && nx.value ? nx.value : new URL('../thank-you/?from=model', location.href).href;
    } catch (err) {
      sending = false;
      go.disabled = false;
      tell(out, 'That did not go through (' + err.message + '). Paste a link to the file instead, '
        + 'or email it to info@tanitxr.org.', 'bad');
    }
  });
})();
// The scanning guide is one long document split across tabs. The panels are all in the page
// already: this only hides the ones you are not reading, and only once it is running, so a
// browser with no JavaScript, a printout and anything crawling the site still get the lot.
(function () {
  const guide = document.getElementById('guide');
  if (!guide) return;
  const tabs = [].slice.call(guide.querySelectorAll('.gtab'));
  const panels = [].slice.call(guide.querySelectorAll('.gpanel'));
  if (!tabs.length || tabs.length !== panels.length) return;
  guide.setAttribute('data-tabs', 'on');

  function open(key, push) {
    let found = false;
    tabs.forEach((t, i) => {
      const on = t.id === 't-' + key;
      if (on) found = true;
      t.setAttribute('aria-selected', on ? 'true' : 'false');
      t.tabIndex = on ? 0 : -1;
      panels[i].classList.toggle('on', on);
    });
    if (!found) { open(tabs[0].id.slice(2), false); return; }
    if (push && history.replaceState) history.replaceState(null, '', '#' + key);
    if (window.tx) tx('guide_tab', { step: key });
  }

  tabs.forEach((t) => t.addEventListener('click', () => {
    open(t.id.slice(2), true);
    guide.scrollIntoView({ block: 'start', behavior: 'smooth' });
  }));

  // arrow keys move along the row, the way a set of tabs is expected to behave
  guide.querySelector('.gtabs').addEventListener('keydown', (e) => {
    const i = tabs.indexOf(document.activeElement);
    if (i < 0) return;
    let j = -1;
    if (e.key === 'ArrowRight') j = (i + 1) % tabs.length;
    if (e.key === 'ArrowLeft') j = (i - 1 + tabs.length) % tabs.length;
    if (e.key === 'Home') j = 0;
    if (e.key === 'End') j = tabs.length - 1;
    if (j < 0) return;
    e.preventDefault();
    tabs[j].focus();
    open(tabs[j].id.slice(2), true);
  });

  // a link into a panel, from the page itself or from somebody else's bookmark
  document.addEventListener('click', (e) => {
    const a = e.target.closest('a[data-go]');
    if (!a) return;
    e.preventDefault();
    open(a.dataset.go, true);
    guide.scrollIntoView({ block: 'start', behavior: 'smooth' });
  });
  addEventListener('hashchange', () => open(location.hash.slice(1), false));
  open((location.hash || '#').slice(1) || tabs[0].id.slice(2), false);
})();
// Nura, wandering the rest of the site. The whole design here is restraint: she says one
// thing per page at most, never in the first seconds, never while the reading badge is on
// screen, and she stops for the visit the second time somebody closes her. The donation ask
// waits until they have been through a few pages, and then keeps away for a month.
(function () {
  const box = document.getElementById('nura');
  if (!box) return;
  let lines = {};
  try { lines = JSON.parse(box.dataset.lines || '{}'); } catch (e) { return; }
  if (!lines.hello) return;

  const SKEY = 'tanitxr.nura', LKEY = 'tanitxr.nura.ask';
  const MONTH = 30 * 24 * 60 * 60 * 1000;
  const sess = () => { try { return JSON.parse(sessionStorage.getItem(SKEY) || '{}'); } catch (e) { return {}; } };
  const keep = (v) => { try { sessionStorage.setItem(SKEY, JSON.stringify(v)); } catch (e) { /* private mode */ } };
  const asked = () => { try { return Number(localStorage.getItem(LKEY) || 0); } catch (e) { return Date.now(); } };
  const noteAsk = () => { try { localStorage.setItem(LKEY, String(Date.now())); } catch (e) { /* private mode */ } };

  const st = sess();
  st.pages = (st.pages || 0) + 1;
  keep(st);
  if (st.hushed) return;                        // closed twice already: not this visit

  // what she has to say here, in order of how much it has been earned. Thanks come before
  // the ask, and "a few of these" has to be true when she says it
  let pick = 'hello';
  if (lines.ask && st.pages >= 5 && st.praised && !st.asked && Date.now() - asked() > MONTH) pick = 'ask';
  else if (lines.praise && st.pages >= 3 && !st.praised) pick = 'praise';

  // each page has a few things she could say. Pick one she has not already used this visit,
  // so a second archive page does not get the same sentence back.
  const said = Array.isArray(st.said) ? st.said : [];
  const choices = lines[pick] || [];
  if (!choices.length) return;
  const fresh = choices.filter((l) => said.indexOf(l.t) === -1);
  const pool = fresh.length ? fresh : choices;
  const line = pool[Math.floor(Math.random() * pool.length)];

  const words = document.getElementById('nura-words');
  const say = document.getElementById('nura-say');
  const tab = document.getElementById('nura-tab');
  const go = document.getElementById('nura-do');
  words.textContent = line.t;
  if (line.cta && line.cta[0] && line.cta[1]) {
    go.textContent = line.cta[0];
    go.href = line.cta[1];
    if (/^https?:/.test(line.cta[1])) { go.target = '_blank'; go.rel = 'noopener'; }
    go.hidden = false;
  }

  let open = false, spoken = false;
  function speak() {
    if (spoken) return;
    // somebody with the page open in a background tab is not reading it, and she has only
    // one thing to say per page: she waits until they are actually looking
    if (document.hidden) {
      document.addEventListener('visibilitychange', () => setTimeout(speak, 3000), { once: true });
      return;
    }
    // the reading badge owns the bottom of the screen while it is up, and on a phone they
    // would sit on top of each other
    const toast = document.getElementById('read-toast');
    if (toast && !toast.hidden) { setTimeout(speak, 6000); return; }
    spoken = true;
    box.hidden = false;
    say.hidden = false;
    show();
    open = true;
    const s2 = sess();
    if (pick === 'ask') { s2.asked = 1; noteAsk(); }
    if (pick === 'praise') s2.praised = 1;
    s2.said = (Array.isArray(s2.said) ? s2.said : []).concat([line.t]).slice(-12);
    keep(s2);
    if (window.tx) tx('nura_said', { ask: pick });
    setTimeout(() => { if (open) shut(false); }, pick === 'ask' ? 20000 : 14000);
  }
  function shut(byHand) {
    open = false;
    box.classList.remove('say');
    setTimeout(() => { say.hidden = true; }, 400);
    if (byHand) {
      const s2 = sess();
      s2.shut = (s2.shut || 0) + 1;
      if (s2.shut >= 2) { s2.hushed = 1; box.hidden = true; }
      keep(s2);
      if (window.tx) tx('nura_closed', { ask: pick });
    }
  }
  function show() {
    void box.offsetWidth;            // let the browser paint the hidden state, so it animates
    box.classList.add('in');
    box.classList.add('say');
    wake();
  }

  // ---- Nura in three dimensions, once somebody has stayed long enough to meet her.
  // The picture in the button is only a poster. When she has actually spoken, and the visitor
  // is on a connection and a device that can take it, the real model loads and takes over:
  // the same figure, the same float, breathing rather than printed. Nothing is downloaded for
  // somebody who leaves in the first half minute, and if any of it fails the poster stays.
  const face = document.getElementById('nura-face');
  const canvas = document.getElementById('nura-live');
  const MODEL = '/assets/models/nura.glb';
  let woke = false, frame = null, mixer = null, clips = null, glance = 0, lastT = 0;

  function tiny() {
    const c = navigator.connection || {};
    if (c.saveData) return true;                                  // they asked for less data
    if (/(^|-)2g$/.test(c.effectiveType || '')) return true;      // it would never arrive
    if ((navigator.deviceMemory || 4) < 1) return true;
    return matchMedia('(prefers-reduced-motion: reduce)').matches;
  }

  async function wake() {
    if (woke || !canvas || tiny()) return;
    woke = true;
    try {
      const THREE = await import('three');
      const { GLTFLoader } = await import('three/addons/loaders/GLTFLoader.js');
      const { MeshoptDecoder } = await import('three/addons/libs/meshopt_decoder.module.js');
      const box0 = face.getBoundingClientRect();
      const wide = Math.max(40, box0.width), tall = Math.max(40, box0.height);
      const renderer = new THREE.WebGLRenderer({ canvas: canvas, alpha: true, antialias: true,
                                                 powerPreference: 'low-power' });
      renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
      renderer.setSize(wide, tall, false);
      renderer.outputColorSpace = THREE.SRGBColorSpace;
      renderer.toneMapping = THREE.ACESFilmicToneMapping;
      renderer.toneMappingExposure = 1.1;
      const scene = new THREE.Scene();
      scene.add(new THREE.AmbientLight(0xf3ece0, 1.15));
      const key = new THREE.DirectionalLight(0xfff3e0, 1.9); key.position.set(-4, 5, 6);
      const fill = new THREE.DirectionalLight(0xe8f0f6, .8); fill.position.set(5, 1, -3);
      const under = new THREE.DirectionalLight(0xfff6ea, .5); under.position.set(0, -4, 4);
      scene.add(key); scene.add(fill); scene.add(under);
      // all of her, standing, the same crop as the poster: crescent at the top, feet at the
      // bottom, and room at the sides for her arms as she turns
      const TOP = 1.03, BOT = -0.03, DIST = 5.5, MID = (TOP + BOT) / 2;
      const cam = new THREE.PerspectiveCamera(30, wide / tall, .01, 100);
      cam.position.set(0, MID, DIST);
      cam.lookAt(0, MID, 0);
      cam.fov = 2 * Math.atan(((TOP - BOT) / 2) / DIST) * 180 / Math.PI;
      cam.updateProjectionMatrix();

      const gltf = await new Promise((ok, fail) => new GLTFLoader()
        .setMeshoptDecoder(MeshoptDecoder).load(MODEL, ok, undefined, fail));
      const o = gltf.scene;
      o.updateMatrixWorld(true);
      const bb = new THREE.Box3().setFromObject(o);
      const sz = bb.getSize(new THREE.Vector3());
      const mid = bb.getCenter(new THREE.Vector3());
      o.position.set(-mid.x, -bb.min.y, -mid.z);
      const her = new THREE.Group();
      her.add(o);
      her.scale.setScalar(1 / (sz.y || 1));           // she is exactly one unit tall
      her.rotation.y = Math.PI;                        // facing the visitor
      scene.add(her);
      if (gltf.animations && gltf.animations.length) {
        mixer = new THREE.AnimationMixer(o);
        clips = {};
        gltf.animations.forEach(a => { clips[a.name.toLowerCase()] = a; });
        const float = gltf.animations.find(a => /float|idle/i.test(a.name)) || gltf.animations[0];
        mixer.clipAction(float).play();
      }

      // she looks towards the pointer, the way she does in the Collection
      let want = 0;
      addEventListener('pointermove', (e) => {
        want = Math.max(-1, Math.min(1, (e.clientX / innerWidth - .5) * 2)) * 0.34;
      }, { passive: true });

      // She breathes while somebody is with her and holds still when they are not: a WebGL
      // loop running on every page of the site for as long as a tab stays open would be a
      // real cost on a phone, and a resting render looks exactly like the picture it replaced.
      const clock = new THREE.Clock();
      let until = 0;
      function tick() {
        if (Date.now() > until) { frame = null; return; }
        frame = requestAnimationFrame(tick);
        const d = clock.getDelta();
        if (mixer) mixer.update(d);
        glance += (want - glance) * Math.min(1, d * 3);
        her.rotation.y = Math.PI + glance;
        renderer.render(scene, cam);
      }
      function run(ms) {
        until = Math.max(until, Date.now() + (ms || 22000));
        if (!frame && !document.hidden) { clock.getDelta(); tick(); }
      }
      function rest() { if (frame) { cancelAnimationFrame(frame); frame = null; } }
      document.addEventListener('visibilitychange', () => document.hidden ? rest() : run(8000));
      box.addEventListener('pointerenter', () => run(14000));
      box.addEventListener('pointermove', () => run(14000), { passive: true });
      window.nuraStir = run;                            // opening her bubble wakes her too
      canvas.hidden = false;
      run();
      face.style.opacity = '0';                        // cross-fade the poster out under her
      window.nuraHappy = () => {                       // a small flourish when she is tapped
        if (!mixer || !clips || !clips['happy']) return;
        const a = mixer.clipAction(clips['happy']);
        a.setLoop(THREE.LoopOnce, 1);
        a.reset().fadeIn(.15).play();
      };
    } catch (e) {
      woke = false;                                    // the poster is a perfectly good Nura
    }
  }
  document.getElementById('nura-hush').addEventListener('click', () => shut(true));
  go.addEventListener('click', () => { if (window.tx) tx('nura_cta', { ask: pick }); });
  tab.addEventListener('click', () => {
    if (window.nuraStir) window.nuraStir(22000);
    if (window.nuraHappy) window.nuraHappy();
    if (open) { shut(false); return; }
    say.hidden = false;
    show();
    open = true;
  });

  // She waits: long enough that she is never the first thing that happens on a page, and
  // she comes sooner for somebody who is clearly reading than for somebody passing through.
  const WAIT = pick === 'hello' ? 26000 : 18000;
  setTimeout(speak, WAIT);
  function onScroll() {
    const h = document.documentElement;
    const seen = (h.scrollTop + window.innerHeight) / (h.scrollHeight || 1);
    if (seen > 0.55 && Date.now() - PAGE_OPENED > 9000) {
      window.removeEventListener('scroll', onScroll);
      speak();
    }
  }
  window.addEventListener('scroll', onScroll, { passive: true });
})();
document.addEventListener('submit', e => {
  const f = e.target;
  // Two things a real visitor produces and a script posting the form does not: time spent on
  // the page, and a value written by JavaScript. The submissions sheet drops anything missing
  // them, which keeps the bots that fill this form out of the approval queue.
  try {
    const t = f.querySelector('input[name="_t"]');
    const j = f.querySelector('input[name="_js"]');
    if (t) t.value = String(Date.now() - PAGE_OPENED);
    if (j) j.value = String(Date.now()).split('').reverse().join('').slice(0, 8);
  } catch (err) { /* never block a real person from sending the form */ }
  if (f && /kit\\.com\\/forms/.test(f.action || '')) window.tx('newsletter_signup', { from: location.pathname.split('/').filter(Boolean)[0] || 'home' });
  else if (f && /formsubmit\\.co/.test(f.action || '')) window.tx('form_submit', { from: location.pathname.split('/').filter(Boolean)[0] || 'home' });
  // Send a copy of the submission to the submissions sheet, so it can be reviewed and approved
  // rather than living only in an inbox. sendBeacon is used because the page is about to
  // navigate away and a normal fetch would be cancelled. The email still goes out as before,
  // and if this copy fails the form is unaffected.
  try {
    if (SHEET && f && /formsubmit\\.co/.test(f.action || '')) {
      navigator.sendBeacon(SHEET, new URLSearchParams(new FormData(f)));
    }
  } catch (err) { /* never let the copy break the form */ }

  // Do not hand the visitor over to the form service. On 2026-09-30 FormSubmit was flapping,
  // returning 522 and 60 second timeouts, and anybody who wrote to us was sent to a blue page
  // saying 500, with no idea whether their message had gone. The post now happens in the
  // background and we show our own page. If their service cannot be reached, we say so in
  // plain words and hand over a pre-filled email instead, so nobody loses what they wrote.
  if (!f || !/formsubmit\\.co/.test(f.action || '') || f.dataset.fmSending) return;
  const to = (f.action.match(/formsubmit\\.co\\/(?:ajax\\/)?(.+)$/) || [])[1];
  if (!to) return;                       // an action we do not recognise keeps the old path
  e.preventDefault();
  f.dataset.fmSending = '1';
  const btn = f.querySelector('button[type=submit],input[type=submit],button:not([type])');
  const was = btn ? (btn.textContent || btn.value) : '';
  if (btn) { btn.disabled = true; if (btn.tagName === 'BUTTON') btn.textContent = fmT().sending; }
  const data = new FormData(f);
  const next = (f.querySelector('input[name=_next]') || {}).value || '';
  const done = () => { f.dataset.fmSending = ''; if (btn) { btn.disabled = false;
    if (btn.tagName === 'BUTTON') btn.textContent = was; } };
  // one retry, three seconds apart: their service returned 500 in half a second and then
  // answered properly on a later try, so a single blip should not be reported as an outage
  const send = () => fetch('https://formsubmit.co/ajax/' + to, { method: 'POST', body: data,
        headers: { 'Accept': 'application/json' } })
    .then(r => { if (!r.ok) throw new Error(r.status); return r.json(); });
  send()
    .catch(() => new Promise(r => setTimeout(r, 3000)).then(send))
    .then(() => { if (next) location.href = next; else { done(); fmSaid(f, true); } })
    .catch(() => {
      done();
      fmSaid(f, false, to, data);
      window.tx('form_send_failed', { from: location.pathname.split('/').filter(Boolean)[0] || 'home' });
    });
});

// the same words in the page's own language (site.js is shared by en, fr and ar)
function fmT() {
  const l = (document.documentElement.lang || 'en').slice(0, 2);
  return ({
    fr: { sending: 'Envoi…', ok: 'Merci, votre message nous est bien parvenu.', subj: 'Depuis tanitxr.org',
          a: 'Notre service de formulaire ne répond pas pour le moment, et vous n’y êtes pour rien. '
           + 'Rien de ce que vous avez écrit n’est perdu : ', link: 'envoyez-le plutôt par e-mail',
          b: ', il est déjà rempli. Ou réessayez dans quelques minutes.' },
    ar: { sending: 'جارٍ الإرسال…', ok: 'شكرًا لك، وصلتنا رسالتك.', subj: 'من tanitxr.org',
          a: 'خدمة النماذج لدينا لا تستجيب حاليًا، وليس ذلك بسبب أي خطأ منك. '
           + 'لم يضع شيء مما كتبته: ', link: 'أرسله عبر البريد الإلكتروني بدلًا من ذلك',
          b: '، فهو معبّأ مسبقًا. أو حاول مجددًا بعد بضع دقائق.' }
  })[l] || { sending: 'Sending…', ok: 'Thank you, that reached us.', subj: 'From tanitxr.org',
             a: 'Our form service is not answering right now, and this is not something you '
              + 'did. Nothing you wrote has been lost: ', link: 'send it as an email instead',
             b: ', already filled in. Or try again in a few minutes.' };
}

// what the person sees when the form service will not answer
function fmSaid(f, ok, to, data) {
  const T = fmT();
  let box = f.querySelector('.fm-err');
  if (!box) { box = document.createElement('p'); box.className = 'fm-err';
    box.setAttribute('role', 'status'); f.appendChild(box); }
  if (ok) { box.textContent = T.ok; box.classList.remove('bad'); return; }
  box.classList.add('bad');
  const body = [];
  if (data) data.forEach((v, k) => { if (k[0] !== '_' && String(v).trim()) body.push(k + ': ' + v); });
  const mail = 'mailto:' + to + '?subject=' + encodeURIComponent(T.subj)
             + '&body=' + encodeURIComponent(body.join('\\n'));
  box.innerHTML = T.a + '<a href="' + mail + '">' + T.link + '</a>' + T.b;
}
// first or returning visitor, once per visit (a flag in this browser only, no cookie, no id)
(function(){
  try {
    if (sessionStorage.getItem('tanitxr.counted')) return;
    sessionStorage.setItem('tanitxr.counted', '1');
    const back = localStorage.getItem('tanitxr.seen');
    localStorage.setItem('tanitxr.seen', String(Date.now()));
    window.tx('visit', { from: back ? 'returning' : 'first' });
  } catch (e) { /* private mode */ }
})();

const hd=document.querySelector('header.site');
addEventListener('scroll',()=>{hd.classList.toggle('scrolled',scrollY>40)},{passive:true});
const nt=document.getElementById('nav-toggle');
if(nt){nt.addEventListener('click',()=>{document.getElementById('mobnav').classList.toggle('open')})}
// "View in 3D": swap a card thumbnail for the live Sketchfab viewer
document.addEventListener('click',e=>{
  const b=e.target.closest('[data-embed]');if(!b)return;
  e.preventDefault();
  const ph=b.closest('.ph');if(!ph)return;
  const f=document.createElement('iframe');
  f.src='https://sketchfab.com/models/'+b.dataset.embed+'/embed?autostart=1&ui_theme=dark&ui_infos=0&ui_watermark=0';
  f.allow='autoplay; fullscreen; xr-spatial-tracking';f.allowFullscreen=true;f.title='3D model';
  ph.innerHTML='';ph.classList.add('live');ph.appendChild(f);
});
// count-up animation on impact numbers
(function(){
  const els=document.querySelectorAll('.cnt');
  if(!els.length)return;
  if(matchMedia('(prefers-reduced-motion: reduce)').matches)return;
  const io=new IntersectionObserver(entries=>{
    entries.forEach(en=>{
      if(!en.isIntersecting)return;
      io.unobserve(en.target);
      const el=en.target,n=+el.dataset.n,s=el.dataset.s||'+',t0=performance.now(),dur=1400;
      function tick(t){
        const p=Math.min(1,(t-t0)/dur),e=1-Math.pow(1-p,3);
        el.textContent=Math.round(n*e)+s;
        if(p<1)requestAnimationFrame(tick);
      }
      requestAnimationFrame(tick);
    });
  },{threshold:.4});
  els.forEach(e=>io.observe(e));
})();

// ---------------- galleries: feature viewers + the object overlay ----------------
(function(){
  const ov=document.getElementById('gov');
  if(!ov)return;
  const objs=window.GAL||[];
  const stage=ov.querySelector('.stage'), label=ov.querySelector('.label');
  let idx=-1;

  // a feature object loads its viewer on click, in place
  document.querySelectorAll('.feat .go').forEach(b=>{
    b.addEventListener('click',()=>{
      const st=b.closest('.stage'), f=document.createElement('iframe');
      f.src='https://sketchfab.com/models/'+st.dataset.uid+'/embed?autostart=1&transparent=1&ui_theme=dark&ui_infos=0&ui_watermark=0';
      f.allow='autoplay; fullscreen; xr-spatial-tracking';f.allowFullscreen=true;
      f.title=st.dataset.title||'3D model';
      st.classList.add('live');st.appendChild(f);
    });
  });

  function esc(t){const d=document.createElement('div');d.textContent=t==null?'':t;return d.innerHTML}

  function show(i){
    if(i<0||i>=objs.length)return;
    idx=i;const o=objs[i];
    stage.innerHTML='';
    const f=document.createElement('iframe');
    f.src='https://sketchfab.com/models/'+o.uid+'/embed?autostart=1&transparent=1&ui_theme=dark&ui_infos=0&ui_watermark=0';
    f.allow='autoplay; fullscreen; xr-spatial-tracking';f.allowFullscreen=true;f.title=o.t+' 3D model';
    stage.appendChild(f);
    let rows='<dt>'+esc(o.hallLabel)+'</dt><dd>'+esc(o.place)+'</dd>';
    if(o.period)rows+='<dt>Period</dt><dd>'+esc(o.period)+'</dd>';
    if(o.scan)rows+='<dt>Scanned by</dt><dd>'+o.scan+'</dd>';
    if(o.opt)rows+='<dt>Optimized by</dt><dd>'+o.opt+'</dd>';
    rows+='<dt>Record</dt><dd>'+(o.gr?'Preservation scan and game-ready twin':'Preservation scan')+'</dd>';
    label.innerHTML='<div class="k">'+esc(o.hall)+'</div><h3>'+esc(o.t)+'</h3>'
      +'<dl>'+rows+'</dl><p>'+esc(o.d)+'</p>'
      +'<a class="more" href="'+o.h+'">Open the full record</a>';
    ov.classList.add('on');document.body.style.overflow='hidden';
    ov.querySelector('.x').focus();
  }
  function close(){ov.classList.remove('on');stage.innerHTML='';document.body.style.overflow=''}

  document.querySelectorAll('.plinth').forEach(p=>{
    p.addEventListener('click',()=>show(+p.dataset.i));
  });
  ov.querySelector('.x').addEventListener('click',close);
  ov.querySelector('.prev').addEventListener('click',()=>show((idx-1+objs.length)%objs.length));
  ov.querySelector('.next').addEventListener('click',()=>show((idx+1)%objs.length));
  ov.addEventListener('click',e=>{if(e.target===ov)close()});
  addEventListener('keydown',e=>{
    if(!ov.classList.contains('on'))return;
    if(e.key==='Escape')close();
    if(e.key==='ArrowLeft')show((idx-1+objs.length)%objs.length);
    if(e.key==='ArrowRight')show((idx+1)%objs.length);
  });
})();
"""

# cache-buster: browsers keep the old stylesheet after a deploy unless the URL changes
# the 3D walk's module script lives in assets-src/walk.js so it stays editable as real JS
with open(os.path.join(HERE, "assets-src", "walk.js")) as _f:
    WALK_JS = _f.read()
with open(os.path.join(HERE, "ref", "museum-3d.json")) as _f:
    WALK_CFG = json.load(_f)
THREE_V = "0.169.0"
THREE_CDN = f"https://cdn.jsdelivr.net/npm/three@{THREE_V}"
# Nura loads herself in three dimensions once a visitor has settled on a page, so every page
# needs to know where "three" is. Declared in the head because an import map has to come
# before the first module import, and only once per document.
THREE_MAP = ('<script type="importmap">{"imports":{"three":"' + THREE_CDN + '/build/three.module.js",'
             '"three/addons/":"' + THREE_CDN + '/examples/jsm/"}}</script>')


ASSET_V = hashlib.md5((CSS + JS + WALK_JS).encode()).hexdigest()[:8]

# ---------------------------------------------------------------- svg icons

ICO_IG = '<svg viewBox="0 0 24 24"><path d="M12 2.2c3.2 0 3.6 0 4.9.1 1.2.1 1.8.2 2.2.4.6.2 1 .5 1.4.9.4.4.7.8.9 1.4.2.4.4 1 .4 2.2.1 1.3.1 1.7.1 4.9s0 3.6-.1 4.9c-.1 1.2-.2 1.8-.4 2.2-.2.6-.5 1-.9 1.4-.4.4-.8.7-1.4.9-.4.2-1 .4-2.2.4-1.3.1-1.7.1-4.9.1s-3.6 0-4.9-.1c-1.2-.1-1.8-.2-2.2-.4-.6-.2-1-.5-1.4-.9-.4-.4-.7-.8-.9-1.4-.2-.4-.4-1-.4-2.2C2.2 15.6 2.2 15.2 2.2 12s0-3.6.1-4.9c.1-1.2.2-1.8.4-2.2.2-.6.5-1 .9-1.4.4-.4.8-.7 1.4-.9.4-.2 1-.4 2.2-.4C8.4 2.2 8.8 2.2 12 2.2m0 3.6a6.2 6.2 0 1 0 0 12.4 6.2 6.2 0 0 0 0-12.4m0 10.2a4 4 0 1 1 0-8 4 4 0 0 1 0 8m6.4-10.4a1.4 1.4 0 1 1-2.9 0 1.4 1.4 0 0 1 2.9 0"/></svg>'
ICO_WEB = '<svg viewBox="0 0 24 24"><path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20m6.9 6h-3a15.6 15.6 0 0 0-1.4-3.6A8 8 0 0 1 18.9 8M12 4a14 14 0 0 1 1.9 4h-3.8A14 14 0 0 1 12 4M4.3 14a8 8 0 0 1 0-4h3.4a16.5 16.5 0 0 0 0 4zm.8 2h3a15.6 15.6 0 0 0 1.4 3.6A8 8 0 0 1 5.1 16m3-8h-3a8 8 0 0 1 4.4-3.6A15.6 15.6 0 0 0 8.1 8M12 20a14 14 0 0 1-1.9-4h3.8A14 14 0 0 1 12 20m2.3-6H9.7a14.7 14.7 0 0 1 0-4h4.6a14.7 14.7 0 0 1 0 4m.3 5.6a15.6 15.6 0 0 0 1.4-3.6h3a8 8 0 0 1-4.4 3.6m1.7-5.6a16.5 16.5 0 0 0 0-4h3.4a8 8 0 0 1 0 4z"/></svg>'
ICO_MAIL = '<svg viewBox="0 0 24 24"><path d="M20 4H4a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2m0 4-8 5-8-5V6l8 5 8-5z"/></svg>'
ICO_GH = '<svg viewBox="0 0 24 24"><path d="M12 .5A12 12 0 0 0 8.2 23.9c.6.1.8-.3.8-.6v-2.2c-3.3.7-4-1.6-4-1.6-.6-1.4-1.4-1.8-1.4-1.8-1.1-.7.1-.7.1-.7 1.2.1 1.8 1.2 1.8 1.2 1.1 1.8 2.8 1.3 3.5 1 .1-.8.4-1.3.8-1.6-2.7-.3-5.5-1.3-5.5-5.9 0-1.3.5-2.4 1.2-3.2-.1-.3-.5-1.5.1-3.2 0 0 1-.3 3.3 1.2a11.5 11.5 0 0 1 6 0c2.3-1.5 3.3-1.2 3.3-1.2.7 1.7.3 2.9.1 3.2.8.8 1.2 1.9 1.2 3.2 0 4.6-2.8 5.6-5.5 5.9.4.4.8 1.1.8 2.2v3.3c0 .3.2.7.8.6A12 12 0 0 0 12 .5"/></svg>'
ICO_SF = '<svg viewBox="0 0 24 24"><path d="M12 2 2 7v10l10 5 10-5V7zm0 2.2 7.5 3.8L12 11.8 4.5 8zM4 9.6l7 3.5v6.7l-7-3.5zm9 10.2v-6.7l7-3.5v6.7z"/></svg>'
ICO_YT = '<svg viewBox="0 0 24 24"><path d="M23.5 6.2a3 3 0 0 0-2.1-2.1C19.5 3.6 12 3.6 12 3.6s-7.5 0-9.4.5A3 3 0 0 0 .5 6.2 31 31 0 0 0 0 12a31 31 0 0 0 .5 5.8 3 3 0 0 0 2.1 2.1c1.9.5 9.4.5 9.4.5s7.5 0 9.4-.5a3 3 0 0 0 2.1-2.1A31 31 0 0 0 24 12a31 31 0 0 0-.5-5.8M9.6 15.6V8.4l6.2 3.6z"/></svg>'


def link_icon(u):
    """(icon svg, label) for a profile link, only the platforms a volunteer actually provided are shown."""
    if u.startswith("mailto:"):
        return ICO_MAIL, "Email"
    h = re.sub(r"^https?://(www\.)?", "", u).split("/")[0].lower()
    for k, ico, lab in (("linkedin.com", ICO_LI, "LinkedIn"), ("instagram.com", ICO_IG, "Instagram"),
                        ("github.com", ICO_GH, "GitHub"), ("sketchfab.com", ICO_SF, "Sketchfab"),
                        ("youtube.com", ICO_YT, "YouTube")):
        if k in h:
            return ico, lab
    return ICO_WEB, h


ICO_SEARCH = '<svg viewBox="0 0 24 24"><path d="M15.5 14h-.8l-.3-.3A6.5 6.5 0 1 0 14 15.5l.3.3v.8l5 5 1.5-1.5-5-5zm-6 0a4.5 4.5 0 1 1 0-9 4.5 4.5 0 0 1 0 9"/></svg>'
ICO_FB = '<svg viewBox="0 0 24 24"><path d="M22 12a10 10 0 1 0-11.6 9.9v-7H7.9V12h2.5V9.8c0-2.5 1.5-3.9 3.8-3.9 1.1 0 2.2.2 2.2.2v2.4h-1.2c-1.2 0-1.6.8-1.6 1.6V12h2.7l-.4 2.9h-2.3v7A10 10 0 0 0 22 12"/></svg>'
ICO_LI = '<svg viewBox="0 0 24 24"><path d="M4.98 3.5C4.98 4.88 3.87 6 2.5 6S0 4.88 0 3.5 1.12 1 2.5 1s2.48 1.12 2.48 2.5M.2 8h4.6v14.8H.2zm7.6 0h4.4v2h.1c.6-1.2 2.1-2.4 4.4-2.4 4.7 0 5.5 3.1 5.5 7.1v8.1h-4.6v-7.2c0-1.7 0-3.9-2.4-3.9s-2.8 1.9-2.8 3.8v7.3H7.8z"/></svg>'

# ---------------------------------------------------------------- shell

# Laura's review of 8 October 2026, with Ines's exceptions: Volunteer, the Scanning Guide,
# Community and Impact in numbers stay; Submit a model, Services and Browse every scan leave
# the menu (the pages still exist and are linked where they belong).
NAV = [
    ("Home", "index.html"),
    ("Digital Projects", "explore.html", [
        ("Explore in 3D", "explore.html"),
        ("Tanit XR Galleries", "galleries.html"),
        ("Virtual Museum", "museum.html"),
    ]),
    ("About", "about.html", [
        ("Our story", "about.html"),
        ("Community", "community.html"),
        ("Impact in numbers", "impact.html"),
        ("Events", "events.html"),
        ("Press and awards", "press.html"),
        ("Our 2026", "year-2026.html"),
    ]),
    ("Our People", "team.html"),
    ("Stories", "news.html"),
    ("Get Involved", "volunteer.html", [
        ("Volunteer", "volunteer.html"),
        ("Scanning Guide", "scanning-guide.html"),
        ("Splats With Phones course", "splats-with-phones.html"),
        ("Bring it to your region", "unique-mappers.html"),
        ("Partner with us", "partners.html"),
        ("Opportunities board", "opportunities.html"),
        ("Member profile", "create-profile.html"),
    ]),
    ("Contact", "contact.html"),
]


def lang_switcher(fname):
    """EN / FR / ع links pointing at this page's siblings in the other languages."""
    if fname in ("404.html",):  # English-only pages, send to the homepages
        fname = "index.html"
    out = []
    for code, d in LANG_DIRS.items():
        if code == LANG:
            href, cls = "#", ' class="on"'
        else:
            up = "../" if LANG != "en" else ""
            href, cls = f"{up}{d}{fname}", ""
        out.append(f'<a href="{href}"{cls} lang="{code}">{LANG_NAMES[code]}</a>')
    return f'<div class="langs">{"".join(out)}</div>'


def _nav_items(entries, active):
    items = []
    for entry in entries:
        name, href, sub = entry[0], entry[1], (entry[2] if len(entry) > 2 else None)
        on = ' class="on"' if href == active else ""
        if sub:
            menu = "".join(f'<a href="{h}">{n}</a>' for n, h in sub)
            items.append(f'<div class="drop"><a href="{href}"{on}>{name}</a><div class="menu">{menu}</div></div>')
        else:
            items.append(f'<a href="{href}"{on}>{name}</a>')
    return "".join(items)


def header_html(active, transparent, fname="index.html"):
    logo = img("tanitxr-logo_red_vertical.png", 300, as_jpeg=False)
    left = _nav_items(NAV[:3], active)     # Home, Digital Projects, About
    right = _nav_items(NAV[3:], active)    # Our Team, News, Get Involved, Contact
    socials = f"""<div class="socials">
<a href="{INSTAGRAM}" target="_blank" rel="noopener" aria-label="Instagram">{ICO_IG}</a>
<a href="{LINKEDIN}" target="_blank" rel="noopener" aria-label="LinkedIn">{ICO_LI}</a>
<a href="{FACEBOOK}" target="_blank" rel="noopener" aria-label="Facebook">{ICO_FB}</a>
</div>"""
    donate = f'<a class="donate" href="support.html">Donate</a>'
    find = (f'<a class="sx-open" href="search.html" aria-label="{term("Search")}" title="{term("Search")}">'
            '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7"/>'
            '<path d="M20 20l-3.8-3.8"/></svg></a>')
    cls = "site" if transparent else "site solid"
    return f"""<header class="{cls}"><div class="bar">
<div class="hside hl">{socials}{find}<div class="hlinks">{left}</div></div>
<a class="logo" href="index.html"><img src="{logo}" alt="Tanit XR"></a>
<div class="hside hr"><div class="hlinks">{right}</div><div class="hcta">{donate}{lang_switcher(fname)}</div></div>
<button id="nav-toggle" aria-label="Menu"><span></span><span></span><span></span></button>
</div>
<nav id="mobnav">{_nav_items(NAV, active)}
<a class="sx-mob" href="search.html">{term("Search")}</a>
{donate}
{lang_switcher(fname)}
</nav></header>"""


def latest_stories(n=3):
    """The newest stories (announcements only fill the gap if there are too few stories)."""
    newest = sorted(NEWS, key=lambda x: x["date"], reverse=True)
    return ([x for x in newest if not is_note(x)] + [x for x in newest if is_note(x)])[:n]


def trending_html():
    # This block sits above the footer of every page. It used to be a fixed "Trending now"
    # list (two scans and the two oldest posts), so a new story never showed up in it.
    rows = []
    for x in latest_stories(3):
        t = img(x["img"], 300) if x.get("img") else None
        timg = f'<img src="{t}" alt="{esc(x["title"])}" loading="lazy">' if t else ""
        rows.append(f'<a href="{x["href"]}">{timg}<span>{esc(x["title"])}</span></a>')
    return f"""<section class="trend pad-sm"><div class="wrap">
<h3>{term("Latest stories")}</h3><div class="row">{''.join(rows)}</div>
<p class="trend-all"><a href="news.html">{term("All news and stories")} →</a></p></div></section>"""


def footer_html():
    return f"""<footer class="site"><div class="wrap"><div class="cols">
<div><h4>About Tanit XR</h4>
<p>Tanit XR is a nonprofit initiative working to digitally preserve Tunisia’s cultural heritage before it
disappears to time, weather, or neglect. Through 3D scanning, an open digital archive, and immersive AR/VR
experiences, we make mosaics, statues, and historic sites accessible to students, researchers, and the
public everywhere.</p>
<div class="fsoc">
<a href="{INSTAGRAM}" target="_blank" rel="noopener" aria-label="Instagram">{ICO_IG}</a>
<a href="{LINKEDIN}" target="_blank" rel="noopener" aria-label="LinkedIn">{ICO_LI}</a>
<a href="{FACEBOOK}" target="_blank" rel="noopener" aria-label="Facebook">{ICO_FB}</a>
</div></div>
<div><h4>Explore</h4>
<a href="archive.html">Archive</a>
<a href="explore.html">Explore in 3D</a>
<a href="galleries.html">Galleries</a>
<a href="community.html">Community</a>
<a href="events.html">Events</a>
<a href="museum.html">Virtual Museum</a>
<a href="news.html">Stories</a>
<a href="opportunities.html">Opportunities</a></div>
<div><h4>Get Involved</h4>
<a href="volunteer.html" style="color:var(--gold);font-weight:700">Volunteer →</a>
<a href="partners.html">Partner with us</a>
<a href="splats-with-phones.html">Splats With Phones course</a>
<a href="support.html">Donate</a>
<a href="contact.html">Contact</a></div>
<div><h4>Contact</h4>
<a href="mailto:{EMAIL}">Email: {EMAIL}</a>
<a href="tel:{PHONE.replace(' ','')}">Phone: {PHONE}</a>
<p style="margin-top:14px;font-size:13.5px">Fiscally sponsored by Florida Community Innovation, a U.S. 501(c)(3) nonprofit.</p></div>
</div><div class="base">
<span>© 2026 Tanit XR. All rights reserved.</span>
<span><a href="privacy.html">Privacy Policy</a></span>
</div></div></footer>"""


_tr_cache = {}

def _tr_patterns(lang):
    """Compiled (pattern, replacement) pairs, longest key first, whitespace-tolerant."""
    if lang not in _tr_cache:
        import translations
        table = translations.FR if lang == "fr" else translations.AR
        pats = []
        for k in sorted(table, key=len, reverse=True):
            # the page is de-dashed before the table runs (see page()), so a key written with
            # an em dash has to be matched in its de-dashed form too
            kk = re.sub(r"[ \t]*\u2014[ \t]*", ", ", k)
            body = r"\s+".join(re.escape(w) for w in kk.split())
            # a key that starts or ends in a letter matches whole words only: 'Explore' must
            # not eat the front of 'Explorer', nor 'Map' the middle of 'Mappers'
            if kk[:1].isalnum():
                body = r"(?<![A-Za-z0-9\u00C0-\u024F])" + body
            if kk[-1:].isalnum():
                body = body + r"(?![A-Za-z0-9\u00C0-\u024F])"
            v = table[k]
            if lang == "ar":
                v = _arabic_typography(v)
            pats.append((re.compile(body), v))
        _tr_cache[lang] = pats
    return _tr_cache[lang]


_AR_MONTHS = {"يناير": "جانفي", "فبراير": "فيفري", "أبريل": "أفريل", "مايو": "ماي",
              "يونيو": "جوان", "يوليو": "جويلية", "أغسطس": "أوت"}


def _arabic_typography(v):
    """Arabic comma and question mark between Arabic words, Tunisian month names."""
    v = re.sub(r"(?<=[\u0600-\u06FF])\s*,\s*(?=[\u0600-\u06FF0-9])", "، ", v)
    v = re.sub(r"(?<=[\u0600-\u06FF])\?", "؟", v)
    for a, b in _AR_MONTHS.items():
        v = re.sub(r"(?<![\u0600-\u06FF])" + a + r"(?![\u0600-\u06FF])", b, v)
    return v


# attributes the table must never rewrite: ids and classes are looked up by scripts, links
# and file names must stay what they are
_ATTR_SKIP = re.compile(
    r"""(\s(?:id|class|name|for|href|src|srcset|style|type|rel|hreflang|lang|dir|action|method
       |enctype|target|role|itemprop|property|aria-controls|aria-labelledby|aria-describedby
       |data-tab|data-track|data-i|data-artist|data-slug)=(?:"[^"]*"|'[^']*'))""", re.X)


def _translate(doc):
    """Apply the current language's string table to everything outside <script> blocks."""
    if LANG == "en":
        return doc.replace("<!--notr-->", "").replace("<!--/notr-->", "")
    pats = _tr_patterns(LANG)
    # <!--notr--> ... <!--/notr--> marks a block that is already in its own language (the El Jem
    # page shows the same abstract in English, French and Arabic): the table must leave it alone
    parts = re.split(r"(<script.*?</script>|<!--notr-->.*?<!--/notr-->)", doc, flags=re.S)
    for i, part in enumerate(parts):
        if part.startswith("<script"):
            continue
        if part.startswith("<!--notr-->"):
            parts[i] = part[len("<!--notr-->"):-len("<!--/notr-->")]
            continue
        bits = _ATTR_SKIP.split(part)
        for j in range(0, len(bits), 2):
            b = bits[j]
            for pat, repl in pats:
                b = pat.sub(lambda m, v=repl: v, b)
            bits[j] = b
        parts[i] = "".join(bits)
    return "".join(parts)


FONTS_LATIN = ("https://fonts.googleapis.com/css2?family=Yeseva+One&family=Roboto:ital,wght@0,400;0,500;"
               "0,700;1,400&family=Roboto+Slab:wght@400;500&display=swap")
FONTS_ARABIC = ("https://fonts.googleapis.com/css2?family=El+Messiri:wght@400;600&family=Tajawal:wght@400;"
                "500;700&display=swap")


# Where the site lives. Swap this for https://tanitxr.org/ at the DNS cutover and every
# link preview follows.
SITE_URL = "https://inestanitxr.github.io/tanitxr.org/"
_domain_file = os.path.join(HERE, "ref", "domain.txt")
CUSTOM_DOMAIN = open(_domain_file).read().strip() if os.path.exists(_domain_file) else ""
if CUSTOM_DOMAIN:
    SITE_URL = f"https://{CUSTOM_DOMAIN}/"

# Where a copy of every form submission goes, so a submission can be reviewed and approved
# instead of living only in an inbox. Empty until the Apps Script web app is deployed, and the
# site then behaves exactly as before. See ref/forms/submissions.gs.
_forms_file = os.path.join(HERE, "ref", "forms.json")
FORMS_CFG = json.load(open(_forms_file)) if os.path.exists(_forms_file) else {}
FORM_SHEET = (FORMS_CFG.get("sheet_endpoint") or "").strip()

with open(os.path.join(HERE, "ref", "analytics.json")) as _f:
    ANALYTICS = json.load(_f)


def thanks_next(kind):
    """FormSubmit needs an absolute URL to send people back to after the captcha."""
    return f'<input type="hidden" name="_next" value="{SITE_URL}{LANG_DIRS[LANG]}thank-you/?from={kind}">'


def analytics_tag():
    """Privacy-friendly visitor counting, only if a code is configured. No cookies either way."""
    cf = (ANALYTICS.get("cloudflare_token") or "").strip()
    gc = (ANALYTICS.get("goatcounter_code") or "").strip()
    if cf:
        return ('<script defer src="https://static.cloudflareinsights.com/beacon.min.js" '
                f'data-cf-beacon=\'{{"token": "{cf}"}}\'></script>')
    if gc:
        return (f'<script data-goatcounter="https://{gc}.goatcounter.com/count" '
                'async src="//gc.zgo.at/count.js"></script>')
    return ""


# Ines's copy carries no em dashes. Imported text (old posts, model descriptions, scraped
# bios) arrives full of them, so every page is normalised once, outside its script blocks.
_SCRIPT_SPLIT = re.compile(r"(<script\b.*?</script>)", re.S)
_EXT_A = re.compile(r'<a\s+([^>]*?href="(https?://[^"]+)"[^>]*?)>', re.I | re.S)


def offsite_opens_away(html):
    """Any link that leaves tanitxr.org opens in its own tab.

    Somebody reading an article follows a citation and their place in the Collection, the
    object they were turning and the article they were halfway through are all gone. This is
    applied to the finished page rather than to each place a link is written, so it covers the
    article bodies and the opportunity board, which come from elsewhere, and anything added
    later without anyone having to remember. rel="noopener" goes with it: a page opened this
    way can otherwise reach back into the one that opened it."""
    parts = _SCRIPT_SPLIT.split(html)

    def fix(m):
        attrs, href = m.group(1), m.group(2)
        if "tanitxr.org" in href or re.search(r"\btarget\s*=", attrs, re.I):
            return m.group(0)
        rel = re.search(r'rel="([^"]*)"', attrs, re.I)
        if rel:
            vals = sorted(set(rel.group(1).split()) | {"noopener"})
            attrs = attrs[:rel.start()] + f'rel="{" ".join(vals)}"' + attrs[rel.end():]
        else:
            attrs = attrs.rstrip() + ' rel="noopener"'
        return f'<a {attrs} target="_blank">'

    for i in range(0, len(parts), 2):
        parts[i] = _EXT_A.sub(fix, parts[i])
    return "".join(parts)


def dedash(html):
    parts = _SCRIPT_SPLIT.split(html)
    for i in range(0, len(parts), 2):
        parts[i] = re.sub(r"[ \t]*\u2014[ \t]*", ", ", parts[i])
    return "".join(parts)


PAGE_META = {}   # fname -> (title, description, card image), for the legacy redirect stubs


def social_img(name):
    """A true 1200x630 preview card, cropped to fill. Link scrapers (LinkedIn, Slack, WhatsApp,
    iMessage, Facebook) want landscape; a portrait image gets shrunk to a thumbnail or dropped."""
    key = ("__card__", name)
    if key in _img_cache:
        return _img_cache[key]
    # already cropped on an earlier build: the original is not needed to say so
    _stem = slugify(os.path.splitext(os.path.basename(str(name).split("?")[0]))[0])
    if _stem and os.path.exists(os.path.join(IMG_OUT, f"{_stem}-card.jpg")):
        _img_cache[key] = f"assets/img/{_stem}-card.jpg"
        return _img_cache[key]
    src = _source_for(name)
    stem = slugify(os.path.splitext(os.path.basename(src))[0])
    out_name = f"{stem}-card.jpg"
    out_path = os.path.join(IMG_OUT, out_name)
    rel = f"assets/img/{out_name}"
    if not os.path.exists(out_path):
        w = h = 0
        r = subprocess.run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", src], capture_output=True, text=True)
        for line in r.stdout.splitlines():
            if "pixelWidth:" in line:
                w = int(line.split(":")[1])
            elif "pixelHeight:" in line:
                h = int(line.split(":")[1])
        if w and h:
            scale = max(1200 / w, 630 / h)
            nw, nh = max(1200, round(w * scale)), max(630, round(h * scale))
            tmp = out_path + ".tmp.jpg"
            subprocess.run(["sips", "--resampleHeightWidth", str(nh), str(nw),
                            "-s", "format", "jpeg", "-s", "formatOptions", "80", src, "--out", tmp],
                           capture_output=True, text=True)
            subprocess.run(["sips", "-c", "630", "1200", tmp, "--out", out_path], capture_output=True, text=True)
            if os.path.exists(tmp):
                os.remove(tmp)
        if not os.path.exists(out_path):
            return img(name, 1200, as_jpeg="jpeg")
    _img_cache[key] = rel
    return rel


# Who she is talking to depends entirely on where they are standing. Somebody on the
# opportunities board most likely arrived from LinkedIn and has never heard of us, somebody
# on the flat archive has not realised the objects open in 3D, and somebody at the end of an
# article is ready for another one. Every line carries somewhere to go. Several lines per
# page means she does not repeat herself on a second visit, and the ask for a donation can
# happen anywhere, because it matters more than any of the rest.
#
# Each line is (what she says, the button, where the button goes). A destination that is a
# bare path is resolved against the language the visitor is reading; "{next}" is filled in
# by the page itself, with the article or object to send them to next.
NURA_LINES = {
    "en": {
        "home": [
            ("Everything here was scanned by a volunteer with a phone. Start anywhere.",
             "Have a look", "explore/"),
            ("{n} objects, scanned in Tunisia, free for anyone. I can show you around them.",
             "Walk through them", "explore/"),
            ("We are a nonprofit. Everything we make stays free, and volunteers make all of it.",
             "Who we are", "about/"),
        ],
        "archive": [
            ("Every one of these opens in 3D. In the Collection they come one at a time and I tell "
             "you about them.", "Open the Collection", "explore/"),
            ("Pick one and turn it around. That is the whole reason we scan them.",
             "See them in 3D", "explore/"),
            ("A volunteer walked around each of these with a phone. You can see the marks the tools "
             "left.", "Start the tour", "explore/"),
        ],
        "object": [
            ("You can turn this one with your finger. Most people never try.",
             "See it in 3D", "explore/"),
            ("There is more where this came from, and I can talk you through it.",
             "Show me another", "{next}"),
            ("Somebody stood in front of this with a phone so you could see it from here.",
             "Meet the volunteers", "team/"),
        ],
        "news": [
            ("These were written by volunteers, in between everything else.",
             "Read the newest one", "{next}"),
            ("Stories from the people doing the scanning, not a press office.",
             "Meet them", "team/"),
        ],
        "article": [
            ("Take your time with this one. It was written slowly.",
             "Read this one next", "{next}"),
            ("If this one held you, there is another.", "The next story", "{next}"),
            ("The objects in this story are in the archive, in 3D.",
             "Go and see them", "explore/"),
        ],
        "people": [
            ("Every person on this page is a volunteer. Nobody here is paid.",
             "Join them", "volunteer/"),
            ("Somebody on this page scanned something you can pick up and turn.",
             "See their work in 3D", "explore/"),
        ],
        "person": [
            ("This one is a volunteer. Nobody here is paid, including them.",
             "Meet the rest of us", "team/"),
            ("You can turn the things this person scanned, right here on the site.",
             "See their work in 3D", "{next}"),
        ],
        "museum": [
            ("This room is built piece by piece, by people who do it after work.",
             "See what goes inside it", "archive/"),
            ("Everything in this museum was scanned in Tunisia first.",
             "Look at the real objects", "explore/"),
        ],
        "opportunities": [
            ("You came for the board. We are Tanit XR: volunteers scanning Tunisian heritage before "
             "it goes, and giving it away free.", "See what we do", "explore/"),
            ("This board is free, and so is everything else we make. We are a nonprofit run by "
             "volunteers.", "Who we are", "about/"),
            ("While you are here: we scan heritage in 3D and put all of it online for anyone.",
             "Have a look", "archive/"),
        ],
        "join": [
            ("You do not need a good camera. A phone and an afternoon is how most of this was made.",
             "How the scanning works", "scanning-guide/"),
            ("Everyone here started by scanning one thing near them.",
             "See what they made", "explore/"),
        ],
        "support": [
            ("Thank you for even opening this page. This is what keeps the scanning going.",
             "See what it pays for", "explore/"),
        ],
        "other": [
            ("I am Nura. I live in the Collection, but I wander.", "Come and see", "explore/"),
            ("Everything on this site was made by volunteers and costs nothing to use.",
             "Start with the objects", "explore/"),
        ],
        "praise": [
            ("You have been through a few of these now. Thank you for looking properly.",
             "There is more in the Collection", "explore/"),
            ("Most people leave before this. You did not.", "Let me show you the rest", "explore/"),
        ],
        "ask": [
            ("None of this sits behind a paywall, and it never will. A small gift keeps the scanning "
             "going.", "Donate", "{donate}"),
            ("Everyone who made this is a volunteer. What money there is goes on scanning, not on us.",
             "Chip in", "{donate}"),
            ("If you have got something out of this, that is what a donation is for.",
             "Give something", "{donate}"),
        ],
        "hush": "Close",
        "tab": "Nura has something to say",
    },
    "fr": {
        "home": [
            ("Tout ici a été numérisé par un bénévole, avec un téléphone. Commencez où vous voulez.",
             "Jeter un œil", "explore/"),
            ("{n} objets, numérisés en Tunisie, gratuits pour tout le monde. Je peux vous les montrer.",
             "Les parcourir", "explore/"),
            ("Nous sommes une association. Tout ce que nous faisons reste gratuit, et ce sont des "
             "bénévoles qui le font.", "Qui nous sommes", "about/"),
        ],
        "archive": [
            ("Chacun de ces objets s’ouvre en 3D. Dans la Collection, ils arrivent un par un et je "
             "vous en parle.", "Ouvrir la Collection", "explore/"),
            ("Choisissez un objet et faites-le tourner. C’est pour cela qu’on les numérise.",
             "Les voir en 3D", "explore/"),
            ("Un bénévole a tourné autour de chacun d’eux avec un téléphone. On voit encore les "
             "traces des outils.", "Commencer la visite", "explore/"),
        ],
        "object": [
            ("Vous pouvez faire tourner celui-ci avec le doigt. Peu de gens essaient.",
             "Le voir en 3D", "explore/"),
            ("Il y en a d’autres d’où vient celui-ci, et je peux vous les raconter.",
             "Montrez-m’en un autre", "{next}"),
            ("Quelqu’un s’est tenu devant cet objet avec un téléphone pour que vous puissiez le voir "
             "d’ici.", "Rencontrer les bénévoles", "team/"),
        ],
        "news": [
            ("Ces textes ont été écrits par des bénévoles, entre deux autres choses.",
             "Lire le plus récent", "{next}"),
            ("Des récits écrits par celles et ceux qui numérisent, pas par un service de presse.",
             "Les rencontrer", "team/"),
        ],
        "article": [
            ("Prenez votre temps. Ce texte a été écrit lentement.", "Lire celui-ci ensuite", "{next}"),
            ("Si celui-ci vous a retenu, il y en a un autre.", "Le récit suivant", "{next}"),
            ("Les objets de ce récit sont dans les archives, en 3D.", "Allez les voir", "explore/"),
        ],
        "people": [
            ("Chaque personne sur cette page est bénévole. Personne n’est payé ici.",
             "Les rejoindre", "volunteer/"),
            ("Quelqu’un sur cette page a numérisé un objet que vous pouvez prendre et faire tourner.",
             "Voir leur travail en 3D", "explore/"),
        ],
        "person": [
            ("Cette personne est bénévole. Personne n’est payé ici, elle non plus.",
             "Rencontrer les autres", "team/"),
            ("Vous pouvez faire tourner ce que cette personne a numérisé, ici même.",
             "Voir son travail en 3D", "{next}"),
        ],
        "museum": [
            ("Cette salle se construit pièce par pièce, par des gens qui s’y mettent après le travail.",
             "Voir ce qu’on y met", "archive/"),
            ("Tout ce que contient ce musée a d’abord été numérisé en Tunisie.",
             "Regarder les vrais objets", "explore/"),
        ],
        "opportunities": [
            ("Vous êtes venu pour le tableau. Nous sommes Tanit XR : des bénévoles qui numérisent le "
             "patrimoine tunisien avant qu’il ne disparaisse, et qui le donnent gratuitement.",
             "Voir ce que nous faisons", "explore/"),
            ("Ce tableau est gratuit, comme tout ce que nous faisons. Nous sommes une association de "
             "bénévoles.", "Qui nous sommes", "about/"),
            ("Puisque vous êtes là : nous numérisons le patrimoine en 3D et nous mettons tout en ligne "
             "pour tout le monde.", "Jeter un œil", "archive/"),
        ],
        "join": [
            ("Pas besoin d’un bon appareil photo. Un téléphone et un après-midi : c’est ainsi que "
             "presque tout cela s’est fait.", "Comment on numérise", "scanning-guide/"),
            ("Tout le monde ici a commencé par numériser une seule chose près de chez soi.",
             "Voir ce qu’ils ont fait", "explore/"),
        ],
        "support": [
            ("Merci rien que d’avoir ouvert cette page. C’est ce qui permet de continuer à numériser.",
             "Voir à quoi cela sert", "explore/"),
        ],
        "other": [
            ("Je suis Nura. J’habite la Collection, mais je me promène.", "Venez voir", "explore/"),
            ("Tout sur ce site a été fait par des bénévoles et ne coûte rien.",
             "Commencer par les objets", "explore/"),
        ],
        "praise": [
            ("Vous en avez déjà parcouru plusieurs. Merci de regarder vraiment.",
             "Il y en a d’autres dans la Collection", "explore/"),
            ("La plupart des gens partent avant. Pas vous.", "Laissez-moi vous montrer la suite",
             "explore/"),
        ],
        "ask": [
            ("Rien de tout cela n’est payant, et ne le sera jamais. Un petit don permet de continuer "
             "à numériser.", "Faire un don", "{donate}"),
            ("Tous ceux qui ont fait cela sont bénévoles. L’argent qu’il y a sert à numériser, pas à "
             "nous.", "Participer", "{donate}"),
            ("Si vous y avez trouvé quelque chose, c’est à cela que sert un don.",
             "Donner quelque chose", "{donate}"),
        ],
        "hush": "Fermer",
        "tab": "Nura a quelque chose à dire",
    },
    "ar": {
        "home": [
            ("كل ما هنا مسحه متطوّع بهاتفه. ابدأ من حيث شئت.", "ألق نظرة", "explore/"),
            ("{n} قطعة، مُسحت في تونس، متاحة للجميع مجانًا. أستطيع أن أريك إياها.",
             "تجوّل بينها", "explore/"),
            ("نحن جمعية غير ربحية. كل ما نصنعه يبقى مجانيًا، ويصنعه متطوّعون.",
             "من نحن", "about/"),
        ],
        "archive": [
            ("كل قطعة هنا تُفتح بثلاثة أبعاد. في المجموعة تأتي واحدة تلو الأخرى وأحدّثك عنها.",
             "افتح المجموعة", "explore/"),
            ("اختر قطعة وأدرها. لهذا نمسحها أصلًا.", "شاهدها بثلاثة أبعاد", "explore/"),
            ("دار متطوّع حول كل واحدة منها بهاتفه. ما زالت آثار الأدوات ظاهرة.",
             "ابدأ الجولة", "explore/"),
        ],
        "object": [
            ("يمكنك إدارة هذه القطعة بإصبعك. قليلون من يجرّبون.", "شاهدها بثلاثة أبعاد", "explore/"),
            ("هناك المزيد من حيث أتت هذه، وأستطيع أن أحدّثك عنها.", "أرني قطعة أخرى", "{next}"),
            ("وقف أحدهم أمام هذه القطعة بهاتفه لتتمكن أنت من رؤيتها من مكانك.",
             "تعرّف على المتطوّعين", "team/"),
        ],
        "news": [
            ("كتب هذه النصوص متطوّعون، بين مشاغلهم.", "اقرأ الأحدث", "{next}"),
            ("حكايات ممن يقومون بالمسح أنفسهم، لا من مكتب صحفي.", "تعرّف عليهم", "team/"),
        ],
        "article": [
            ("خذ وقتك. كُتب هذا النص على مهل.", "اقرأ هذا بعده", "{next}"),
            ("إن شدّك هذا النص، فهناك غيره.", "الحكاية التالية", "{next}"),
            ("القطع المذكورة في هذه الحكاية موجودة في الأرشيف بثلاثة أبعاد.",
             "اذهب وشاهدها", "explore/"),
        ],
        "people": [
            ("كل شخص في هذه الصفحة متطوّع. لا أحد هنا يتقاضى أجرًا.", "انضم إليهم", "volunteer/"),
            ("أحد من في هذه الصفحة مسح قطعة يمكنك أن تحملها وتديرها.",
             "شاهد عملهم بثلاثة أبعاد", "explore/"),
        ],
        "person": [
            ("هذا الشخص متطوّع. لا أحد هنا يتقاضى أجرًا، ولا هو.", "تعرّف على البقية", "team/"),
            ("يمكنك إدارة ما مسحه هذا الشخص، هنا على الموقع.", "شاهد عمله بثلاثة أبعاد", "{next}"),
        ],
        "museum": [
            ("تُبنى هذه القاعة قطعة قطعة، بأيدي أناس يعملون عليها بعد دوامهم.",
             "شاهد ما يوضع فيها", "archive/"),
            ("كل ما في هذا المتحف مُسح في تونس أولًا.", "انظر إلى القطع الحقيقية", "explore/"),
        ],
        "opportunities": [
            ("جئت من أجل اللوحة. نحن تانيت إكس آر: متطوّعون يمسحون التراث التونسي قبل أن يزول، "
             "ويتيحونه مجانًا.", "شاهد ما نقوم به", "explore/"),
            ("هذه اللوحة مجانية، وكذلك كل ما نصنعه. نحن جمعية يديرها متطوّعون.",
             "من نحن", "about/"),
            ("ما دمت هنا: نحن نمسح التراث بثلاثة أبعاد وننشره كاملًا للجميع.",
             "ألق نظرة", "archive/"),
        ],
        "join": [
            ("لا تحتاج كاميرا جيدة. هاتف وبعض الوقت بعد الظهر: هكذا صُنع أغلب هذا.",
             "كيف يتم المسح", "scanning-guide/"),
            ("كل من هنا بدأ بمسح شيء واحد قريب منه.", "شاهد ما صنعوه", "explore/"),
        ],
        "support": [
            ("شكرًا لك لمجرّد فتحك هذه الصفحة. هذا ما يُبقي المسح مستمرًا.",
             "شاهد إلى أين يذهب", "explore/"),
        ],
        "other": [
            ("أنا نورا. أعيش في المجموعة، لكنني أتجوّل.", "تعال وانظر", "explore/"),
            ("كل ما في هذا الموقع صنعه متطوّعون ولا يكلّف شيئًا.", "ابدأ بالقطع", "explore/"),
        ],
        "praise": [
            ("لقد تصفّحت عدة صفحات. شكرًا لأنك تنظر بعناية.", "هناك المزيد في المجموعة", "explore/"),
            ("معظم الناس يغادرون قبل هذا. أنت لم تفعل.", "دعني أريك البقية", "explore/"),
        ],
        "ask": [
            ("لا شيء من هذا خلف حاجز مدفوع، ولن يكون. تبرّع صغير يُبقي المسح مستمرًا.",
             "تبرّع", "{donate}"),
            ("كل من صنع هذا متطوّع. ما يوجد من مال يذهب إلى المسح، لا إلينا.",
             "شارك بتبرّع", "{donate}"),
            ("إن كنت قد استفدت من هذا، فلهذا يكون التبرّع.", "أعطِ شيئًا", "{donate}"),
        ],
        "hush": "إغلاق",
        "tab": "نورا لديها ما تقوله",
    },
}


def nura_kind(fname):
    """Which of her lines fits this page."""
    if fname.startswith("archive/"):
        return "object"
    if fname.startswith("news/"):
        return "article"
    if fname.startswith("team/"):
        return "person"
    return {"index.html": "home", "archive.html": "archive", "galleries.html": "archive",
            "news.html": "news", "team.html": "people", "museum.html": "museum",
            "volunteer.html": "join", "opportunities.html": "opportunities",
            "create-profile.html": "join", "scanning-guide.html": "join",
            "support.html": "support", "donate.html": "support"}.get(fname, "other")


# pages where a companion would be in the way, or where she already exists in person
NURA_SKIP = {"year-2026.html", "explore.html", "404.html", "coming-soon.html", "thank-you.html", "privacy.html"}

# pages where she still has something to say, but asking for money would be rude: the page
# where they are already giving, and every page built around a form to fill in
NURA_NO_ASK = {"support.html", "donate.html", "contact.html", "volunteer.html",
               "create-profile.html", "partners.html", "services.html", "team.html"}


def nura_html(fname, nxt=None):
    """Her lines for this page. `nxt` is (button, path): the one thing this particular page
    can send somebody to that no other page can, an article after this article, another
    object from the same dig, the models a volunteer scanned. Lines that need it are left
    out when the page has none, so she never offers 3D where there is nothing to turn."""
    if fname in NURA_SKIP:
        return ""
    L = NURA_LINES.get(LANG, NURA_LINES["en"])
    root = "/" + LANG_DIRS[LANG]

    def some(key):
        out = []
        for t, label, href in L[key]:
            if href == "{next}":
                if not nxt:
                    continue
                label, href = nxt[0] or label, nxt[1]
            elif href == "{donate}":
                href = root + "support.html"
            elif href and not href.startswith("http"):
                href = root + href
            out.append({"t": t.replace("{n}", str(len(MODELS))),
                        "cta": [label, href]} if label else {"t": t})
        return out

    kind = nura_kind(fname)
    lines = {"hello": some(kind) or some("other"), "praise": some("praise")}
    # no asking for money on the page where they are already giving it, or over a form
    # somebody is in the middle of filling in
    if kind != "support" and fname not in NURA_NO_ASK:
        lines["ask"] = some("ask")
    blob = esc(json.dumps(lines, ensure_ascii=False))
    face = img("nura-companion.png", 258, as_jpeg=False)
    return f"""
<div id="nura" hidden data-lines="{blob}">
  <button id="nura-tab" type="button" aria-label="{esc(L['tab'])}">
    <img id="nura-face" src="{face}" alt="" width="86" height="111" loading="lazy" decoding="async">
    <canvas id="nura-live" hidden></canvas>
  </button>
  <div id="nura-say" role="status" hidden>
    <button id="nura-hush" type="button" aria-label="{esc(L['hush'])}">&times;</button>
    <p id="nura-words"></p>
    <a id="nura-do" href="#" hidden></a>
  </div>
</div>"""


def first_name(full):
    """Dr. Caroline Nickerson is called Caroline, not Dr."""
    parts = [w for w in str(full).split()
             if w.rstrip(".").lower() not in ("dr", "prof", "mr", "ms", "mrs", "mx", "eng")]
    return parts[0] if parts else str(full)


def read_badge_html(kind):
    """The end-of-reading badge, for pages that are actually read to the end: an article and an
    object's page. Google Arts & Culture gives one when you finish a story, and it works because
    it marks finishing something, not arriving. The words live here rather than in the script so
    they get translated with the rest of the page."""
    if kind == "story":
        first = "You read it to the end"
        more = "Three stories read"
        icon, bid, back = "\u2726", "read-story", "news.html"
    else:
        first = "You gave this one your time"
        more = "Ten objects studied"
        icon, bid, back = "\u25c8", "read-object", "archive.html"
    return f"""
<span id="read-end" aria-hidden="true" data-badge="{bid}" style="display:block;height:1px"></span>
<div id="read-toast" hidden>
<span class="rt-icon" aria-hidden="true">{icon}</span>
<div><b>Badge earned</b>
<p class="rt-first">{first}</p>
<p class="rt-more" hidden>{more}</p></div>
<a class="rt-go" href="{back}">More like this</a>
<button id="rt-close" type="button" aria-label="Close">&times;</button></div>"""


def page(fname, title, body, active=None, transparent=False, desc=TAGLINE, trending=True,
         share_img="aug-20260813_124249.jpg", jsonld=None, read_badge=None, nura_next=None,
         share_title=None, head_title=None):
    # like the original site, the menu floats over the page hero photo wherever there is one
    transparent = transparent or 'class="page-hero"' in body
    if LANG == "ar":
        html_attrs = 'lang="ar" dir="rtl"'
        fonts = FONTS_ARABIC
        font_fix = ("<style>:root{--serif:'El Messiri',serif;--sans:'Tajawal',-apple-system,sans-serif;"
                    "--slab:'Tajawal',sans-serif}body{font-size:17.5px}"
                    "header.site .logo span{letter-spacing:.05em}</style>")
    else:
        html_attrs = f'lang="{LANG}"'
        fonts = FONTS_LATIN
        font_fix = ""
    # LinkedIn and the rest need absolute urls, and a real preview image
    if LANG == "en":
        PAGE_META[fname] = (title, desc, share_img)
    # BreadcrumbList mirrors the crumb trail people can see, so a search result or an
    # assistant can say where a page sits instead of quoting a bare URL
    if fname not in ("index.html", "404.html"):
        _base = SITE_URL + LANG_DIRS[LANG]
        _crumbs = [{"@type": "ListItem", "position": 1, "name": "Home", "item": _base}]
        _dirpart = posixpath.dirname(fname)
        if _dirpart:
            _sec = PAGE_META.get(_dirpart + ".html", (_dirpart.replace("-", " ").title(),))[0]
            _crumbs.append({"@type": "ListItem", "position": 2, "name": _sec,
                            "item": f"{_base}{_dirpart}/"})
        _crumbs.append({"@type": "ListItem", "position": len(_crumbs) + 1, "name": title,
                        "item": f"{_base}{fname[:-5]}/"})
        _bc = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": _crumbs}
        if jsonld is None:
            jsonld = [_bc]
        elif isinstance(jsonld, list):
            jsonld = list(jsonld) + [_bc]
        else:
            jsonld = [jsonld, _bc]
    _dir = "" if LANG == "en" else LANG_DIRS[LANG]
    _slug = "" if fname == "index.html" else fname[:-5] + "/"
    page_url = SITE_URL + _dir + _slug
    share_url = SITE_URL + social_img(share_img)
    # the headline a link preview shows. iMessage and WhatsApp print this under the picture,
    # and "Home" says nothing to someone who has never heard of us, so a page can give its own.
    og_title = esc(share_title) if share_title else esc(title) + " \u2013 Tanit XR"
    # the same page in the other languages, so search engines show the right one
    hreflang = "".join(f'<link rel="alternate" hreflang="{c}" href="{SITE_URL}{d}{_slug}">'
                       for c, d in LANG_DIRS.items()) + f'<link rel="alternate" hreflang="x-default" href="{SITE_URL}{_slug}">'
    # structured data: the organisation on every page, plus whatever the page adds
    _org = {"@context": "https://schema.org", "@type": "NGO", "name": "Tanit XR", "url": SITE_URL,
            "logo": SITE_URL + img("tanitxr-logo_red_vertical.png", 300, as_jpeg=False),
            "description": "A volunteer community that 3D-scans Tunisia's endangered heritage with phones and publishes it free in 3D, AR and VR.",
            "foundingDate": "2025", "areaServed": "Tunisia", "email": EMAIL,
            "sameAs": [INSTAGRAM, LINKEDIN, FACEBOOK, "https://sketchfab.com/TanitXR"]}
    _ld = [_org] + (jsonld or [])
    ldjson = "".join('<script type="application/ld+json">' + json.dumps(x, ensure_ascii=False) + '</script>' for x in _ld)

    doc = f"""<!DOCTYPE html>
<html {html_attrs}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(head_title or title)} – TANIT XR</title>
<meta name="description" content="{esc(desc)}">
<link rel="canonical" href="{page_url}">
{hreflang}
<meta property="og:type" content="website">
<meta property="og:site_name" content="Tanit XR">
<meta property="og:locale" content="{LANG}">
<meta property="og:title" content="{og_title}">
<meta property="og:description" content="{esc(desc)}">
<meta property="og:url" content="{page_url}">
<meta property="og:image" content="{share_url}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="{og_title}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{og_title}">
<meta name="twitter:description" content="{esc(desc)}">
<meta name="twitter:image" content="{share_url}">
{ldjson}
<meta name="theme-color" content="#fdf8f0">
<link rel="icon" href="{img('tanitxr-logo_red_vertical.png', 120, as_jpeg=False)}">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="{fonts}" rel="stylesheet">
<link rel="apple-touch-icon" href="{img('cropped-TanitXR-Logo_red_vertical.png', 180, as_jpeg=False)}">
<link rel="stylesheet" href="assets/style.css?v={ASSET_V}">{font_fix}
{'' if 'type="importmap"' in body else THREE_MAP}
</head>
<body>
{header_html(active or fname, transparent, fname)}
{body}
{read_badge_html(read_badge) if read_badge else ''}
{nura_html(fname, nura_next)}
{trending_html() if trending else ''}
{footer_html()}
<script src="assets/site.js?v={ASSET_V}"></script>
{analytics_tag()}
</body>
</html>"""
    # em dashes become ", " before the string table runs: the table is built from the
    # finished pages, which never carry an em dash, so a sentence written with one in the
    # source (the scanning guide has dozens) was translated against text that no key matched
    doc = _translate(dedash(doc))

    # ---- pretty URLs: every page (except the homepage and 404) lives in its own
    # directory, so links are tanitxr.org/archive/ instead of /archive.html
    is_index = fname == "index.html"
    is_404 = fname == "404.html"
    out_dir_rel = LANG_DIRS[LANG] + ("" if (is_index or is_404) else fname[:-5] + "/")
    P = "../" * out_dir_rel.count("/")

    def _pretty_root(root_html):
        d, b = posixpath.split(root_html)
        stem = b[:-5]
        return (d + "/" if d else "") + ("" if stem == "index" else stem + "/")

    def _link_repl(m):
        attr, ups, sub, stem = m.group(1), m.group(2), m.group(3), m.group(4)
        query, anchor = m.group(5) or "", m.group(6) or ""
        old = posixpath.normpath(posixpath.join(LANG_DIRS[LANG], ups + sub + stem + ".html"))
        href = P + _pretty_root(old) + query + anchor
        return f'{attr}="{href or "./"}"'

    # the query string has to be part of the pattern: without it a link like explore.html?tour=1
    # was left alone and pointed at a page inside the current directory, which does not exist
    doc = re.sub(r'(href|src)="((?:\.\./)*)((?:[A-Za-z0-9_-]+/)*)([A-Za-z0-9_-]+)\.html(\?[^"#]*)?(#[^"]*)?"', _link_repl, doc)
    doc = re.sub(r'(href|src|poster)="(?:\.\./)*(assets/[^"]*)"', lambda m: f'{m.group(1)}="{P}{m.group(2)}"', doc)
    # The object viewer on Galleries keeps its links in a <script> as JSON, so the attribute
    # pass above never saw them: all 42 "Open the full record" links pointed at
    # /galleries/archive/<slug>.html, a 404 on every one, in all three languages, since the
    # page was added on 2026-09-17. Same rewrite, applied to that one JSON key.
    def _json_link_repl(m):
        ups, sub, stem, anchor_ = m.group(1), m.group(2), m.group(3), m.group(4) or ""
        old = posixpath.normpath(posixpath.join(LANG_DIRS[LANG], ups + sub + stem + ".html"))
        return '"h": "' + P + _pretty_root(old) + anchor_ + '"'

    doc = re.sub(r'"h":\s*"((?:\.\./)*)((?:[A-Za-z0-9_-]+/)*)([A-Za-z0-9_-]+)\.html(#[^"]*)?"',
                 _json_link_repl, doc)

    doc = re.sub(r'url\((?:\.\./)*(assets/[^)]*)\)', lambda m: f"url({P}{m.group(1)})", doc)
    doc = re.sub(r"fetch\('(?:\.\./)*profiles-live\.json'\)", f"fetch('{P}profiles-live.json')", doc)

    out_dir = os.path.join(DOCS, out_dir_rel)
    os.makedirs(out_dir, exist_ok=True)
    if is_404:
        doc = doc.replace("<head>\n", f'<head>\n<base href="/{LANG_DIRS[LANG]}">\n'
                          '<meta name="robots" content="noindex">\n', 1)
        doc = re.sub(r'<link rel="canonical"[^>]*>\n?', "", doc, count=1)
        doc = re.sub(r'<link rel="alternate" hreflang="[^"]*" href="[^"]*">', "", doc)
    with open(os.path.join(out_dir, "index.html" if not (is_index or is_404) else fname), "w") as f:
        f.write(dedash(doc))
    if not is_404:
        SITEMAP.append(out_dir_rel)
        _search_add(fname, out_dir_rel, doc, desc)
    if not (is_index or is_404):
        # flat alias (archive.html -> archive/) so links shared before the rename keep working
        stem = fname[:-5]
        # The alias is written as a DIRECTORY named "archive.html", not a file. GitHub Pages
        # tries a file of that name first, so a file here would swallow the bare path
        # /archive and serve this stub. As a directory it does not, and /archive gets a real
        # 301 to /archive/, which every crawler follows. /archive.html still works, through
        # its own 301 to /archive.html/.
        alias_file = os.path.join(DOCS, LANG_DIRS[LANG], fname)
        if os.path.isfile(alias_file):
            os.remove(alias_file)
        alias_path = os.path.join(alias_file, "index.html")
        os.makedirs(os.path.dirname(alias_path), exist_ok=True)
        # Absolute, so it cannot resolve to /x/x/ whichever way a client normalises the URL.
        # The alias carries the real page's preview tags: people share a URL without the
        # trailing slash all the time, and a scraper that lands here must still get a card.
        target = f"/{LANG_DIRS[LANG]}{stem}/"
        with open(alias_path, "w") as f:
            f.write(
                f'<!DOCTYPE html><html lang="{LANG}"><head><meta charset="utf-8">'
                f'<title>{esc(title)} \u2013 TANIT XR</title>'
                f'<meta name="description" content="{esc(desc)}">'
                f'<link rel="canonical" href="{page_url}">'
                f'<meta property="og:type" content="website">'
                f'<meta property="og:site_name" content="Tanit XR">'
                f'<meta property="og:title" content="{esc(title)} \u2013 Tanit XR">'
                f'<meta property="og:description" content="{esc(desc)}">'
                f'<meta property="og:url" content="{page_url}">'
                f'<meta property="og:image" content="{share_url}">'
                f'<meta property="og:image:width" content="1200">'
                f'<meta property="og:image:height" content="630">'
                f'<meta name="twitter:card" content="summary_large_image">'
                f'<meta http-equiv="refresh" content="0;url={target}">'
                f'<script>location.replace("{target}"+location.hash);</script></head>'
                f'<body><p><a href="{target}">Continue to {esc(title)}</a></p></body></html>')


# ---- site search: one small JSON file per language, read by search.html in the browser.
# Every page that page() writes is listed with its title, description and opening text.
SEARCH = {}
_SEARCH_SKIP = {"search.html", "thank-you.html", "coming-soon.html", "privacy.html", "create-profile.html"}


def _search_add(fname, out_dir_rel, doc, desc):
    if fname in _SEARCH_SKIP or 'name="robots" content="noindex' in doc:
        return
    kind = ("story" if fname.startswith("news/") else "scan" if fname.startswith("archive/")
            else "person" if fname.startswith("team/") else "page")
    m = re.search(r"<title>(.*?)</title>", doc, re.S)
    title = re.sub(r"\s*[\u2013|-]\s*TANIT XR\s*$", "", htmod.unescape(m.group(1)).strip(), flags=re.I) if m else fname
    main = doc.split("</header>", 1)[-1]
    for stop in ('<section class="trend', '<footer class="site"'):
        main = main.split(stop, 1)[0]
    main = re.sub(r"<(script|style|nav|form)\b.*?</\1>", " ", main, flags=re.S)
    text = re.sub(r"\s+", " ", htmod.unescape(re.sub(r"<[^>]+>", " ", main))).strip()
    thumb = re.search(r'<meta property="og:image" content="([^"]*)"', doc)
    SEARCH.setdefault(LANG, []).append({
        "t": title, "u": "/" + out_dir_rel, "k": kind,
        "d": htmod.unescape(desc or "")[:220],
        "x": text[:6000 if kind == "story" else 900]})


def write_search_index():
    with open(os.path.join(DOCS, LANG_DIRS[LANG], "search.json"), "w", encoding="utf-8") as f:
        json.dump(SEARCH.get(LANG, []), f, ensure_ascii=False, separators=(",", ":"))


def build_search():
    labels = {"story": term("Story"), "scan": term("3D scan"), "person": term("Person"), "page": term("Page")}
    body = f"""
<section class="pad sx-page"><div class="wrap" style="max-width:860px">
<h1 class="sec-title" style="text-align:start">{term("Search the site")}</h1>
<form class="sx-form" role="search" onsubmit="return false">
<input id="sx-q" type="search" autocomplete="off" autofocus aria-label="{term("Search the site")}"
 placeholder="{term("A place, an object, a person, an event")}">
</form>
<p id="sx-count" class="sx-count" aria-live="polite"></p>
<div id="sx-out" data-none="{term("Nothing found for")}" data-n="{term("results")}"
 data-story="{labels['story']}" data-scan="{labels['scan']}" data-person="{labels['person']}" data-page="{labels['page']}"></div>
<p class="sx-hint">{term("Try")}: <a href="search.html?q=Carthage">Carthage</a> · <a href="search.html?q=mosaic">mosaic</a> ·
<a href="search.html?q=embassy">embassy</a> · <a href="search.html?q=workshop">workshop</a> · <a href="search.html?q=Kairouan">Kairouan</a></p>
</div></section>
<script>
(function(){{
  const q=document.getElementById('sx-q'),out=document.getElementById('sx-out'),cnt=document.getElementById('sx-count');
  const norm=s=>(s||'').toLowerCase().normalize('NFD').replace(/[\\u0300-\\u036f\\u064b-\\u0652]/g,'');
  const escH=s=>{{const d=document.createElement('span');d.textContent=s||'';return d.innerHTML}};
  let idx=null;
  fetch('/{LANG_DIRS[LANG]}search.json').then(r=>r.json()).then(j=>{{
    idx=j.map(e=>({{e,t:norm(e.t),d:norm(e.d),x:norm(e.x)}}));run();}}).catch(()=>{{}});
  function snippet(e,words){{
    const nx=norm(e.x);let at=-1;
    for(const w of words){{at=nx.indexOf(w);if(at>=0)break}}
    if(at<0||words.every(w=>norm(e.t).includes(w)))return e.d||e.x.slice(0,170);
    const a=Math.max(0,at-70);
    return (a?'…':'')+e.x.slice(a,at+130)+'…';
  }}
  function run(){{
    if(!idx)return;
    const words=norm(q.value).split(/\\s+/).filter(w=>w.length>1);
    if(!words.length){{out.innerHTML='';cnt.textContent='';return}}
    const hits=[];
    for(const r of idx){{
      let sc=0,ok=true;
      for(const w of words){{
        const a=r.t.includes(w),b=r.d.includes(w),c=r.x.includes(w);
        if(!(a||b||c)){{ok=false;break}}
        sc+=(a?6:0)+(b?2:0)+(c?1:0);
      }}
      if(ok){{if(r.e.k==='story')sc+=2;hits.push([sc,r.e])}}
    }}
    hits.sort((a,b)=>b[0]-a[0]);
    cnt.textContent=hits.length?hits.length+' '+out.dataset.n:out.dataset.none+' "'+q.value.trim()+'"';
    out.innerHTML=hits.slice(0,40).map(([s,e])=>'<a class="sx-hit" href="'+e.u+'"><span class="sx-kind sx-'+e.k+'">'
      +escH(out.dataset[e.k])+'</span><b>'+escH(e.t)+'</b><span class="sx-snip">'+escH(snippet(e,words))+'</span></a>').join('');
    try{{history.replaceState(null,'','?q='+encodeURIComponent(q.value.trim()))}}catch(_){{}}
  }}
  q.value=new URLSearchParams(location.search).get('q')||'';
  let t;q.addEventListener('input',()=>{{clearTimeout(t);t=setTimeout(run,120)}});
}})();
</script>"""
    page("search.html", term("Search"), body, trending=False,
         desc="Search Tanit XR: every 3D scan, story, person and page on the site.")


def page_hero(title, crumb=None, bg=None, pos="center"):
    bg = bg or "aug-PXL_0811_151718.jpg"
    bgd = (f'<div class="bg" style="background-image:url({img(bg, 1800, as_jpeg=True)});'
           f'background-position:{pos}"></div>')
    return f"""<div class="page-hero">{bgd}<div class="wrap">
<h1>{title}</h1>
<div class="crumb"><a href="index.html">Home</a> &nbsp;›&nbsp; {crumb or title}</div>
</div></div>"""


# ---------------------------------------------------------------- data prep

def _clean_wp_content(c):
    """Turn WordPress post HTML into clean prose HTML with local images."""
    c = re.sub(r"<!--.*?-->", "", c, flags=re.S)
    c = re.sub(r"<div id=['\"]jp-relatedposts.*", "", c, flags=re.S)
    c = re.sub(r"<div class=['\"]sharedaddy.*", "", c, flags=re.S)
    # localize images: replace <img ...> with local processed copy
    def fix_img(m):
        tag = m.group(0)
        src = re.search(r'src="([^"]+)"', tag)
        if not src:
            return ""
        u = src.group(1)
        # wp-content URLs are localized; a bare filename is a file we already keep in media/
        if "wp-content" not in u and "/" in u:
            return ""
        try:
            local = img(u, 1400)
        except Exception as e:
            print(f"  !! post image {u.split('/')[-1][:50]}: {e}")
            return ""
        alt = re.search(r'alt="([^"]*)"', tag)
        # data-size="small" keeps a low-resolution photo from being stretched across the column
        small = " SMALLIMG" if 'data-size="small"' in tag else ""
        return f'<img{small} src="{local}" alt="{alt.group(1) if alt else ""}" loading="lazy">'
    c = re.sub(r"<img[^>]*>", fix_img, c)
    # strip srcset/sizes remnants and wp class soup on common tags
    c = re.sub(r'\s(?:class|style|id|data-[a-z-]+|srcset|sizes|width|height|decoding|fetchpriority|loading)="[^"]*"',
               "", c)
    c = c.replace("<img SMALLIMG ", '<img style="max-width:240px;display:block;margin-inline:auto" ')
    c = re.sub(r"<(/?)figure[^>]*>", r"", c)
    c = re.sub(r"<figcaption[^>]*>(.*?)</figcaption>",
               r'<p style="font-size:13.5px;color:var(--gray);margin-top:-12px">\1</p>', c, flags=re.S)
    # keep sketchfab/youtube iframes, restore lazy attr
    c = c.replace("<img ", '<img loading="lazy" ')
    c = re.sub(r"<iframe", '<iframe loading="lazy" allow="autoplay; fullscreen; xr-spatial-tracking"', c)
    c = fix_mojibake(c)
    return c


NEWS = json.load(open(os.path.join(HERE, "ref", "news.json")))
_WP_MODELS = json.load(open(os.path.join(HERE, "ref", "models.json")))

# known full location strings, used to complete titles that Sketchfab stored truncated
_PLACES = ["Byrsa Hill, Carthage", "Roman Villas of Carthage", "Tophet of Salammbo, Carthage",
           "Tophet of Salammbo (Carthage)", "Baths of Antoninus", "Water Temple of Zaghouan",
           "Water Temple, Zaghouan", "Medina of Tunis", "Zawiya of Sidi Sahbi",
           "Mausoleum of Sidi Sahbi, Kairouan", "Madrasa Al-Bachia, Medina of Tunis",
           "Medersa Slimanya"]


# Sketchfab caps model names, so some arrive cut off mid-place ("… Roman Villas of Cartha…").
_PLACE_FULL = {
    "Byrsa Hill": "Byrsa Hill, Carthage",
    "Roman villas of Carthage": "Roman Villas of Carthage",
    "Tophet of Salammbo, Carthage": "Tophet of Salammbo, Carthage",
    "Baths of Antoninus": "Baths of Antoninus",
    "Water Temple, Zaghouan": "Water Temple, Zaghouan",
    "Zawiya of Sidi Sahbi": "Mausoleum of Sidi Sahbi, Kairouan",
    "Medina of Tunis": "Medina of Tunis",
    "New Site (Flood)": "Nabeul",
}


def _complete_title(t, place=None):
    t = t.replace("Mausolegt", "Mausoleum")
    t = re.sub(r"^Test Scan\s*[\u2013\u2014-]\s*", "", t)      # a working label, not a name
    t = re.sub(r"\s*(?:…|\.\.\.)\s*$", "", t).rstrip(" –—-,")
    for full in _PLACES:
        if t.endswith(full):
            return t
        for cut in range(len(full) - 1, 3, -1):
            if t.endswith(full[:cut]):
                return t[: len(t) - cut] + full
    # still dangling on a connector: finish it with the artifact's own place
    full = _PLACE_FULL.get(place or "")
    if full and re.search(r"\b(of|the|at|in|from)$", t):
        t = re.sub(r"\s*\b(?:of|the|at|in|from)$", "", t)
        return f"{t} – {full}" if "–" not in t[-28:] else f"{t}, {full}"
    return t


def _clean_model_text(txt):
    txt = fix_mojibake(txt or "")
    txt = re.sub(r"\s*(?:📍|üìç|\bü\S*|�\S*)?\s*\[[\d.,\s-]+\]\s*\(\s*https?://scaniver\.se\S*\s*\)\s*$", "", txt)
    txt = re.sub(r"[�]+\S*", "", txt)
    txt = re.sub(r"https?://scaniver\.se\S*", "", txt)
    txt = re.sub(r"\[([^\]]*)\]\(\s*[^)]*\s*\)", "", txt)  # markdown tag-links from Sketchfab
    txt = re.sub(r"ü\S{1,3}", "", txt)  # residual emoji mojibake
    return re.sub(r"\s+", " ", txt).strip(" .|-–—") + "."


def _drop_byline(txt):
    """Take the writer's name off the front of the prose.

    Every one of these posts opens by naming its author, because on the old site there was
    nowhere else to put it. The page prints a proper byline now, so the same name arriving
    twice reads as a mistake, and it made the excerpt on the news page start with a name
    instead of the story."""
    txt = re.sub(r"^\s*By[:\s][^.\n]{0,80}?(?:\.|\n|$)", "", txt, count=1, flags=re.I)
    # the role on its own line, left behind under the old byline
    txt = re.sub(r"^\s*[A-Z][A-Za-z ]{0,40},\s*Tanit\s?XR\.?\s*", "", txt, count=1)
    return txt.lstrip(" .\u00a0")


for n in NEWS:
    n["title"] = fix_mojibake(n["title"]).strip().rstrip(".")
    n["text"] = _drop_byline(fix_mojibake(n["text"]))
    # "url" pins the address when a story's title changes after people have shared its link
    n["clean_slug"] = n.get("url") or slugify(n["title"])
    n["href"] = f"news/{n['clean_slug']}.html"

# ---- the archive: built from the Sketchfab ORG inventory (ref/archive-data.json,
# regenerated by compile_archive.py). Each artifact pairs the raw photogrammetry scan
# (preservation record) with its optimized game-ready twin when a public one exists.
_ARCH_ALL = json.load(open(os.path.join(HERE, "ref", "archive-data.json")))
_ARCH = _ARCH_ALL["artifacts"]
VOLUNTEER_MADE = _ARCH_ALL.get("volunteer_made", [])

# Volunteers made two different kinds of thing and the site only ever counted one of them.
# Twelve models went up on Sketchfab; twenty two more are the pieces of the virtual museum
# itself, modelled in Unity by Patrick Molen and Kristina Reyes and converted for the web.
# The Collection has always shown both, which is why it said 33 while the archive said 12.
_MADE_PIECES_FILE = os.path.join(HERE, "ref", "made-pieces.json")
MADE_PIECES = (json.load(open(_MADE_PIECES_FILE))["pieces"]
               if os.path.exists(_MADE_PIECES_FILE) else [])

# What the Collection has actually been used for, counted by tools/collection_stats.py from
# the public counters. Shown on the page itself: the people who made this deserve to see that
# somebody is looking, and a funder asking about reach can read it off the site.
_STATS_FILE = os.path.join(HERE, "ref", "collection-stats.json")
COLLECTION_STATS = json.load(open(_STATS_FILE)) if os.path.exists(_STATS_FILE) else {}


def _piece_uid(pc):
    m = re.search(r"3d-models/([a-f0-9]{32})", pc.get("sketchfab") or "")
    return m.group(1) if m else None


# everything a volunteer made by hand, in one list, so one number can be told everywhere
MADE_ALL = ([{"title": v["title"], "thumb": v.get("thumb"), "uid": v.get("uid"),
              "by": v.get("by"), "href": f"https://sketchfab.com/models/{v['uid']}"}
             for v in VOLUNTEER_MADE]
            + [{"title": pc["title"], "thumb": pc["slug"] + ".png", "uid": _piece_uid(pc),
                "name": pc["by"], "href": pc.get("href", "museum.html"), "piece": True}
               for pc in MADE_PIECES])
CREATORS = json.load(open(os.path.join(HERE, "ref", "creators-map.json")))


def member_slug(sketchfab_user):
    return CREATORS.get("sketchfab", {}).get(sketchfab_user)


def author_slug(name):
    return CREATORS.get("authors", {}).get(name)


def creator_credit(sketchfab_user):
    """(display name, profile href or None) for a Sketchfab creator, None if unknown/org account.
    Volunteers without a profile yet are credited by name from CREATORS['pending']."""
    slug = member_slug(sketchfab_user)
    if slug and slug in TEAM_BY_SLUG:
        return TEAM_BY_SLUG[slug]["name"], TEAM_BY_SLUG[slug]["href"]
    name = CREATORS.get("pending", {}).get(sketchfab_user)
    return (name, None) if name else (None, None)


def credit_link(name, href):
    return (f'<a href="{href}" style="color:var(--gold-text);font-weight:700">{esc(name)}</a>' if href
            else f'<b>{esc(name)}</b>')


# contributions accumulated per member slug, rendered on their profile
CONTRIB = {}

def _add_contrib(slug, kind, label, href, uid=None, thumb=None):
    if not slug:
        return
    CONTRIB.setdefault(slug, {"scanned": [], "optimized": [], "made": [], "drew": [], "wrote": [],
                              "built": [], "spoke": []})
    CONTRIB[slug][kind].append({"label": label, "href": href, "uid": uid, "thumb": thumb})


WALK_MAX_BYTES = 8_000_000
# Splats on Explore (ref/splats.json). A phone capture saved as .spz is about 9 MB, and it is
# fetched only when a visitor reaches it, so the ceiling sits a little above the one for models.
SPLAT_EXTS = (".spz", ".ply", ".splat", ".ksplat")
SPLAT_MAX_BYTES = 12_000_000
# The splat renderer. 0.1.x is the last line of Spark that runs on the three.js this site ships
# (2.x needs three 0.180 or later). Imported by assets-src/walk.js on demand, never up front.
SPARK_URL = "https://cdn.jsdelivr.net/npm/@sparkjsdev/spark@0.1.10/dist/spark.module.min.js"


def _explore_index():
    """Sketchfab uid -> the object's slug in the Collection, for everything the page can show.

    Built once and shared with build_walk, so a card can never offer a 3D view of something
    the Collection does not actually have.
    """
    models_dir = os.path.join(HERE, "media", "models")
    on_disk = ({f[:-4] for f in os.listdir(models_dir) if f.endswith(".glb")}
               if os.path.isdir(models_dir) else set())
    by_uid, too_big = {}, []
    man = os.path.join(HERE, "ref", "models-manifest.json")   # versioned; media/models is not
    if os.path.exists(man):
        with open(man) as f:
            for e in json.load(f).get("models", []):
                if e["slug"] not in on_disk:
                    continue
                pth = os.path.join(models_dir, e["slug"] + ".glb")
                if os.path.getsize(pth) > WALK_MAX_BYTES:
                    too_big.append((e["slug"], os.path.getsize(pth)))
                    continue
                by_uid[e["uid"]] = e["slug"]
    return by_uid, too_big, on_disk


EXPLORE_BY_UID, _EXPLORE_TOO_BIG, _EXPLORE_ON_DISK = _explore_index()


def _explore_made():
    """The museum pieces the Collection shows. They are keyed by their own slug, not by a
    Sketchfab uid, so a uid lookup alone misses all eighteen of Patrick's."""
    out, mp = {}, os.path.join(HERE, "ref", "made-pieces.json")
    if not os.path.exists(mp):
        return out
    with open(mp) as f:
        for pc in json.load(f)["pieces"]:
            if pc.get("kit") or pc["slug"] not in _EXPLORE_ON_DISK:
                continue                       # the building kit is not shown on its own
            gp = os.path.join(HERE, "media", "models", pc["slug"] + ".glb")
            if os.path.exists(gp) and os.path.getsize(gp) <= WALK_MAX_BYTES:
                out[pc["slug"]] = pc["slug"]
                m = re.search(r"models/([a-f0-9]+)", pc.get("sketchfab") or "")
                if m:
                    out[m.group(1)] = pc["slug"]
    return out


EXPLORE_BY_UID.update(_explore_made())


def explore_href(uid):
    """Where to send somebody who wants to see this in 3D: our page, at that object."""
    slug = EXPLORE_BY_UID.get(uid) if uid else None
    return f"explore.html#{slug}" if slug else None


def model_card(title, thumb, href, meta="", uid=None, external=False, cls=""):
    """Card with a thumbnail that swaps to the live Sketchfab viewer on click (data-embed → site.js).
    Uses a <div>, not <a>, so the credit inside can be its own link."""
    # Ines, 2026-09-30: a 3D view always lands on our own Collection, never on the Sketchfab
    # post. Where the Collection has the object we link straight to it; only where it does not
    # do we fall back to the old in-place Sketchfab viewer, so nothing loses its 3D view.
    mine = explore_href(uid)
    if mine:
        href, external = mine, False
    # Only a card that really is a 3D model gets this. uid is what says so. Dropping that test
    # put "View in 3D" on every card with a link, including Caroline's workshop photographs,
    # which have no 3D anything.
    if not uid:
        play = ""
    else:
        # where the Collection has no copy, the button follows the card to whichever of our
        # pages it already points at, the museum or the object's record. The Sketchfab viewer
        # stays only as the last resort, for a card whose own link leaves the site.
        target = mine or (None if external else href)
        play = (f'<a class="play" href="{target}" aria-label="View in 3D">▶ View in 3D</a>'
                if target else
                f'<button class="play" data-embed="{uid}" aria-label="View in 3D">▶ View in 3D</button>')
    tgt = ' target="_blank" rel="noopener"' if external else ""
    if thumb:
        fit = ' class="contain"' if str(thumb).startswith("alyssa-") else ""
        ph = (f'<div class="ph"><a href="{href}"{tgt}><img src="{img(thumb, 800)}"{fit} alt="{esc(title)}" loading="lazy"></a>'
              f'{play}</div>')
    else:
        ph = f'<div class="ph blank">{play}</div>'
    return (f'<div class="card {cls}">{ph}<div class="tx"><h3><a href="{href}"{tgt}>{esc(title)}</a></h3>'
            f'{f"<div class=meta>{meta}</div>" if meta else ""}</div></div>')
_wp_by_slug = {w["slug"]: w for w in _WP_MODELS}
MODELS = []
_matched_wp = set()
for a in _ARCH:
    title = _complete_title(fix_mojibake(a["title"]).strip().rstrip("."), a.get("place"))
    wpm = _wp_by_slug.get(a.get("wp_slug"))
    if wpm:
        _matched_wp.add(wpm["slug"])
    img_src = (wpm or {}).get("img") or a.get("thumb") or ""
    MODELS.append({
        "title": title,
        "slug": (wpm or {}).get("slug") or slugify(title),
        "clean_slug": slugify(title),
        "href": f"archive/{slugify(title)}.html",
        "site": a["site"],
        "place": fix_mojibake(a["place"]),
        "cats": [a["site"]],
        "date": a["date"],
        "sketchfab": f"https://sketchfab.com/models/{a['preservation']}/embed" if a["preservation"] else None,
        "gameready": a.get("gameready"),
        "scanned_by": a.get("scanned_by", ""),
        "optimized_by": a.get("optimized_by", ""),
        "text": _clean_model_text(a["desc"]),
        "img": img_src,
    })
for w in _WP_MODELS:  # old-site scans with no org counterpart keep their original embeds
    if w["slug"] in _matched_wp:
        continue
    title = fix_mojibake(w["title"]).strip().rstrip(".")
    uid = re.search(r"models/([a-f0-9]+)", w["sketchfab"] or "")
    MODELS.append({
        "title": title, "slug": w["slug"], "clean_slug": slugify(title),
        "href": f"archive/{slugify(title)}.html",
        "site": "Kairouan" if "Sidi" in title else "Carthage",
        "place": "Carthage", "cats": w["cats"], "date": w["date"],
        "sketchfab": w["sketchfab"], "gameready": None,
        "text": _clean_model_text(w["text"]), "img": w["img"],
    })
# Old-site entries can slugify onto the same page as an org scan (same object, two uploads).
# Keep one per URL, preferring the record that carries credits / a game-ready twin.
_by_href = {}
for _m in MODELS:
    _cur = _by_href.get(_m["href"])
    _score = (bool(_m.get("gameready")), bool(_m.get("scanned_by")), len(_m.get("text") or ""))
    if _cur is None or _score > _cur[0]:
        _by_href[_m["href"]] = (_score, _m)
MODELS = [v[1] for v in _by_href.values()]
MODELS.sort(key=lambda m: (m["site"], m["place"], m["title"]))
for n in NEWS:
    n["href"] = f"news/{n['clean_slug']}.html"

PEOPLE_EXTRA = load("person_extra.json")
PEOPLE_PHOTOS = load("people_photos.json")
# WP had two uploads named headshot.png / Headshot.png (Rachel's + "Charity Headshot"); on a
# case-insensitive disk they collided, so Rachel's is stored under its own name.
PHOTO_OVERRIDES = {"Rachel West": "rachel-west-headshot.png"}

CORE_TEAM = [
    ("Ines Said", "Founder"),
    ("Julia Moreno-Molen", "Project Manager"),
    ("Melek Said", "Regional Manager"),
    ("Dr. Caroline Nickerson", "Partnerships & Community"),
    ("Margarita Johnson", "Research and Writing"),
    ("Fatma Slama", "Community Liaison"),
    ("Dr. Laura Harrison", "Chief Scientist"),
]
CONTRIBUTORS = [
    ("Ana Beatriz Vega González", "XR Development"),
    ("Oussema Ghattassi", "Volunteer"),
    ("Nick Reno", "XR Developer"),
    ("Rachel West", "2D Design & 3D Generalist"),
    ("Phil Chacko", "XR Advisor"),
    ("Ryan George", "3D Modeler & Web Contributor"),
    ("Patrick Molen", "3D Generalist"),
    ("Nick Kaufmann", "Photogrammetry, Grants and Opportunities"),
    ("Kristina Reyes", "3D Generalist"),
    ("Cam Kania", "Creative Director / Experiential Designer"),
    ("Brianne Lehan", "Strategy & Creative Support"),
    ("Alyssa George", "Illustrator and Designer"),
]


def person_record(name, role):
    slug = slugify(name)
    extra = PEOPLE_EXTRA.get(slug) or next(
        (v for k, v in PEOPLE_EXTRA.items() if v["name"] == name), None) or {}
    body = extra.get("body", "")
    # body starts with "Name Role bio...", strip name/role prefix and icon junk
    bio = body
    for pre in (name, role, extra.get("name", "")):
        if pre and bio.lower().startswith(pre.lower()):
            bio = bio[len(pre):].lstrip(" ,–-")
    bio = re.sub(r"email \[#\d+\] Created with Sketch\.?", "", bio).strip()
    bio = re.sub(r"\s+", " ", bio)
    bio = bio.replace("Awardpresented", "Award presented")
    if bio and bio[0].islower():
        bio = f"{name} {bio}"
    photo = PHOTO_OVERRIDES.get(name) or PEOPLE_PHOTOS.get(name)
    return {
        "name": name, "role": role, "slug": slug, "bio": bio,
        "photo": photo, "links": extra.get("links", []),
        "href": f"team/{slug}.html",
    }


# Everyone on Our People comes from one file, ref/people.json, in the same shape the volunteer
# profile form produces. It was generated once from the old sources (a name list here plus the
# WordPress bios, photos and links) with `python3 build.py --dump-people`. Edit that file, or let
# an approved form submission add to it; nothing about people is spread across the code any more.
PEOPLE_FILE = os.path.join(HERE, "ref", "people.json")
if os.path.exists(PEOPLE_FILE):
    _people = json.load(open(PEOPLE_FILE))["people"]
    _live = [p for p in _people if p.get("approved", False)]
    # "quote" is optional: a line in the person's own words, from their own public post
    TEAM = [{k: p[k] for k in ("name", "role", "slug", "bio", "photo", "links")}
            | {"quote": p.get("quote", ""), "href": f"team/{p['slug']}.html"}
            for p in _live if p.get("group") == "core"]
    COMMUNITY = [{k: p[k] for k in ("name", "role", "slug", "bio", "photo", "links")}
                 | {"quote": p.get("quote", ""), "href": f"team/{p['slug']}.html"}
                 for p in _live if p.get("group") != "core"]
else:                                    # first run, before the file exists
    TEAM = [person_record(n, r) for n, r in CORE_TEAM]
    COMMUNITY = [person_record(n, r) for n, r in CONTRIBUTORS]
TEAM_BY_SLUG = {p["slug"]: p for p in TEAM + COMMUNITY}
_pi18n = os.path.join(HERE, "ref", "people-i18n.json")
PEOPLE_I18N = json.load(open(_pi18n))["people"] if os.path.exists(_pi18n) else {}


def person_card(p):
    """The link preview for a profile: the person's own photo beside their name, 1200x630.
    Returns a media file name, or None (no photo, or the card could not be drawn) so the page
    falls back to the site's default preview."""
    if not p.get("photo"):
        return None
    name = f"person-card-{p['slug']}.jpg"
    dest = os.path.join(HERE, "media", name)
    try:
        src = _source_for(p["photo"])
        _media_files[name.lower()] = dest
        if os.path.exists(dest) and os.path.getmtime(dest) >= os.path.getmtime(src):
            return name
        from PIL import Image, ImageDraw, ImageFont, ImageOps
        W, H = 1200, 630
        card = Image.new("RGB", (W, H), (14, 18, 22))
        ph = ImageOps.fit(ImageOps.exif_transpose(Image.open(src)).convert("RGB"), (H, H),
                          centering=(0.5, 0.3))
        card.paste(ph, (0, 0))
        d = ImageDraw.Draw(card)
        d.rectangle((H, 0, H + 8, H), fill=(255, 205, 5))
        logo = Image.open(os.path.join(HERE, "media", "TanitXR-Logo_red_vertical.png")).convert("RGBA")
        logo.thumbnail((120, 120))
        card.paste(logo, (H + 60, 56), logo)
        serif = "/System/Library/Fonts/Supplemental/Georgia Bold.ttf"
        sans = "/System/Library/Fonts/Supplemental/Arial Bold.ttf"
        words, lines, size = p["name"].split(), [], 64
        while True:
            f = ImageFont.truetype(serif, size)
            lines, cur = [], ""
            for w in words:
                t = (cur + " " + w).strip()
                if cur and d.textlength(t, font=f) > W - H - 110:
                    lines.append(cur); cur = w
                else:
                    cur = t
            lines.append(cur)
            if (len(lines) <= 3 and max(d.textlength(l, font=f) for l in lines) <= W - H - 110) or size <= 36:
                break
            size -= 4
        y = 250
        for l in lines:
            d.text((H + 60, y), l, font=f, fill=(255, 255, 255)); y += int(size * 1.18)
        d.text((H + 60, y + 18), "TANIT XR", font=ImageFont.truetype(sans, 24), fill=(255, 205, 5))
        d.text((H + 60, H - 70), "tanitxr.org", font=ImageFont.truetype(sans, 22), fill=(200, 200, 200))
        card.save(dest, quality=90)
        # a redrawn card must replace the cropped copy made from the old one
        old = os.path.join(IMG_OUT, f"{slugify(name[:-4])}-card.jpg")
        if os.path.exists(old):
            os.remove(old)
        return name
    except Exception as e:
        print(f"  ! {p['name']}: preview card not drawn ({str(e)[:70]})")
        return None

if "--dump-people" in sys.argv:   # one-off: write the consolidated list, then stop
    _out = []
    for _p, _grp in [(x, "core") for x in TEAM] + [(x, "community") for x in COMMUNITY]:
        _out.append({"name": _p["name"], "role": _p["role"], "slug": _p["slug"], "group": _grp,
                     "bio": _p["bio"], "photo": _p["photo"], "links": _p["links"], "approved": True})
    json.dump({"_what": "Everyone shown on Our People. One record per person, the same shape the "
                        "volunteer profile form produces. approved must be true to appear.",
               "people": _out}, open(os.path.join(HERE, "ref", "people.json"), "w"),
              indent=1, ensure_ascii=False)
    print(f"wrote ref/people.json with {len(_out)} people")
    raise SystemExit(0)

# volunteer profiles submitted through the new site (profiles/*.json)
PROFILE_DIR = os.path.join(HERE, "profiles")
if os.path.isdir(PROFILE_DIR):
    for fn in sorted(os.listdir(PROFILE_DIR)):
        if fn.endswith(".json"):
            with open(os.path.join(PROFILE_DIR, fn)) as f:
                d = json.load(f)
            # fails closed: a submission is only published once someone sets approved to true,
            # so a file dropped in here by mistake cannot put a stranger on Our People
            if not d.get("approved", False):
                continue
            slug = slugify(d["name"])
            COMMUNITY.append({
                "name": d["name"], "role": d.get("role", "Volunteer"), "slug": slug,
                "bio": d.get("bio", ""), "photo": d.get("photo") or d.get("photo_url"),
                "links": [d[k] for k in ("linkedin", "instagram", "website", "github", "sketchfab", "other_link") if d.get(k)] + ([f"mailto:{d['public_email']}"] if d.get("public_email") else []),
                "href": f"team/{slug}.html",
            })

# A photo URL comes from whatever someone typed into the profile form, and a link can 404, expire
# or be a typo. One of those must not stop the whole site from building: drop the photo and the
# card falls back to the person's initial, exactly as it does when no photo was given.
def _photo_reachable(person):
    if not person.get("photo"):
        return
    try:
        _source_for(person["photo"])
    except Exception as e:
        print(f"  ! {person['name']}: photo could not be fetched ({str(e)[:60]}). "
              f"Showing their initial instead. Fix or clear \"photo\" in ref/people.json.")
        person["photo"] = None


for _p in TEAM + COMMUNITY:
    _photo_reachable(_p)

# opportunities
TERMS = load("terms.json")
OPP_RAW = load("opportunity.json")
OPPS = []
for o in OPP_RAW:
    txt = fix_mojibake(htmod.unescape(re.sub(r"<[^>]+>", " ", o["content"]["rendered"])))
    txt = re.sub(r"\s+", " ", txt).strip()
    terms = {}
    for grp in o.get("_embedded", {}).get("wp:term", []):
        for t in grp:
            terms.setdefault(t["taxonomy"], []).append(t["name"])
    dl = None
    mdl = re.search(r"(?:deadline|due|closes?|apply by|submit(?:ted)? by|applications? close[sd]?)[^.]{0,60}?"
                    r"([A-Z][a-z]+ \d{1,2}, \d{4})", txt, re.I)
    if mdl:
        dl = mdl.group(1)
    OPPS.append({
        "slug": o["slug"],
        "title": fix_mojibake(htmod.unescape(o["title"]["rendered"])),
        "desc": txt,
        "type": (terms.get("opportunity_type") or [""])[0],
        "eligibility": terms.get("eligibility", []),
        "region": (terms.get("region") or [""])[0],
        "country": (terms.get("country") or [""])[0],
        "mode": (terms.get("participation-mode") or [""])[0],
        "deadline_type": (terms.get("deadline_type") or [""])[0],
        "deadline_date": dl,
        "url": None,
        "published": o["date"][:10],
    })

# merge deadline dates / apply links / new entries harvested from the LinkedIn
# newsletter (ref/opportunity_updates.json)
_upd_path = os.path.join(HERE, "ref", "opportunity_updates.json")
if os.path.exists(_upd_path):
    _upd = json.load(open(_upd_path))
    for n in _upd.get("new", []):
        OPPS.append({
            "slug": slugify(n["title"]),
            "title": n["title"],
            "desc": n["desc"],
            "type": n.get("type", ""),
            "eligibility": n.get("eligibility", []),
            "region": n.get("region", ""),
            "country": "",
            "mode": n.get("mode", ""),
            "deadline_type": n.get("deadline_type", "Fixed" if n.get("deadline_date") else "Rolling"),
            "deadline_date": n.get("deadline_date"),
            "url": n.get("url"),
            "published": n.get("published", "2026-06-29"),
        })
    for key, patch in _upd.get("matches", {}).items():
        for o in OPPS:
            if o["slug"] == key or o["slug"].startswith(key) or key.startswith(o["slug"]):
                for field in ("deadline_date", "url", "deadline_type", "desc"):
                    if patch.get(field):
                        o[field] = patch[field]
                break
        else:
            print(f"  !! opportunity update matched nothing: {key}")

# ref/opportunity_updates.json records deadlines as "YYYY-MM-DD"; the older scraped
# entries carry "September 14, 2026". Normalise to the display form so _dl_date below
# can read every entry, an unparseable date reads as "no deadline", which would keep
# a closed call on the board forever and print the raw ISO string on its card.
import datetime as _dt


def _parse_any_date(s):
    for fmt in ("%Y-%m-%d", "%B %d, %Y", "%b %d, %Y"):
        try:
            return _dt.datetime.strptime(s, fmt).date()
        except (TypeError, ValueError):
            continue
    return None


for o in OPPS:
    _d = _parse_any_date(o["deadline_date"])
    if _d:
        o["deadline_date"] = _d.strftime("%B %-d, %Y")

# a "Fixed" deadline with no recoverable date on a months-old posting is long past —
# mark it closed rather than showing a dateless "Deadline: Fixed"
_stale = (_dt.date.today() - _dt.timedelta(days=60)).isoformat()
for o in OPPS:
    if not o["deadline_date"] and o["deadline_type"] in ("Fixed", "TBA", "") and o["published"] < _stale:
        o["deadline_type"] = "Closed"


def _dl_date(o):
    try:
        return _dt.datetime.strptime(o["deadline_date"], "%B %d, %Y").date()
    except (TypeError, ValueError):
        return None


def _is_open(o):
    if o["deadline_type"] == "Closed":
        return False
    d = _dl_date(o)
    return d is None or d >= _dt.date.today()


# featured listing: configured slug if still open, else the best open fallback
FEATURED_ACTIVE = {}
_feat_cfg = _upd.get("featured", {}) if os.path.exists(_upd_path) else {}
for slug, photo in _feat_cfg.items():
    o = next((x for x in OPPS if x["slug"] == slug), None)
    if o and _is_open(o):
        FEATURED_ACTIVE[slug] = photo or FEATURED_DEFAULT_PHOTOS.get(
            o["type"], FEATURED_DEFAULT_PHOTOS["_default"])
if not FEATURED_ACTIVE:
    candidates = [o for o in OPPS if _is_open(o) and o.get("url")]
    dated = sorted([o for o in candidates if _dl_date(o) and (_dl_date(o) - _dt.date.today()).days >= 5],
                   key=_dl_date)
    pick = (dated or sorted(candidates, key=lambda o: o["published"], reverse=True) or [None])[0]
    if pick:
        FEATURED_ACTIVE[pick["slug"]] = FEATURED_DEFAULT_PHOTOS.get(
            pick["type"], FEATURED_DEFAULT_PHOTOS["_default"])
        print(f"  featured (auto-picked): {pick['title']}")

FEATURED_BASENAMES = ["e55b902d5e35430eb6bc4b1d4d477134.jpeg",
                      "ac789b797d4e4528aab59e898676a6f3.jpeg",
                      "acd421bb938b40a798640f0895cb290d.jpeg"]

def _find_featured():
    out = []
    for b in FEATURED_BASENAMES:
        for m in MODELS:
            if m["img"] and os.path.basename(m["img"]).lower() == b.lower():
                out.append(m)
                break
    return out or MODELS[:3]

FEATURED = _find_featured()


# ---------------------------------------------------------------- pages

# ---- recognition & press facts (verified 2026-09-12) ------------------------
PRESS = [
    {"k": "Award", "t": "Auggie Awards 2026, Finalist, Best Societal Impact",
     "d": "Tanit XR was a finalist in the Best Societal Impact category at Augmented World Expo USA 2026, the XR industry's main awards, selected by public vote and expert review.",
     "u": "https://www.awexr.com/blog/1382-2026-auggie-awards-finalists-announced", "date": "June 2026", "anchor": "auggie", "img": "awe.svg", "logo": True},
    {"k": "Video", "t": "Spatial Creator Spotlight, Awesome Future",
     "d": "Volunteers 3D Scanning Tunisia's Endangered Heritage Sites Before the Ocean Takes Them: "
          "a full episode with Ines Said on how Tanit XR started, how the scanning works and who does it.",
     "u": "https://youtu.be/CY6u3LGEN3E", "date": "September 24, 2026", "anchor": "spotlight", "img": "spotlight-episode.jpg", "logo": False},
    {"k": "Podcast", "t": "Voices of VR #1728, Preserving Tunisian Cultural Heritage with Tanit XR",
     "d": "Kent Bye interviewed Ines Said at AWE USA 2026 about phone-based reality capture, volunteers and heritage at risk.",
     "u": "https://voicesofvr.com/1728-preserving-tunisian-cultural-heritage-with-tanit-xr-reality-capture", "date": "July 2, 2026", "anchor": "voices", "img": "voicesofvr.png", "logo": True},
    {"k": "Talk", "t": "EMERGE, Machine Learning and Citizen Science: Tanit XR",
     "d": "Ines Said talked about Tanit XR and answered questions at the monthly lunch and learn of EMERGE, a University of Florida citizen science project built on the NASA GLOBE Observer program and supported by ESIP.",
     "u": "https://us06web.zoom.us/meeting/register/5Ocw31rtR1inKRG5HxcZUw", "date": "December 3, 2026", "anchor": "emerge", "img": "sv-IMG_1315.jpg", "logo": False},
    {"k": "Talk", "t": "AWE USA 2026, From Scans to XR: A Practical Pipeline for Cultural Heritage",
     "d": "Ines Said and Margarita Johnson presented Tanit XR's pipeline at Augmented World Expo USA 2026 in Long Beach, California, on 18 June.",
     "u": "https://www.awexr.com/usa-2026/speakers/2677-ines-said", "date": "June 2026", "anchor": "awe", "img": "awe.svg", "logo": True},
    {"k": "Video", "t": "Niantic Spatial, video interview with Nathan Bowser",
     "d": "Nathan Bowser interviewed Ines Said for Niantic Spatial about Tanit XR and the Scaniverse capture of the amphitheatre of El Jem; Niantic published the video on its channels.",
     "u": "press.html#niantic", "date": "2026", "anchor": "niantic", "img": "0976604ed7d24ab5db5b5574520fcdf9.jpg", "logo": False},
    {"k": "Paper", "t": "El Jem Conference 2026, Paper in English, French and Tunisian Arabic",
     "d": "Our paper on digital documentation, XR and citizen science for community-driven heritage preservation, presented in April 2026.",
     "u": "el-jem-conference.html", "date": "April 2026", "anchor": "eljem", "img": "el-jem.jpg", "logo": False},
    {"k": "Press", "t": "Al Jazeera, Can artificial intelligence bring Arab antiquities back to life? (Arabic)",
     "d": "Al Jazeera's technology desk on 3D scanning, digital archives and AI reconstruction across the Arab world, with Ines Said on why Tanit XR keeps missing parts missing and marks anything rebuilt, and Dr. Laura Harrison on scans as measurable references for restoration.",
     "u": "https://www.aljazeera.net/tech/2026/10/11/%D9%87%D9%84-%D9%8A%D8%B3%D8%AA%D8%B7%D9%8A%D8%B9-%D8%A7%D9%84%D8%B0%D9%83%D8%A7%D8%A1-%D8%A7%D9%84%D8%A7%D8%B5%D8%B7%D9%86%D8%A7%D8%B9%D9%8A-%D8%A5%D8%B9%D8%A7%D8%AF%D8%A9", "date": "October 11, 2026", "anchor": "aljazeera-ai", "img": "ines-byrsa-column.jpg", "logo": False},
    {"k": "Press", "t": "Al Jazeera, \"Tanit XR\": a non-profit platform documenting Tunisian heritage digitally (Arabic)",
     "d": "Al Jazeera's culture desk profiled Tanit XR in Arabic: a non-profit building a precise digital library of Tunisia's sites and artifacts with photogrammetry and Gaussian splats, before time and neglect erase them.",
     "u": "https://www.aljazeera.net/culture/2025/10/12/%D8%AA%D8%A7%D9%86%D9%8A%D8%AA-%D8%A5%D9%83%D8%B3-%D8%A2%D8%B1-%D9%85%D9%86%D8%B5%D8%A9-%D8%BA%D9%8A%D8%B1-%D8%B1%D8%A8%D8%AD%D9%8A%D8%A9-%D8%AA%D9%88%D8%AB%D9%82", "date": "October 12, 2025", "anchor": "aljazeera", "img": "aljazeera.svg", "logo": True},
    {"k": "Exhibition", "t": "XR Women Museum, two exhibitions in FrameVR, curated by Paige Dansinger",
     "d": "Tanit XR's work was shown in the XR Women Museum, including its \"Garden: In Full Bloom\" exhibition, an immersive museum of 30+ gallery worlds directed by Paige Dansinger.",
     "u": "https://framevr.io/xrwomenmuseum", "date": "2026", "anchor": "xrwomen", "img": "xrwomen.png", "logo": True},
    {"k": "Article", "t": "Carthage Magazine, Preserving Tunisia's Heritage Through Immersive Technology",
     "d": "Feature on how Tanit XR uses photogrammetry, Scaniverse and Gaussian splatting to build an open archive of Tunisian heritage.",
     "u": "https://carthagemagazine.com/tanit-xr-preserving-tunisias-heritage-through-immersive-technology/", "date": "2026", "anchor": "carthage", "img": "carthagemagazine.png", "logo": True},
    {"k": "Article", "t": "Medium / Women Write, Tanit XR: Preserving Tunisia's Heritage Through Immersive Technology",
     "d": "Ines Said on why Tanit XR exists and where it is going, published in the Women Write collection.",
     "u": "https://medium.com/women-write/tanit-xr-preserving-tunisias-heritage-through-immersive-technology-c9238dab7675", "date": "2026", "anchor": "medium", "img": "img_7367-copy.jpg", "logo": False},
    {"k": "Event", "t": "Reality Hack at MIT 2026, five days at MIT's XR hackathon",
     "d": "Ines Said took part in Reality Hack at MIT as a hacker in January 2026. The three lines Nura speaks on Explore were recorded that week.",
     "u": "events.html#past-events", "date": "January 2026", "anchor": "realityhack", "img": "reality-hack-team.jpg", "logo": False},
    {"k": "Event", "t": "ImmerseGT 2026, Sponsored track at Georgia Tech's XR hackathon",
     "d": "We sponsored a heritage track and a $300 prize; Dr. Caroline Nickerson led a workshop on citizen science and XR.",
     "u": "immersegt-2026.html", "date": "April 10–12, 2026", "anchor": "immersegt", "img": "IMG_6912.jpg", "logo": False},
    {"k": "Event", "t": "CityCamp Gainesville Hack Day 2026, heritage challenge",
     "d": "Tanit XR's heritage challenge at the official MLH Hack Day hosted by Florida Community Innovation at the University of Florida: build something usable from our 3D scans, or a public-history project that needs no code.",
     "u": "https://citycamp-hack-day.devpost.com/", "date": "September 20, 2026", "anchor": "citycamp", "img": "citycamp-2026-group.jpg", "logo": False},
    {"k": "Partnership", "t": "TanitXR & the Unique Mappers, expanding to Nigeria",
     "d": "The Unique Mappers Network (500+ citizen scientists) is replicating the Tanit XR model in Nigeria with a mini-grant from our fiscal sponsor.",
     "u": "unique-mappers.html", "date": "2026", "anchor": "nigeria", "img": "164961718_137972651589064_4119697293414013034_n.jpg", "logo": False},
]
NIANTIC_EMBED = "https://www.linkedin.com/embed/feed/update/urn:li:activity:7488488682652495873"

COMMUNITY_ACTS = [
    ("📅", "Weekly community call, Thursdays, 12 pm Eastern", "Volunteers from Tunisia, the US, Europe and Nigeria meet every Thursday at 12 pm Eastern (5 pm Tunisia) to review scans, plan trips and help each other."),
    ("🏛", "History lessons", "Short sessions on the sites and objects we scan, Carthage, the Tophet, the medina of Tunis, so every model comes with its story."),
    ("📱", "Splats With Phones workshop", "A 6-week course with Mark Jeffcock on capturing 3D models and Gaussian splats with a phone."),
    ("🤝", "Mentoring & interview prep", "Portfolio reviews, mock interviews and career advice for students and early-career volunteers."),
    ("🎤", "Events & conferences", "We speak, exhibit and sponsor: AWE, the El Jem conference, Reality Hack at MIT, ImmerseGT at Georgia Tech, and more."),
    ("🌍", "Cultural exchange", "Volunteers who have never been to Tunisia learn its history while modeling lamps, pottery and plants for our virtual museum, and we learn about theirs."),
]
COMMUNITY_PHOTOS = ["sv-IMG_1315.jpg", "aug-PXL_0814_112926.jpg", "sv-IMG_4213.jpg",
                    "aug-PXL_0809_170720.jpg", "sv-IMG_8547.jpg"]



def subscribe_form(dark=True):
    """Kit sign-up form. Two interest checkboxes appear once KIT_TAGS has the tag ids."""
    inp = ("flex:1;min-width:220px;padding:13px 16px;border:none;border-radius:6px;font-size:15.5px" if dark
           else "flex:1;min-width:220px;padding:13px 16px;border:1px solid var(--mist);border-radius:6px;font-size:15.5px")
    lab = "rgba(255,255,255,.85)" if dark else "var(--ink)"
    boxes = ""
    if KIT_TAGS.get("opportunities") and KIT_TAGS.get("news"):
        boxes = (f'<div style="display:flex;gap:22px;flex-wrap:wrap;margin:12px 0 0;font-size:14.5px;color:{lab}">'
                 f'<label style="display:flex;gap:8px;align-items:center;font-weight:400;margin:0"><input type="checkbox" name="tags[]" value="{KIT_TAGS["opportunities"]}" checked> Opportunities (every 1–2 weeks)</label>'
                 f'<label style="display:flex;gap:8px;align-items:center;font-weight:400;margin:0"><input type="checkbox" name="tags[]" value="{KIT_TAGS["news"]}" checked> Tanit XR news (occasional)</label></div>')
    return (f'<form class="nice" action="https://app.kit.com/forms/{KIT_FORM_ID}/subscriptions" method="post" '
            f'data-sv-form="{KIT_FORM_ID}" style="max-width:none">'
            f'<div style="display:flex;gap:12px;flex-wrap:wrap">'
            f'<input name="email_address" type="email" placeholder="you@example.com" required aria-label="Email" style="{inp}">'
            f'<button class="btn btn-gold" type="submit" style="margin-top:0">Subscribe Free</button></div>{boxes}</form>')

def newsletter_section():
    """The home page's newsletter band, also on Community and every archive object page, where
    assistants like ChatGPT send people who had no way to stay in touch. Keep the wording as is:
    translations.py matches these exact strings, line break included."""
    return f"""<section class="pad" style="background:var(--cloud)"><div class="wrap" style="max-width:760px">
<div class="eyebrow">Newsletter</div>
<h2 class="sec-title" style="font-size:30px">Opportunities and news, in your inbox</h2>
<p class="sec-sub" style="margin:0 0 20px">Grants, residencies and open calls for artists and XR creators every one to two
weeks, only things we’d apply to ourselves, plus occasional Tanit XR news. Free, unsubscribe any time.</p>
{subscribe_form(dark=False)}
</div></section>"""

def recognition_strip():
    """Press/recognition logo row (grayscale, colour on hover), like the original site's partner strip."""
    items = [
        ("awe.svg", "AWE · Auggie Awards 2026", "Finalist, Best Societal Impact", PRESS[0]["u"]),
        ("voicesofvr.png", "Voices of VR", "Episode #1728", PRESS[1]["u"]),
        (None, "Niantic Spatial", "Video interview", "press.html#niantic"),
        ("aljazeera.svg", "Al Jazeera", "Al Jazeera · Culture feature", next(x["u"] for x in PRESS if x["anchor"] == "aljazeera")),
        (None, "XR Women Museum", "Two exhibitions", "https://framevr.io/xrwomenmuseum"),
        ("georgiatech.svg", "Georgia Tech · ImmerseGT", "Track sponsor 2026", "immersegt-2026.html"),
    ]
    out = ""
    for fn, name, sub, u in items:
        ext = ' target="_blank" rel="noopener"' if u.startswith("http") else ""
        mark = (f'<img src="{img(fn, 400, as_jpeg=False)}" alt="{esc(name)}" loading="lazy">' if fn
                else f'<span class="wordmark">{esc(name)}</span>')
        out += f'<a href="{u}"{ext} title="{esc(name)}, {esc(sub)}">{mark}<span class="cap">{sub}</span></a>'
    return f'<div class="logos">{out}</div>'


ALYSSA_ART = [
    ("alyssa-illustration-1.png", "An amphora wearing a graduation cap, with a book titled Carthage"),
    ("alyssa-illustration-2.png", "A globe with Tanit XR volunteers standing on every continent"),
    ("alyssa-illustration-3.png", "Two hands holding a phone that shows the Draped Statue of Byrsa Hill in augmented reality"),
    ("alyssa-murex-shell.png", "A purple murex shell"),
]


def art_spot(f, alt, size=230):
    """One of Alyssa's illustrations as a centred spot, with her credit underneath."""
    return (f'<figure class="art-spot" style="max-width:{size}px"><img src="{img(f, 600)}" alt="{esc(alt)}" loading="lazy">'
            f'<figcaption>Illustration: <a href="team/alyssa-george.html">Alyssa George</a></figcaption></figure>')


def community_art():
    return '<div class="art-grid">' + "".join(
        f'<figure><img src="{img(f, 900)}" alt="{esc(alt)}" loading="lazy"></figure>'
        for f, alt in ALYSSA_ART) + '</div>'


def community_mosaic():
    return '<div class="mosaic">' + "".join(
        f'<img src="{img(f, 1200 if i == 0 else 700)}" alt="Tanit XR volunteers" loading="lazy">'
        for i, f in enumerate(COMMUNITY_PHOTOS)) + '</div>'


def community_acts(limit=None):
    return '<div class="acts">' + "".join(
        f'<div class="act"><div class="ic">{ic}</div><b>{t}</b><p>{d}</p></div>'
        for ic, t, d in COMMUNITY_ACTS[:limit]) + '</div>'


def press_cards(items):
    out = ""
    for x in items:
        ext = ' target="_blank" rel="noopener"' if x["u"].startswith("http") else ""
        # Ines, Oct 2026: the page was dry without pictures. A photo of the thing where there
        # is one, the outlet's mark where there is not.
        pic = ""
        if x.get("img"):
            cls = ' class="logo"' if x.get("logo") else ""
            pic = f'<div class="pph"><img src="{img(x["img"], 800, as_jpeg=False)}"{cls} alt="" loading="lazy"></div>'
        out += (f'<a href="{x["u"]}"{ext}>{pic}<div class="k">{x["k"]} · {x["date"]}</div><h3>{esc(x["t"])}</h3>'
                f'<p>{esc(x["d"])}</p></a>')
    return f'<div class="press">{out}</div>'


def funding_band():
    return f"""
<section class="band pad" id="funding"><div class="wrap">
<div class="eyebrow">How we're funded</div>
<h2 class="sec-title">Honest numbers</h2>
<p class="sec-sub" style="margin:0;max-width:760px">Tanit XR is run entirely by volunteers. So far most costs, travel to
sites, tools, hosting, hackathon prizes, have been paid out of pocket by our founders, plus a few individual donations
through our fiscal sponsor, the Florida Community Innovation Foundation (a US 501(c)(3), so donations are tax-deductible).
We are applying for grants and building partnerships to change that. Donations keep the community running: hosting,
volunteer hours, optimizing and publishing models, the virtual museum, scanning and site clean-up days, our free course
and workshops, and better equipment. Here is what a donation does:</p>
<div class="money">
<div><b>$25</b><span>A field trip for a volunteer: transport, mobile data for uploads, backups.</span></div>
<div><b>$50</b><span>A month of hosting and tools for the archive and the volunteers who optimize models.</span></div>
<div><b>$250</b><span>A free workshop or course session for the community, Splats With Phones, history lessons, mentoring.</span></div>
<div><b>$1,000</b><span>Toward the virtual museum and, one day, a professional scanner like the XGRIDS PortalCam.</span></div>
</div>
<div style="margin-top:32px;display:flex;gap:14px;flex-wrap:wrap">
<a class="btn btn-gold" href="support.html">Donate</a>
<a class="btn btn-line-light" href="partners.html">Work with us</a>
<a class="btn btn-line-light" href="support.html">See the full breakdown</a></div>
</div></section>"""



def _home_pill():
    """The pill above the home headline: the next event while one is coming, else Our 2026."""
    e = next_event()
    if e and e.get("links"):
        d = _dt.date.fromisoformat(e["date"])
        return (f'<a class="hm26-pill" href="{e["links"][0][1]}" onclick="window.tx&amp;&amp;tx(\'home_click/next-event-pill\')">'
                f'<b>{d.strftime("%b")} {d.day}</b> {esc(e["title"].split(":")[0])}, {esc(e["where"]).lower()} and free &rarr;</a>')
    return ('<a class="hm26-pill" href="year-2026.html" onclick="window.tx&amp;&amp;tx(\'home_click/our-2026-pill\')">'
            '<b>New</b> Our 2026, the year in review &rarr;</a>')


def build_home():
    pillars = [
        ("archive.png", "Scan &amp; Preserve",
         "Volunteers capture statues, mosaics and ruins with their phones. Every scan becomes a permanent, open record.",
         "Explore the Archive", "archive.html"),
        ("ARVR.png", "Optimize &amp; Build",
         "Remote volunteers turn raw scans into game-ready models, AR lessons and our virtual museum.",
         "Visit the virtual museum", "museum.html"),
        ("education.png", "Learn Together",
         "Weekly community calls, history lessons on the sites we scan, and the Splats With Phones workshop.",
         "Join the community", "community.html"),
        ("volunteer.png", "Mentor &amp; Grow",
         "Interview prep, portfolio reviews and mentoring for students and early-career volunteers, across four continents.",
         "Volunteer with us", "volunteer.html"),
        ("research.png", "Research &amp; Share",
         "Academic papers, conference presentations, public talks, hackathons and workshops. We publish and share our research and insights with a global audience.",
         "Press &amp; recognition", "press.html"),
        ("research-1.png", "Extend Beyond Tunisia",
         "We are building a global framework for collaborative digital heritage. It started in Tunisia, inspired by Tanit, the goddess of protection. We are now extending the model globally, partnering with the Unique Mappers in Nigeria and others.",
         "TanitXR &amp; the Unique Mappers", "unique-mappers.html"),
    ]
    pillar_html = "".join(
        f'<div class="pillar"><img src="{img(p[0], 400, as_jpeg=False)}" alt="{esc(p[1])}">'
        f'<h3>{p[1]}</h3><p>{p[2]}</p><a href="{p[4]}">{p[3]} →</a></div>'
        for p in pillars)

    feat = "".join(
        f'<a class="card" href="{m["href"]}"><div class="ph"><img src="{img(m["img"], 800)}" alt="{esc(m["title"])}" loading="lazy"></div>'
        f'<div class="tx"><h3>{esc(m["title"])}</h3><div class="meta">{esc(m["place"])}</div></div></a>'
        for m in FEATURED)

    team = "".join(
        f'<a class="member" href="{p["href"]}">'
        + (f'<div class="ph"><img src="{img(p["photo"], 400)}" alt="{esc(p["name"])}" loading="lazy"></div>'
           if p["photo"] else f'<div class="ph blank">{esc(p["name"][0])}</div>')
        + f'<h3>{esc(p["name"])}</h3><div class="role">{esc(p["role"])}</div>'
          f'<div class="more">Read More →</div></a>'
        for p in TEAM)

    # the three newest stories, so the home page always leads to the latest write-up
    stories = "".join(
        f'<a class="card" href="{n["href"]}"><div class="ph"><img src="{img(n["img"], 800)}" '
        f'alt="{esc(n["title"])}" loading="lazy"></div><div class="tx">'
        f'<div class="meta">{n["date"]}' + (f' · {esc(news_author(n)[1])}' if news_author(n)[1] else "")
        + f'</div><h3>{esc(n["title"])}</h3></div></a>'
        for n in latest_stories(3))

    quotes = [
        ("I joined Tanit XR because I didn’t want to see our history disappear. When you walk through ruins in "
         "Carthage or Dougga, you can already see the erosion and damage from weather and time. Volunteering with "
         "Tanit XR gave me a way to fight back against that loss. Every scan I help with feels like I’m protecting "
         "a piece of Tunisia for future generations.", "Melek Said"),
        ("I joined Tanit XR because of the community. I love the people involved, and I am so grateful that we get "
         "to work together to celebrate our shared global, human heritage and shine a world spotlight on one of the "
         "most beautiful countries out there: Tunisia.", "Caroline Nickerson, PhD"),
        ("I started Tanit XR by simply walking around Carthage with my phone, scanning ruins because I couldn’t "
         "stand the idea of them being lost forever. Over time I realized this was bigger than me: people in "
         "Tunisia and abroad wanted to help, and it became a movement. Climate change, erosion, and neglect are "
         "real threats, but every scan is a way to push back, to make sure our heritage is preserved and "
         "celebrated.", "Ines Said"),
    ]
    quote_html = "".join(f'<div class="quote"><p>“{q}”</p><b>{a}</b></div>' for q, a in quotes)
    quote_html += "".join(review_card(t) for t in TESTIMONIALS["items"] if t.get("home"))

    partners = "".join(
        f'<img src="{img(fn, 300, as_jpeg=False)}" alt="{alt}" loading="lazy">'
        for fn, alt in [("FCI.webp", "Florida Community Innovation"), ("aaas-1.jpg", "AAAS"),
                        ("sketchfab.png", "Sketchfab"), ("FTAV.jpeg", "FTAV"),
                        ("Logon-logo.jpg", "Logon")])

    body = f"""
<div class="hero hm-hero"><video class="hm-herovid" poster="{img("home-hero-poster.jpg", 1600)}" autoplay muted loop playsinline preload="metadata" aria-hidden="true"><source src="{vid("home-hero-tall.mp4")}" type="video/mp4" media="(max-width:820px) and (orientation:portrait)"><source src="{vid("home-hero-wide.mp4")}" type="video/mp4"></video><div class="hm-heroscrim"></div>
<div class="in">
{_home_pill()}
<h1>Heritage at Risk.<br>Technology at Hand.</h1>
<p>The world’s archaeological sites are vanishing faster than they can be protected. Climate change brings floods,
storms and heat that accelerate erosion. Without urgent action, pieces of world history could disappear. With every
scan, Tanit XR creates a permanent archive. Even if the physical site is lost, the digital memory survives, for
schools, museums and future generations.</p>
<div class="ctas"><a class="btn btn-gold" href="community.html">Join the Community</a>
<a class="btn btn-dark" href="explore.html">Explore in 3D</a></div>
<span class="hm-herocredit">Our volunteers in Carthage, summer 2026. Filmed by Melek Said.</span>
</div></div>

{home_events()}
<section class="hm26-band"><div class="wrap hm26-in">
<a class="hm26-pic" href="year-2026.html" onclick="window.tx&amp;&amp;tx('home_click/our-2026-picture')"><img src="{img({"fr": "y26-share-card-fr.jpg", "ar": "y26-share-card-ar.jpg"}.get(LANG, "y26-share-card.jpg"), 1200)}" alt="Our 2026" loading="lazy"></a>
<div class="hm26-txt">
<div class="eyebrow">Year in review</div>
<h2 class="sec-title">Our 2026</h2>
<p class="sec-sub" style="margin:0 0 24px">A storm, a museum, an embassy, a classroom, and a hundred people with phones. Tap through our year, with the objects in 3D.</p>
<a class="btn btn-gold" href="year-2026.html" onclick="window.tx&amp;&amp;tx('home_click/our-2026-button')">See our 2026</a>
</div></div></section>

<section class="pad-sm cream"><div class="wrap center">
<div class="eyebrow">Recognized by</div>
{recognition_strip()}
</div></section>

<section class="pad"><div class="wrap center" style="max-width:860px">
<div class="eyebrow">More than an archive</div>
<h2 class="sec-title">One phone, the ruins of Carthage, and now a community</h2>
<p class="sec-sub" style="margin:0;font-size:18px">Tanit XR was founded by Ines Said, who grew up in Tunisia surrounded
by ruins. Today, we are a global community of volunteers in Tunisia, the U.S., Europe and Africa who meet every week
to scan, optimize, teach and learn history, mentor students, and publish and present research. We are building a free,
open archive of Tunisia’s heritage, which we hope will be a model for other underrepresented regions.</p>
</div>{people_strip()}</section>

{field_life_block(cloud=True)}
{pano_block()}
{weekly_card()}
<section class="band photo statsband"><div class="bg" style="background-image:url({img('sv-IMG_0511.jpg', 1800)})"></div>
<div class="wrap">
<div class="stats big">
<div><b>{stat('artifacts')}</b><span>3D models published, free to download</span></div>
<div><b>{stat('sites')}</b><span>Heritage sites documented</span></div>
<div><b>{stat('volunteers')}</b><span>Volunteers on four continents</span></div>
<div><b>{stat('reach')}</b><span>People reached online</span></div>
</div></div></section>

<section class="pad"><div class="wrap">
<div class="center" style="max-width:820px;margin:0 auto 40px">
<div class="eyebrow">What we do</div>
<h2 class="sec-title">Our Approach to Digital Heritage</h2></div>
<div class="pillars">{pillar_html}</div>
</div></section>

<section class="pad"><div class="wrap center">
<div class="eyebrow">Featured Scans</div>
<h2 class="sec-title">Highlights from the Tanit XR Archive</h2>
<div class="cards" style="text-align:left">{feat}</div>
<p style="margin-top:34px"><a class="btn btn-line" href="archive.html">Open the Full Archive</a></p>
</div></section>

<section class="pad cream" id="stories"><div class="wrap center">
<div class="eyebrow">{term("Latest stories")}</div>
<h2 class="sec-title">{term("From the field and the community")}</h2>
<div class="cards" style="text-align:start;margin-top:34px">{stories}</div>
<p style="margin-top:34px"><a class="btn btn-line" href="news.html">{term("All news and stories")}</a></p>
</div></section>

{reels_block()}
<section class="pad collection-band"><div class="wrap">
<div class="cb-grid">
<div>
<div class="eyebrow">Explore in 3D</div>
<h2 class="sec-title" style="margin-bottom:14px">Walk through the collection</h2>
<p class="sec-sub" style="margin:0 0 18px">Every object our volunteers have scanned in Tunisia, one at a
time, in 3D, in your browser. Turn each one with a finger. Nura, our guide, floats beside you and
tells you what you are looking at. Save the ones you love, share them, collect badges, step into
each maker's own gallery, or put on a headset.</p>
<ul class="cb-feats">
<li>Turn any object</li><li>Meet Nura</li><li>Save and share</li><li>Makers’ galleries</li><li>Works in VR</li>
</ul>
<p><a class="btn btn-gold" href="explore.html">Explore in 3D</a>
&nbsp; <a class="btn btn-line" href="galleries.html">Browse with descriptions</a></p>
</div>
<a class="cb-art" href="explore.html" aria-label="Explore in 3D">
<span class="cb-ring"></span>
<img src="{img('explore-hero.jpg', 1000)}" alt="The Tanit Stela in 3D, with Nura the guide floating beside it" loading="lazy">
<span class="cb-tag">Drag to turn</span>
<img class="cb-inset" src="{img('explore-gallery.jpg', 600)}" alt="A maker's gallery: pieces on plinths in a round room" loading="lazy">
</a>
</div>
</div></section>

{newsletter_section()}

<section class="pad-sm"><div class="wrap center">
<div class="eyebrow">Partners &amp; Supporters</div>
<div class="partners" style="margin-top:22px">{partners}</div>
</div></section>
"""
    page("index.html", "Home", body, transparent=True, trending=False,
         share_title="Tunisia's heritage, scanned in 3D", share_img="share-card-2026-11.jpg",
         desc="Tanit XR is a volunteer nonprofit preserving Tunisia's endangered heritage in 3D. Explore Carthage, Kairouan, Zaghouan and the medina of Tunis as free 3D models you can turn in your browser, in AR and in VR.",
         jsonld=[{"@context": "https://schema.org", "@type": "WebSite", "name": "Tanit XR", "url": SITE_URL,
                  "inLanguage": ["en", "fr", "ar"], "publisher": {"@type": "NGO", "name": "Tanit XR"}}]
                + event_jsonld())


def build_community():
    steps = [
        ("Fill the volunteer form", "Tell us what you like doing, scanning, 3D, writing, design, research, teaching."),
        ("Join Slack and the Thursday call", "A member of the team welcomes you, and you meet everyone on the next call, Thursdays at 12 pm Eastern."),
        ("Pick a first task", "Optimize a scan, write the history of an object, model something Tunisian, or plan a field trip."),
        ("Once accepted, create your profile", "Accepted volunteers get their own page here: your scans, models and articles are credited to you."),
    ]
    steps_html = "".join(f'<div><b>{t}</b><p style="color:var(--gray);font-size:14.5px;margin-top:6px">{d}</p></div>' for t, d in steps)
    body = f"""
{page_hero("Community", '<a href="volunteer.html">Get Involved</a> &nbsp;›&nbsp; Community', bg="sv-IMG_1315.jpg", pos="center 35%")}
<section class="pad"><div class="wrap">
<div class="center" style="max-width:820px;margin:0 auto 40px">
<div class="eyebrow">More than an archive</div>
<h2 class="sec-title">We started as an archive. We became a community.</h2>
<p class="sec-sub" style="margin:0">Tanit XR is volunteers in Tunisia, the United States, Europe and Nigeria who meet
every week. We scan on the ground and optimize remotely, learn the history behind every object, run workshops,
mentor students, attend events together, and share Tunisian culture with people who had never heard of Carthage.
Everything we make is free and open.</p></div>
{community_mosaic()}
</div></section>
{field_life_block(cloud=False)}

<section class="pad" style="background:var(--cloud)"><div class="wrap">
<div class="center"><div class="eyebrow">What we do together</div>
<h2 class="sec-title">A week at Tanit XR</h2></div>
{community_acts()}
<div style="max-width:820px;margin:40px auto 0;background:#fff;border:1px solid var(--mist);border-radius:10px;padding:24px 28px">
<b style="font-family:var(--serif);font-size:19px;font-weight:400">Recorded history lessons</b>
<p style="color:var(--gray);font-size:14.5px;margin:6px 0 12px">Julia records a short lesson each week so volunteers in any time zone can follow along and pick a task.</p>
<ul style="padding-left:20px;line-height:1.9;color:var(--ink)">{"".join(f'<li><a href="{u}" target="_blank" rel="noopener" style="color:var(--gold-text)">{esc(t)}</a> <span style="color:var(--gray);font-size:13px">· {d}</span></li>' for t, d, u in HISTORY_LESSONS)}</ul>
</div>
</div></section>

<section class="pad" id="community-art"><div class="wrap">
<div class="center" style="max-width:820px;margin:0 auto 34px">
<div class="eyebrow">Community art</div>
<h2 class="sec-title">Drawn by our volunteers</h2>
<p class="sec-sub" style="margin:0">Alyssa George, illustrator and designer from the University of South Florida, draws
the Tanit XR story: an amphora heading to class, volunteers on every continent, the Draped Statue of Byrsa Hill
appearing on a phone, and the murex shell that gave Carthage its purple.</p></div>
{community_art()}
<p class="center" style="margin-top:26px;color:var(--gray);font-size:14.5px">Illustrations by
<a href="team/alyssa-george.html" style="color:var(--gold-text)">Alyssa George</a> ·
<a href="https://www.instagram.com/alyssumsinbloom/" target="_blank" rel="noopener" style="color:var(--gold-text)">@alyssumsinbloom</a>
&nbsp; <a class="btn btn-line" href="team/alyssa-george.html" style="margin-left:10px">See her profile</a></p>
</div></section>

{events_block()}
{past_events_block()}
<section class="pad"><div class="wrap">
<div class="center"><div class="eyebrow">Join</div>
<h2 class="sec-title">How to get in</h2>
<p class="sec-sub">No archaeology or 3D background needed. Our first scans were made with a phone.</p></div>
<div class="steps">{steps_html}</div>
<p class="center" style="margin-top:34px">
<a class="btn btn-gold" href="{VOLUNTEER_FORM_URL}" target="_blank" rel="noopener">Volunteer Interest Form</a>
&nbsp; <a class="btn btn-line" href="team.html">Meet the community</a></p>
</div></section>

<section class="pad" style="background:var(--cloud)"><div class="wrap center">
<div class="eyebrow">🏺 Made by our volunteers</div>
<h2 class="sec-title">What comes out of the weekly calls</h2>
<div class="cards" style="text-align:left">{volunteer_made_cards(3)}</div>
<p style="margin-top:30px"><a class="btn btn-line" href="archive.html#volunteer-made">See all {len(MADE_ALL)} volunteer-made models</a></p>
</div></section>

<section class="band pad"><div class="bg" style="background-image:url({img('sv-IMG_1232.jpg', 1800)})"></div>
<div class="wrap center">
<div class="eyebrow">Where we’re going</div>
<h2 class="sec-title">Bring the model to your region</h2>
<p class="sec-sub" style="color:rgba(255,255,255,.85)">Tunisia is the pilot. The Unique Mappers are replicating it in
Nigeria. If your community’s heritage is under-documented, we want to hear from you.</p>
<a class="btn btn-gold" href="contact.html">Contact us</a>
&nbsp; <a class="btn btn-line-light" href="unique-mappers.html">The Nigeria pilot</a>
</div></section>
{newsletter_section()}"""
    page("community.html", "Community", body, active="volunteer.html",
         desc="Tanit XR is a weekly community of volunteers in Tunisia, the US, Europe and Nigeria, scanning, learning history, mentoring and building a free 3D archive.",
         jsonld=event_jsonld())


# volunteers building the virtual museum (from Slack #vr-app / #volunteer-updates, Sept 2026) and Julia's recorded lessons
MUSEUM_BUILDERS = "Patrick Molen (the original room and the modular building kit every new room is assembled from), Ala (a wing inspired by the Roman baths of Dougga), Kristina Reyes (a furnished room), Cam Kania (narrative and thematic brief, experience design), Claire Natanek, Rachel West, Nick Kaufmann, Ana Beatriz Vega and Ray (models and optimization)"
HISTORY_LESSONS = [
    ("First Phoenicians and Tyrian Purple Origins", "July 31, 2026", "https://www.loom.com/share/e4717da8892544bca7b7aff597e27407"),
    ("Mini history lesson 2, Carthage's craft quarters", "August 6, 2026", "https://www.loom.com/share/53d0a3afb9b14734a9c4b643d4f15b6e"),
    ("Mini history lesson 3", "August 18, 2026", "https://www.loom.com/share/27ad26874ff84c1d95be7a2a2f42bedd"),
]


def vid(name):
    """Copy a pre-encoded web video from media/video/web into docs/assets/video and return its site path."""
    src = os.path.join(HERE, "media", "video", "web", name)
    out_dir = os.path.join(DOCS, "assets", "video")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, name)
    if not os.path.exists(out) and os.path.exists(src):
        shutil.copy(src, out)
    return f"assets/video/{name}"


def build_museum():
    body = f"""
{page_hero("Virtual Museum", '<a href="archive.html">Archive</a> &nbsp;›&nbsp; Virtual Museum', bg="museum-courtyard-pool.jpg", pos="center 45%")}
<section class="pad"><div class="wrap">
<div class="center" style="max-width:820px;margin:0 auto 40px">
<div class="eyebrow">In progress</div>
<h2 class="sec-title">A museum built by volunteers, from real scans</h2>
<p class="sec-sub" style="margin:0">The first community-led virtual museum of Tunisian heritage. Every artifact inside was
scanned in Tunisia by our volunteers and optimized by volunteers around the world; the rooms are modeled by hand so
anyone in the community can build a new one. Built in Unity with photogrammetry and Gaussian splats. Still in
progress, this is what it looks like today.</p>
<p style="color:var(--gray);font-size:14.5px;margin-top:14px">Built so far by {MUSEUM_BUILDERS}, coordinated on the Thursday call.</p></div>
<video class="vid" controls preload="none" playsinline poster="{img('museum-domed-hall-fountain.jpg', 1400)}"
src="{vid('museum-walkthrough-06.mp4')}"></video>
<p class="center" style="color:var(--gray);font-size:14px;margin-top:10px">Walkthrough recorded in the Unity editor, March 2026.</p>
<p class="center" style="margin-top:18px"><a class="btn btn-gold" href="/{LANG_DIRS[LANG]}explore/?hall=1">Step into the hall in your browser, with the real scans</a></p>
<div class="shots museum" style="margin-top:34px">
<img src="{img('museum-hall-arches.jpg', 900)}" alt="Domed hall with striped arches" loading="lazy">
<img src="{img('museum-statue-niche.jpg', 900)}" alt="Scanned Roman statue in a niche" loading="lazy">
<img src="{img('museum-tiled-corridor.jpg', 900)}" alt="Tiled corridor with a scanned artifact" loading="lazy">
</div>
</div></section>

<section class="pad" style="background:var(--cloud)"><div class="wrap">
<div class="center"><div class="eyebrow">How it works</div>
<h2 class="sec-title">Rooms you can walk through, objects you can get close to</h2></div>
<div class="acts">
<div class="act"><div class="ic">🏛</div><b>Real artifacts</b><p>Punic stelae, Roman statues and mosaics, doors and tilework from the medina, the same scans you find in our open archive, placed life-size.</p></div>
<div class="act"><div class="ic">🧩</div><b>Modular rooms</b><p>Walls, arches and courtyards are built from a kit of pre-made pieces designed by Patrick Molen, so volunteers can puzzle together a new gallery without starting from scratch.</p></div>
<div class="act"><div class="ic">🎧</div><b>Sound from the sites</b><p>Ambient sound recorded at the real places, wind, footsteps, echoes, so each gallery feels different.</p></div>
<div class="act"><div class="ic">🧭</div><b>A guide</b><p>Nura, a guide character modeled in Blender, walks with you and tells the story behind each object. Her narrated tour is being written now.</p></div>
<div class="act"><div class="ic">🕶</div><b>Headset, browser, phone</b><p>Planned for Viverse so it runs cross-platform, in VR, and as a scroll-to-walk version in any browser for classrooms.</p></div>
<div class="act"><div class="ic">🏺</div><b>Made by the community</b><p>Lamps, pottery and plants modeled by volunteers furnish the rooms. Optimized scans keep it light enough for phones.</p></div>
</div>
</div></section>

<section class="pad"><div class="wrap">
<div class="center"><div class="eyebrow">Progress</div>
<h2 class="sec-title">From greybox to galleries</h2></div>
<div class="timeline">
<div><img src="{img('museum-progress-jan-2026.jpg', 800)}" alt="The virtual museum in January 2026: first courtyard and corridor with scanned statues placed" loading="lazy"><b>January 2026</b><p>First courtyard and corridor blocked out; scanned statues placed.</p></div>
<div><img src="{img('museum-hall-arches.jpg', 800)}" alt="The virtual museum in March 2026: a domed hall with striped arches, tiled floors and a fountain" loading="lazy"><b>March 2026</b><p>Domed hall with striped arches, tiled floors, fountain and lighting.</p></div>
<div><img src="{img('museum-courtyard-pool.jpg', 800)}" alt="The virtual museum courtyard with a pool, terraces and a sculpted canopy" loading="lazy"><b>March 2026</b><p>Courtyard with pool, terraces and the sculpted canopy.</p></div>
<div><img src="{img('museum-second-room-greybox.jpg', 800)}" alt="The second wing of the virtual museum under construction, a colonnade and galleries in greybox" loading="lazy"><b>August 2026</b><p>Second wing under construction, colonnade and galleries in greybox.</p></div>
</div>
<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:22px;margin-top:34px">
<div><video class="vid" controls preload="none" playsinline poster="{img('museum-hall-arches.jpg', 1000)}" src="{vid('museum-walkthrough-03.mp4')}"></video>
<p style="color:var(--gray);font-size:14px;margin-top:8px">The domed hall, March 2026.</p></div>
<div><video class="vid" controls preload="none" playsinline muted poster="{img('museum-second-room-greybox.jpg', 1000)}" src="{vid('museum-second-room.mp4')}"></video>
<p style="color:var(--gray);font-size:14px;margin-top:8px">The second wing in greybox, August 2026.</p></div>
</div>
</div></section>

<section class="pad" style="background:var(--cloud)"><div class="wrap center">
<div class="eyebrow">🏺 Inside the museum</div>
<h2 class="sec-title">Objects made by our volunteers</h2>
<div class="cards" style="text-align:left">{volunteer_made_cards(3)}</div>
<p style="margin-top:30px"><a class="btn btn-line" href="archive.html#volunteer-made">See all {len(MADE_ALL)} volunteer-made models</a>
&nbsp; <a class="btn btn-line" href="archive.html">Browse the scans on display</a></p>
</div></section>

<section class="band pad"><div class="bg" style="background-image:url({img('museum-tiled-corridor.jpg', 1800)})"></div>
<div class="wrap center">
<div class="eyebrow">Help finish it</div>
<h2 class="sec-title">Build a room. Fund a room.</h2>
<p class="sec-sub" style="color:rgba(255,255,255,.85)">Unity developers, 3D artists, sound designers and writers are
building this on Thursday calls. Donations pay for the tools and hosting that get it onto headsets and into classrooms.</p>
<a class="btn btn-gold" href="volunteer.html">Volunteer</a>
&nbsp; <a class="btn btn-line-light" href="support.html">Donate</a>
</div></section>"""
    page("museum.html", "Virtual Museum", body, active="archive.html",
         desc="The first community-led virtual museum of Tunisian heritage, real scans placed in rooms built by volunteers in Unity. Walkthroughs, progress and how to help.")


def build_services():
    # Principle (Ines, 2026-09-12): volunteer work is NEVER sold. Only what the leadership team delivers itself.
    services = [
        ("🎓", "Workshops & training",
         "Phone-scanning workshops and sessions on XR for heritage and community-driven documentation, delivered by "
         "our leadership team, in person in Tunisia and the US, or online.",
         "For schools, universities, museums, NGOs and companies; from a two-hour intro to a multi-day program. We "
         "have been asked to train groups of 200.",
         "Free for student groups and grassroots organizations · contracted delivery for institutions"),
        ("🎤", "Talks & consulting",
         "Keynotes, panels and workshops on XR for heritage, phone-based reality capture and building a volunteer "
         "community, and help for organizations that want to replicate the Tanit XR model in their region.",
         "For conferences, universities, companies and heritage organizations. Our founder has spoken at AWE USA "
         "2026 and the El Jem conference; our method is being replicated in Nigeria.",
         "Speaking fees and consulting rates on request"),
        ("📣", "Sharing opportunities",
         "Reach artists, XR developers and changemakers through the Art, XR & Impact Opportunities newsletter and the "
         "opportunities board on this site.",
         "For funders, festivals, residencies and programs looking for strong applicants from under-represented "
         "regions. Featured placement on the board and in the newsletter; we only share calls that fit our readers.",
         "Free for grassroots calls · sponsored placement for institutions"),
        ("💻", "Hackathon & challenge tracks",
         "We design and judge heritage tracks for hackathons and student challenges, bringing our open 3D archive and "
         "a real problem to your participants.",
         "For universities, hackathon organizers and companies. We sponsored a track at ImmerseGT 2026 at Georgia "
         "Tech and ran one at CityCamp Gainesville in September 2026.",
         "Co-sponsored"),
    ]
    cards = "".join(
        f'<div class="act" style="display:flex;flex-direction:column"><div class="ic">{ic}</div><b>{t}</b><p>{d}</p>'
        f'<p style="margin-top:10px">{who}</p>'
        f'<p style="margin-top:auto;padding-top:14px;color:var(--gold-text);font-weight:700;font-size:13.5px">{price}</p></div>'
        for ic, t, d, who, price in services)
    body = f"""
{page_hero("Services", '<a href="about.html">About</a> &nbsp;›&nbsp; Services', bg="sv-IMG_4299.jpg", pos="center 40%")}
<section class="pad"><div class="wrap">
<div class="center" style="max-width:820px;margin:0 auto 40px">
<div class="eyebrow">Work with us</div>
<h2 class="sec-title">Work with the Tanit XR team</h2>
<p class="sec-sub" style="margin:0">A few things our leadership team can do for organizations, never our
volunteers’ work, which is not for sale. Grassroots heritage and community groups get our help for free; institutions,
companies and funders pay a low rate that goes straight back into the community, hosting, tools, training and
field trips.</p></div>
<div class="acts" style="margin-top:0">{cards}</div>
</div></section>

<section class="pad" style="background:var(--cloud)"><div class="wrap">
<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:44px;align-items:start">
<div>
<div class="eyebrow">How it works</div>
<h2 class="sec-title">Three steps</h2>
<div class="steps" style="grid-template-columns:1fr">
<div><b>Tell us what you need</b><p style="color:var(--gray);font-size:14.5px;margin-top:6px">A few lines about your objects, audience or event, your timeline and where you are.</p></div>
<div><b>We scope it together</b><p style="color:var(--gray);font-size:14.5px;margin-top:6px">A short call with our team. We tell you what is free, what has a rate, and what our volunteers can realistically deliver.</p></div>
<div><b>You get the work, and the community gets funded</b><p style="color:var(--gray);font-size:14.5px;margin-top:6px">Invoices go through our fiscal sponsor, the Florida Community Innovation Foundation (a US 501(c)(3)).</p></div>
</div>
</div>
<div>
<div class="eyebrow">Get in touch</div>
<h2 class="sec-title">Partner with us</h2>
<form class="nice" action="{FORM_ENDPOINT}" method="POST">
<input type="hidden" name="_subject" value="Services inquiry, tanitxr.org">
<input type="hidden" name="_form" value="services">
<input type="hidden" name="_captcha" value="true">
{thanks_next("services")}
<input type="hidden" name="_template" value="table">
<input type="text" name="_honey" style="display:none">
<input type="text" name="url" class="hp" tabindex="-1" autocomplete="off" aria-hidden="true">
<input type="hidden" name="_t" value=""><input type="hidden" name="_js" value="">
<label class="req" for="sv-name">Name</label><input id="sv-name" type="text" name="name" required>
<label class="req" for="sv-org">Organization</label><input id="sv-org" type="text" name="organization" required>
<label class="req" for="sv-email">Email</label><input id="sv-email" type="email" name="email" required>
<label class="req" for="sv-type">What are you interested in?</label>
<select id="sv-type" name="service" required><option value="">Pick one</option>
<option>Workshops &amp; training</option><option>Talks &amp; consulting</option><option>Sharing opportunities</option>
<option>Hackathon &amp; challenge tracks</option><option>Something else</option></select>
<label for="sv-msg">Tell us more</label><textarea id="sv-msg" name="message" rows="4" placeholder="Objects, audience, dates, location, budget if you have one."></textarea>
<button class="btn btn-gold" type="submit">Send</button>
</form>
<p style="color:var(--gray);font-size:13.5px;margin-top:12px">Or email <a href="mailto:{EMAIL}" style="color:var(--gold-text)">{EMAIL}</a>.</p>
</div></div></div></section>

<section class="band pad"><div class="wrap center">
<div class="eyebrow">Prefer to give?</div>
<h2 class="sec-title">Every service funds the community, so does every donation</h2>
<a class="btn btn-gold" href="support.html">Donate</a>
&nbsp; <a class="btn btn-line-light" href="index.html#funding">How we’re funded</a>
</div></section>"""
    page("services.html", "Services", body, active="about.html",
         desc="Work with the Tanit XR team: workshops and training, talks and consulting, sharing opportunities and hackathon tracks, free for grassroots groups, low rates for institutions. Our volunteers’ work is never for sale.")


def build_press():
    groups = [("Awards", ["auggie"]), ("Exhibitions", ["xrwomen"]), ("Talks & events", ["emerge", "awe", "eljem", "immersegt", "realityhack", "citycamp"]),
              ("Podcasts & video", ["spotlight", "voices", "niantic"]), ("Articles", ["aljazeera-ai", "aljazeera", "carthage", "medium"]),
              ("Partnerships", ["nigeria"])]
    by = {x["anchor"]: x for x in PRESS}
    sections = ""
    for title, keys in groups:
        sections += f'<h2 class="sec-title" style="font-size:30px;margin:46px 0 18px">{title}</h2>' + press_cards([by[k] for k in keys])
    body = f"""
{page_hero("Press &amp; Recognition", '<a href="about.html">About</a> &nbsp;›&nbsp; Press &amp; Recognition', bg="sv-IMG_1232.jpg", pos="center 30%")}
<section class="pad-sm" style="padding-bottom:0">{people_strip(EVENT_SHOTS)}</section>
<section class="pad"><div class="wrap">
<p class="sec-sub" style="margin:0 0 10px;max-width:800px">Where Tanit XR has been recognized, featured and heard. For
interviews, talks or media requests write to <a href="mailto:{EMAIL}" style="color:var(--gold-text)">{EMAIL}</a>.</p>
{sections}
<h2 class="sec-title" id="niantic" style="font-size:30px;margin:46px 0 18px">Featured by Niantic Spatial</h2>
<p class="sec-sub" style="margin:0 0 18px;max-width:800px">Nathan Bowser interviewed Ines Said for Niantic Spatial about Tanit XR and our Scaniverse capture of the amphitheatre of El Jem.</p>
<div class="embed16" style="max-width:820px"><iframe src="{NIANTIC_EMBED}" title="Niantic Spatial feature on Tanit XR" allowfullscreen loading="lazy"></iframe></div>
<p style="margin-top:12px"><a class="btn btn-line" href="https://www.linkedin.com/feed/update/urn:li:activity:7488488682652495873" target="_blank" rel="noopener">Watch the post on LinkedIn</a></p>
<h2 class="sec-title" style="font-size:30px;margin:46px 0 18px">Publications</h2>
<div class="press">
<a href="assets/pdf/El-Jem-2026-Paper_English.pdf" target="_blank" rel="noopener"><div class="k">Paper · English</div><h3>El Jem Conference 2026 paper</h3><p>Digital documentation, XR and citizen science for community-driven heritage preservation.</p></a>
<a href="assets/pdf/El-Jem-2026-Paper_French.pdf" target="_blank" rel="noopener"><div class="k">Paper · Français</div><h3>Article de la conférence d’El Jem 2026</h3><p>Documentation numérique, XR et science participative.</p></a>
<a href="assets/pdf/El-Jem-2026-Paper_Arabic.pdf" target="_blank" rel="noopener"><div class="k">Paper · دارجة تونسية</div><h3>ورقة مؤتمر الجم 2026</h3><p>التوثيق الرقمي والواقع الممتد والعلوم التشاركية.</p></a>
</div>
<h2 class="sec-title" style="font-size:30px;margin:46px 0 18px">Media kit</h2>
<div class="press">
<a href="assets/pdf/TanitXR_One-Pager_English-French-Arabic.pdf" target="_blank" rel="noopener"><div class="k">PDF</div><h3>One-pager (EN / FR / AR)</h3><p>Who we are, what we do, how to help, one page in three languages.</p></a>
<a href="{img('tanitxr-logo_red_vertical.png', 1200, as_jpeg=False)}" target="_blank" rel="noopener"><div class="k">PNG</div><h3>Logo, vertical</h3><p>Transparent background, red mark.</p></a>
<a href="{img('tanitxr-logo_red_horizontal.png', 1600, as_jpeg=False)}" target="_blank" rel="noopener"><div class="k">PNG</div><h3>Logo, horizontal</h3><p>Transparent background, red mark.</p></a>
</div>
</div></section>
<section class="band pad"><div class="wrap center">
<div class="eyebrow">Support the work</div>
<h2 class="sec-title">Volunteer-run, founder-funded, so far</h2>
<p class="sec-sub" style="color:rgba(255,255,255,.85)">Our recognition came before our funding. Help us change that.</p>
<a class="btn btn-gold" href="support.html">Donate</a>
&nbsp; <a class="btn btn-line-light" href="index.html#funding">How we’re funded</a>
</div></section>"""
    page("press.html", "Press & Recognition", body, active="about.html",
         desc="Awards, talks, podcasts, articles and papers about Tanit XR, including the Auggie Awards 2026 finalist nomination and the Voices of VR interview.")



# Upcoming events. Past ones drop off at build time, so nothing on the site goes stale.
EVENTS = [
    {"date": "2026-09-20", "when": "Sunday, September 20, 10am to 6pm",
     "start": "2026-09-20T10:00:00-04:00", "end": "2026-09-20T18:00:00-04:00",
     "city": "Gainesville", "region": "FL", "country": "US",
     "img": "sv-IMG_1315.jpg", "announced": "2026-08-20",
     "title": "CityCamp Gainesville Hack Day: two Tanit XR tracks",
     "where": "Reitz Union, Room G330, University of Florida",
     "desc": "A six hour hack day, an official Major League Hacking event hosted by Florida "
             "Community Innovation with NASA. Tanit XR has two tracks: build an interactive "
             "experience from one of our real 3D scans, or create a public history or "
             "communications piece about Tunisian heritage. No coding needed for the second.",
     "links": [("Register on MLH", "https://events.mlh.com/events/14677-citycamp-gainesville-hack-day"),
               ("Devpost", "https://citycamp-hack-day.devpost.com/")],
     "recap": "Our heritage challenge ran at the official Major League Hacking hack day hosted by "
              "Florida Community Innovation at the University of Florida, with two tracks: build an "
              "interactive experience from one of our real 3D scans, or make a public history piece "
              "with no code needed.",
     "past_links": [("See the projects on Devpost", "https://citycamp-hack-day.devpost.com/")]},
    # past events stay on the site, under "Where we have been" on the Community page.
    # "date" is only used for sorting and for the upcoming/past split, never shown; the
    # reader sees "when", so an event we only know the month of says just the month.
    # the exact days are not on record here, so the reader sees the month
    {"date": "2026-01-25", "when": "January 2026",
     "city": "Cambridge", "region": "MA", "country": "US", "img": "reality-hack-team.jpg",
     "title": "Reality Hack at MIT",
     "where": "MIT, Cambridge, MA",
     "desc": "Five days at MIT's XR hackathon, in the snow. Ines Said took part as a hacker, and "
             "the three lines Nura speaks on Explore were recorded that week.",
     "links": [("Hear Nura on Explore", "explore.html")]},
    {"date": "2026-04-10", "when": "April 10 to 12, 2026",
     "city": "Atlanta", "region": "GA", "country": "US", "img": "sv-IMG_1315.jpg",
     "title": "ImmerseGT at Georgia Tech, sponsored heritage track",
     "where": "Georgia Tech, Atlanta",
     "desc": "We sponsored a heritage track and a $300 prize at Georgia Tech's XR hackathon, and "
             "Dr. Caroline Nickerson led a workshop on citizen science and XR.",
     "links": [("What we did", "immersegt-2026.html")]},
    {"date": "2026-04-01", "when": "April 2026",
     "city": "El Jem", "region": "Mahdia", "country": "TN", "img": "sv-IMG_1232.jpg",
     "title": "El Jem Conference, our paper presented",
     "where": "El Jem, Tunisia",
     "desc": "Our paper on digital documentation, XR and citizen science for community-led heritage "
             "preservation, presented at the El Jem conference and published here in English, French "
             "and Tunisian Arabic.",
     "links": [("Read the paper", "el-jem-conference.html")]},
    {"date": "2026-10-23", "when": "Friday, October 23, 6pm to 8pm",
     "start": "2026-10-23T18:00:00-04:00", "end": "2026-10-23T20:00:00-04:00",
     "city": "Washington", "region": "DC", "country": "US",
     "img": "dc-evening-IMG_3757.jpg", "announced": "2026-09-15",
     "title": "Tunisia & America, Learning Together: an evening at the Embassy of Tunisia",
     "where": "Embassy of Tunisia, 1515 Massachusetts Ave NW, Washington, DC",
     "desc": "An evening on Tunisian history, on culture travelling between countries, and on "
             "using technology for something worthwhile. Dr. Caroline Nickerson on her time in "
             "Tunisia, and an introduction to the volunteers who make "
             "Tanit XR. For Tunisians and friends of Tunisia equally, and for anyone working where "
             "technology, art and social impact meet. Seating is limited, entry is by guest list, "
             "so please sign up by Monday October 19.",
     "links": [("Reserve a seat", "dc.html")],
     "recap": "A full room at the Embassy of Tunisia, hosted with TAYP. Ines Said told the story of "
              "the project and showed the collection, Dr. Caroline Nickerson spoke about her year "
              "with Tanit XR and her time in Tunisia, and guests stood inside the collection in VR.",
     "past_links": [("Read about the evening", "news/an-evening-at-the-embassy-of-tunisia.html"),
                    ("The event page", "dc.html")]},
    {"date": "2026-12-02", "when": "Wednesday, December 2, 6pm to 7pm ET",
     "start": "2026-12-02T18:00:00-05:00", "end": "2026-12-02T19:00:00-05:00",
     "online": True, "img": "dc-tanit-sign-mosaic.jpg", "announced": "2026-11-14",
     "title": "Was Queen Elissa Real? An online session with Julia Moreno-Molen",
     "where": "Online",
     "desc": "Elissa of Tyre founded Carthage in legend, with the people who came with her and the hide "
             "of an ox. Julia separates the threads: how the myth changed with each teller, what "
             "archaeology suggests about how Carthage began, and why her story has lasted nearly "
             "3,000 years. Free, hosted with Florida Community Innovation.",
     "links": [("Save my spot", "elissa.html")],
     "recap": "An hour online with Julia Moreno-Molen on Elissa of Tyre: the founding myth and how it "
              "changed with each teller, what archaeology suggests about how Carthage began, and what "
              "her story means in Tunisia today. Our first online history session.",
     "past_links": [("The session page", "elissa.html")]},
    {"date": "2027-01-06", "when": "Wednesday, January 6, 6pm ET",
     "start": "2027-01-06T18:00:00-05:00", "end": "2027-01-06T19:00:00-05:00",
     "online": True, "img": "vision-board-share.jpg", "announced": "2026-12-31",
     "title": "Start the Year Strong, Together: a virtual vision board day",
     "where": "Online",
     "desc": "We all say we want to make a vision board, then the blank page makes it hard to start. "
             "So we are making them together, on Zoom, with prompts to guide us and a space to share "
             "our hopes for 2027. On paper or on a screen. Free, hosted with Florida Community Innovation.",
     "blurb": "Make your vision board with us, live on Zoom. Everyone is welcome.",
     "links": [("Save my spot", "vision-board.html")]},
    {"date": "2026-10-27", "when": "Tuesday, October 27",
     "start": "2026-10-27", "end": "2026-10-27",
     "city": "Lexington", "region": "VA", "country": "US",
     "img": "wl-class-talk.jpg", "announced": "2026-10-27",
     "title": "A class at Washington and Lee University",
     "where": "Williams School, Washington and Lee University, Lexington, VA",
     "desc": "A guest session in BUS 3835, Technology and Transformation of the Arts.",
     "links": [("Read about the class", "news/tanit-xr-in-a-washington-and-lee-classroom.html")],
     "recap": "A guest session in BUS 3835, Technology and Transformation of the Arts. The students "
              "scanned objects in class and on campus with their phones, and saw their own scans in "
              "VR a few minutes later, next to the Tanit XR collection.",
     "past_links": [("Read about the class", "news/tanit-xr-in-a-washington-and-lee-classroom.html"),
                    ("The class room on Explore", "/class/")]},
    # the day of the outing is not on record, so the reader sees the month; "date" is the
    # forum's last day and only sorts the row
    {"date": "2026-11-07", "when": "November 2026",
     "city": "Oudhna", "region": "Ben Arous", "country": "TN",
     "img": "oudhna-dsi-amphitheatre.jpg",
     "title": "A phone scanning workshop at Oudhna, with the Forum International des DSI",
     "where": "Oudhna (ancient Uthina), Tunisia",
     "desc": "During the forum's outing to the Roman city of Uthina, Melek Said and Youssef Lakdhar "
             "showed participants how to scan the ruins in 3D with a phone, then spoke with the "
             "Tunisian press.",
     "links": [("Read about the workshop", "news/a-phone-scanning-workshop-in-the-ruins-of-oudhna.html")]},
]


def field_life_block(cloud=False):
    """Two short silent clips from Dougga. They are here for the people in them: the sites we scan
    are places where somebody still walks a flock home."""
    bgc = ' style="background:var(--cloud)"' if cloud else ""
    return f"""<section class="pad fl-sec"{bgc}><div class="wrap"><div class="fl-grid">
<div class="fl-text"><div class="eyebrow">People first</div>
<h2 class="sec-title">The places we scan are alive</h2>
<p>A shepherd walks his flock past the Roman Capitol of Dougga. People still live, work and walk among the stones we scan, and that is who the work is for.</p>
<p><a class="btn btn-gold" href="volunteer.html">Join us in the field</a></p></div>
<video class="fl-wide" src="{vid("dougga-shepherd.mp4")}" poster="{img("dougga-shepherd-poster.jpg", 1400)}" autoplay muted loop playsinline preload="metadata" aria-label="A shepherd and his sheep walking past the ruins of Dougga"></video>
<video class="fl-tall" src="{vid("dougga-walk.mp4")}" poster="{img("dougga-walk-poster.jpg", 800)}" autoplay muted loop playsinline preload="metadata" aria-label="Walking through Dougga at golden hour"></video>
</div></div></section>
<style>.fl-grid{{display:grid;grid-template-columns:1fr 1.45fr .62fr;gap:22px;align-items:center}}
.fl-grid video{{width:100%;display:block;border-radius:14px;object-fit:cover;box-shadow:0 14px 34px rgba(0,0,0,.18);background:#161b20}}
.fl-wide{{aspect-ratio:16/10}}.fl-tall{{aspect-ratio:9/16}}
.fl-text p{{margin:0 0 20px}}
@media(max-width:900px){{.fl-grid{{grid-template-columns:1.6fr 1fr}}.fl-text{{grid-column:1/3}}.fl-wide{{aspect-ratio:auto;height:100%}}}}
</style>"""


EVENT_SHOTS = [("reality-hack-team.jpg", "Reality Hack at MIT"), ("IMG_6912.jpg", "ImmerseGT, Atlanta"),
               ("ets-2026-ines-stage.jpg", "On stage in San Antonio"), ("dc-evening-ines-talk.jpg", "Washington, October"),
               ("wl-class-talk.jpg", "A class at Washington and Lee"), ("oudhna-dsi-amphitheatre.jpg", "A workshop at Oudhna")]


def people_strip(shots=None):
    """The volunteers themselves, straight under the first words of the home page."""
    shots = shots or [("IMG_1232.jpg", "Walking into El Jem"), ("field-scanning-lion.jpg", "A volunteer, a phone, a statue"),
             ("aug-PXL_0814_112926.jpg", "Summer in Tunisia"), ("IMG_8391-rotated.jpg", "On the road to a site"),
             ("y26-thursday-call.jpg", "Every Thursday, on a call"), ("oudhna-dsi-team.jpg", "Youssef and Melek at Oudhna")]
    figs = "".join(f'<figure><img src="{img(n, 800)}" alt="{esc(c)}" loading="lazy"><figcaption>{c}</figcaption></figure>'
                   for n, c in shots)
    return f"""<div class="pp-strip">{figs}</div>
<style>.pp-strip{{display:grid;grid-template-columns:repeat(6,1fr);gap:12px;max-width:1500px;margin:34px auto 0;padding:0 18px}}
.pp-strip figure{{margin:0;position:relative;border-radius:12px;overflow:hidden;aspect-ratio:3/4;box-shadow:0 10px 26px rgba(0,0,0,.16)}}
.pp-strip figure:nth-child(even){{transform:translateY(16px)}}
.pp-strip img{{width:100%;height:100%;object-fit:cover;display:block}}
.pp-strip figcaption{{position:absolute;left:0;right:0;bottom:0;padding:26px 10px 9px;font-size:13px;font-weight:600;color:#fff;text-align:start;background:linear-gradient(transparent,rgba(0,0,0,.72))}}
@media(max-width:900px){{.pp-strip{{grid-template-columns:repeat(3,1fr);gap:8px;padding:0 10px}}.pp-strip figure:nth-child(even){{transform:none}}.pp-strip figcaption{{font-size:11.5px;padding:20px 7px 6px}}}}
</style>"""


def pano_block():
    """Ines's panorama of Dougga at golden hour: it drifts slowly, and a drag or a swipe looks around."""
    return f"""<section class="pn-sec" aria-label="A panorama of Dougga">
<div class="pn-view"><img src="{img("dougga-panorama.jpg", 2000)}" alt="The Roman city of Dougga at golden hour, from the Capitol across the forum to the hills" draggable="false"></div>
<div class="pn-cap"><b>Dougga, golden hour</b><span>Drag to look around</span><i>Photo by Ines Said</i></div></section>
<style>.pn-sec{{position:relative;background:#161b20}}
.pn-view{{overflow-x:auto;overflow-y:hidden;cursor:grab;scrollbar-width:none;-webkit-overflow-scrolling:touch}}
.pn-view::-webkit-scrollbar{{display:none}}.pn-view.pn-drag{{cursor:grabbing}}
.pn-view img{{display:block;height:min(62vh,520px);width:auto;max-width:none;user-select:none}}
.pn-cap{{position:absolute;inset-inline-start:22px;bottom:18px;color:#fff;display:flex;flex-direction:column;gap:2px;pointer-events:none;text-shadow:0 2px 12px rgba(0,0,0,.7)}}
.pn-cap b{{font-family:var(--serif);font-size:24px}}.pn-cap span{{font-size:13px;letter-spacing:.14em;text-transform:uppercase;color:var(--gold)}}.pn-cap i{{font-size:12.5px;font-style:normal;opacity:.85}}
@media(max-width:700px){{.pn-view img{{height:46vh}}.pn-cap b{{font-size:19px}}}}
</style>
<script>(function(){{document.querySelectorAll('.pn-view').forEach(function(v){{
var dir=1,hold=false,x0=0,s0=0,seen=false;
new IntersectionObserver(function(e){{seen=e[0].isIntersecting}}).observe(v);
function step(){{if(seen&&!hold){{v.scrollLeft+=dir*.4;if(v.scrollLeft<=0)dir=1;if(v.scrollLeft>=v.scrollWidth-v.clientWidth-1)dir=-1}}requestAnimationFrame(step)}}
if(!matchMedia('(prefers-reduced-motion:reduce)').matches)requestAnimationFrame(step);
v.addEventListener('pointerdown',function(e){{hold=true;x0=e.clientX;s0=v.scrollLeft;v.classList.add('pn-drag')}});
addEventListener('pointermove',function(e){{if(hold&&e.pointerType==='mouse')v.scrollLeft=s0-(e.clientX-x0)}});
addEventListener('pointerup',function(){{if(hold){{v.classList.remove('pn-drag');setTimeout(function(){{hold=false}},2500)}}}});
v.addEventListener('touchstart',function(){{hold=true}},{{passive:true}});v.addEventListener('touchend',function(){{setTimeout(function(){{hold=false}},2500)}},{{passive:true}});
}})}})();</script>"""


def tunisia_team_block(cloud=False):
    """Melek Said and Youssef Lakdhar, the team on the ground: their photo, what they did this year, Melek's film."""
    bg = ' style="background:var(--cloud)"' if cloud else ""
    return f"""<section class="pad tt-sec"{bg}><div class="wrap tt-grid">
<figure><img src="{img("oudhna-dsi-team.jpg", 900)}" alt="Youssef Lakdhar and Melek Said at Oudhna" loading="lazy"><figcaption>Youssef and Melek at Oudhna, November 2026</figcaption></figure>
<div><div class="eyebrow">On the ground in Tunisia</div>
<h2 class="sec-title">Melek and Youssef</h2>
<p><b>Melek Said</b>, our Regional Manager, and <b>Youssef Lakdhar</b> are our team in Tunisia. Days after Storm Harry they walked out to Neapolis with their phones and scanned what the sea had uncovered. In November they taught a forum of technology leaders to scan Roman stone at Oudhna. Melek also filmed our summer: Kerkouane, Carthage and the bay.</p>
<p><a href="team/melek-said.html" style="color:var(--gold-text);font-weight:700">Meet Melek →</a> &nbsp;
<a href="news/storm-harry-neapolis-and-a-digital-moment-of-preservation.html" style="color:var(--gold-text);font-weight:700">The storm story →</a></p></div>
<figure><video src="{vid("tunisia-carthage.mp4")}" poster="{img("tunisia-carthage-poster.jpg", 1000)}" autoplay muted loop playsinline preload="metadata" aria-label="Carthage, filmed by Melek Said"></video><figcaption>Carthage, filmed by Melek Said</figcaption></figure>
</div></section>
<style>.tt-grid{{display:grid;grid-template-columns:.8fr 1.1fr 1fr;gap:34px;align-items:center}}
.tt-grid figure{{margin:0}}.tt-grid img,.tt-grid video{{width:100%;display:block;border-radius:14px;object-fit:cover;box-shadow:0 14px 34px rgba(0,0,0,.18);background:#161b20}}
.tt-grid img{{aspect-ratio:3/4}}.tt-grid video{{aspect-ratio:4/5}}
.tt-grid figcaption{{font-size:13px;opacity:.7;margin-top:8px}}
@media(max-width:900px){{.tt-grid{{grid-template-columns:1fr 1fr;gap:16px}}.tt-grid>div{{grid-column:1/-1;order:-1}}}}
</style>"""


def scan_day_block():
    """Melek's film of a day at Kerkouane, for the pages that ask people to join: this is what they join."""
    return f"""<section class="pad sd-sec" style="background:var(--cloud)"><div class="wrap sd-grid">
<video src="{vid("tunisia-kerkouane.mp4")}" poster="{img("tunisia-kerkouane-group.jpg", 1400)}" autoplay muted loop playsinline preload="metadata" aria-label="Our volunteers at the Punic city of Kerkouane"></video>
<div><div class="eyebrow">A day with us</div>
<h2 class="sec-title">This is what a field trip looks like</h2>
<p>Sun, hats, old stones and friends. Our volunteers at Kerkouane, the Punic town on Cape Bon, in the summer of 2026.</p>
<p class="sd-credit">Filmed and edited by Melek Said</p></div>
</div></section>
<style>.sd-grid{{display:grid;grid-template-columns:1.5fr 1fr;gap:34px;align-items:center}}
.sd-grid video{{width:100%;display:block;border-radius:14px;aspect-ratio:16/9;object-fit:cover;box-shadow:0 14px 34px rgba(0,0,0,.18);background:#161b20}}
.sd-credit{{font-size:13.5px;opacity:.7;margin:0}}
@media(max-width:900px){{.sd-grid{{grid-template-columns:1fr;gap:18px}}}}
</style>"""


REELS = [
    ("DQzoh8kjMxS", "reel-DQzoh8kjMxS.jpg", "A day out in the field"),
    ("DRQHsRRjKcT", "reel-DRQHsRRjKcT.jpg", "Inside the amphitheatre of El Jem"),
    ("DQ7TSw5jHVg", "reel-DQ7TSw5jHVg.jpg", "Zriba El Alia, the village in the hills"),
    ("DUGe2gOEbh0", "reel-DUGe2gOEbh0.jpg", "Scanning a Roman statue"),
]


def reels_block():
    """Four of our short field videos. Each card is a still until it is pressed, then the video
    plays in place, so the page stays light and nothing loads from Instagram before a press."""
    cards = "".join(
        f'<a class="rl-card" href="https://www.instagram.com/reel/{rid}/" data-rl="{rid}" target="_blank" rel="noopener">'
        f'<img src="{img(ph, 700)}" alt="{esc(t)}" loading="lazy"><span class="rl-play" aria-hidden="true"></span>'
        f'<span class="rl-cap">{t}</span></a>' for rid, ph, t in REELS)
    return f"""<section class="pad rl-sec"><div class="wrap center">
<div class="eyebrow">Watch us in the field</div>
<h2 class="sec-title">Come scan with us</h2>
<p class="sec-sub" style="margin:0 auto 30px;max-width:640px">Short videos from our days out: the drive, the site, the phones, the people.</p>
<div class="rl-row">{cards}</div>
<p style="margin-top:30px"><a class="btn btn-line" href="{INSTAGRAM}" target="_blank" rel="noopener">More videos on Instagram</a></p>
</div></section>
<style>.rl-row{{display:grid;grid-template-columns:repeat(4,1fr);gap:18px;max-width:1080px;margin:0 auto}}
.rl-card{{position:relative;display:block;aspect-ratio:9/16;border-radius:14px;overflow:hidden;background:#161b20;box-shadow:0 14px 34px rgba(0,0,0,.18)}}
.rl-card img{{width:100%;height:100%;object-fit:cover;display:block;transition:transform .5s}}
.rl-card:hover img{{transform:scale(1.04)}}
.rl-card iframe{{position:absolute;inset:0;width:100%;height:100%;border:0;background:#fff}}
.rl-play{{position:absolute;left:50%;top:50%;width:62px;height:62px;margin:-31px 0 0 -31px;border-radius:50%;background:rgba(0,0,0,.55);border:2px solid #fff}}
.rl-play::after{{content:"";position:absolute;left:24px;top:18px;border-style:solid;border-width:12px 0 12px 19px;border-color:transparent transparent transparent #fff}}
.rl-cap{{position:absolute;left:0;right:0;bottom:0;padding:34px 12px 12px;background:linear-gradient(transparent,rgba(0,0,0,.85));color:#fff;font-size:14.5px;line-height:1.3;text-align:start}}
@media(max-width:820px){{.rl-row{{grid-template-columns:repeat(4,68%);overflow-x:auto;scroll-snap-type:x mandatory;gap:12px;padding-bottom:8px;-webkit-overflow-scrolling:touch}}.rl-card{{scroll-snap-align:center}}}}
</style>
<script>document.querySelectorAll(".rl-card").forEach(function(c){{c.addEventListener("click",function(e){{
if(c.querySelector("iframe"))return;e.preventDefault();
var f=document.createElement("iframe");f.src="https://www.instagram.com/reel/"+c.dataset.rl+"/embed/";
f.allow="autoplay; encrypted-media; picture-in-picture; fullscreen";f.title=c.querySelector(".rl-cap").textContent;
c.appendChild(f);}});}});</script>"""


def past_events_block(heading="Where we have been", cloud=True):
    """Past events stay on the site. Compact rows, newest first, with whatever we published about them."""
    today = _dt.date.today().isoformat()
    gone = sorted([e for e in EVENTS if e["date"] < today], key=lambda e: e["date"], reverse=True)
    if not gone:
        return ""
    rows = ""
    for e in gone:
        links = " &nbsp;·&nbsp; ".join(
            f'<a href="{u}"{' target="_blank" rel="noopener"' if u.startswith("http") else ""}>{esc(t)}</a>'
            for t, u in e.get("past_links", e.get("links", [])))
        rows += (f'<div class="past-ev"><div class="past-when">{esc(e["when"])}</div>'
                 f'<div><b>{esc(e["title"])}</b>'
                 f'<div class="past-where">{esc(e["where"])}</div>'
                 f'<p>{esc(e.get("recap") or e["desc"])}</p>'
                 + (f'<p class="past-links">{links}</p>' if links else "")
                 + '</div></div>')
    return f"""
<section class="pad" id="past-events"{' style="background:var(--cloud)"' if cloud else ''}><div class="wrap">
<div class="center"><div class="eyebrow">{esc(heading)}</div>
<h2 class="sec-title">What we have already done</h2></div>
<div class="past-events">{rows}</div>
</div></section>"""


def build_events():
    """Everything we go to or host, on one page: what is coming, then what we have done."""
    coming = events_block(heading="Coming up") or """
<section class="pad"><div class="wrap center" style="max-width:760px">
<div class="eyebrow">Coming up</div>
<h2 class="sec-title">Nothing on the calendar right now</h2>
<p class="sec-sub" style="margin:0 auto 26px">Our community call is every Thursday at 12 pm Eastern, and new events are announced in the newsletter first.</p>
<a class="btn btn-gold" href="community.html">Join the Community</a>
</div></section>"""
    body = f"""
{page_hero("Events", '<a href="about.html">About</a> &nbsp;›&nbsp; Events', bg="IMG_9631.jpg", pos="center 40%")}
<section class="pad-sm" style="padding-bottom:0">{people_strip(EVENT_SHOTS)}</section>
<section class="pad-sm"><div class="wrap center" style="max-width:800px">
<p class="sec-sub" style="margin:0 auto">Talks, hackathons, workshops and evenings where you can meet Tanit XR, and the ones we have already done.</p>
</div></section>
{coming}
{past_events_block()}
<section class="band pad"><div class="wrap center">
<div class="eyebrow">Want us at your event?</div>
<h2 class="sec-title">We speak, teach and run scanning workshops</h2>
<a class="btn btn-gold" href="partners.html">Partner with us</a>
&nbsp; <a class="btn btn-line-light" href="contact.html">Contact</a>
</div></section>"""
    page("events.html", "Events", body, active="about.html",
         desc="Tanit XR events: upcoming talks, hackathons and workshops, and everything already done in 2026, from Reality Hack at MIT and ImmerseGT to the Embassy of Tunisia in Washington.")


def event_jsonld():
    """Schema.org Event for each upcoming event, with the fields Google Search Console asks for:
    a structured address inside location, an image, a performer, an end time and an offer."""
    today = _dt.date.today().isoformat()
    out = []
    for e in EVENTS:
        if e["date"] < today:
            continue
        where = e["where"]
        offer_url = e["links"][0][1] if e.get("links") else SITE_URL + "community/#events"
        if e.get("online"):
            page_url = offer_url if offer_url.startswith("http") else SITE_URL + offer_url.replace(".html", "/")
            location = {"@type": "VirtualLocation", "url": page_url}
        else:
            location = {"@type": "Place", "name": where,
                        "address": {"@type": "PostalAddress",
                                    "addressLocality": e.get("city", ""),
                                    "addressRegion": e.get("region", ""),
                                    "addressCountry": e.get("country", "US")}}
        out.append({
            "@context": "https://schema.org", "@type": "Event", "name": e["title"],
            "startDate": e.get("start", e["date"]), "endDate": e.get("end", e["date"]),
            "eventAttendanceMode": ("https://schema.org/OnlineEventAttendanceMode" if e.get("online")
                                    else "https://schema.org/OfflineEventAttendanceMode"),
            "eventStatus": "https://schema.org/EventScheduled",
            "description": e["desc"],
            "image": [SITE_URL + social_img(e.get("img") or "aug-20260813_124249.jpg")],
            "location": location,
            "organizer": {"@type": "NGO", "name": "Tanit XR", "url": SITE_URL},
            "performer": {"@type": "Organization", "name": "Tanit XR", "url": SITE_URL},
            "isAccessibleForFree": True,
            "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD",
                       "availability": "https://schema.org/InStock",
                       "validFrom": e.get("announced", e["date"]), "url": offer_url},
        })
    return out


def next_event():
    """The soonest event that has not happened yet, or None."""
    today = _dt.date.today().isoformat()
    live = sorted([e for e in EVENTS if e["date"] >= today], key=lambda e: e["date"])
    return live[0] if live else None


def home_events():
    """Home page, right under the hero (Ines, 31 Dec 2026: upcoming and recent events should be
    clear to someone visiting). The next event as a big card with its picture and button, and
    beside it the last three we did, each with its link. With nothing coming up, only the
    recent ones show. All classes are hme-, kept in this block."""
    today = _dt.date.today().isoformat()
    live = sorted([e for e in EVENTS if e["date"] >= today], key=lambda e: e["date"])
    gone = sorted([e for e in EVENTS if e["date"] < today], key=lambda e: e["date"], reverse=True)[:3]
    if not live and not gone:
        return ""
    up = ""
    for e in live[:2]:
        d = _dt.date.fromisoformat(e["date"])
        t, u = e["links"][0] if e.get("links") else ("See the event", "events.html")
        ext = ' target="_blank" rel="noopener"' if u.startswith("http") else ""
        up += f"""<a class="hme-next" href="{u}"{ext} onclick="window.tx&amp;&amp;tx('home_click/next-event')">
<img src="{img(e["img"], 1000)}" alt="" loading="lazy">
<div class="hme-nb"><div class="hme-when"><b>{d.strftime('%b')} {d.day}</b> {esc(e["when"])} &nbsp;·&nbsp; {esc(e["where"])}</div>
<h3>{esc(e["title"])}</h3>
<span class="btn btn-gold">{esc(t)}</span></div></a>"""
    rows = ""
    for e in gone:
        d = _dt.date.fromisoformat(e["date"])
        t, u = (e.get("past_links") or e.get("links") or [("See the event", "events.html")])[0]
        ext = ' target="_blank" rel="noopener"' if u.startswith("http") else ""
        rows += (f'<a class="hme-past" href="{u}"{ext}><img src="{img(e["img"], 400)}" alt="" loading="lazy">'
                 f'<span><small>{d.strftime("%b")} {d.day}, {d.year}</small><b>{esc(e["title"])}</b></span></a>')
    return f"""<style>
.hme-sec{{background:#fdf8f0;padding:54px 0}}
.hme-grid{{display:grid;grid-template-columns:{'1.25fr 1fr' if up and rows else '1fr'};gap:36px;align-items:start;margin-top:26px}}
.hme-col h4{{font-size:12px;letter-spacing:.18em;text-transform:uppercase;color:#8a6200;margin:0 0 12px;font-weight:700}}
.hme-next{{display:block;background:#fff;border:1px solid rgba(74,53,43,.14);border-radius:16px;overflow:hidden;text-decoration:none;color:inherit;
  box-shadow:0 10px 28px rgba(74,53,43,.1);transition:transform .2s;margin-bottom:16px}}
.hme-next:hover{{transform:translateY(-3px)}}
.hme-next img{{display:block;width:100%;aspect-ratio:1200/630;object-fit:cover}}
.hme-nb{{padding:18px 22px 22px}}
.hme-when{{font-size:14px;color:#6d5a49;margin-bottom:6px}}
.hme-when b{{background:#ffcd05;color:#111;border-radius:999px;padding:3px 11px;font-size:12px;letter-spacing:.06em;text-transform:uppercase;margin-inline-end:6px}}
.hme-nb h3{{font-family:var(--serif);font-weight:400;font-size:25px;line-height:1.2;margin:0 0 14px;color:#2e2118}}
.hme-past{{display:grid;grid-template-columns:84px 1fr;gap:14px;align-items:center;padding:10px;border-radius:12px;text-decoration:none;color:inherit;
  background:#fff;border:1px solid rgba(74,53,43,.12);margin-bottom:10px}}
.hme-past:hover{{border-color:#c9a227}}
.hme-past img{{width:84px;height:64px;object-fit:cover;border-radius:8px;display:block}}
.hme-past small{{display:block;font-size:12.5px;color:#7a6756;margin-bottom:2px}}
.hme-past b{{font-weight:500;font-size:15.5px;line-height:1.3;color:#2e2118}}
.hme-all{{font-size:14.5px}}
@media(max-width:820px){{.hme-sec{{padding:36px 0}}.hme-grid{{grid-template-columns:1fr;gap:26px}}.hme-nb h3{{font-size:22px}}}}
</style>
<section class="hme-sec" id="events"><div class="wrap">
<div class="center"><div class="eyebrow">Events</div>
<h2 class="sec-title">{'Join us' if up else 'Where we have been'}</h2></div>
<div class="hme-grid">
{f'<div class="hme-col"><h4>Coming up</h4>{up}</div>' if up else ''}
{f'<div class="hme-col"><h4>Recently</h4>{rows}<a class="hme-all" href="events.html">All events &rarr;</a></div>' if rows else ''}
</div>
</div></section>"""


def event_corner():
    """A small invitation to the next event, for the busiest page (the opportunities board, about
    as many visits as the home page). Bottom corner, slides in after a few seconds, closes with
    one tap and stays closed for that visitor, and removes itself once the event has started.
    Nothing shows when no event is coming up. Classes and ids are evc-, kept in this block."""
    e = next_event()
    if not e or not e.get("links"):
        return ""
    d = _dt.date.fromisoformat(e["date"])
    t, u = e["links"][0]
    key = "evc-" + e["date"]
    title = e["title"].split(":")[0]
    return f"""<style>
#evc{{position:fixed;inset-inline-end:22px;bottom:22px;z-index:50;width:310px;max-width:calc(100vw - 28px);background:#fffdf8;border:1px solid rgba(74,53,43,.18);
  border-radius:14px;box-shadow:0 14px 38px rgba(28,20,14,.22);padding:16px 18px 16px;transform:translateY(20px);opacity:0;pointer-events:none;
  transition:transform .35s,opacity .35s}}
#evc.evc-on{{transform:none;opacity:1;pointer-events:auto}}
#evc .evc-tag{{font-size:11.5px;letter-spacing:.14em;text-transform:uppercase;font-weight:700;color:#8a6200;margin:0 22px 6px 0}}
#evc .evc-t{{font-family:var(--serif);font-size:20px;line-height:1.2;color:#2e2118;margin:0 0 6px}}
#evc p{{font-size:14px;line-height:1.45;color:#5b4a3c;margin:0 0 12px}}
#evc .evc-go{{display:inline-block;background:#ffcd05;color:#111;font-weight:700;font-size:14px;padding:8px 16px;border-radius:6px;text-decoration:none}}
#evc .evc-x{{position:absolute;top:8px;inset-inline-end:8px;width:30px;height:30px;border:0;background:none;font-size:20px;line-height:1;color:#7a6756;cursor:pointer;border-radius:50%}}
#evc .evc-x:hover{{background:rgba(74,53,43,.08)}}
@media(max-width:560px){{#evc{{inset-inline:10px;bottom:10px;width:auto;max-width:none;padding:12px 14px}}#evc p{{display:none}}#evc .evc-t{{font-size:17px;margin-bottom:10px}}}}
@media(prefers-reduced-motion:reduce){{#evc{{transition:none}}}}
</style>
<aside id="evc" aria-label="Upcoming event" data-start="{e.get("start", e["date"])}" data-key="{key}">
<button class="evc-x" type="button" aria-label="Close">&times;</button>
<div class="evc-tag">{d.strftime('%b')} {d.day} &nbsp;·&nbsp; {esc(e["where"])} &nbsp;·&nbsp; Free</div>
<div class="evc-t">{esc(title)}</div>
<p>{esc(e.get("blurb") or e["desc"].split(". ")[0] + ".")}</p>
<a class="evc-go" href="{u}" onclick="window.tx&amp;&amp;tx('board_click/next-event')">{esc(t)} &rarr;</a>
</aside>
<script>
(function(){{
  var b=document.getElementById('evc'); if(!b) return;
  var gone=false; try{{gone=localStorage.getItem(b.dataset.key)==='x';}}catch(e){{}}
  if(gone||Date.now()>new Date(b.dataset.start).getTime()){{b.remove();return;}}
  setTimeout(function(){{b.classList.add('evc-on');}},4000);
  b.querySelector('.evc-x').addEventListener('click',function(){{
    b.classList.remove('evc-on'); try{{localStorage.setItem(b.dataset.key,'x');}}catch(e){{}}
    setTimeout(function(){{b.remove();}},400);
  }});
}})();
</script>"""


def events_block(heading="Coming up", cloud=False):
    today = _dt.date.today().isoformat()
    live = [e for e in EVENTS if e["date"] >= today]
    if not live:
        return ""
    cards = ""
    for e in live:
        links = " &nbsp; ".join(
            f'<a class="btn {"btn-gold" if i == 0 else "btn-line"}" href="{u}" target="_blank" '
            f'rel="noopener">{esc(t)}</a>' for i, (t, u) in enumerate(e["links"]))
        d = _dt.date.fromisoformat(e["date"])
        cards += f"""
<div class="ev"><div class="ev-date"><b>{d.day}</b><span>{d.strftime('%b')}</span></div>
<div class="ev-body"><div class="ev-when">{esc(e["when"])}</div>
<h3>{esc(e["title"])}</h3>
<div class="ev-where">{esc(e["where"])}</div>
<p>{esc(e["desc"])}</p>
{f'<p class="ev-links">{links}</p>' if links else ''}
</div></div>"""
    return f"""
<section class="pad" id="events"{' style="background:var(--cloud)"' if cloud else ''}><div class="wrap">
<div class="center"><div class="eyebrow">{esc(heading)}</div>
<h2 class="sec-title">Where to find us next</h2></div>
<div class="events">{cards}</div>
</div></section>"""


# Rooms are named the way a curator would name them, not by file category. Each room says
# what the objects are for; the sizes in the labels are the real measured ones.
# The first object a visitor meets. The Tanit Stela carries the symbol the organisation is
# named for, which is a better opening than whatever happens to sort first.
WALK_OPENER = "tanit-stela"

# which recorded line belongs to which object (see media/audio, from MIT Reality Hack)
NURA_VOICE = {
    "tanit-stela-tophet-of-salammbo-carthage": "nura-object-1.mp3",
    "draped-statue-byrsa-hill-carthage": "nura-object-2.mp3",
    "roman-column-byrsa-hill-carthage": "nura-object-3.mp3",
}
# any recording named nura-<key>.mp3 in media/audio is picked up automatically: <slug> for an
# object's opener, <slug>--more for its longer line (see tools/nura_script.py)
_audio_dir = os.path.join(HERE, "media", "audio")
if os.path.isdir(_audio_dir):
    for _fn in sorted(os.listdir(_audio_dir)):
        if _fn.startswith("nura-") and _fn.endswith(".mp3"):
            NURA_VOICE.setdefault(_fn[5:-4], _fn)


WALK_ROOMS = [
    ("Stones raised to Tanit",
     "Two thousand years ago, families set these stones in the Tophet of Carthage. Many still carry the sign of Tanit, the goddess this whole project is named after",
     ["stela", "stelae"]),
    ("The people of Carthage",
     "Romans of Byrsa Hill and the villas, carved in marble. Most lost a head or an arm on the way to us, and they are still unmistakably people",
     ["statue", "torso", "figure", "togatus", "bust"]),
    ("What held the roof up",
     "Columns and capitals from the temples, baths and villas. The roofs are long gone. These stayed standing",
     ["column", "capital"]),
    ("Floors people walked on",
     "Mosaics from the Roman villas of Carthage. Somebody set every one of these little stones by hand, and people walked over them for centuries",
     ["mosaic"]),
    ("Doors still in use",
     "Doors and tilework from Tunis and Kairouan that still open and close every day. This is heritage people live inside",
     ["door", "tilework"]),
    ("Where prayer faces",
     "Mihrabs and niches from mosques, madrasas and a Roman water temple. Each one tells you which way to turn",
     ["niche", "mihrab", "mahram"]),
    ("Words cut in stone",
     "Latin and Arabic inscriptions, every letter cut by hand. Some of them can still be read",
     ["inscri", "laurel", "architectural fragment", "architectural block", "relief", "calligraph"]),
    ("Water, carried and kept",
     "From the temple over the spring at Zaghouan, water travelled ninety kilometres to Carthage. These basins and wells are where it arrived",
     ["basin", "bir ", "bir(", "well", "fountain"]),
    ("Rooms and passages",
     "Whole places rather than single objects: passages under the baths, tiled interiors, and a city the sea gave back for a few days",
     ["test scan", "passageway", "neapolis", "interior"]),
    ("Everyday things",
     "A loom, a carpet. Nothing grand, just what people used, which is exactly why we kept them",
     ["loom", "carpet"]),
]
# the volunteer-made half of the collection, by kind. Each maker still has a gallery of their own.
MADE_ROOMS = [
    ("Lamps and lanterns", "Light the way it falls in a Tunisian home, modelled by volunteers who studied the real ones",
     ["lamp", "lantern", "light"]),
    ("Pots, plants and gardens", "Succulents, a cactus, clay pots and palms for the museum's courtyards",
     ["succulent", "cactus", "pot", "palm", "bamboo", "plant"]),
    ("Kitchen and table", "A tagine and a plate: the everyday Tunisia our volunteers wanted in the museum",
     ["tagine", "plate", "bowl", "cup"]),
    ("From the sea", "The murex shell whose dye made Carthage rich and its cloth purple",
     ["murex", "shell"]),
    ("Fountains and courtyards", "Water and stone for the museum's open air",
     ["fountain", "bench", "courtyard"]),
    ("Rooms of the museum", "Whole spaces built by volunteers: the main hall, a furnished room, the plinths and rugs inside",
     ["hall", "room", "plinth", "rug", "display"]),
    ("The building kit", "Arches, walls, pillars and ceilings: puzzle pieces any volunteer can take and assemble into a gallery of their own",
     ["arch", "wall", "pillar", "ceiling", "cieling"]),
]
WALK_MADE = ("Made by hand, today",
             "Not scans. Our volunteers modelled these themselves for the virtual museum, learning Tunisia's history as they went")
WALK_MAX_PER_ROOM = 5
# a few titles read badly once the place is stripped; these are the names we use instead
WALK_TITLES = {"neapolis-site-revealed-by-floods-in-tunisia": "Neapolis, uncovered by the storm",
               "test-scan-underground-passageways": "Underground passageways"}
# the background recording, with the credit its licence asks for. Replace the file and the
# credit together when a Tunisian recording we hold the rights to comes along.
MUSIC = {"file": "bg-oriental-nights.mp3",
         "credit": "Music: Oriental Nights by Ahmad Al-Nakib (CC BY 3.0, via the Internet Archive)",
         "href": "https://archive.org/details/OrientalNights"}

# Nura speaks in short, warm lines. The long factual text stays on the label, where it
# belongs; she only opens with one line and lets you ask for more.
NURA_OPENERS = {
    "The people of Carthage": "This was a portrait of someone once. We only have part of them now.",
    "What held the roof up": "This used to hold up a roof. Quite a job, for two thousand years.",
    "Stones raised to Tanit": "Someone placed this stone here more than two thousand years ago.",
    "Floors people walked on": "People walked across this every day. Look at the detail under their feet.",
    "Doors still in use": "This door is still in use. Someone probably opened it this morning.",
    "Where prayer faces": "This niche shows which way to face when you pray.",
    "Words cut in stone": "Someone carved these letters by hand. See if you can read any.",
    "Water, carried and kept": "Water ran through here on its way to a whole city.",
    "Rooms and passages": "This one is a whole place, not a single object. Turn it slowly.",
    "Everyday things": "Nothing grand, just something people used. That is why we kept it.",
    "Other objects": "This one does not fit a category, which makes it my favourite kind.",
    "Made by hand, today": "This one is not a scan. A volunteer built it from nothing.",
    "Lamps and lanterns": "A volunteer modelled this from photos of real Tunisian lamps. Look at how the light would fall.",
    "Pots, plants and gardens": "Every Tunisian courtyard has these. A volunteer grew this one from nothing.",
    "Kitchen and table": "Something from a Tunisian kitchen, modelled by someone who wanted it in the museum.",
    "From the sea": "This shell made Carthage rich. Its dye was the purple of emperors.",
    "Fountains and courtyards": "Water in the middle of the courtyard, like a real Tunisian house.",
    "Rooms of the museum": "This is a whole room of the museum, built by a volunteer.",
    "The building kit": "A building block. Volunteers snap these together into new galleries.",
}

# where the area's line is wrong for one object (an eagle is not a portrait, a well is not
# the aqueduct), the object gets its own. Keyed by file slug prefix.
NURA_HI = {
    "bird-of-prey-statue": "Not a person this time. An eagle, wings folded, from a Roman villa in Carthage. Weather has softened the feathers.",
    "carved-architectural-block": "Laurel leaves, cut in stone. Romans gave laurel to winners and emperors. No letters here, just the pattern.",
    "carved-architectural-blocks": "Laurel leaves, cut in stone. Romans gave laurel to winners and emperors. No letters here, just the pattern.",
    "architectural-fragment-with-relief": "Laurel leaves, cut in stone. Romans gave laurel to winners and emperors. No letters here, just the pattern.",
    "niche-wall-water-temple": "This niche held a statue of a water spirit. The spring behind it fed an aqueduct that ran over 90 km to Carthage.",
    "sacred-niche-roman-water-temple": "This niche held a statue of a water spirit. The spring behind it fed an aqueduct that ran over 90 km to Carthage.",
    "bir-traditional-well": "A household well in the medina. Families drew their own water here long before pipes.",
    "interior-with-tilework": "Glazed tiles from a house in the medina. Hard to scan: the glaze reflects like a mirror.",
    "tilework-wall-panel": "Glazed tiles inside the Zawiya of Sidi Sahib in Kairouan. Hard to scan: the glaze reflects like a mirror.",
    "neapolis-site": "This is a piece of a drowned city. A storm pulled the sand back and volunteers scanned it before the sea covered it again.",
    "tanit-stela": "Look for the sign of Tanit: a triangle, a bar, a circle. Families carved it on stones like this two thousand years ago.",
}


def nura_hi(slug):
    for k, v in NURA_HI.items():
        if k in slug:          # slugs carry prefixes like test-scan-
            return v
    return None


_openers_path = os.path.join(HERE, "ref", "nura-openers.json")
NURA_OPENERS_BY_SLUG = (json.load(open(_openers_path)).get("openers", {})
                        if os.path.exists(_openers_path) else {})


def nura_opener(slug):
    o = NURA_OPENERS_BY_SLUG.get(slug)
    return (o.get(LANG) or o.get("en")) if o else None


_notes_path = os.path.join(HERE, "ref", "nura-notes.json")
NURA_NOTES = json.load(open(_notes_path)).get("notes", {}) if os.path.exists(_notes_path) else {}


def nura_note(slug, fallback):
    """Nura's 'Tell me more' line, in her voice and the page's language, else the archive text."""
    n = NURA_NOTES.get(slug)
    if not n:
        return fallback
    return n.get(LANG) or n.get("en") or fallback


with open(os.path.join(HERE, "ref", "model-dims.json")) as _f:
    MODEL_DIMS = json.load(_f)
# where each scan was made, recovered from the location links the phone app wrote into the
# original descriptions; only objects with real coordinates appear here
_gps_path = os.path.join(HERE, "ref", "model-gps.json")
MODEL_GPS = json.load(open(_gps_path)) if os.path.exists(_gps_path) else {}


def walk_room(title):
    t = title.lower()
    for label, sub, keys in WALK_ROOMS:
        if any(k in t for k in keys):
            return label
    return "Other objects"


_PLACE_TAIL = re.compile(
    r"[\s,\u2013\u2014-]+(?:of\s+)?(?:the\s+)?(?:byrsa hill|roman villas?(?: of carthage)?|"
    r"tophet of salammb[o\u00f4](?:\s*\(?carthage\)?)?|baths of antoninus|water temple(?:,? of)?"
    r"(?:\s*zaghouan)?|zaghouan|zawiya of sidi sahbi|mausoleum of sidi sahbi|medersa slimanya|"
    r"madrasa al[- ]bachia|medina of tunis|zitouna mosque|kairouan|carthage|tunisia|nabeul)"
    r"[\s,()]*$", re.I)


def short_title(title):
    """'Draped Statue - Byrsa Hill, Carthage' -> 'Draped Statue'. Place is its own field."""
    t = re.sub(r"\s+", " ", title).strip()
    parts = re.split(r"\s+[\u2013\u2014-]\s+", t)
    head = parts[0].strip()
    if head.lower().rstrip(".") in ("test scan", "new site") and len(parts) > 1:
        head = parts[1].strip()
    for _ in range(3):                       # peel repeated place tails
        stripped = _PLACE_TAIL.sub("", head).strip(" ,-\u2013\u2014")
        if stripped == head or len(stripped) < 4:
            break
        head = stripped
    return head if len(head) >= 4 else t


def walk_credit(m):
    """Who did the work, only where the data can actually support the claim.

    scanned_by is never a person in this data, only blank or the org account, so scans are
    credited to the community. optimized_by is the Sketchfab account that uploaded the
    game-ready file; where that maps to a real person we name them, and where it is only a
    username we say a volunteer rather than printing the username as if it were a name.
    """
    if m.get("credit"):                         # living heritage: the scanners are known by name
        return m["credit"]
    if m.get("made"):
        return f'Modelled by {m["by"]}' if m.get("by") else "Modelled by a Tanit XR volunteer"
    if m.get("cls"):
        return f'Scanned by {m["by"]}' if m.get("by") else "Scanned in class"
    ov = next((v for k, v in CREATORS.get("model_overrides", {}).items()
               if not k.startswith("_") and k.lower() in m["title"].lower()), {})
    o_name, o_href = creator_credit(m.get("optimized_by"))
    if ov.get("optimized") in TEAM_BY_SLUG:
        o_name, o_href = TEAM_BY_SLUG[ov["optimized"]]["name"], True
    bits = ["Scanned by a Tanit XR volunteer"]
    if o_name:                                  # a username is better than a vague stand-in
        bits.append(f"optimized by {o_name}")
    return " \u00b7 ".join(bits)


# a few place names come out of the scan data in working shorthand
PLACE_DISPLAY = {
    "New Site (Flood)": "Neapolis, Nabeul",
    "Zawiya of Sidi Sahbi": "Zawiya of Sidi Sahbi, Kairouan",
    "Byrsa Hill": "Byrsa Hill, Carthage",
    "Water Temple, Zaghouan": "Water Temple, Zaghouan",
}


def nice_place(p):
    return PLACE_DISPLAY.get(p, p)


def walk_person(m):
    """The volunteer to introduce on this object, if we know who they are and they have a page."""
    if m.get("cls"):
        return None
    if m.get("made"):
        if not m.get("by"):
            return None
        # the made-by field carries a display name, so match the person by their own slug;
        # author_slug only covers article writers and misses every modeller
        slug = author_slug(m["by"]) or slugify(m["by"])
        p = TEAM_BY_SLUG.get(slug)
        return ({"name": p["name"], "href": p["href"], "photo": img(p["photo"], 200),
                 "verb": "modelled"} if (p and p.get("photo")) else None)
    ov = next((v for k, v in CREATORS.get("model_overrides", {}).items()
               if k.lower() in m["title"].lower()), {})
    for field, verb, ovkey in (("optimized_by", "optimized", "optimized"),
                               ("scanned_by", "scanned", "scanned")):
        slug = ov.get(ovkey) or member_slug(m.get(field))
        p = TEAM_BY_SLUG.get(slug or "")
        if p and p.get("photo"):
            return {"name": p["name"], "href": p["href"], "photo": img(p["photo"], 200),
                    "verb": verb}
    return None


def bio_opening(bio, limit=150):
    """The first sentence or two of a volunteer's own profile text, whole sentences only."""
    bio = re.sub(r"\s+", " ", bio or "").strip()
    if not bio:
        return ""
    out = ""
    for part in (re.findall(r"[^.!?]+[.!?]", bio) or [bio]):
        if out and len(out) + len(part) > limit:
            break
        out += part
        if len(out) >= 100:
            break
    return out.strip()


def walk_people(items):
    """Who to introduce at the door of a gallery, for every maker who has one in this build.

    A room exists for anybody named as an object's artist or as its credited person, so the
    names are taken from the same two fields the room itself is built from. The words are
    the volunteer's own, straight from ref/people.json, never written for them.
    """
    by_name = {pp["name"]: pp for pp in TEAM_BY_SLUG.values()}
    names = {n for it in items
             for n in (it.get("artist"), (it.get("person") or {}).get("name")) if n}
    out = {}
    for n in sorted(names):
        pp = by_name.get(n)
        if not pp:
            print(f"  ! walk: {n} has a gallery but no entry in ref/people.json, "
                  f"so their room opens with no introduction")
            continue
        out[n] = {"role": pp.get("role") or "", "href": pp["href"],
                  "line": bio_opening(pp.get("bio"))}
    return out


def nura_line(m):
    """One short, factual remark for Nura, from the object's own description."""
    t = re.sub(r"<[^>]+>", " ", m.get("text") or "")
    t = htmod.unescape(t)
    t = re.split(r"\U0001F4CC|This model is part of the Tanit XR", t)[0]
    t = re.sub(r"\s*[\u2013\u2014]\s*", ", ", t)          # no em dashes in our copy
    t = re.sub(r"\s+", " ", t).strip()
    if not t:
        return ""
    first = re.split(r"(?<=[.!?])\s+", t)[0].strip()
    if len(first) > 165:
        first = first[:162].rsplit(" ", 1)[0] + "..."
    return first


def human_size(d):
    """A readable real-world size, using the two biggest dimensions for flat things."""
    if not d:
        return ""
    w, h, dp = d["w"], d["h"], d["d"]
    if h < 0.12 and max(w, dp) > 0.3:                 # a pavement or slab, lying flat
        return f"{max(w, dp):.2f} m across"
    if h < 0.02:
        return ""
    return f"{h:.2f} m tall"


WEEKLY = None
# Laura, Oct 2026: the week's object deserves a paragraph a person wrote. One per object, in
# their own words; an object without one falls back to Nura's line.
WEEKLY_NOTES = {
    "architectural-fragments-baths-of-antoninus":
        "The Baths of Antoninus are part of the Archaeological Site of Carthage, a UNESCO World Heritage Site in "
        "Tunisia. Built between 145 and 162 CE, during the reign of the Roman emperor Antoninus Pius, they were among "
        "the largest Roman baths in the empire. Today, all that remains is the basement, with passageways and furnaces "
        "that once heated the extensive public baths. The site sits directly on the Mediterranean coast and is "
        "threatened by erosion. Tanit XR scanned the site in 2025.",
}


def weekly_card():
    """One object pinned for the week, the same for everyone, so the newsletter and the
    social posts have a fixed beat and the home page changes on its own."""
    it = WEEKLY
    if not it:
        return ""
    root = "/" + LANG_DIRS[LANG]
    thumb = f'<img src="/{it["thumb"]}" alt="" loading="lazy">' if it.get("thumb") else ""
    return (f'<section class="pad weekly"><div class="wrap weekly-wrap">{thumb}<div>'
            f'<div class="eyebrow">{term("Object of the week")}</div>'
            f'<h2 class="sec-title" style="margin:6px 0">{esc(it["title"])}</h2>'
            f'<p class="sec-sub" style="margin:0 0 14px">{esc(it["place"])}'
            f'{(" · " + esc(it["size"])) if it.get("size") else ""}. {esc(WEEKLY_NOTES.get(it["slug"], it["hi"]))}</p>'
            f'<a class="btn btn-gold" href="{root}explore/#{it["slug"]}">{term("Explore in 3D")}</a>'
            f'</div></div></section>')


def collection_numbers():
    """The Collection's own numbers, in public, at the end of the walk.

    Counted by tools/collection_stats.py from the public counters, so they are as fresh as the
    last run of it rather than live. A date is shown for that reason: a number with no date is
    a claim, a number with a date is a fact."""
    st = COLLECTION_STATS
    if not st or not st.get("object_views"):
        return ""
    # views, because that is the number a funder or a sponsor asks about. Saves are counted
    # but not shown: a save lives in one browser until that browser is cleared.
    rows = [(st["objects"], term("objects, scanned and modelled by volunteers")),
            (st["object_views"], term("times one of them has been opened")),
            (st["experience_views"], term("people have opened this Collection")),
            (st.get("per_visit"), term("objects looked at in an average visit"))]
    # the Collection's own view count is read live, so it is right now rather than right at
    # the last build. The built-in number is what shows if the counter cannot be reached.
    cells = ""
    for n, w in rows:
        if not n:
            continue
        i = ' id="wnum-views"' if w == term("people have opened this Collection") else ""
        cells += f'<div><b{i}>{n:,g}</b><span>{esc(w)}</span></div>' 
    try:
        import datetime as _d
        when = long_date(_d.date.fromisoformat(st["as_of"]))
    except Exception:
        when = st.get("as_of", "")
    return (f'<div class="wnums">{cells}</div>'
            f'<p class="wnums-when">{term("Counted to")} {esc(when)}. '
            f'{term("From a counter that uses no cookies and follows nobody.")}</p>')


def build_walk():
    """The simple one: one artifact at a time, scroll to move, drag to turn."""
    models_dir = os.path.join(HERE, "media", "models")
    by_uid, too_big, on_disk = EXPLORE_BY_UID, _EXPLORE_TOO_BIG, _EXPLORE_ON_DISK
    for slug, n in too_big:
        print(f"  ! walk: skipping {slug} ({n/1e6:.0f} MB, over the 8 MB page budget)")
    overrides = {o["slug"]: o for o in WALK_CFG.get("overrides", [])}

    by_room = {}
    for m in MODELS:
        pres = re.search(r"models/([a-f0-9]+)", m["sketchfab"] or "")
        fs = (by_uid.get(m.get("gameready"))
              or by_uid.get(pres.group(1) if pres else None)
              or (m["clean_slug"] if m["clean_slug"] in on_disk else None))
        if fs:
            by_room.setdefault(walk_room(m["title"]), []).append({**m, "file_slug": fs})
    made = []
    for vm in VOLUNTEER_MADE:
        fs = by_uid.get(vm.get("uid"))
        if fs:
            byname, byhref = creator_credit(vm.get("by"))
            made.append({"title": vm["title"], "file_slug": fs, "place": "Made by volunteers",
                         "site": "Made by volunteers", "href": "archive.html#volunteer-made",
                         "by": byname, "made": True, "thumb": vm.get("thumb"),
                         "sketchfab": f"https://sketchfab.com/models/{vm['uid']}/embed"})
    # pieces of the virtual museum itself, converted from the Unity project
    mp = os.path.join(HERE, "ref", "made-pieces.json")
    if os.path.exists(mp):
        with open(mp) as f:
            for _k, pc in enumerate(json.load(f)["pieces"]):
                gp = os.path.join(models_dir, pc["slug"] + ".glb")
                th = os.path.join(HERE, "media", "thumbs", pc["slug"] + ".png")
                if os.path.exists(th):
                    _media_files[os.path.basename(th).lower()] = th
                # the building kit stays out of the Collection: an arch alone on a plain
                # background looks broken, not like a piece of a museum
                if pc.get("kit"):
                    continue
                if pc["slug"] in on_disk and os.path.getsize(gp) <= WALK_MAX_BYTES:
                    made.append({"title": pc["title"], "file_slug": pc["slug"],
                                 "place": "Made by volunteers", "site": "Made by volunteers",
                                 "href": pc.get("href", "museum.html"), "by": pc["by"], "made": True,
                                 "thumb": os.path.basename(th) if os.path.exists(th) else None,
                                 "sketchfab": pc.get("sketchfab"),
                                 "text": pc.get("note", ""), "hi": pc.get("hi"), "order": _k})
    # the made pieces by kind; anything that fits no kind goes under the general heading
    def made_room(m):
        t = (m["title"] + " " + m["file_slug"]).lower()
        for label, sub, keys in MADE_ROOMS:
            if any(k in t for k in keys):
                return label
        return WALK_MADE[0]
    made_rooms = []
    if made:
        bykind = {}
        for mm in made:
            bykind.setdefault(made_room(mm), []).append(mm)
        order = [l for l, _, _ in MADE_ROOMS] + [WALK_MADE[0]]
        subs = {l: s for l, s, _ in MADE_ROOMS}
        subs[WALK_MADE[0]] = WALK_MADE[1]
        for label in order:
            group = bykind.get(label)
            if group:
                group.sort(key=lambda g: (g.get("order", 999), g["title"]))
                made_rooms.append((label, subs[label], group, None))

    out_dir = os.path.join(DOCS, "assets", "models")
    os.makedirs(out_dir, exist_ok=True)
    shipped, items, blocks = set(), [], ""
    rooms = [(l, sb, None, None) for l, sb, _ in WALK_ROOMS] + [("Other objects", "", None, None)]
    # Living heritage: scans of things still made and used today (Sejnane pottery first). A room
    # of its own after the archaeology, counted with the scans. Fails closed like the workshop
    # scans: an item shows only once approved is explicitly true and its file is on disk.
    lh_path = os.path.join(HERE, "ref", "living-heritage.json")
    if os.path.exists(lh_path):
        with open(lh_path) as f:
            lh = json.load(f)
        lh_per = {}
        for c in lh.get("items", []):
            if not c.get("approved", False) or c["slug"] not in on_disk:
                continue
            if os.path.getsize(os.path.join(models_dir, c["slug"] + ".glb")) > WALK_MAX_BYTES:
                continue
            g = lh.get("groups", {}).get(c.get("group"), {})
            lh_per.setdefault(c.get("group"), []).append(
                {"title": c["title"], "file_slug": c["slug"], "place": g.get("place") or "Living heritage",
                 "site": "Living heritage", "href": "explore.html", "thumb": None,
                 "credit": c.get("credit") or g.get("credit"), "hi": c.get("hi"), "text": c.get("text", ""),
                 "sketchfab": f"https://sketchfab.com/models/{c['uid']}/embed" if c.get("uid") else None})
        for gk, grp in lh_per.items():
            g = lh.get("groups", {}).get(gk, {})
            rooms.append((g.get("label") or "Living heritage", g.get("sub") or "", grp, None))
    # Gaussian splats: a capture kept as millions of soft points instead of a solid surface, so a
    # place keeps its light and its surroundings. Listed in ref/splats.json, files in media/splats
    # (.spz, .ply, .splat or .ksplat). Fails closed like every room fed by a list: shown only once
    # approved is explicitly true and the file is on disk. The renderer loads in the browser only
    # when a visitor reaches one of these.
    sp_path = os.path.join(HERE, "ref", "splats.json")
    splats_dir = os.path.join(HERE, "media", "splats")
    late_rooms = []                 # places outside Tunisia: a room of their own after everything else
    if os.path.exists(sp_path):
        with open(sp_path) as f:
            sp = json.load(f)
        # the list carries its own French and Arabic ("fr": {...}, "ar": {...} on a group or an item)
        loc = lambda o, k: (o.get(LANG) or {}).get(k) or o.get(k)
        sp_per = {}
        for c in sp.get("items", []):
            fn = c.get("file") or (c["slug"] + ".spz")
            solid = fn.lower().endswith(".glb")          # a solid model that belongs with the splats
            src = os.path.join(models_dir if solid else splats_dir, fn)
            if not c.get("approved", False) or not (solid or fn.lower().endswith(SPLAT_EXTS)) or not os.path.exists(src):
                continue
            if os.path.getsize(src) > (WALK_MAX_BYTES if solid else SPLAT_MAX_BYTES):
                print(f"  ! explore: {fn} is too large for the page, left out")
                continue
            g = sp.get("groups", {}).get(c.get("group"), {})
            sp_per.setdefault(c.get("group"), []).append(
                {"title": loc(c, "title"), "file_slug": fn[:-4] if solid else c["slug"],
                 **({} if solid else {"splat": fn}), "listed": True,
                 "place": loc(c, "place") or loc(g, "place") or "Scanned as a splat",
                 "site": loc(g, "label") or "Splats", "href": "explore.html", "thumb": None,
                 "credit": c.get("credit") or g.get("credit") or "Scanned by a Tanit XR volunteer",
                 "hi": loc(c, "hi"), "text": loc(c, "text") or "", "in_tunisia": bool(c.get("in_tunisia")), "dims": c.get("dims"),
                 **({"rotate": c["rotate"]} if c.get("rotate") else {})})
        for gk, grp in sp_per.items():
            g = sp.get("groups", {}).get(gk, {})
            room = (loc(g, "label") or "Splats", loc(g, "sub") or "", grp, None)
            (rooms if all(m["in_tunisia"] for m in grp) else late_rooms).append(room)
    rooms += made_rooms
    # Scans made by people learning with us at a workshop or a class. They are not Tunisian
    # heritage, so each workshop gets a room of its own at the end and they share the "From our
    # workshops" track instead of sitting among the scans from Tunisia.
    cls_path = os.path.join(HERE, "ref", "class-models.json")
    if os.path.exists(cls_path):
        with open(cls_path) as f:
            cls = json.load(f)
        # one entry per workshop; a file from before this change carried a single label at the top
        shops = cls.get("workshops") or {"": {k: cls.get(k, "") for k in ("label", "sub", "where", "place")}}
        first = next(iter(shops), "")
        per = {}
        for c in cls.get("items", []):
            # fails closed: a scan someone sent in is shown only once approved is explicitly
            # true, so a file dropped into the queue cannot put itself on the site
            if not c.get("approved", False):
                continue
            if c["slug"] not in on_disk or os.path.getsize(os.path.join(models_dir, c["slug"] + ".glb")) > WALK_MAX_BYTES:
                continue
            w = c.get("workshop") or first
            sh = shops.get(w) or shops.get(first) or {}
            per.setdefault(w, []).append(
                {"title": c["title"], "file_slug": c["slug"], "place": sh.get("place") or "Scanned at a workshop",
                 "site": sh.get("label") or "Workshop scans", "href": "explore.html", "by": c.get("by"),
                 "cls": True, "thumb": None, "date": c.get("date", ""),
                 "hi": (c.get("by") + " scanned this while learning with us" if c.get("by")
                        else "Scanned by someone learning with us")
                       + (" at " + sh["where"] if sh.get("where") else "")
                       + ". Walk round it and see how it came out."})
        for w, cg in per.items():
            sh = shops.get(w) or shops.get(first) or {}
            cg.sort(key=lambda g: g.get("date", ""))
            rooms.append((sh.get("label") or "Workshop scans",
                          sh.get("sub") or "Scanned by the people in the room", cg, None))
    rooms += late_rooms
    for label, sub, preset, artist in rooms:
        group = preset if preset is not None else by_room.get(label)
        if not group:
            continue
        if preset is None:
            group.sort(key=lambda g: (not g["file_slug"].startswith(WALK_OPENER), g["title"]))
        room_btn = (f'<button class="room-open" data-artist="{esc(artist)}">'
                    f'Visit {esc(artist.split()[0])}\u2019s gallery</button>'
                    ) if artist else ""
        blocks += (f'<section class="warea"><div><div class="wch">{esc(sub) if sub else "Tanit XR"}'
                   f'</div><h2>{esc(label)}</h2>'
                   f'<div class="wn">{len(group)} object{"s" if len(group) != 1 else ""}</div>'
                   f'{room_btn}'
                   f'</div></section>')
        for m in group:
            d = MODEL_DIMS.get(m["file_slug"])
            ov = overrides.get(m["file_slug"], {})
            measured = not m.get("by") and not m.get("cls")   # props were modelled, not scanned to scale
            voice = NURA_VOICE.get(m["file_slug"])
            voice_more = NURA_VOICE.get(m["file_slug"] + "--more")
            gps = MODEL_GPS.get(m["file_slug"])
            items.append({"slug": m["file_slug"],
                          "title": WALK_TITLES.get(m["file_slug"]) or short_title(m["title"]),
                          "artist": (m.get("by") or None) if m.get("made") else None,
                          **({"gps": [gps["lat"], gps["lon"]]} if gps else {}),
                          **({"voice": voice} if voice else {}),
                          **({"voiceMore": voice_more} if voice_more else {}),
                          "href": m.get("href", "archive.html"),
                          "place": nice_place(m["place"]),
                          "size": human_size(d) if measured else "",
                          "credit": walk_credit(m),
                          "person": walk_person(m),
                          "thumb": img(m.get("img") or m.get("thumb"), 260)
                                   if (m.get("img") or m.get("thumb")) else "",
                          "hi": (m.get("hi") or nura_opener(m["file_slug"]) or nura_hi(m["file_slug"]) or NURA_OPENERS.get(label)
                                 or (NURA_OPENERS[WALK_MADE[0]] if m.get("made") else "Have a look at this one."))
                                + (f' {human_size(d)}.' if measured and human_size(d) else ""),
                          "note": nura_note(m["file_slug"], nura_line(m) if measured else
                                  (m.get("text") or
                                   (f'{short_title(m["title"])}, scanned at one of our workshops'
                                    f'{" by " + m["by"] if m.get("by") else ""} with a phone.' if m.get("cls") else
                                    f'{short_title(m["title"])}, modelled by hand for our virtual '
                                    f'museum{", by " + m["by"] if m.get("by") else ""}.'))),
                          "dims": [d["w"], d["h"], d["d"]] if (d and measured) else None,
                          "real": measured,
                          **({"cls": True} if m.get("cls") else {}),
                          **({"rotate": ov["rotate"]} if ov.get("rotate") else {}),
                          **({"tilt": ov["tilt"]} if "tilt" in ov else {})})
            if m.get("listed"):
                # counted with "Scanned in Tunisia" only when the list says the place is there
                items[-1]["real"] = bool(m.get("in_tunisia"))
                if m.get("dims"):
                    items[-1]["dims"] = m["dims"]    # metres, as shown: wide, tall, deep. Lets a place be stood in
                if not items[-1]["real"]:
                    items[-1]["away"] = True     # outside Tunisia: none of the three switches is lit
                if m.get("rotate"):
                    items[-1]["rotate"] = m["rotate"]
            if m.get("splat"):
                items[-1]["splat"] = m["splat"]
                shutil.copy(os.path.join(splats_dir, m["splat"]), os.path.join(out_dir, m["splat"]))
                shipped.add(m["splat"])
            else:
                shutil.copy(os.path.join(models_dir, m["file_slug"] + ".glb"),
                            os.path.join(out_dir, m["file_slug"] + ".glb"))
                shipped.add(m["file_slug"] + ".glb")
            i = len(items) - 1
            uid = re.search(r"models/([a-f0-9]+)", m.get("sketchfab") or "")
            fb = ""
            if uid:
                fb = (f'<div class="wst-fallback" hidden><h3>{esc(short_title(m["title"]))}</h3>'
                      f'<iframe data-src="https://sketchfab.com/models/{uid.group(1)}/embed?ui_theme=dark"'
                      f' title="{esc(m["title"])} 3D model" allow="autoplay; fullscreen;'
                      f' xr-spatial-tracking" allowfullscreen loading="lazy"></iframe></div>')
            blocks += (f'<section class="wst" data-i="{i}">'
                       f'<h3 class="wsr">{esc(short_title(m["title"]))}, {esc(m["place"])}</h3>'
                       f'{fb}</section>')

    # Nura's three recorded lines from MIT Reality Hack, matched to their objects by the
    # script order and confirmed by duration (41s, 39s, 36s)
    audio_src = os.path.join(HERE, "media", "audio")
    audio_out = os.path.join(DOCS, "assets", "audio")
    if os.path.isdir(audio_src):
        os.makedirs(audio_out, exist_ok=True)
        for fn in os.listdir(audio_src):
            if fn.endswith(".mp3"):
                shutil.copy(os.path.join(audio_src, fn), os.path.join(audio_out, fn))

    nura_src = os.path.join(models_dir, "nura.glb")      # the guide who stands for scale
    if os.path.exists(nura_src):
        shutil.copy(nura_src, os.path.join(out_dir, "nura.glb"))
        shipped.add("nura.glb")

    for stale in set(os.listdir(out_dir)) - shipped:
        if stale.endswith(".glb") or stale.lower().endswith(SPLAT_EXTS):
            os.remove(os.path.join(out_dir, stale))
    if not items:
        print("  ! walk: no models, run tools/pull_sketchfab_models.py")

    rooms = blocks.count('class="warea"')
    n_cls = sum(1 for i in items if i.get("cls"))      # workshop scans, for the "From our workshops" switch
    # nuraYaw turns the character to face the viewer; adjust here if she ends up backwards
    music = None
    if os.path.exists(os.path.join(HERE, "media", "audio", MUSIC["file"])):
        music = {"src": MUSIC["file"], "credit": MUSIC["credit"]}
    global WEEKLY
    if COLLECTION_STATS:
        COLLECTION_STATS["objects"] = len(items)      # the band under the walk counts this page
    if items:
        import datetime as _dt
        _wk = _dt.date.today().isocalendar()
        _solid = [i for i in items if not i.get("splat") and not i.get("away")] or items   # the home page card shows a solid model
        WEEKLY = _solid[(_wk[0] * 53 + _wk[1]) * 7 % len(_solid)]
    if LANG != "en":
        import walk_i18n
        for it in items:
            it["title"] = _translate(it["title"])
            it["place"] = _translate(it["place"])
            it["size"] = walk_i18n.size(it["size"], LANG)
            it["credit"] = walk_i18n.credit(it["credit"], LANG)
            it["hi"] = walk_i18n.opener(it["hi"], LANG)
            if it.get("person") and it["person"].get("verb"):
                it["person"]["verb"] = walk_i18n.VERB[LANG].get(it["person"]["verb"], it["person"]["verb"])
    cfg_json = json.dumps({"nuraYaw": WALK_CFG.get("nura_yaw", 180),
                           "stats": {"scans": _stats["artifacts"], "sites": _stats["sites"],
                                     "volunteers": _stats["volunteers"]},
                           "gc": (ANALYTICS.get("goatcounter_code") or "").strip(),
                           # our own view counter, which counts opens rather than people.
                           # Off until the script knows the action: an older deployment would
                           # file each view ping as a form submission.
                           "sheet": (FORM_SHEET if FORMS_CFG.get("view_counter") else ""),
                           "views": ANALYTICS.get("view_counter") or {},
                           "links": {"donate": "support.html", "volunteer": "volunteer.html",
                                     "newsletter": "opportunities.html#subscribe"},
                           **({"music": music} if music else {}),
                           "people": walk_people(items),
                           "items": items}, ensure_ascii=False)
    body = f"""
<h1 class="sr-only">Explore Tunisia's heritage in 3D</h1>
<div id="walk-stage"><canvas id="walk-canvas"></canvas>
<div id="rotate-cue" aria-hidden="true">
<svg viewBox="0 0 240 150">
<ellipse class="rc-ring" cx="120" cy="75" rx="98" ry="34"/>
<path class="rc-arrow" d="M22 75a98 34 0 0 0 40 24"/>
<path class="rc-head" d="M64 88l-14 16 22 4z"/>
<path class="rc-arrow" d="M218 75a98 34 0 0 1-40 24"/>
<path class="rc-head" d="M176 88l14 16-22 4z"/>
</svg>
<span class="rc-label">Drag to turn</span>
</div></div>

<a id="embed-out" href="" target="_blank" rel="noopener">{term("Open at tanitxr.org")}</a>
<div id="chip-row">
<div id="exp-views" hidden><b>0</b> <span>views</span></div>
<button id="saved-chip" aria-label="Open the ones you love">
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 21s-7.5-4.7-9.3-9A5.2 5.2 0 0 1 12 6.6 5.2 5.2 0 0 1 21.3 12c-1.8 4.3-9.3 9-9.3 9z"/></svg>
<b id="saved-count">0</b> <span class="sc-word">loved</span> <span class="sc-prog"></span></button>
</div>

<div id="saved-tray" hidden>
<div class="st-head"><h3>Your collection</h3>
<button id="saved-close" aria-label="Close">&times;</button></div>
<p id="st-prog" class="st-prog" hidden></p>
<div class="st-tabs"><button class="st-tab on" data-tab="saved">Loved</button>
<button class="st-tab" data-tab="badges">Badges</button></div>
<div id="saved-list"></div>
<div id="badge-list" hidden></div>
<div class="st-foot">
<button id="saved-share" class="wf-btn solid">Share my collection</button>
<button id="saved-clear" class="wf-btn">Clear</button>
</div>
</div>

<div id="badge-toast" hidden><span class="bt-icon"></span>
<div><b>Badge earned</b><p id="bt-name"></p></div>
<button id="bt-share" class="wf-btn">Share it</button>
<button id="bt-close" aria-label="Close">&times;</button></div>

<div id="track-switch">
<button class="tsw on" data-track="scans" aria-pressed="true">Scanned in Tunisia <b>{sum(1 for i in items if i.get("real"))}</b></button>
<button class="tsw" data-track="made" aria-pressed="false">Made by volunteers <b>{sum(1 for i in items if not i.get("real") and not i.get("cls") and not i.get("away"))}</b></button>
{f'<button class="tsw" data-track="class" aria-pressed="false">{term("From our workshops")} <b>{n_cls}</b></button>' if n_cls else ""}
</div>

<button id="map-toggle" title="See the whole collection at a glance">
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 5h5v5H3zm7 0h4v5h-4zm6 0h5v5h-5zM3 12h5v7H3zm7 0h4v7h-4zm6 0h5v7h-5z"/></svg>
Map</button>
<div id="filmstrip" hidden></div>
<button id="sound-toggle" aria-pressed="true" title="Sound is on. Tap to mute. {MUSIC["credit"]}">
<svg class="on-ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 9v6h4l5 5V4L7 9H3zm13.5 3A4.5 4.5 0 0 0 14 8v8a4.5 4.5 0 0 0 2.5-4zM14 3.2v2.1a7 7 0 0 1 0 13.4v2.1a9 9 0 0 0 0-17.6z"/></svg>
<svg class="off-ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 9v6h4l5 5V4L7 9H3zm13.6 3l2.7-2.7-1.4-1.4L15.2 10.6l-2.7-2.7-1.4 1.4 2.7 2.7-2.7 2.7 1.4 1.4 2.7-2.7 2.7 2.7 1.4-1.4z"/></svg>
Sound</button>

<button id="more-toggle" aria-label="More" aria-expanded="false"><span></span><span></span><span></span></button>
<div id="more-sheet" hidden>
<button class="ms-track" data-track="scans">Scanned in Tunisia</button>
<button class="ms-track" data-track="made">Made by volunteers</button>
{'<button class="ms-track" data-track="class">{term("From our workshops")}</button>' if n_cls else ""}
<button class="ms-act" data-for="scan-entry">How to scan</button>
<button class="ms-act" data-for="map-toggle">Map of everything</button>
<button class="ms-act ms-sound" data-for="sound-toggle">Sound</button>
<button class="ms-act ms-ar" data-for="ar-button" hidden>See it in your space (AR)</button>
</div>
<button id="scan-entry" title="See how a scan is made">
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 3l-1.5 2H4a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-3.5L15 3H9zm3 5.5a5 5 0 1 1 0 10 5 5 0 0 1 0-10z"/></svg>
How to scan</button>

<div id="scan-panel" hidden>
<div class="wcard">
<div class="wch">How these are made</div>
<h2>Walk around it, slowly</h2>
<p>That is honestly most of it. Walk a full circle around the object with your phone, then
another circle a little higher, then one lower, so every photo overlaps the last. We use
Scaniverse, which is free. Nura is showing you the path right now.</p>
<p class="tiny">The technique is the easy part. Our guide also covers asking permission and
taking care of the place you are in.</p>
<p><a class="btn btn-gold" href="scanning-guide.html">Read the scanning guide</a>
&nbsp;<button id="scan-done" class="wf-btn">Got it</button></p>
</div>
</div>

<div id="room-bar" hidden>
<button id="room-back" aria-label="Back to the collection">&#8249;</button>
<div class="room-who-wrap"><div class="wch" id="room-eyebrow">Gallery</div><h2 id="room-title"></h2>
<div id="room-who" hidden><span id="room-line"></span><a id="room-prof" href="">{term("Read their profile")}</a></div></div>
<div id="room-count"></div>
<div id="room-hint">Drag to look around. Tap anything to get closer.</div>
</div>

<div id="share-sheet" hidden>
<div class="ss-card" role="dialog" aria-labelledby="ss-title">
<button id="ss-close" aria-label="Close">&times;</button>
<div class="ss-head"><div class="wch">Share it</div><h3 id="ss-title">Share this</h3>
<p class="ss-sub">Every share helps more people see this. Pick where it goes, the caption comes along.</p></div>
<div class="ss-body">
<div class="ss-left"><img id="ss-preview" alt="The picture you are about to share">
<button class="ss-mini" data-net="save">Save the picture</button></div>
<div class="ss-right">
<label class="ss-lab" for="ss-caption">Caption <span>(you can edit it)</span></label>
<textarea id="ss-caption" rows="4" spellcheck="false"></textarea>
<div class="ss-nets">
<button class="ss-net" data-net="native" hidden><span class="ss-ic"><svg viewBox="0 0 24 24"><path d="M12 3l4 4h-3v8h-2V7H8l4-4zm-7 9h2v7h10v-7h2v9H5v-9z"/></svg></span><span>Share…</span></button>
<a class="ss-net" data-net="linkedin" target="_blank" rel="noopener"><span class="ss-ic"><svg viewBox="0 0 24 24"><path d="M4.98 3.5a2.5 2.5 0 1 1 0 5 2.5 2.5 0 0 1 0-5zM3 9h4v12H3zm7 0h3.8v1.7h.1c.5-1 1.8-2 3.7-2 4 0 4.7 2.6 4.7 6V21h-4v-5.5c0-1.3 0-3-1.8-3s-2.1 1.4-2.1 2.9V21H10z"/></svg></span><span>LinkedIn</span></a>
<button class="ss-net" data-net="instagram"><span class="ss-ic"><svg viewBox="0 0 24 24"><path d="M7 2h10a5 5 0 0 1 5 5v10a5 5 0 0 1-5 5H7a5 5 0 0 1-5-5V7a5 5 0 0 1 5-5zm0 2a3 3 0 0 0-3 3v10a3 3 0 0 0 3 3h10a3 3 0 0 0 3-3V7a3 3 0 0 0-3-3H7zm5 3.5a4.5 4.5 0 1 1 0 9 4.5 4.5 0 0 1 0-9zm0 2a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5zM17.6 5.2a1.2 1.2 0 1 1 0 2.4 1.2 1.2 0 0 1 0-2.4z"/></svg></span><span>Instagram</span></button>
<a class="ss-net" data-net="facebook" target="_blank" rel="noopener"><span class="ss-ic"><svg viewBox="0 0 24 24"><path d="M13.5 22v-8h2.7l.4-3.2h-3.1V8.7c0-.9.3-1.6 1.6-1.6h1.7V4.2c-.3 0-1.3-.2-2.5-.2-2.5 0-4.2 1.5-4.2 4.3v2.5H7.3V14h2.8v8h3.4z"/></svg></span><span>Facebook</span></a>
<a class="ss-net" data-net="whatsapp" target="_blank" rel="noopener"><span class="ss-ic"><svg viewBox="0 0 24 24"><path d="M12 2a10 10 0 0 0-8.6 15.1L2 22l5-1.3A10 10 0 1 0 12 2zm0 2a8 8 0 1 1-4.1 14.9l-.3-.2-2.7.7.7-2.6-.2-.3A8 8 0 0 1 12 4zm-3 4.3c-.2 0-.6.1-.9.4-.3.3-1.1 1.1-1.1 2.6s1.1 3 1.3 3.2c.2.2 2.2 3.4 5.4 4.6 2.6 1 3.2.8 3.7.8.6-.1 1.8-.7 2-1.5.3-.7.3-1.3.2-1.5-.1-.1-.3-.2-.6-.4l-2-1c-.3-.1-.5-.2-.7.2-.2.3-.8 1-1 1.2-.2.2-.3.2-.6.1-.3-.2-1.3-.5-2.4-1.5-.9-.8-1.5-1.8-1.7-2.1-.2-.3 0-.5.1-.6l.5-.6c.2-.2.2-.4.3-.6.1-.2 0-.4 0-.6l-.9-2.1c-.2-.5-.4-.5-.6-.5z"/></svg></span><span>WhatsApp</span></a>
<a class="ss-net" data-net="x" target="_blank" rel="noopener"><span class="ss-ic"><svg viewBox="0 0 24 24"><path d="M17.5 3h3.1l-6.8 7.8L21.8 21h-6.3l-4.9-6.4L5 21H1.9l7.3-8.3L1.5 3h6.4l4.4 5.9L17.5 3zm-1.1 16.2h1.7L6.6 4.7H4.8l11.6 14.5z"/></svg></span><span>X</span></a>
<button class="ss-net" data-net="copy"><span class="ss-ic"><svg viewBox="0 0 24 24"><path d="M10.6 13.4a1 1 0 0 1 0-1.4l2.8-2.8a1 1 0 1 1 1.4 1.4L12 13.4a1 1 0 0 1-1.4 0zM7.8 17.7a3 3 0 0 1 0-4.2l2.1-2.1 1.4 1.4-2.1 2.1a1 1 0 1 0 1.4 1.4l2.1-2.1 1.4 1.4-2.1 2.1a3 3 0 0 1-4.2 0zm8.4-8.4l-1.4-1.4 2.1-2.1a3 3 0 1 1 4.2 4.2l-2.1 2.1-1.4-1.4 2.1-2.1a1 1 0 1 0-1.4-1.4l-2.1 2.1z"/></svg></span><span>Copy link</span></button>
<button class="ss-net" data-net="embed"><span class="ss-ic"><svg viewBox="0 0 24 24"><path d="M9.4 16.6L4.8 12l4.6-4.6L8 6l-6 6 6 6 1.4-1.4zm5.2 0l4.6-4.6-4.6-4.6L16 6l6 6-6 6-1.4-1.4z"/></svg></span><span>{term("Copy embed code")}</span></button>
</div>
<p id="ss-hint" class="ss-note" aria-live="polite"></p>
</div>
</div>
</div>
</div>

<div id="vol-cameo" hidden>
<img id="vc-photo" src="" alt="">
<div><p id="vc-line"></p><b id="vc-who"></b>
<button id="vc-room" class="vc-room" hidden>See their room</button>
<a id="vc-link" href="team.html">Their page</a></div>
<button id="vc-close" aria-label="Close">&times;</button>
</div>

<button id="nura-dot" aria-label="Nura has something to say"><span></span></button>
<div id="nura-bubble" hidden>
<button id="nura-close" aria-label="Close">&times;</button>
<p id="nura-text" aria-live="polite"></p>
<div id="nura-long" hidden></div>
<div class="nb-row">
<button id="nura-more" class="nb-more">Tell me more</button>
<button id="nura-speak" class="nb-speak" aria-label="Read this aloud">
<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 10v4h3l4 3V7L6 10H3zm11.5 2a3.5 3.5 0 0 0-2-3.16v6.32A3.5 3.5 0 0 0 14.5 12z"/></svg>
</button>
</div>
</div>

<div id="scroll-cue" hidden aria-hidden="true"><span class="sc-desk">{term("Keep scrolling")}</span><span class="sc-phone">{term("Swipe up for the next one")}</span>
<svg viewBox="0 0 24 14" aria-hidden="true"><path d="M2 2l10 10L22 2"/></svg></div>
<div id="walk-label">
<button id="wf-prev" class="wf-round wf-l" aria-label="Previous object">&#8249;</button>
<button id="wf-next" class="wf-round wf-r" aria-label="Next object">&#8250;</button>
<div class="wf-panel">
<div id="wf-id" class="wf-id"></div>
<h2 id="wf-title" aria-live="polite"></h2>
<div id="wf-by" class="wf-by"></div>
<span id="wf-stats" class="wf-stats" hidden></span>
<div class="wf-acts">
<div class="wf-row">
<button id="wf-save" class="wf-btn">Save &#9825;</button>
<button id="wf-inside" class="wf-btn" hidden>Step inside</button>
<button id="wf-share" class="wf-btn solid">Share to protect it</button>
</div>
<div class="wf-row wf-row2">
<a class="wf-btn gold" href="support.html">Donate</a>
<a id="wf-record" class="wf-link" href="archive.html">Read more</a>
<button id="ar-button" class="wf-btn" hidden title="Passthrough on a headset, camera AR on a phone">See it in your space</button>
<a id="wf-map" class="wf-map" href="#" target="_blank" rel="noopener" hidden title="Where this was scanned">
<span class="wf-map-tile"><img id="wf-map-img" alt=""><i class="wf-pin"></i></span>
<span class="wf-map-txt"><b>Scanned here</b><small>&copy; OpenStreetMap</small></span>
</a>
</div>
</div>
</div>
</div>

<div id="walk-scroll">
<section class="wst-intro" aria-hidden="true"></section>
{blocks}
<section class="wst-end"><div class="wcard wide">
<h2>Every one of these was scanned by a volunteer</h2>
<p>The sizes on the labels are the real ones. A full museum you can walk through is being
built separately by Patrick, Cam and the team, and every object here will hang in it.</p>
<p><a class="btn btn-gold" href="galleries.html">Browse with descriptions</a>
&nbsp;<a class="wmore" href="volunteer.html">Volunteer with us</a></p>
{collection_numbers()}
</div><p class="music-credit"><a href="{MUSIC["href"]}" target="_blank" rel="noopener">{MUSIC["credit"]}</a></p></section>
</div>

<script type="importmap">
{{"imports":{{"three":"{THREE_CDN}/build/three.module.js","three/addons/":"{THREE_CDN}/examples/jsm/","@sparkjsdev/spark":"{SPARK_URL}"}}}}
</script>
<script>window.WALK_CFG={cfg_json}</script>
<script type="module" src="assets/walk{'' if LANG == 'en' else '.' + LANG}.js?v={ASSET_V}"></script>"""

    page("explore.html", "Explore in 3D", body, active="explore.html", transparent=True,
         trending=False,
         jsonld=[{"@context": "https://schema.org", "@type": "WebApplication", "name": "Explore in 3D, the Tanit XR collection",
                  "url": SITE_URL + "explore/", "applicationCategory": "EducationalApplication", "operatingSystem": "Any",
                  "browserRequirements": "WebGL", "isAccessibleForFree": True, "inLanguage": ["en", "fr", "ar"],
                  "description": f"{len(items)} objects of Tunisian heritage scanned and modelled by volunteers, in 3D, AR and VR.",
                  "publisher": {"@type": "NGO", "name": "Tanit XR"}}],
         share_img="explore-og.jpg",
         desc=f"Tunisia's heritage in your hands: {len(items)} objects scanned and modelled by "
              "volunteers. Turn them, meet Nura, save and share them, in your browser or a headset.")
    # the page used to live at /walk/; that address still works and carries the object hash
    for _pre in ("", "fr/", "ar/"):
        _d = os.path.join(DOCS, _pre + "walk")
        os.makedirs(_d, exist_ok=True)
        _dest = f"/{_pre}explore/"
        _card = SITE_URL + social_img("explore-og.jpg")
        _desc = ("Tunisia's heritage in your hands: objects scanned and modelled by volunteers. "
                 "Turn them, meet Nura, save and share them, in your browser or a headset.")
        with open(os.path.join(_d, "index.html"), "w", encoding="utf-8") as _f:
            _f.write('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
                     '<title>Explore in 3D \u2013 TANIT XR</title>'
                     f'<meta name="description" content="{_desc}">'
                     f'<link rel="canonical" href="{SITE_URL}{_pre}explore/">'
                     '<meta property="og:type" content="website">'
                     '<meta property="og:site_name" content="Tanit XR">'
                     '<meta property="og:title" content="Explore in 3D \u2013 Tanit XR">'
                     f'<meta property="og:description" content="{_desc}">'
                     f'<meta property="og:url" content="{SITE_URL}{_pre}explore/">'
                     f'<meta property="og:image" content="{_card}">'
                     '<meta property="og:image:width" content="1200">'
                     '<meta property="og:image:height" content="630">'
                     '<meta name="twitter:card" content="summary_large_image">'
                     f'<meta http-equiv="refresh" content="0;url={_dest}">'
                     f'<script>location.replace("{_dest}" + location.search + location.hash)</script>'
                     f'</head><body><p>Moved: <a href="{_dest}">tanitxr.org/explore</a></p></body></html>')
    # tanitxr.org/class: short enough to type in a headset. Opens Explore in classroom mode
    # (no donate asks) on the first scan the class sent in, or at the start if there are none yet.
    _d = os.path.join(DOCS, "class")
    os.makedirs(_d, exist_ok=True)
    with open(os.path.join(_d, "index.html"), "w", encoding="utf-8") as _f:
        _f.write('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
                 '<title>Workshop scans \u2013 TANIT XR</title><meta name="robots" content="noindex">'
                 '<meta http-equiv="refresh" content="0;url=/explore/?class=1#class">'
                 '<script>location.replace("/explore/?class=1#class")</script>'
                 '</head><body><p><a href="/explore/?class=1#class">Workshop scans on Explore</a></p></body></html>')


# ---------------------------------------------------------------- galleries
# A curated exhibition over the same scans the Archive lists: five halls, a feature
# object with a wall label, and an overlay you can walk with the arrow keys.
HALLS = [
    ("I", "Carthage", "Punic and Roman", "Carthage",
     "Phoenician settlers founded Carthage and it grew into the capital of an empire that ran the "
     "western Mediterranean. Rome destroyed it in 146 BCE, then rebuilt it as the capital of Roman "
     "Africa. What stands today is layered. Punic stelae raised to Tanit and Baal Hammon sit a short "
     "walk from Roman columns, villa mosaics and the largest bath complex Rome built in Africa. Our "
     "volunteers scanned across four areas of the site."),
    ("II", "Water Temple, Zaghouan", "Roman, 2nd century CE", "Zaghouan",
     "Under Hadrian, Rome built a temple around a mountain spring at Zaghouan. From here an aqueduct "
     "carried water more than 90 kilometres to Carthage, one of the longest in the Roman world. The "
     "temple is the monumental head of that system. Niches once held statues of water deities, "
     "laurel friezes ran along the cornices, and a Latin slab recorded who paid for it."),
    ("III", "Kairouan", "7th century onward", "Kairouan",
     "Kairouan was founded in 670 CE and became the first Islamic city of the Maghreb and its "
     "spiritual centre for centuries. The Zawiya of Sidi Sahib, known as the Barber's Mosque, holds "
     "some of the finest Ottoman era ceramic tilework and carved stucco in Tunisia. Scanning interiors "
     "like these is difficult. The surfaces are reflective, the light is low and the detail is small."),
    ("IV", "Medina of Tunis", "8th century onward", "Medina of Tunis",
     "The medina grew around the Zitouna Mosque and became one of the great cities of the Islamic "
     "world under the Almohads and the Hafsids. It is not a ruin. People live and work here now. "
     "These scans are doors, wells, looms and prayer niches recorded in streets that are still in "
     "daily use, including the Madrasa Al Bachia of 1752 and the Medersa Slimanya."),
    ("V", "Neapolis", "Punic and Roman, exposed 2026", "Neapolis",
     "In early 2026 Storm Harry stripped sand off the seabed near Nabeul and exposed part of "
     "Neapolis, a Punic and later Roman city that collapsed into the sea after a tsunami in the 4th "
     "century CE. Stone blocks and wall lines were visible for a few days before the sediment "
     "returned. Tanit XR captured the newly exposed area inside that window. This hall holds one "
     "object, and it is the reason we work quickly."),
]

# feature object per hall, matched on a unique part of the title
HALL_FEATURE = {
    "Carthage": "Tanit Stela",
    "Zaghouan": "Sacred Niche",
    "Kairouan": "Wooden Door with Tilework",
    "Medina of Tunis": "Ornamental Mihrab",
    "Neapolis": "Neapolis Site Revealed",
}

PLACE_PERIOD = {
    "Byrsa Hill": "Roman",
    "Roman villas of Carthage": "Roman",
    "Tophet of Salammbo, Carthage": "Punic",
    "Baths of Antoninus": "Roman, 2nd century CE",
    "Water Temple, Zaghouan": "Roman, 2nd century CE",
    "Zawiya of Sidi Sahbi": "Ottoman era",
    "New Site (Flood)": "Punic and Roman",
}


def _gal_blurb(m, n=340):
    """First couple of sentences of a model's description, without the boilerplate."""
    t = re.sub(r"<[^>]+>", " ", m.get("text") or "")
    t = htmod.unescape(t)
    t = re.split(r"📌|This model is part of the Tanit XR", t)[0]
    t = re.sub(r"\s*[—–]\s*", ", ", t)  # Ines's copy carries no em dashes
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) < 40 or "](" in t:          # a broken or empty source text: let the caller fall back
        return ""
    if len(t) <= n:
        return t
    cut = t[:n]
    dot = cut.rfind(". ")
    return (cut[:dot + 1] if dot > 120 else cut.rstrip() + "…")


def _gal_credits(m):
    """(scanned-by html, optimized-by html) for the wall label."""
    ov = next((v for k, v in CREATORS.get("model_overrides", {}).items()
               if k.lower() in m["title"].lower()), {})
    s_name, s_href = creator_credit(m.get("scanned_by"))
    o_name, o_href = creator_credit(m.get("optimized_by"))
    if ov.get("scanned") in TEAM_BY_SLUG:
        s_name, s_href = TEAM_BY_SLUG[ov["scanned"]]["name"], TEAM_BY_SLUG[ov["scanned"]]["href"]
    if ov.get("optimized") in TEAM_BY_SLUG:
        o_name, o_href = TEAM_BY_SLUG[ov["optimized"]]["name"], TEAM_BY_SLUG[ov["optimized"]]["href"]
    mk = lambda n, h: (credit_link(n, h) if n else "")
    return mk(s_name, s_href), mk(o_name, o_href)


def build_galleries():
    by_site = {}
    for m in MODELS:
        if m.get("sketchfab"):
            by_site.setdefault(m["site"], []).append(m)

    objs, sections, dirtiles = [], "", ""
    total = sum(len(by_site.get(h[3], [])) for h in HALLS)

    for rn, name, period, site, intro in HALLS:
        items = by_site.get(site, [])
        if not items:
            continue
        key = HALL_FEATURE.get(site, "")
        feat = next((m for m in items if key.lower() in m["title"].lower()), None) \
            or next((m for m in items if m.get("gameready")), items[0])
        rest = [m for m in items if m is not feat]

        # ---- directory tile
        dirtiles += (f'<a href="#hall-{slugify(site)}">'
                     f'<img src="{img(feat["img"], 700)}" alt="{esc(feat["title"])}" loading="lazy">'
                     f'<div class="cap"><div class="rn">HALL {rn}</div><h3>{esc(name)}</h3>'
                     f'<div class="n">{len(items)} object{"s" if len(items) != 1 else ""}</div>'
                     f'</div></a>')

        # ---- feature object + wall label
        f_uid = re.search(r"models/([a-f0-9]+)", feat["sketchfab"]).group(1)
        f_scan, f_opt = _gal_credits(feat)
        rows = f'<dt>Site</dt><dd>{esc(feat["place"])}</dd>'
        fper = PLACE_PERIOD.get(feat["place"], "")
        if fper:
            rows += f'<dt>Period</dt><dd>{esc(fper)}</dd>'
        if f_scan:
            rows += f'<dt>Scanned by</dt><dd>{f_scan}</dd>'
        if f_opt:
            rows += f'<dt>Optimized by</dt><dd>{f_opt}</dd>'
        rows += ('<dt>Record</dt><dd>' +
                 ('Preservation scan and game-ready twin' if feat.get("gameready") else 'Preservation scan') +
                 '</dd>')
        feature = (
            '<div class="feat"><div class="stage" data-uid="' + f_uid + '" data-title="' + esc(feat["title"]) + '">'
            f'<img src="{img(feat["img"], 1200)}" alt="{esc(feat["title"])}" loading="lazy">'
            '<button class="go" aria-label="View this object in 3D"><span>▶ View in 3D</span></button></div>'
            '<div class="label"><div class="k">Hall ' + rn + ' &nbsp;·&nbsp; feature object</div>'
            f'<h3>{esc(feat["title"])}</h3><dl>{rows}</dl><p>{esc(_gal_blurb(feat))}</p>'
            f'<a class="more" href="{feat["href"]}">Open the full record</a></div></div>')

        # ---- the rest, on plinths
        plinths = ""
        for m in rest:
            uid = re.search(r"models/([a-f0-9]+)", m["sketchfab"]).group(1)
            sc, op = _gal_credits(m)
            objs.append({
                "uid": uid, "t": m["title"], "place": m["place"], "hall": f"Hall {rn} · {name}",
                "hallLabel": "Site", "period": PLACE_PERIOD.get(m["place"], ""),
                "scan": sc, "opt": op, "gr": bool(m.get("gameready")),
                "d": _gal_blurb(m), "h": m["href"],
            })
            i = len(objs) - 1
            gr = '<span class="gr">GAME READY</span>' if m.get("gameready") else ""
            plinths += (f'<button class="plinth" data-i="{i}">'
                        f'<div class="ph"><img src="{img(m["img"], 600)}" alt="{esc(m["title"])}" loading="lazy">{gr}</div>'
                        f'<div class="tx"><b>{esc(m["title"])}</b><span>{esc(m["place"])}</span></div></button>')
        plinth_block = f'<div class="plinths">{plinths}</div>' if plinths else ""

        sections += f"""
<section class="gal-sec hall" id="hall-{slugify(site)}"><div class="gal-wrap">
<div class="hd"><div class="rn">{rn}</div><h2>{esc(name)}</h2><div class="per">{esc(period)}</div></div>
<p class="intro">{intro}</p>
{feature}
{plinth_block}
</div></section>"""

    # ---- entrance: a wall of the objects themselves, dimmed
    _scan_by = {"en": ", a 3D scan by Tanit XR", "fr": ", une numérisation 3D par Tanit XR",
                "ar": "، مسح ثلاثي الأبعاد من إنجاز Tanit XR"}[LANG]
    wall = "".join(f'<img src="{img(m["img"], 320)}" alt="{esc(m["title"])}{_scan_by}" loading="lazy">'
                   for m in (MODELS * 3)[:40] if m.get("img"))
    gal_json = json.dumps(objs, ensure_ascii=False)

    body = f"""
<section class="gal-sec gal-door">
<div class="tiles">{wall}</div><div class="veil"></div>
<div class="gal-wrap inner">
<div class="eyebrow">Tanit XR Galleries</div>
<h1>Walk through Tunisia, one object at a time</h1>
<p>Five halls of real heritage, scanned on location by volunteers with phones and cameras.
Every object here can be turned, zoomed and opened in full. Nothing is behind glass.</p>
<div class="gal-figs">
<div><b>{total}</b><span>Objects</span></div>
<div><b>{len(HALLS)}</b><span>Halls</span></div>
<div><b>2,800</b><span>Years covered</span></div>
</div>
<a class="gal-scroll" href="#directory">Enter the galleries ↓</a>
</div></section>

<section class="gal-sec" id="directory"><div class="gal-wrap">
<div class="gal-dir">{dirtiles}</div>
</div></section>
{sections}

<section class="gal-sec hall"><div class="gal-wrap" style="text-align:center;max-width:760px">
<h2 style="font-family:var(--serif);color:#fdf8f0;font-size:clamp(28px,4vw,42px);font-weight:400">
Every object in here was saved by a volunteer</h2>
<p style="color:rgba(243,236,224,.76);margin:18px 0 30px">Most were captured with a phone. The halls are
also being rebuilt as a real space you can walk in VR, room by room, by the same team.</p>
<a class="btn btn-gold" href="museum.html">Visit the virtual museum</a>
&nbsp;<a class="gal-scroll" href="volunteer.html" style="margin-top:0">Volunteer with us</a>
<p style="color:rgba(243,236,224,.5);font-size:14px;margin-top:34px">Looking for a specific scan, a
download or the game-ready twins? <a href="archive.html" style="color:var(--gold)">Browse the full
archive</a>.</p>
</div></section>

<div class="gov" id="gov" role="dialog" aria-modal="true" aria-label="Object viewer">
<button class="x" aria-label="Close">✕</button>
<div class="box"><div class="stage"></div><div class="label"></div></div>
<div class="arrows"><button class="prev">← Previous</button><button class="next">Next →</button></div>
</div>
<script>window.GAL={gal_json}</script>"""

    page("galleries.html", "Galleries", body, active="archive.html", transparent=True,
         share_img="museum-hall-arches.jpg",
         desc="Five halls of Tunisian heritage scanned by Tanit XR volunteers. Turn every object in 3D, "
              "from Punic stelae at Carthage to Ottoman tilework in Kairouan.")


def build_archive():
    sites = sorted({m["site"] for m in MODELS})
    fbtns = ('<button class="fbtn on" data-f="*">All ({})</button>'.format(len(MODELS))
             + f'<a class="fbtn jump" href="#volunteer-made">\U0001f3fa {term("Made by volunteers")}'
               f' ({len(MADE_ALL)}) \u2193</a>') + "".join(
        f'<button class="fbtn" data-f="{esc(s)}">{esc(s)} ({sum(1 for m in MODELS if m["site"] == s)})</button>'
        for s in sites)
    cards = "".join(
        f'<a class="card arch" data-site="{esc(m["site"])}" href="{m["href"]}">'
        f'<div class="ph"><img src="{img(m["img"], 800)}" alt="{esc(m["title"])}" loading="lazy"></div>'
        f'<div class="tx"><h3>{esc(m["title"])}</h3><div class="meta">{esc(m["place"])}'
        + ('&nbsp; <span class="chip" style="font-size:11.5px">🎮 Game-ready</span>' if m.get("gameready") else '')
        + '</div></div></a>'
        for m in MODELS)
    body = f"""
{page_hero("Explore the Tanit XR Archive", "Archive", bg="aug-20260813_124249.jpg")}
<section class="pad"><div class="wrap">
<div class="arch-3d">
<div><div class="eyebrow">New</div><h2 class="sec-title" style="margin:0 0 8px">Explore it in 3D</h2>
<p class="sec-sub" style="margin:0">Every object here, one at a time, in your browser. Turn it with a finger, hear its story
from Nura, save and share it, or put on a headset.</p></div>
<a class="btn btn-gold" href="explore.html">Explore in 3D</a>
</div>
<p class="sec-sub" style="margin:0 0 30px">A free, growing library of 3D scans of Tunisia’s endangered
heritage, mosaics, statues, stelae, and ruins captured by our volunteers. Every model can be explored
interactively, and viewed in augmented reality on your phone.</p>
<div class="arch-index">
<a class="ix" href="#grid"><b>{len(MODELS)}</b><span><strong>heritage scans</strong>
Photogrammetry records of statues, mosaics, stelae and ruins, preservation quality, with game-ready twins.</span></a>
<a class="ix gold" href="#volunteer-made"><b>{len(MADE_ALL)}</b><span><strong>models made by our volunteers</strong>
Lamps, pottery, plants and everyday objects modeled by hand for our virtual museum.
<em class="ix-go">{term("See all")} {len(MADE_ALL)} \u2192</em></span></a>
</div>
<div class="filters">{fbtns}</div>
<div class="cards" id="grid">{cards}</div>
</div></section>
<script>
document.addEventListener('DOMContentLoaded',()=>{{
document.querySelectorAll('.fbtn').forEach(b=>b.addEventListener('click',()=>{{
  document.querySelectorAll('.fbtn').forEach(x=>x.classList.remove('on'));b.classList.add('on');
  const f=b.dataset.f;
  document.querySelectorAll('.card.arch').forEach(c=>{{c.style.display=(f==='*'||c.dataset.site===f)?'':'none'}});
}}));
}});
</script>
{_volunteer_made_section()}
<section class="band pad"><div class="bg" style="background-image:url({img('aug-20260813_124249.jpg', 1800)})"></div>
<div class="wrap center">
<div class="eyebrow">Become a volunteer</div>
<h2 class="sec-title">Every scan here was made by a volunteer</h2>
<p class="sec-sub" style="color:rgba(255,255,255,.85)">You don’t need to be an archaeologist or a
technologist to make an impact. Our first scans were made with a phone. Whether on the ground in Tunisia or
helping remotely, every volunteer contributes to preserving history.</p>
<a class="btn btn-gold" href="volunteer.html">Volunteer</a>
</div></section>"""
    page("archive.html", "Archive", body,
         desc="Every 3D scan Tanit XR volunteers have made of Tunisian heritage: mosaics, statues, stelae, columns and doors from Carthage, Kairouan, Zaghouan and the medina of Tunis. Free to view, study and explore in 3D.")


def volunteer_made_cards(limit=None):
    cards = ""
    for vm in MADE_ALL[:limit]:
        # a Sketchfab upload names its uploader; a museum piece carries the maker's own name
        if vm.get("name"):
            byname = vm["name"]
            byslug = author_slug(byname) or slugify(byname)
            byhref = TEAM_BY_SLUG[byslug]["href"] if byslug in TEAM_BY_SLUG else None
        else:
            byname, byhref = creator_credit(vm.get("by"))
        credit = ("by " + (f'<a href="{byhref}" style="color:var(--gold-text);font-weight:700">{esc(byname)}</a>'
                  if byhref else esc(byname))) if byname else ""
        cards += model_card(vm["title"], vm.get("thumb"), vm["href"], meta=credit,
                            uid=vm.get("uid"), external=vm["href"].startswith("http"))
    return cards


def _volunteer_made_section():
    if not MADE_ALL:
        return ""
    cards = volunteer_made_cards()
    return f"""
<section class="pad" style="background:var(--cloud)" id="volunteer-made"><div class="wrap">
<div class="center"><div class="eyebrow">🏺 Made by our volunteers</div>
<h2 class="sec-title">Recreated by hand, for VR &amp; learning</h2>
<p class="sec-sub">Beyond photogrammetry scans, our volunteers model Tunisian objects, pottery, lamps,
tilework, everyday heritage, from scratch, for our virtual museum and community projects.</p></div>
<div class="cards">{cards}</div></div></section>"""


MANUAL_CONTRIB = {  # work Sketchfab can't record, confirmed by Ines
    "ana-beatriz-vega-gonzalez": [  # "Bety" on Slack
        ("built", "Scanning & optimization guide for volunteers (with Rachel West and Nick Kaufmann)", "scanning-guide.html", None, "sv-IMG_4213.jpg"),
        ("built", "Social media videos for Tanit XR", "community.html", None, "aug-PXL_0814_112926.jpg"),
    ],
    "alyssa-george": [
        ("drew", "Carthage goes to class: an amphora in a graduation cap", "community.html#community-art", None, "alyssa-illustration-1.png"),
        ("drew", "One archive, volunteers on every continent", "community.html#community-art", None, "alyssa-illustration-2.png"),
        ("drew", "The Draped Statue of Byrsa Hill, in your hand", "community.html#community-art", None, "alyssa-illustration-3.png"),
        ("drew", "The murex shell, source of Tyrian purple", "community.html#community-art", None, "alyssa-murex-shell.png"),
    ],
    "dr-caroline-nickerson": [
        ("spoke", "Workshop on citizen science and XR at ImmerseGT 2026", "immersegt-2026.html", None, "immersegt-caroline-workshop.jpg"),
        ("built", "Hosting and mentoring at both of our hackathons", "immersegt-2026.html", None, "sv-IMG_1315.jpg"),
        ("spoke", "Speaking for Tanit XR at several events", "press.html", None, "sv-IMG_1232.jpg"),
    ],
    "margarita-johnson": [
        ("spoke", "AWE USA 2026: From Scans to XR, a practical pipeline for cultural heritage",
         "press.html#awe", None, "sv-IMG_1232.jpg"),
    ],
    "ines-said": [
        ("spoke", "AWE USA 2026: From Scans to XR, a practical pipeline for cultural heritage",
         "press.html#awe", None, "sv-IMG_1232.jpg"),
        ("spoke", "Voices of VR #1728, on preserving Tunisian heritage", "press.html#voices", None, "aug-PXL_0814_112926.jpg"),
        ("built", "El Jem Conference 2026 paper, in English, French and Tunisian Arabic",
         "el-jem-conference.html", None, "el-jem.jpg"),
    ],
    "melek-said": [
        ("spoke", "At the El Jem conference in person, April 2026", "el-jem-conference.html", None, "el-jem.jpg"),
        ("built", "Photogrammetry scans of artifacts in the collection", "archive.html", None, "sv-IMG_4213.jpg"),
        ("scanned", "Neapolis, scanned with Youssef Lakdhar days after Storm Harry",
         "news/storm-harry-neapolis-and-a-digital-moment-of-preservation.html", None, "oudhna-dsi-team.jpg"),
        ("spoke", "A phone scanning workshop at Oudhna, with Youssef Lakdhar, November 2026",
         "news/a-phone-scanning-workshop-in-the-ruins-of-oudhna.html", None, "oudhna-dsi-amphitheatre.jpg"),
        ("built", "Films of our summer in Tunisia: Kerkouane, Carthage and the bay", "community.html", None, "tunisia-kerkouane-group.jpg"),
    ],
    "youssef-lakdhar": [
        ("scanned", "Neapolis, scanned with Melek Said days after Storm Harry",
         "news/storm-harry-neapolis-and-a-digital-moment-of-preservation.html", "69c17d81b8054f5ca7c447f582bd8634", "oudhna-dsi-team.jpg"),
        ("spoke", "A phone scanning workshop at Oudhna, with Melek Said, November 2026",
         "news/a-phone-scanning-workshop-in-the-ruins-of-oudhna.html", None, "oudhna-dsi-amphitheatre.jpg"),
    ],
    "julia-moreno-molen": [
        ("built", "Community lead: coordinating the volunteers", "community.html", None, "aug-PXL_0814_112926.jpg"),
        ("built", "The spring sprint, where volunteers modelled the museum's props",
         "archive.html#volunteer-made", None, "museum-progress-jan-2026.jpg"),
        ("spoke", "Running the history sessions", "community.html", None, "sv-IMG_1315.jpg"),
    ],
    "kristina-reyes": [   # named on the museum page, but her profile listed nothing
        ("built", "A furnished room in the virtual museum", "museum.html", None, "museum-second-room-greybox.jpg"),
    ],
    "cam-kania": [
        ("built", "Virtual museum, narrative and thematic brief, experience design", "museum.html", None, "museum-progress-jan-2026.jpg"),
    ],
    "patrick-molen": [
        ("built", "Virtual museum, the original room and the modular building kit", "museum.html", None, "museum-progress-jan-2026.jpg"),
        ("built", "Tutorial videos for volunteers", "community.html", None, "museum-hall-arches.jpg"),
        ("built", "Mentoring students", "community.html", None, "sv-IMG_1315.jpg"),
    ],
}


def check_credits():
    """Say out loud when a credit was meant for someone and reached nobody.

    Every attribution on the site passes through a lookup keyed on a name, a slug or a
    Sketchfab username, and each of those lookups fails quietly: the page simply builds
    without the byline and the person's profile never mentions the work. Margarita's
    Material and Meaning article sat uncredited for months that way. These checks turn
    every one of those silences into a line in the build output."""
    said = []
    def warn(line):
        said.append(line)

    # a map pointing at a person who is not on the site
    for src, m in (("creators-map authors", CREATORS.get("authors", {})),
                   ("creators-map sketchfab", CREATORS.get("sketchfab", {}))):
        for k, slug in m.items():
            if slug and slug not in TEAM_BY_SLUG:
                warn(f"{src}: {k!r} points at {slug!r}, who is not in ref/people.json")
    for slug in MANUAL_CONTRIB:
        if slug not in TEAM_BY_SLUG:
            warn(f"MANUAL_CONTRIB: {slug!r} is not in ref/people.json, so that work shows nowhere")

    # an uploader nobody recognises: neither a member nor a named pending volunteer
    pending = CREATORS.get("pending", {})
    known = CREATORS.get("sketchfab", {})   # a username mapped to null is the org account, on purpose
    seen = {}
    for m in MODELS:
        for field in ("scanned_by", "optimized_by"):
            u = m.get(field)
            if u and not member_slug(u) and u not in pending and u not in known:
                seen.setdefault(u, 0)
                seen[u] += 1
    for vm in VOLUNTEER_MADE:
        u = vm.get("by")
        if u and not member_slug(u) and u not in pending and u not in known:
            seen.setdefault(u, 0)
            seen[u] += 1
    for u, n in sorted(seen.items(), key=lambda kv: -kv[1]):
        warn(f"Sketchfab user {u!r} made {n} thing(s) and is credited to nobody. "
             f"Add them to creators-map.json under 'sketchfab' or 'pending'.")

    # an override written for a model title that does not exist
    titles = [m["title"].lower() for m in MODELS]
    for k in CREATORS.get("model_overrides", {}):
        if k.startswith("_"):
            continue
        if not any(k.lower() in t for t in titles):
            warn(f"model_overrides: no model title contains {k!r}, so that reassignment does nothing")

    # someone on the site whose work the site never mentions
    silent = [p["name"] for slug, p in TEAM_BY_SLUG.items()
              if not any(CONTRIB.get(slug, {}).values())]
    if said or silent:
        print("\n  credits:")
        for line in said:
            print(f"    !! {line}")
        if silent:
            print(f"    ·  no work listed on the profile of: {', '.join(sorted(silent))}")


def build_model_pages():
    CONTRIB.clear()  # rebuilt each language pass
    for slug, items in MANUAL_CONTRIB.items():
        for kind, label, href, uid, thumb in items:
            _add_contrib(slug, kind, label, href, uid=uid, thumb=thumb)
    for vm in VOLUNTEER_MADE:  # decorative props → "made" contribution
        _add_contrib(member_slug(vm.get("by")), "made", vm["title"],
                     f"https://sketchfab.com/models/{vm['uid']}", uid=vm["uid"], thumb=vm.get("thumb"))
    for pc in MADE_PIECES:     # the museum itself, modelled piece by piece
        _slug = author_slug(pc["by"]) or slugify(pc["by"])
        _add_contrib(_slug if _slug in TEAM_BY_SLUG else None, "made", pc["title"],
                     pc.get("href", "museum.html"), uid=_piece_uid(pc), thumb=pc["slug"] + ".png")
    for i, m in enumerate(MODELS):
        prev_m = MODELS[i - 1] if i > 0 else MODELS[-1]
        next_m = MODELS[(i + 1) % len(MODELS)]
        sk = m["sketchfab"]
        sk_id = re.search(r"models/([a-f0-9]+)", sk).group(1) if sk else None
        embed = (f'<iframe class="embed" src="{sk}?ui_theme=dark" title="{esc(m["title"])} 3D model" '
                 f'allow="autoplay; fullscreen; xr-spatial-tracking" allowfullscreen '
                 f'loading="lazy"></iframe>') if sk else \
            f'<img src="{img(m["img"], 1400)}" alt="{esc(m["title"])}" style="border-radius:12px">'
        sk_link = (f'<a class="btn btn-line" href="https://sketchfab.com/3d-models/{sk_id}" target="_blank" '
                   f'rel="noopener">View on Sketchfab</a>') if sk_id else ""
        gr = m.get("gameready")
        gr_html = f"""
<div style="margin-top:56px;padding-top:34px;border-top:2px solid var(--gold)">
<div class="eyebrow">🎮 Game-ready version</div>
<p style="color:#3c454c;max-width:760px">The scan above is our full-detail <b>preservation record</b>.
This optimized version is light enough for real-time use, game engines, WebXR, VR, and community
projects. Build something with it.</p>
<iframe class="embed" src="https://sketchfab.com/models/{gr}/embed?ui_theme=dark"
title="{esc(m["title"])}, game-ready 3D model" allow="autoplay; fullscreen; xr-spatial-tracking"
allowfullscreen loading="lazy"></iframe>
<p style="margin-top:16px"><a class="btn btn-gold" href="https://sketchfab.com/3d-models/{gr}"
target="_blank" rel="noopener">Open the game-ready model on Sketchfab</a></p>
</div>""" if gr else ""
        # creator attribution (records the contribution onto the member's profile)
        credits = []
        s_slug = member_slug(m.get("scanned_by"))
        o_slug = member_slug(m.get("optimized_by"))
        s_name, s_href = creator_credit(m.get("scanned_by"))
        o_name, o_href = creator_credit(m.get("optimized_by"))
        # Sketchfab only records the uploader; Ines can reassign credit per model in creators-map.json
        ov = next((v for k, v in CREATORS.get("model_overrides", {}).items()
                   if k.lower() in m["title"].lower()), {})
        if ov.get("scanned") in TEAM_BY_SLUG:
            s_slug = ov["scanned"]; s_name, s_href = TEAM_BY_SLUG[s_slug]["name"], TEAM_BY_SLUG[s_slug]["href"]
        if ov.get("optimized") in TEAM_BY_SLUG:
            o_slug = ov["optimized"]; o_name, o_href = TEAM_BY_SLUG[o_slug]["name"], TEAM_BY_SLUG[o_slug]["href"]
        if s_slug:
            _add_contrib(s_slug, "scanned", m["title"], m["href"], uid=sk_id, thumb=m["img"])
        if s_name:
            credits.append(f'3D scan by {credit_link(s_name, s_href)}')
        if o_slug and o_slug != s_slug:
            _add_contrib(o_slug, "optimized", m["title"], m["href"], uid=gr, thumb=m["img"])
        if o_name:
            credits.append(f'game-ready optimization by {credit_link(o_name, o_href)}')
        credit_html = (f'<p style="color:var(--gray);font-size:14.5px;margin-top:6px">👐 ' +
                       " · ".join(credits) + "</p>") if credits else ""
        text = esc(m["text"])[:4000]
        body = f"""
{page_hero(esc(m["title"]), f'<a href="archive.html">Archive</a> &nbsp;›&nbsp; {esc(m["title"])}')}
<section class="pad"><div class="wrap" style="max-width:960px">
{embed}
<div style="margin:26px 0 10px"><span class="chip">{esc(m["site"])}</span><span class="chip gold">{esc(m["place"])}</span>{'<span class="chip">🎮 Game-ready available</span>' if gr else ''}</div>
{credit_html}
<p style="color:#3c454c">{text}</p>
<div style="display:flex;gap:14px;flex-wrap:wrap;margin-top:30px">
{sk_link}
<a class="btn btn-gold" href="archive.html">← Back to Archive</a>
</div>
{gr_html}
<p class="cite" style="margin-top:22px;font-size:13.5px;color:var(--gray)">{term("How to cite")}: Tanit XR volunteers, “{esc(short_title(m["title"]))}”, {term("3D scan")}, {esc(m["place"])}, {str(m.get("date") or "")[:4]}, tanitxr.org/archive/{m["href"][:-5]}/. {term("Free to view and study; credit Tanit XR when you reuse it.")}</p>
<p style="margin-top:26px;padding:16px 20px;background:var(--cloud);border-radius:10px;font-size:14.5px;color:var(--gray)">
🤝 This scan exists because of volunteers, from scanning on site to cleanup and research.
<a href="volunteer.html" style="color:var(--gold-text);font-weight:700">Join us →</a></p>
<div style="display:flex;justify-content:space-between;margin-top:44px;padding-top:22px;border-top:1px solid var(--mist);font-size:14.5px">
<a href="{prev_m['href']}" style="text-decoration:none;color:var(--gray)">← {esc(prev_m['title'][:40])}</a>
<a href="{next_m['href']}" style="text-decoration:none;color:var(--gray);text-align:right">{esc(next_m['title'][:40])} →</a>
</div>
</div></section>
{newsletter_section()}"""
        page(m["href"], m["title"], body, active="archive.html",
             desc=_desc(m["text"]) or f'{m["title"]}: a 3D scan made by Tanit XR volunteers in Tunisia, free to view, turn and download.', read_badge="object",
             nura_next=(None, "/" + LANG_DIRS[LANG] + next_m["href"][:-5] + "/"),
             jsonld=[{"@context": "https://schema.org", "@type": "3DModel", "name": m["title"],
                      "url": SITE_URL + m["href"][:-5] + "/", "isAccessibleForFree": True,
                      "contentLocation": {"@type": "Place", "name": nice_place(m["place"]) + ", Tunisia"},
                      "description": re.sub(r"<[^>]+>", " ", m.get("text") or "")[:300].strip() or m["title"],
                      "creator": {"@type": "Organization", "name": "Tanit XR volunteers"},
                      "encodingFormat": "model/gltf-binary",
                      **({"image": SITE_URL + img(m.get("img") or m.get("thumb"), 900)} if (m.get("img") or m.get("thumb")) else {}),
                      "license": "https://creativecommons.org/licenses/by-nc-sa/4.0/"}])


# Who wrote what, and which posts are pieces of writing rather than announcements from the
# organisation. Two different things were sitting in one list: four stories by volunteers and
# a notice about a hack day.
NEWS_AUTHOR = {
    "storm-harry-neapolis-and-a-digital-moment-of-preservation": "Margarita Johnson",
    "material-and-meaning-marble-identity-and-cultural-exchange-in-ancient-carthage": "Margarita Johnson",
    "a-beginning-why-tanit-xr-exists": "Ines Said",
    "a-2-000-year-old-ghost-town-on-cape-bon": "Laura Harrison",
    "an-evening-at-the-embassy-of-tunisia": "Caroline Nickerson",
    # an announcement from the organisation, deliberately unsigned
    "tanit-xr-at-citycamp-gainesville-hack-day": None,
}

# posts that announce something rather than tell you something
NEWS_NOTES = {"tanit-xr-at-citycamp-gainesville-hack-day",
              "our-episode-of-spatial-creator-spotlight"}


def _news_match(slug, table):
    """slugify() stops at sixty characters, so a long headline gets a shorter folder name than
    the one written here. Matching on either being the start of the other means a credit can no
    longer vanish because of where a title happened to be trimmed."""
    if slug in table:
        return True, (table[slug] if isinstance(table, dict) else True)
    for k in table:
        if k.startswith(slug) or slug.startswith(k):
            return True, (table[k] if isinstance(table, dict) else True)
    return False, None


def news_author(n):
    """(is there an entry for this post, the author or None)"""
    return _news_match(n["clean_slug"], NEWS_AUTHOR)


def is_note(n):
    return _news_match(n["clean_slug"], NEWS_NOTES)[0]


def build_news():
    def card(n):
        # the date alone said nothing about which of the two things a post was, so each card
        # now says who wrote it, or that it is an announcement
        who = news_author(n)[1]
        meta = f'{n["date"]} · {term("Announcement")}' if is_note(n) else (
            f'{n["date"]} · {esc(who)}' if who else n["date"])
        excerpt = esc(n["text"][:220]) + "…"
        return f"""<a class="card" href="{n['href']}">
<div class="ph"><img src="{img(n['img'], 800)}" alt="{esc(n['title'])}" loading="lazy"></div>
<div class="tx"><div class="meta">{meta}</div><h3>{esc(n['title'])}</h3>
<p style="color:var(--gray);font-size:14.5px;margin-top:8px">{excerpt}</p></div></a>"""

    newest = sorted(NEWS, key=lambda x: x["date"], reverse=True)
    stories = [n for n in newest if not is_note(n)]
    notes = [n for n in newest if is_note(n)]

    def section(title, blurb, items, anchor):
        if not items:
            return ""
        return f"""<h2 class="sec-title nws-sec" id="{anchor}" style="text-align:start;margin-top:8px">{title}</h2>
<p style="color:var(--gray);max-width:62ch;margin:6px 0 26px">{blurb}</p>
<div class="cards">{"".join(card(n) for n in items)}</div>"""

    body = f"""
{page_hero(term("News and stories"), "News", bg="aug-PXL_0811_150055.jpg")}
{events_block(cloud=False)}
<section class="pad"><div class="wrap">
<nav class="nws-jump" aria-label="{term("News and stories")}">
<a href="news.html#stories">{term("Stories")} <b>{len(stories)}</b></a>
{f'<a href="news.html#announcements">{term("Announcements")} <b>{len(notes)}</b></a>' if notes else ''}
<a href="news.html#press">{term("Press &amp; Recognition")}</a>
</nav>
{section(term("Stories"), term("Written by our volunteers: what they scanned, and what they found out about it."), stories, "stories")}
<div style="height:54px"></div>
{section(term("Announcements"), term("What we are doing and where we will be."), notes, "announcements")}
<div style="height:54px"></div>
<h2 class="sec-title nws-sec" id="press" style="text-align:start;margin-top:8px">{term("Press &amp; Recognition")}</h2>
<p style="color:var(--gray);max-width:62ch;margin:6px 0 26px">{term("Awards, talks, podcasts and articles about Tanit XR.")}</p>
{press_cards(PRESS[:6])}
<p style="margin-top:26px"><a class="btn btn-line" href="press.html">{term("All press, talks and papers")}</a></p>
</div></section>"""
    _newest = (stories or newest)
    _nxt_news = ((None, "/" + LANG_DIRS[LANG] + _newest[0]["href"][:-5] + "/") if _newest else None)
    page("news.html", term("News and stories"), body, active="news.html", nura_next=_nxt_news,
         trending=False,
         desc="Stories written by Tanit XR volunteers about Carthage and Tunisian heritage, "
              "and announcements about where the project will be next.")

    for n in NEWS:
        content = _clean_wp_content(n["content"])
        # the first paragraph of these posts is usually the old byline, which the page now
        # prints properly just above it
        content = re.sub(r"^\s*<p[^>]*>\s*(?:<[^>]+>\s*)*By[:\s][^<]{0,90}</p>", "", content,
                         count=1, flags=re.I)
        content = re.sub(r"^\s*<p[^>]*>\s*(?:<(?:em|i|strong|b)>\s*)?"
                         r"[A-Z][A-Za-z ]{0,40},\s*Tanit\s?XR\.?\s*"
                         r"(?:</(?:em|i|strong|b)>\s*)?</p>", "", content, count=1)
        author = news_author(n)[1]
        a_slug = author_slug(author) if author else None
        if a_slug:
            _add_contrib(a_slug, "wrote", n["title"], n["href"], thumb=n.get("img"))
            byline = (f'{term("By")} <a href="{TEAM_BY_SLUG[a_slug]["href"]}" '
                      f'style="color:var(--gold-text);font-weight:700">{esc(author)}</a> · ') \
                if a_slug in TEAM_BY_SLUG else f'{term("By")} {esc(author)} · '
        else:
            byline = f'{term("By")} {esc(author)} · ' if author else ""
        body = f"""
{page_hero(esc(n["title"]), f'<a href="news.html">News</a> &nbsp;›&nbsp; {esc(n["title"][:50])}', bg=n.get("img") or None)}
<section class="pad"><div class="wrap"><div class="prose">
<p style="color:var(--gray);font-size:14px">{byline}{term("Published")} {n['date']}</p>
{content}
<p style="margin-top:40px"><a class="btn btn-line" href="news.html">← All News</a></p>
</div></div></section>"""
        _art = {"@context": "https://schema.org", "@type": "Article", "headline": n["title"][:110],
                "description": n["text"][:300], "datePublished": n["date"],
                "url": SITE_URL + n["href"][:-5] + "/", "inLanguage": LANG,
                "publisher": {"@type": "NGO", "name": "Tanit XR", "url": SITE_URL},
                "mainEntityOfPage": SITE_URL + n["href"][:-5] + "/"}
        if author:
            _art["author"] = {"@type": "Person", "name": author}
        if n.get("img"):
            _art["image"] = [SITE_URL + social_img(n["img"])]
        # the one thing this page can offer that no other can: the next story to read
        _others = [o for o in newest if o["clean_slug"] != n["clean_slug"] and not is_note(o)]
        _nxt = (f'{term("Read")} "{_others[0]["title"][:42]}"', "/" + LANG_DIRS[LANG] + _others[0]["href"][:-5] + "/") \
            if _others else None
        page(n["href"], n["title"], body, active="news.html", desc=_desc(n["text"]) or f'{n["title"]}, from the Tanit XR news.', jsonld=[_art],
             read_badge=None if is_note(n) else "story", nura_next=_nxt)


def build_people():
    def grid(people):
        return "".join(
            f'<a class="member" href="{p["href"]}">'
            + (f'<div class="ph"><img src="{img(p["photo"], 400)}" alt="{esc(p["name"])}" loading="lazy"></div>'
               if p["photo"] else f'<div class="ph blank">{esc(p["name"][0])}</div>')
            + f'<h3>{esc(p["name"])}</h3><div class="role">{esc(p["role"])}</div>'
              f'<div class="more">Read More →</div></a>'
            for p in people)
    body = f"""
{page_hero("Our People", "Our People", bg="sv-IMG_1315.jpg", pos="center 30%")}
<section class="pad-sm" style="padding-bottom:0">{people_strip()}</section>
<section class="pad"><div class="wrap center">
<div class="eyebrow">Meet the team</div>
<h2 class="sec-title">Core Team</h2>
<div class="team" style="margin-top:38px">{grid(TEAM)}</div>
<h2 class="sec-title" style="margin-top:70px">Community Contributors</h2>
<div class="team" style="margin-top:38px">{grid(COMMUNITY)}</div>
<div class="notice" style="text-align:left;max-width:720px;margin:56px auto 0">
<b>Are you a Tanit XR volunteer?</b> <a href="create-profile.html" style="color:var(--gold-text)">Create your
profile</a> and it will appear here once approved.</div>
</div></section>
<script>
// live profiles submitted since the last build (see profiles/README.md)
fetch('profiles-live.json').then(r=>r.ok?r.json():[]).then(list=>{{
  const grid=document.querySelectorAll('.team')[1];
  if(!grid||!Array.isArray(list))return;
  const baked=new Set([...document.querySelectorAll('.member h3')].map(h=>h.textContent.trim().toLowerCase()));
  list.filter(p=>p&&p.name&&p.approved!==false&&!baked.has(p.name.trim().toLowerCase())).forEach(p=>{{
    const a=document.createElement('a');a.className='member';
    a.href=p.linkedin||p.website||p.instagram||'#';
    if(a.href!=='#')a.target='_blank';
    const ph=p.photo?'<div class="ph"><img src="'+p.photo.replace(/"/g,'')+'" alt="'+(p.name||'Tanit XR volunteer')+'" loading="lazy"></div>'
      :'<div class="ph blank">'+p.name[0]+'</div>';
    const escT=s=>{{const d=document.createElement('span');d.textContent=s||'';return d.innerHTML}};
    a.innerHTML=ph+'<h3>'+escT(p.name)+'</h3><div class="role">'+escT(p.role||'Volunteer')+'</div>';
    grid.appendChild(a);
  }});
}}).catch(()=>{{}});
</script>"""
    page("team.html", "Our People", body,
         desc="The volunteers behind Tanit XR, in Tunisia, the United States, Europe and Nigeria: who they are and every scan, 3D model and article each of them has contributed.")

    def link_label(u):
        if u.startswith("mailto:"):
            return "Email"
        host = re.sub(r"^https?://(www\.)?", "", u).split("/")[0]
        for k, lab in (("linkedin.com", "LinkedIn"), ("instagram.com", "Instagram"), ("github.com", "GitHub"),
                       ("x.com", "X"), ("twitter.com", "X"), ("youtube.com", "YouTube"), ("sketchfab.com", "Sketchfab")):
            if k in host:
                return lab
        return host

    for p in TEAM + COMMUNITY:
        links = ('<div class="plinks">' + "".join(
            f'<a href="{esc(u)}" target="_blank" rel="noopener" title="{esc(link_icon(u)[1])}" aria-label="{esc(link_icon(u)[1])}">'
            f'{link_icon(u)[0]}</a>' for u in p["links"]) + '</div>') if p["links"] else ""
        photo = (f'<img src="{img(p["photo"], 700)}" alt="{esc(p["name"])}" '
                 f'style="border-radius:14px;max-width:340px;width:100%">') if p["photo"] else ""
        # French and Arabic pages show the translated bio (ref/people-i18n.json); the table must
        # not run over it again, so it is marked as already in its own language
        _tr_p = PEOPLE_I18N.get(p["slug"], {}).get(LANG, {}) if LANG != "en" else {}
        _bio_txt = _tr_p.get("bio") or p["bio"]
        _quote_txt = _tr_p.get("quote") or p.get("quote")
        _nt = (lambda h: f"<!--notr-->{h}<!--/notr-->") if _tr_p.get("bio") else (lambda h: h)
        bio = _nt(esc(_bio_txt)) if p["bio"] else "Part of the Tanit XR volunteer network."
        # contributions this person made (scans, optimizations, models, articles)
        c = CONTRIB.get(p["slug"], {})
        blocks = []
        total = 0
        for kind, heading, meta in (("spoke", "🎤 Talks, workshops and events", "Talk or event"),
                                    ("built", "🏗 Built for the community", "Community"),
                                    ("scanned", "🏛 3D scans captured", "Photogrammetry scan"),
                                    ("optimized", "🎮 Models optimized for game/VR", "Game-ready optimization"),
                                    ("made", "🏺 Models made by hand", "Modeled for the virtual museum"),
                                    ("drew", "🎨 Illustrations", "Illustration"),
                                    ("wrote", "✍️ Articles written", "Article")):
            seen, cards = set(), ""
            for it in c.get(kind, []):
                if it["label"] in seen:
                    continue
                seen.add(it["label"])
                cards += model_card(it["label"], it["thumb"], it["href"], meta=meta, uid=it["uid"],
                                    external=it["href"].startswith("http"))
            if cards:
                total += len(seen)
                blocks.append(f'<h3 style="margin:38px 0 18px;font-size:22px">{heading}</h3>'
                              f'<div class="cards">{cards}</div>')
        # the 3D hint only makes sense when there is something on the page to view that way:
        # a profile of talks and workshops was telling people to press a button that is not there
        viewable = any(it.get("uid") for items in c.values() for it in items)
        hint = ('<p class="sec-sub" style="margin:0">Press <b>View in 3D</b> on any model to '
                'explore it right here.</p>') if viewable else ""
        contrib_html = (f'<section class="pad" style="background:var(--cloud);padding-top:56px"><div class="wrap">'
                        f'<div class="eyebrow">Contributions to Tanit XR</div>'
                        f'<h2 class="sec-title" style="font-size:32px">Some of what {esc(first_name(p["name"]))} has made with us</h2>'
                        f'{hint}'
                        f'{"".join(blocks)}</div></section>') if blocks else ""
        body = f"""
{page_hero(esc(p["name"]), f'<a href="team.html">Our People</a> &nbsp;›&nbsp; {esc(p["name"])}')}
<section class="pad"><div class="wrap" style="max-width:960px">
<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:44px;align-items:start">
<div>{photo}</div>
<div>
<div class="eyebrow">{esc(p["role"])}</div>
<p style="font-size:17px;color:#2c343b">{bio}</p>{f'<div class="quote" style="margin-top:22px;padding:22px 24px"><p>{_nt("“" + esc(_quote_txt) + "”")}</p></div>' if p.get("quote") else ""}
<div style="margin-top:26px">{links}</div>
</div></div>
</div></section>
{contrib_html}
<section class="pad-sm"><div class="wrap" style="max-width:960px">
<p><a class="btn btn-gold" href="team.html">← Back to Our People</a></p>
</div></section>"""
        _person = {"@context": "https://schema.org", "@type": "Person", "name": p["name"],
                   "url": SITE_URL + p["href"][:-5] + "/",
                   "description": _bio_txt[:300] if p["bio"] else "Volunteer with Tanit XR.",
                   "memberOf": {"@type": "NGO", "name": "Tanit XR", "url": SITE_URL}}
        if p.get("role"):
            _person["jobTitle"] = p["role"]
        if p.get("photo"):
            _person["image"] = SITE_URL + img(p["photo"], 700)
        if p.get("links"):
            _person["sameAs"] = [u for u in p["links"] if isinstance(u, str) and u.startswith("http")]
        # she offers to show their work in 3D only when they actually have a model on the site
        _mine = next((it for kind in ("scanned", "optimized", "made") for it in c.get(kind, [])
                      if it.get("uid")), None)
        page(p["href"], p["name"], body, active="team.html",
             nura_next=((None, _mine["href"] if _mine["href"].startswith("http")
                         else "/" + LANG_DIRS[LANG] + _mine["href"][:-5] + "/") if _mine else None),
             desc=(_desc(_bio_txt) or f'{p["name"]}, {p.get("role") or "volunteer"} with Tanit XR, preserving Tunisian heritage in 3D.'),
             jsonld=[_person], **({"share_img": _pc} if (_pc := person_card(p)) else {}))


def dump_board():
    """The board as plain data, so other things can use it without running a whole build.

    tools/opportunity_cards.py reads this to make the Instagram cards."""
    out = [{k: o.get(k) for k in ("slug", "title", "desc", "type", "eligibility", "region",
                                  "country", "mode", "deadline_type", "deadline_date", "url")}
           for o in OPPS]
    with open(os.path.join(HERE, "ref", "board.json"), "w", encoding="utf-8") as f:
        json.dump({"_what": "Every opportunity on the board, written on each build.",
                   "built": _dt.date.today().isoformat(), "items": out}, f,
                  indent=1, ensure_ascii=False)


def build_opportunities():
    LBL = {
        "en": {"dl": "Deadline: ", "closed": "Closed", "days": " days left", "day": " day left", "today": "closes today",
               "none": "No opportunities match those filters.", "det": "See details",
               "apply": "Apply / Info →", "more": "▾ More", "less": "▴ Less",
               "feat": "★ Featured", "helpful": "👍 Helpful", "applied": "✅ I applied",
               "share": "Share", "passon": "Pass it on", "shsub": "Every share helps the right person find this call. Pick where it goes, the note comes along.", "note": "Note", "edit": "(you can edit it)", "native": "Share…", "copy": "Copy link", "copied": "Copied, paste it anywhere.", "email": "Email", "pastehint": "Note copied. Paste it into your post when it opens.", "mailhint": "Note copied too. If no email app opens, paste it into a new email.", "opening": "Opening with the note filled in.",
               "found": "Found on the Tanit XR opportunities board, curated by Ines Said. New calls every two weeks, free:",
               "vol": "Volunteer with us →", "closedh": "Closed opportunities", "showall": "Show all {n} closed opportunities", "showless": "Show fewer", "open": "open", "closedl": "closed", "clear": "Clear all", "terms": {}},
        "fr": {"dl": "Date limite : ", "closed": "Clôturé", "days": " jours restants", "day": " jour restant", "today": "dernier jour",
               "none": "Aucune opportunité ne correspond à ces filtres.", "det": "Voir les détails",
               "apply": "Postuler / Infos →", "more": "▾ Plus", "less": "▴ Moins",
               "feat": "★ À la une", "helpful": "👍 Utile", "applied": "✅ J’ai postulé",
               "share": "Partager", "passon": "Faites passer", "shsub": "Chaque partage aide la bonne personne à trouver cet appel. Choisissez où il va, le mot l’accompagne.", "note": "Mot", "edit": "(vous pouvez le modifier)", "native": "Partager…", "copy": "Copier le lien", "copied": "Copié, collez-le où vous voulez.", "email": "E-mail", "pastehint": "Mot copié. Collez-le dans votre publication quand elle s’ouvre.", "mailhint": "Mot copié aussi. Si aucune messagerie ne s’ouvre, collez-le dans un nouvel e-mail.", "opening": "Ouverture avec le mot déjà rempli.",
               "found": "Trouvé sur le tableau des opportunités de Tanit XR, tenu par Ines Said. De nouveaux appels toutes les deux semaines, gratuit :",
               "vol": "Devenez bénévole →", "closedh": "Opportunités clôturées", "showall": "Voir les {n} opportunités clôturées", "showless": "Voir moins", "open": "ouvertes", "closedl": "clôturées", "clear": "Tout effacer",
               "terms": TERMS["fr"]},
        "ar": {"dl": "الموعد النهائي: ", "closed": "مغلق", "days": " أيام متبقية", "day": " يوم متبقٍ", "today": "آخر يوم",
               "none": "لا توجد فرص مطابقة لهذه المرشحات.", "det": "انظر التفاصيل",
               "apply": "قدّم / التفاصيل ←", "more": "▾ المزيد", "less": "▴ أقل",
               "feat": "★ مميّزة", "helpful": "👍 مفيدة", "applied": "✅ لقد قدّمت",
               "share": "مشاركة", "passon": "مرّرها", "shsub": "كل مشاركة تساعد الشخص المناسب على إيجاد هذه الفرصة. اختر وجهتها، والرسالة ترافقها.", "note": "الرسالة", "edit": "(يمكنك تعديلها)", "native": "مشاركة…", "copy": "نسخ الرابط", "copied": "تم النسخ، الصقه في أي مكان.", "email": "بريد", "pastehint": "تم نسخ الرسالة. الصقها في منشورك عندما يُفتح.", "mailhint": "تم نسخ الرسالة أيضًا. إن لم يُفتح تطبيق البريد، الصقها في رسالة جديدة.", "opening": "يُفتح والرسالة مكتوبة.",
               "found": "من لوحة فرص Tanit XR التي تعدّها Ines Said. فرص جديدة كل أسبوعين، مجانًا:",
               "vol": "تطوّع معنا ←", "closedh": "فرص انتهت", "showall": "عرض كل الفرص المنتهية ({n})", "showless": "عرض أقل", "open": "مفتوحة", "closedl": "منتهية", "clear": "مسح الكل",
               "terms": TERMS["ar"]},
    }[LANG]
    data = []
    for o in OPPS:
        rec = {
            "id": o["slug"],
            "t": o["title"], "d": o["desc"], "ty": o["type"], "el": o["eligibility"],
            "rg": o["region"], "co": o["country"], "md": o["mode"],
            "dt": o["deadline_type"], "dd": o["deadline_date"], "pub": o["published"],
            "u": o.get("url"),
        }
        if o["slug"] in FEATURED_ACTIVE:
            rec["f"] = 1
            rec["ph"] = img(FEATURED_ACTIVE[o["slug"]], 1000)
        data.append(rec)
    # permanent house listing: volunteering with Tanit XR is always open
    data.insert(0, {
        "id": "volunteer-with-tanit-xr", "tx": 1,
        "t": "Volunteer with Tanit XR, Preserve Heritage in 3D & XR",
        "d": "Tanit XR is powered by volunteers: 3D scanning, model cleanup, XR development, "
             "historical research, writing, translation, and storytelling. Join from Tunisia or "
             "anywhere in the world, all experience levels welcome, fully remote friendly.",
        "ty": "Volunteer", "el": ["Open to all"], "rg": "Global", "co": "", "md": "Remote",
        "dt": "Rolling", "dd": None, "pub": _dt.date.today().isoformat(), "u": "../volunteer/",
    })
    # Everything below is built by JavaScript in the browser, which means an AI crawler or any
    # client that does not run scripts sees an empty page. So the open calls are also written into
    # the HTML here. render() replaces this the instant the script runs, so nobody sees it twice.
    _today = _dt.date.today().isoformat()

    _dl_word = {"en": "Deadline ", "fr": "Date limite ", "ar": "الموعد النهائي "}[LANG]

    def _parse_date(v):
        for fmt in ("%Y-%m-%d", "%B %d, %Y", "%d %B %Y", "%b %d, %Y"):
            try:
                return _dt.datetime.strptime(str(v).strip(), fmt).date()
            except ValueError:
                continue
        return None

    def _deadline(r):
        if r["dd"]:
            d = _parse_date(r["dd"])
            return _dl_word + (long_date(d) if d else str(r["dd"]))
        return term(r["dt"]) if r["dt"] else term("Open")

    def _past(r):
        d = _parse_date(r["dd"]) if r["dd"] else None
        return bool(d) and d.isoformat() < _today

    _open = [r for r in data if r["dt"] != "Closed" and not _past(r)]
    _open.sort(key=lambda r: (r["dd"] is None, str(r["dd"] or ""), r["t"]))
    _for_word = {"en": "for", "fr": "pour", "ar": "لـ"}[LANG]

    def _meta(r):
        bits = [term(r["ty"]), term(r["md"]), term(r["rg"]), _deadline(r)]
        if r["el"]:
            bits.append(f'{_for_word} ' + ", ".join(term(e) for e in r["el"]))
        return " · ".join(b for b in bits if b and b.strip())
    _rows = "".join(
        f'<li><h3><a href="{esc(r["u"] or "#opp-" + r["id"])}">{esc(r["t"])}</a></h3>'
        f'<p class="bf-meta">{esc(_meta(r))}</p>'
        f'<p>{esc(r["d"])}</p></li>' for r in _open)
    board_fallback = (f'<ol class="board-fallback">{_rows}</ol>' if _rows else "")
    opp_jsonld = [{
        "@context": "https://schema.org", "@type": "ItemList",
        "name": "Art, XR and Impact Opportunities, curated by Tanit XR",
        "description": "Grants, residencies, fellowships, open calls and events for artists, XR creators, "
                       "educators, students and changemakers. Free, updated regularly.",
        "url": SITE_URL + "opportunities/", "numberOfItems": len(_open),
        "itemListOrder": "https://schema.org/ItemListOrderAscending",
        "itemListElement": [
            {"@type": "ListItem", "position": i + 1, "name": r["t"],
             "description": r["d"][:300], "url": r["u"] or (SITE_URL + "opportunities/#opp-" + r["id"])}
            for i, r in enumerate(_open)],
    }]

    types = sorted({o["type"] for o in OPPS if o["type"]})
    eligs = sorted({e for o in OPPS for e in o["eligibility"]})
    modes = sorted({o["mode"] for o in OPPS if o["mode"]})
    def fdrop(key, label, values):
        boxes = "".join(f'<label><input type="checkbox" data-key="{key}" value="{esc(v)}"> {esc(term(v))} <span class="n" data-n="{esc(v)}"></span></label>' for v in values)
        return (f'<details class="fdrop" data-key="{key}"><summary>{label} <span class="car">▾</span></summary>'
                f'<div class="panel">{boxes}</div></details>')
    def opts(vals):
        return "".join(f'<option value="{esc(v)}">{esc(v)}</option>' for v in vals)
    body = f"""
{page_hero("Art, XR &amp; Impact Opportunities", "Art, XR &amp; Impact Opportunities", bg="aug-PXL_0811_150245.jpg")}
<section class="pad"><div class="wrap">
<p class="sec-sub" style="margin:0 0 26px;max-width:860px">A curated board of grants, residencies, fellowships, open calls,
and events for artists, XR creators, educators, students, and changemakers, updated regularly by the
Tanit XR team. Also published as our
<a href="https://www.linkedin.com/newsletters/art-xr-impact-opportunities-7370189407523454976/"
target="_blank" rel="noopener" style="color:var(--gold-text)">LinkedIn newsletter</a>.</p>
<div class="subtop" id="subscribe">
<div><b style="font-family:var(--serif);font-size:20px;font-weight:400;display:block">Get these in your inbox</b>
<span style="color:var(--gray);font-size:14px">New opportunities every one to two weeks. Free.</span></div>
{subscribe_form(dark=False)}
</div>
<div class="tb2">
<div class="tb-left"><span class="count" id="count"></span>
{fdrop("ty", "Type", types)}{fdrop("el", "Eligibility", eligs)}{fdrop("md", "Mode", modes)}
<button type="button" id="soon" class="soonbtn">⏰ Closing this week</button>
</div>
<div class="tb-right">
<label class="search"><span class="ico">{ICO_SEARCH}</span><input type="search" id="q" placeholder="Search…"></label>
<label class="sortsel"><span>Sort:</span><select id="sort"><option value="soon">Deadline soonest</option><option value="new">Newest</option></select></label>
</div>
</div>
<div class="quick"><span class="qlabel">Quick picks</span>
<button type="button" class="qbtn" data-q="Artists">For artists</button><button type="button" class="qbtn" data-q="XR Creators">For XR creators</button>
<button type="button" class="qbtn" data-q="Students">For students</button><button type="button" class="qbtn" data-q="Non-profits">For nonprofits</button>
</div>
<div id="active" class="active"></div>
<div id="featured"></div>
<div id="board">{board_fallback}</div>
<div id="closedwrap" hidden><h3 class="closed-h"></h3><div id="closed"></div>
<p style="margin-top:18px"><button id="moreclosed" class="btn btn-line" type="button"></button></p></div>

<div id="opp-share" hidden>
<div class="os-card" role="dialog" aria-labelledby="os-title">
<button id="os-close" aria-label="Close">&times;</button>
<div class="eyebrow">{LBL["passon"]}</div><h3 id="os-title"></h3>
<p class="os-sub">{LBL["shsub"]}</p>
<label class="os-lab" for="os-caption">{LBL["note"]} <span>{LBL["edit"]}</span></label>
<textarea id="os-caption" rows="4" spellcheck="false"></textarea>
<div class="os-nets">
<button class="os-net" data-net="native" hidden><span class="os-ic"><svg viewBox="0 0 24 24"><path d="M12 3l4 4h-3v8h-2V7H8l4-4zm-7 9h2v7h10v-7h2v9H5v-9z"/></svg></span><span>{LBL["native"]}</span></button>
<a class="os-net" data-net="whatsapp" target="_blank" rel="noopener"><span class="os-ic"><svg viewBox="0 0 24 24"><path d="M12 2a10 10 0 0 0-8.6 15.1L2 22l5-1.3A10 10 0 1 0 12 2zm0 2a8 8 0 1 1-4.1 14.9l-.3-.2-2.7.7.7-2.6-.2-.3A8 8 0 0 1 12 4zm-3 4.3c-.2 0-.6.1-.9.4-.3.3-1.1 1.1-1.1 2.6s1.1 3 1.3 3.2c.2.2 2.2 3.4 5.4 4.6 2.6 1 3.2.8 3.7.8.6-.1 1.8-.7 2-1.5.3-.7.3-1.3.2-1.5-.1-.1-.3-.2-.6-.4l-2-1c-.3-.1-.5-.2-.7.2-.2.3-.8 1-1 1.2-.2.2-.3.2-.6.1-.3-.2-1.3-.5-2.4-1.5-.9-.8-1.5-1.8-1.7-2.1-.2-.3 0-.5.1-.6l.5-.6c.2-.2.2-.4.3-.6.1-.2 0-.4 0-.6l-.9-2.1c-.2-.5-.4-.5-.6-.5z"/></svg></span><span>WhatsApp</span></a>
<a class="os-net" data-net="linkedin" target="_blank" rel="noopener"><span class="os-ic"><svg viewBox="0 0 24 24"><path d="M4.98 3.5a2.5 2.5 0 1 1 0 5 2.5 2.5 0 0 1 0-5zM3 9h4v12H3zm7 0h3.8v1.7h.1c.5-1 1.8-2 3.7-2 4 0 4.7 2.6 4.7 6V21h-4v-5.5c0-1.3 0-3-1.8-3s-2.1 1.4-2.1 2.9V21H10z"/></svg></span><span>LinkedIn</span></a>
<a class="os-net" data-net="facebook" target="_blank" rel="noopener"><span class="os-ic"><svg viewBox="0 0 24 24"><path d="M13.5 22v-8h2.7l.4-3.2h-3.1V8.7c0-.9.3-1.6 1.6-1.6h1.7V4.2c-.3 0-1.3-.2-2.5-.2-2.5 0-4.2 1.5-4.2 4.3v2.5H7.3V14h2.8v8h3.4z"/></svg></span><span>Facebook</span></a>
<a class="os-net" data-net="x" target="_blank" rel="noopener"><span class="os-ic"><svg viewBox="0 0 24 24"><path d="M17.5 3h3.1l-6.8 7.8L21.8 21h-6.3l-4.9-6.4L5 21H1.9l7.3-8.3L1.5 3h6.4l4.4 5.9L17.5 3zm-1.1 16.2h1.7L6.6 4.7H4.8l11.6 14.5z"/></svg></span><span>X</span></a>
<a class="os-net" data-net="email"><span class="os-ic"><svg viewBox="0 0 24 24"><path d="M3 5h18a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1zm1 2.4V17h16V7.4l-8 5-8-5zM4.6 7l7.4 4.6L19.4 7H4.6z"/></svg></span><span>{LBL["email"]}</span></a>
<button class="os-net" data-net="copy"><span class="os-ic"><svg viewBox="0 0 24 24"><path d="M10.6 13.4a1 1 0 0 1 0-1.4l2.8-2.8a1 1 0 1 1 1.4 1.4L12 13.4a1 1 0 0 1-1.4 0zM7.8 17.7a3 3 0 0 1 0-4.2l2.1-2.1 1.4 1.4-2.1 2.1a1 1 0 1 0 1.4 1.4l2.1-2.1 1.4 1.4-2.1 2.1a3 3 0 0 1-4.2 0zm8.4-8.4l-1.4-1.4 2.1-2.1a3 3 0 1 1 4.2 4.2l-2.1 2.1-1.4-1.4 2.1-2.1a1 1 0 1 0-1.4-1.4l-2.1 2.1z"/></svg></span><span>{LBL["copy"]}</span></button>
</div>
<p id="os-hint" class="os-note" aria-live="polite"></p>
</div>
</div>

<div class="band" style="margin-top:64px;border-radius:14px;padding:44px 38px">
<div style="max-width:640px">
<div class="eyebrow">Newsletter</div>
<h2 class="sec-title" style="font-size:30px">Never miss a deadline</h2>
<p style="margin-bottom:22px">Get new grants, residencies, and open calls for art, XR &amp; impact in your
inbox, free, from the Tanit XR team. You'll also be first to hear how our heritage-preservation work is
going.</p>
{subscribe_form()}
<p style="font-size:13px;color:rgba(255,255,255,.6);margin-top:12px">No spam, opportunities and Tanit XR
news only. Also published on
<a href="https://www.linkedin.com/newsletters/art-xr-impact-opportunities-7370189407523454976/"
target="_blank" rel="noopener" style="color:var(--gold)">LinkedIn</a>.</p>
</div>
</div>

<div style="margin-top:26px;background:var(--cloud);border:1px solid var(--mist);border-radius:12px;padding:36px 34px">
<h2 class="sec-title" style="font-size:28px">Know an opportunity we should feature?</h2>
<p style="color:var(--gray);margin-bottom:6px">Send it our way, if it's a fit, it will appear on this board
and in the newsletter.</p>
<form class="nice" action="{FORM_ENDPOINT}" method="POST">
<input type="hidden" name="_subject" value="Opportunity submission, tanitxr.org">
<input type="hidden" name="_form" value="opportunity">
<input type="hidden" name="_captcha" value="true">
{thanks_next("opportunity")}
<input type="text" name="_honey" style="display:none">
<input type="text" name="url" class="hp" tabindex="-1" autocomplete="off" aria-hidden="true">
<input type="hidden" name="_t" value=""><input type="hidden" name="_js" value="">
<label class="req" for="oname">Opportunity name</label>
<input id="oname" name="opportunity" required>
<label class="req" for="olink">Link</label>
<input id="olink" name="link" type="url" placeholder="https://…" required>
<label for="odl">Deadline (if you know it)</label>
<input id="odl" name="deadline">
<label for="odesc">Who is it for / anything we should know</label>
<textarea id="odesc" name="details" style="min-height:90px"></textarea>
<label for="osub">Your name or email (optional, so we can credit or thank you)</label>
<input id="osub" name="submitted_by">
<button class="btn btn-gold" type="submit">Submit Opportunity</button>
</form>
</div>
</div></section>
<script>
// image paths in this data are site-root relative; resolve them beside the stylesheet,
// whose href the build has already rewritten to the right depth for this page
const ASSET=p=>p?new URL(String(p).replace(/^assets\\//,''),document.querySelector('link[href*="style.css"]').href).href:'';
const OPPS={json.dumps(data)};
const LBL={json.dumps(LBL, ensure_ascii=False)};
const RX={json.dumps(REACTIONS_ENDPOINT)};
let STATS={{}};
const board=document.getElementById('board');
const featBox=document.getElementById('featured');
const lsGet=k=>{{try{{return localStorage.getItem(k)}}catch(e){{return null}}}};
const lsSet=(k,v)=>{{try{{localStorage.setItem(k,v)}}catch(e){{}}}};
function track(type,id){{
  // GoatCounter first, so these exist even with the reactions server off (it always has been):
  // which calls people open, which they share and where, read by tools/analytics_report.py
  const M={{click:'opp_apply',share:'opp_share_open'}};
  if(window.tx){{ if(M[type]) tx(M[type],{{on:id}}); else if(type.indexOf('share-')===0) tx('opp_share',{{net:type.slice(6)}}); }}
  if(!RX)return;
  try{{navigator.sendBeacon(RX+'/track',new Blob([JSON.stringify({{type,id}})],{{type:'application/json'}}))}}catch(e){{}}
}}
const ev=(name,v)=>{{ if(window.tx) tx(name,v===undefined?undefined:{{on:String(v)}}); }};
// the share sheet: one for the page, filled per call. The note is editable, every link reads it live.
const OS=document.getElementById('opp-share');
function openShare(o){{
  const e=encodeURIComponent, cap=document.getElementById('os-caption'), hint=document.getElementById('os-hint');
  document.getElementById('os-title').textContent=o.title; cap.value=o.text; hint.textContent='';
  const note=()=>cap.value.trim();
  const nat=OS.querySelector('[data-net="native"]'); nat.hidden=!navigator.share;
  nat.onclick=async()=>{{ try{{await navigator.share({{title:o.title,text:note(),url:o.url}});}}catch(x){{}} }};
  // LinkedIn and Facebook drop any text a site sends (their rule, not ours), so the note goes to the
  // clipboard first and the post opens ready for a paste. Email links do nothing on a computer with no
  // mail app set up, which is most people on webmail, so email copies the note as well.
  const copyNote=async()=>{{ try{{await navigator.clipboard.writeText(note());return true;}}catch(x){{return false;}} }};
  const HINT={{linkedin:LBL.pastehint,facebook:LBL.pastehint,email:LBL.mailhint}};
  const link=(net,fn)=>{{ const a=OS.querySelector('[data-net="'+net+'"]'); a.href=fn();
    a.onclick=()=>{{ a.href=fn(); track('share-'+net,o.id);
      if(HINT[net]){{ copyNote().then(ok=>{{ hint.textContent=ok?HINT[net]:''; }}); }} else hint.textContent=LBL.opening; }}; }};
  link('whatsapp',()=>'https://wa.me/?text='+e(note()));
  link('linkedin',()=>'https://www.linkedin.com/sharing/share-offsite/?url='+e(o.url));
  link('facebook',()=>'https://www.facebook.com/sharer/sharer.php?u='+e(o.url)+'&quote='+e(note()));
  link('x',()=>'https://twitter.com/intent/tweet?text='+e(note().replace(o.url,'').trim())+'&url='+e(o.url));
  link('email',()=>'mailto:?subject='+e(o.title)+'&body='+e(note()));
  OS.querySelector('[data-net="copy"]').onclick=async()=>{{ try{{await navigator.clipboard.writeText(note());hint.textContent=LBL.copied;track('share-copy',o.id);}}catch(x){{}} }};
  OS.hidden=false; document.body.style.overflow='hidden';
  setTimeout(()=>{{ if(!matchMedia('(max-width:760px)').matches) cap.focus(); }},50);
}}
function closeShare(){{ OS.hidden=true; document.body.style.overflow=''; }}
document.getElementById('os-close').addEventListener('click',closeShare);
OS.addEventListener('click',e=>{{ if(e.target===OS) closeShare(); }});
document.addEventListener('keydown',e=>{{ if(e.key==='Escape'&&!OS.hidden) closeShare(); }});
function reactsHtml(o){{
  if(!RX||o._closed)return '';
  const s=STATS[o.id]||{{}};
  const mk=(type,label)=>{{
    const n=(s[type]||0)+(lsGet('rx:'+type+':'+o.id)?0:0);
    const on=lsGet('rx:'+type+':'+o.id)?' class="on"':'';
    return '<button'+on+' data-rx="'+type+'" data-id="'+o.id+'">'+label+(n?' · '+n:'')+'</button>';
  }};
  return '<div class="reacts">'+mk('thumbs',LBL.helpful)+mk('applied',LBL.applied)+'</div>';
}}
// a call stays open through the whole of its last day: the bare date means midnight at the START
// of that day, which marked every call closed on the very day people rush to apply
function parseDate(s){{if(!s)return null;const d=new Date(s);if(isNaN(d))return null;d.setHours(23,59,59,999);return d;}}
// whole calendar days left, 0 on the last day
function daysLeft(d,now){{const a=new Date(d),b=new Date(now);a.setHours(0,0,0,0);b.setHours(0,0,0,0);return Math.round((a-b)/864e5);}}
const F={{ty:new Set(),el:new Set(),md:new Set()}};
const ACT=document.getElementById('active');
document.querySelectorAll('.fdrop input[type=checkbox]').forEach(cb=>cb.addEventListener('change',()=>{{
  const set=F[cb.dataset.key]; cb.checked?set.add(cb.value):set.delete(cb.value);
  if(cb.checked) ev('opp_filter',cb.dataset.key+'-'+cb.value); render();
}}));
document.addEventListener('click',e=>{{ document.querySelectorAll('.fdrop[open]').forEach(d=>{{ if(!d.contains(e.target)) d.removeAttribute('open'); }});
  }});
document.querySelectorAll('.fdrop').forEach(d=>d.addEventListener('toggle',()=>{{ if(d.open) document.querySelectorAll('.fdrop[open]').forEach(o=>{{ if(o!==d) o.removeAttribute('open'); }}); }}));
function drawActive(){{
  const chips=[];
  for(const k of Object.keys(F)) for(const v of F[k]) chips.push('<span class="achip">'+v+'<button type="button" data-k="'+k+'" data-v="'+v+'" aria-label="Remove">×</button></span>');
  ACT.innerHTML=chips.join('')+(chips.length?'<button type="button" class="clearf" id="clearf">'+LBL.clear+'</button>':'');
    ACT.querySelectorAll('.achip button').forEach(b=>b.addEventListener('click',()=>{{
    F[b.dataset.k].delete(b.dataset.v); const cb=document.querySelector('.fdrop input[data-key="'+b.dataset.k+'"][value="'+b.dataset.v.replace(/"/g,'\\"')+'"]'); if(cb)cb.checked=false; render();
  }}));
  const c=document.getElementById('clearf'); if(c)c.addEventListener('click',()=>{{ Object.values(F).forEach(x=>x.clear()); document.querySelectorAll('.fdrop input').forEach(x=>x.checked=false); render(); }});
}}
function fillCounts(){{
  const now=new Date(); const open=OPPS.filter(o=>!(o.dt==='Closed'||(parseDate(o.dd)&&parseDate(o.dd)<now)));
  document.querySelectorAll('.fdrop .n').forEach(n=>{{
    const key=n.closest('.fdrop').dataset.key, v=n.dataset.n;
    const c=open.filter(o=>key==='el'?o.el.includes(v):o[key]===v).length; n.textContent='('+c+')';
  }});
}}
fillCounts();
let soonOnly=false;
document.getElementById('soon').addEventListener('click',e=>{{ soonOnly=!soonOnly; e.currentTarget.classList.toggle('on',soonOnly); if(soonOnly) ev('opp_filter','closing-this-week'); render(); }});
document.querySelectorAll('.qbtn').forEach(b=>b.addEventListener('click',()=>{{
  const v=b.dataset.q; F.el.has(v)?F.el.delete(v):(F.el.add(v),ev('opp_quick',v));
  const cb=document.querySelector('.fdrop input[data-key="el"][value="'+v+'"]'); if(cb)cb.checked=F.el.has(v);
  render();
}}));
let showAllClosed=false;
document.getElementById('moreclosed').addEventListener('click',()=>{{showAllClosed=!showAllClosed;if(showAllClosed)ev('opp_closed_list');render();if(!showAllClosed)document.getElementById('closedwrap').scrollIntoView({{behavior:'smooth',block:'start'}});}});
function render(){{
  // every word, in any order: "MIT reality hack" has to find "Reality Hack at MIT"
  const words=document.getElementById('q').value.toLowerCase().split(/\s+/).filter(Boolean);
  const ft=F.ty, fe=F.el, fm=F.md;
  const sort=document.getElementById('sort').value;
  const now=new Date();
  let list=OPPS.filter(o=>
    words.every(w=>(o.t+' '+o.d).toLowerCase().includes(w)) &&
    (!ft.size||ft.has(o.ty)) && (!fe.size||o.el.some(x=>fe.has(x))) && (!fm.size||fm.has(o.md)));
  if(soonOnly){{ list=list.filter(o=>{{const d=parseDate(o.dd);return d&&d>=now&&daysLeft(d,now)<=7;}}); }}
  list.forEach(o=>{{
    o._d=parseDate(o.dd);
    o._closed = !!(o.dt==='Closed' || (o._d && o._d < now));
  }});
  if(sort==='new'){{ list.sort((a,b)=>b.pub.localeCompare(a.pub)); }}
  else {{
    list.sort((a,b)=>{{
      if(a._closed!==b._closed) return a._closed?1:-1;
      if(a._d&&b._d) return a._d-b._d;
      if(a._d) return -1; if(b._d) return 1;
      return b.pub.localeCompare(a.pub);
    }});
  }}
  function dlOf(o){{
    if(o._closed)return [LBL.closed,'closed'];
    if(o._d){{
      const days=daysLeft(o._d,now);
      return [LBL.dl+o.dd+(days<=14?' · '+(days===0?LBL.today:days+(days===1?LBL.day:LBL.days)):''), days<=14?'soon':''];
    }}
    if(o.dt&&o.dt!=='Fixed')return [LBL.dl+(LBL.terms[o.dt]||o.dt),''];
    return [LBL.dl+LBL.det,''];
  }}
  function chipsOf(o){{
    return (o.tx?'<span class="chip feat">🏺 Tanit XR</span>':'')
      + [o.ty,o.md,o.rg||o.co].filter(Boolean).map(c=>'<span class="chip">'+c+'</span>').join('')
      + o.el.map(c=>'<span class="chip gold">'+c+'</span>').join('');
  }}
  // Ines, Oct 2026: a share button on every block, so a reader can pass it on, and every
  // pass-on carries the board, the newsletter and her name with it
  function shareHtml(o,dl){{
    if(o._closed)return '';
    const url=location.origin+location.pathname.replace(/opportunities\/?.*$/,'')+'o/'+o.id+'/?ref=share';
    const text=o.t+(dl?' · '+dl:'')+'\\n'+LBL.found+' '+url;
    const e=encodeURIComponent;
    return '<button type="button" class="shr" aria-label="'+LBL.share+'" title="'+LBL.share+'" data-id="'+o.id+'" data-text="'+e(text)+'" data-url="'+e(url)+'" data-t="'+e(o.t)+'">'+
      '<svg viewBox="0 0 24 24"><path d="M12 3l4 4h-3v8h-2V7H8l4-4zm-7 9h2v7h10v-7h2v9H5v-9z"/></svg></button>';
  }}
  function footOf(o,dl){{ const h=btnOf(o)+shareHtml(o,dl); return h?'<div class="opp-foot">'+h+'</div>':''; }}
  function btnOf(o){{
    if(!o.u||o._closed)return '';
    if(o.tx)return '<a class="btn btn-gold apply" data-id="'+o.id+'" style="padding:8px 20px;font-size:13.5px" href="'+o.u+'">'+LBL.vol+'</a>';
    return '<a class="btn btn-gold apply" data-id="'+o.id+'" style="padding:8px 20px;font-size:13.5px" href="'+o.u+'" target="_blank" rel="noopener">'+LBL.apply+'</a>';
  }}
  const feats=list.filter(o=>o.f&&!o._closed);
  let rest=list.filter(o=>!feats.includes(o));
  rest=[...rest.filter(o=>o.tx),...rest.filter(o=>!o.tx)];
  featBox.innerHTML=feats.map(o=>{{
    const [dl,cls]=dlOf(o);
    return '<div class="opp" id="opp-'+o.id+'"><div class="fx">'+
      '<div class="top"><span class="chip feat">'+LBL.feat+'</span>'+chipsOf(o)+'</div>'+
      '<h3>'+o.t+'</h3><div class="dl '+cls+'">'+dl+'</div>'+
      '<p class="desc">'+o.d+'</p>'+reactsHtml(o)+footOf(o,dl)+'</div>'+
      '<div class="fp" style="background-image:url('+ASSET(o.ph)+')"></div></div>';
  }}).join('');
  const card=(o,extra)=>{{
    const [dl,cls]=dlOf(o);
    const more=o.d.length>260?'<button class="more" type="button">'+LBL.more+'</button>':'';
    return '<div class="opp'+(o._closed?' closed':'')+(extra||'')+'" id="opp-'+o.id+'"><div class="top">'+chipsOf(o)+'</div>'+
      '<h3>'+o.t+'</h3><div class="dl '+cls+'">'+dl+'</div>'+
      '<p class="desc">'+o.d+'</p>'+more+reactsHtml(o)+footOf(o,o._closed?'':dl)+'</div>';
  }};
  const openList=rest.filter(o=>!o._closed), closedList=rest.filter(o=>o._closed);
  board.innerHTML=openList.map(o=>card(o)).join('')||(closedList.length?'':'<p style="color:var(--gray)">'+LBL.none+'</p>');
  const cw=document.getElementById('closedwrap'), cb=document.getElementById('closed'), mb=document.getElementById('moreclosed');
  if(closedList.length){{
    cw.hidden=false;
    cw.querySelector('.closed-h').textContent=LBL.closedh+' ('+closedList.length+')';
    cb.innerHTML=closedList.map((o,i)=>card(o,(i>=3&&!showAllClosed)?' hid':'')).join('');
    mb.hidden=closedList.length<=3;
    mb.textContent=showAllClosed?LBL.showless:LBL.showall.replace('{{n}}',closedList.length);
  }} else {{ cw.hidden=true; }}
  document.getElementById('count').textContent=openList.length+' '+LBL.open+' · '+closedList.length+' '+LBL.closedl;
  drawActive();
  document.querySelectorAll('.qbtn').forEach(b=>b.classList.toggle('on',F.el.has(b.dataset.q)));
  document.querySelectorAll('#board .more').forEach(b=>b.addEventListener('click',()=>{{
    const card=b.closest('.opp');card.classList.toggle('x');
    if(card.classList.contains('x')) ev('opp_more',card.id.replace(/^opp-/,''));
    b.textContent=card.classList.contains('x')?LBL.less:LBL.more;
  }}));
  document.querySelectorAll('.apply').forEach(a=>a.addEventListener('click',()=>track('click',a.dataset.id)));
  document.querySelectorAll('.shr').forEach(b=>b.addEventListener('click',()=>{{
    const d=decodeURIComponent; track('share',b.dataset.id);
    openShare({{id:b.dataset.id,title:d(b.dataset.t),text:d(b.dataset.text),url:d(b.dataset.url)}});
  }}));
  document.querySelectorAll('.reacts button').forEach(b=>b.addEventListener('click',()=>{{
    const type=b.dataset.rx,id=b.dataset.id;
    if(lsGet('rx:'+type+':'+id))return;
    lsSet('rx:'+type+':'+id,'1');
    track(type,id);
    b.classList.add('on');
    const s=STATS[id]=STATS[id]||{{}};s[type]=(s[type]||0)+1;
    b.textContent=(type==='thumbs'?LBL.helpful:LBL.applied)+' · '+s[type];
  }}));
}}
['q','sort'].forEach(id=>{{
  document.getElementById(id).addEventListener('input',render);
}});
// what people look for: the term once they stop typing, and separately the ones that found nothing,
// which is the list of calls readers wanted and the board did not have
let qTimer=0, qLast='';
document.getElementById('q').addEventListener('input',()=>{{
  clearTimeout(qTimer);
  qTimer=setTimeout(()=>{{
    const q=document.getElementById('q').value.trim().toLowerCase().slice(0,40);
    if(q.length<3||q===qLast)return; qLast=q;
    ev(board.querySelector('.opp')?'opp_search':'opp_search_empty',q);
  }},1800);
}});
document.getElementById('sort').addEventListener('change',e=>ev('opp_sort',e.target.value));
render();
// how far down the board people get, in cards actually on screen
(function(){{
  if(!('IntersectionObserver' in window))return;
  const seen=new Set(), marks=[6,12,24]; let sentAll=false;
  const io=new IntersectionObserver(es=>es.forEach(x=>{{
    if(!x.isIntersecting)return; seen.add(x.target.id); io.unobserve(x.target);
    while(marks.length&&seen.size>=marks[0]) ev('opp_depth',String(marks.shift())+'-cards');
    const total=board.querySelectorAll('.opp').length;
    if(!sentAll&&total>24&&seen.size>=total){{sentAll=true;ev('opp_depth','all');}}
  }}),{{threshold:.5}});
  const watch=()=>board.querySelectorAll('.opp').forEach(c=>io.observe(c));
  watch(); new MutationObserver(watch).observe(board,{{childList:true}});
}})();
// time spent reading the board, counting only while the tab is in front
(function(){{
  let t=0; const marks=[1,3,10];
  setInterval(()=>{{ if(document.visibilityState!=='visible')return; t+=15;
    if(marks.length&&t>=marks[0]*60) ev('opp_dwell',marks.shift()+'-min'); }},15000);
}})();
if(location.hash&&location.hash.startsWith('#opp-')){{
  try{{const el=document.querySelector(location.hash);
    ev('opp_landing',location.hash.slice(5));
    if(el){{el.scrollIntoView({{block:'center'}});el.style.boxShadow='0 0 0 3px var(--gold)';}}
  }}catch(e){{}}
}}
if(RX){{
  track('view','board');
  fetch(RX+'/stats').then(r=>r.json()).then(s=>{{STATS=s&&typeof s==='object'?s:{{}};render();}}).catch(()=>{{}});
}}
</script>"""
    body += event_corner()
    page("opportunities.html", "Art, XR & Impact Opportunities", body, active="opportunities.html",
         jsonld=opp_jsonld,
         desc="A free curated board of grants, residencies, fellowships, open calls and events for artists, "
              "XR creators, educators, students and changemakers. Updated regularly by Tanit XR, and sent free by email.")
    _share_cards(data, _deadline, _past, LBL)


def _share_cards(data, deadline_of, past, lbl):
    """tanitxr.org/o/<call>/ : what a shared call links to. LinkedIn and Facebook build their preview
    card from the page's tags and ignore any text sent with the link, so each call gets a page whose
    card reads its title, its deadline and the board line. People are sent straight to the card on
    the board, with the ref kept so GoatCounter still shows the visit as a share."""
    lang_dir = os.path.join(DOCS, LANG_DIRS[LANG]) if LANG_DIRS[LANG] else DOCS
    out = os.path.join(lang_dir, "o")
    os.makedirs(out, exist_ok=True)
    try:
        board_html = open(os.path.join(lang_dir, "opportunities", "index.html"), encoding="utf-8").read()
        og_img = re.search(r'og:image" content="([^"]+)', board_html).group(1)
    except Exception:
        og_img = ""
    keep = set()
    line = lbl["found"].rstrip(" :：")
    for r in data:
        # closed calls keep their page too: someone may have shared it, and the card is still on the board
        slug = r["id"]
        keep.add(slug)
        d = os.path.join(out, slug)
        os.makedirs(d, exist_ok=True)
        title = htmod.escape(r["t"])
        desc = htmod.escape(re.sub(r"\b0(\d)\b", r"\1", f"{deadline_of(r)}. {line}."))
        canon = f"https://{CUSTOM_DOMAIN or 'tanitxr.org'}/{LANG_DIRS[LANG]}o/{slug}/"
        target = f"../../opportunities/?ref=share#opp-{slug}"
        with open(os.path.join(d, "index.html"), "w", encoding="utf-8") as f:
            f.write(f"""<!doctype html><html lang="{LANG}"{' dir="rtl"' if LANG == 'ar' else ''}><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<title>{title} · Tanit XR</title>
<meta name="description" content="{desc}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="Tanit XR">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{desc}">
<meta property="og:url" content="{canon}">
<meta property="og:image" content="{og_img}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{title}">
<meta name="twitter:description" content="{desc}">
<meta name="twitter:image" content="{og_img}">
<script>
var q=new URLSearchParams(location.search), ref=(q.get('ref')||'share').replace(/[^A-Za-z0-9_-]/g,'').slice(0,30)||'share';
location.replace({json.dumps(target)}.replace('ref=share','ref='+ref));
</script>
<noscript><meta http-equiv="refresh" content="0;url={target}"></noscript>
</head><body><p><a href="{target}">{title}</a></p></body></html>""")
    # never delete one: a link shared months ago should still land on the board


def build_go_links():
    """tanitxr.org/go/<call>?ref=nl21 counts a click on a newsletter item, then forwards to the
    organiser. Newsletter items used to link straight out, so nobody could tell which ones readers
    opened. One page per call that has an apply link, closed ones included so old editions still
    work, and the link follows the board: fix a URL in the data and every past edition is fixed."""
    gc = (ANALYTICS.get("goatcounter_code") or "").strip()
    out = os.path.join(DOCS, "go")
    os.makedirs(out, exist_ok=True)
    rows = [(o["slug"], o["title"], o["url"]) for o in OPPS if o.get("url")]
    rows.append(("volunteer-with-tanit-xr", "Volunteer with Tanit XR", f"https://{CUSTOM_DOMAIN or 'tanitxr.org'}/volunteer/"))
    rows.append(("opportunities", "Tanit XR opportunities board", f"https://{CUSTOM_DOMAIN or 'tanitxr.org'}/opportunities/"))
    keep = set()
    for slug, title, url in rows:
        if not re.match(r"^https?://", url or ""):
            continue
        keep.add(slug)
        d = os.path.join(out, slug)
        os.makedirs(d, exist_ok=True)
        t = htmod.escape(title)
        u = htmod.escape(url, quote=True)
        counter = ("" if not gc else
                   f'<script data-goatcounter="https://{gc}.goatcounter.com/count" async src="//gc.zgo.at/count.js" '
                   'data-goatcounter-settings=\'{"no_onload":true}\' onload="hit()" onerror="go()"></script>')
        with open(os.path.join(d, "index.html"), "w", encoding="utf-8") as f:
            f.write(f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<title>{t} · Tanit XR</title>
<link rel="canonical" href="{u}">
<script>
var U={json.dumps(url)}, S={json.dumps(slug)}, T={json.dumps(title)}, done=false;
function go(){{ if(!done){{ done=true; location.replace(U); }} }}
function hit(){{
  try{{ var r=(new URLSearchParams(location.search).get('ref')||'direct').toLowerCase().replace(/[^a-z0-9-]/g,'').slice(0,30)||'direct';
    goatcounter.count({{path:'go/'+r+'/'+S, title:T, event:true}}); }}catch(e){{}}
  setTimeout(go,80);
}}
setTimeout(go,1200);
</script>
{counter}
<noscript><meta http-equiv="refresh" content="0;url={u}"></noscript>
<style>body{{font:16px/1.5 system-ui,sans-serif;color:#111518;display:grid;place-items:center;min-height:90vh;margin:0}}a{{color:#8a6200}}</style>
</head><body><p>Opening <a href="{u}">{t}</a></p></body></html>""")
    # pages for calls that have left the data are kept on purpose: a sent newsletter links to them forever
    print(f"  {len(keep)} newsletter click links written to go/")


def build_volunteer():
    faqs = [
        ("How do I join?",
         f"Fill in the <a href='{VOLUNTEER_FORM_URL}' target='_blank' rel='noopener'>volunteer form</a> and "
         "tell us what you enjoy doing. Someone from the team writes back, adds you to Slack, and you meet "
         "everyone on the next Thursday call. That is the whole process."),
        ("Do I need to know 3D, or archaeology?",
         "No. Our first scans were made with a phone by someone who had never scanned anything. People here "
         "write, design, research, teach, translate, organise trips, model objects, clean up scans, apply for "
         "grants and run our social media. If you are curious about Tunisia's history, there is a place for you."),
        ("Can I volunteer remotely?",
         "Yes. Only the field trips in Tunisia are in person. Cleaning up scans, 3D modelling, XR development, research, writing, translation and design all happen online, and the weekly call is on Zoom."),
        ("I know Blender or photogrammetry. What would I do?",
         "Take a raw phone scan and make it ready for the web, AR and VR: clean the mesh, reduce the polygon count and fix the textures. Or model a heritage object by hand for the virtual museum. Your name goes on every model you work on."),
        ("Is it paid?",
         "Not yet. Everyone at Tanit XR is a volunteer, including the founders, and most costs so far have come "
         "out of our own pockets. We will never ask volunteers to work so that someone else earns; when funding "
         "arrives, the first people we want to pay are the volunteers on the ground in Tunisia."),
        ("How much time does it take?",
         "As much as you can give. Tasks are small and self-contained: one scan to clean up, one object to "
         "research, one article to write. Some people come to the Thursday call every week, some appear once a "
         "month. You set the pace and you can pause whenever life gets busy."),
        ("How do you work together?",
         "Mostly on Slack, across four continents and as many time zones. Once a week we meet on a call, "
         "Thursdays at 12 pm Eastern, 5 pm in Tunisia, to look at new scans, learn the history behind them and "
         "help each other with whatever is stuck. Julia records a short history lesson each week for anyone who "
         "cannot make it."),
        ("What do I get out of it?",
         "Your work is credited to you, on your own page here and on every model you touch. You learn "
         "photogrammetry, 3D and XR by doing them on real heritage. Students get portfolio reviews, mock "
         "interviews and mentoring from people working in the field. And you become part of a community that "
         "genuinely likes each other."),
        ("I run an organisation. Can we work with you?",
         "Please write. We work with universities, museums, mapping communities and nonprofits, in Tunisia and "
         "beyond. The Unique Mappers in Nigeria are the first community bringing the model to a second country. "
         f"Reach us at <a href='mailto:{EMAIL}'>{EMAIL}</a>."),
    ]
    faq_html = "".join(
        f"<details><summary>{q}</summary><div class='a'>{a}</div></details>" for q, a in faqs)
    body = f"""
{page_hero("Volunteer", "Volunteer", bg="sv-IMG_8547.jpg", pos="center 22%")}
{scan_day_block()}
{reels_block()}
<section class="pad"><div class="wrap" style="max-width:880px">
<div class="center">
{art_spot("alyssa-illustration-3.png", "Two hands holding a phone that shows the Draped Statue of Byrsa Hill in augmented reality")}
<h2 class="sec-title">Want to join our team of volunteers?</h2>
<p class="sec-sub">Tanit XR is a small volunteer nonprofit that preserves endangered heritage with 3D scanning and photogrammetry. You can help from anywhere: scan with your phone, clean up and optimize 3D models in Blender, build for AR and VR, or research, write, translate and design.</p>
<p class="sec-sub">Fill out our volunteer interest form and we will connect with you about available
opportunities.</p>
<a class="btn btn-gold" href="{VOLUNTEER_FORM_URL}" target="_blank" rel="noopener">Volunteer Interest Form</a>
&nbsp; <a class="btn btn-line" href="scanning-guide.html">Read the Scanning Guide</a>
</div>
<figure class="infographic"><img src="{img('Volunteer-Page-English-2.png', 1600, as_jpeg=False)}"
alt="Tanit XR, Volunteer to help protect global heritage. Cultural memory powered by volunteers and digital technology." loading="lazy"></figure>
<div class="center" style="margin-top:80px"><div class="eyebrow">🏺 What our volunteers create</div>
<h2 class="sec-title">From a phone scan to a museum-ready model</h2>
<p class="sec-sub">Volunteers scan sites on the ground, optimize models for VR, write articles, and model heritage
objects by hand, like these.</p></div>
<div class="cards" style="grid-template-columns:repeat(auto-fill,minmax(240px,1fr))">{volunteer_made_cards(3)}</div>
<p class="center" style="margin-top:26px"><a class="btn btn-line" href="archive.html#volunteer-made">See all {len(MADE_ALL)} volunteer-made models</a></p>
<div class="quote" style="max-width:680px;margin:70px auto 0"><p>“TanitXR has been a haven for volunteers looking to flex the skills they don’t get time for in their day jobs or learn new ones.”</p><b><a href="team/julia-moreno-molen.html">Julia Moreno-Molen</a></b><span class="qrole">Project manager and volunteer coordinator</span></div>
<h2 class="sec-title" style="margin-top:70px">Frequently Asked Questions</h2>
<div class="faq" style="margin-top:28px">{faq_html}</div>
{_guide_link()}
</div></section>
<section class="band pad"><div class="wrap center">
<div class="eyebrow">Become a volunteer</div>
<h2 class="sec-title">Come and help us keep Tunisia’s history</h2>
<p class="sec-sub" style="color:rgba(255,255,255,.82)">Everything on this site was made by volunteers, on
Thursday calls and weekend field trips. Whatever time you have, there is a piece of this that is yours to
do.</p>
<a class="btn btn-gold" href="{VOLUNTEER_FORM_URL}" target="_blank" rel="noopener">Volunteer</a>
</div></section>"""
    page("volunteer.html", "Volunteer", body, head_title="Volunteer in 3D heritage preservation, from anywhere",
         desc="Volunteer with Tanit XR, a small nonprofit preserving endangered heritage in 3D. Remote roles in 3D scanning, photogrammetry, Blender model cleanup, XR development, research, writing, translation and design. No experience needed.",
         jsonld=[{"@context": "https://schema.org", "@type": "FAQPage",
                  "mainEntity": [{"@type": "Question", "name": _q,
                                  "acceptedAnswer": {"@type": "Answer", "text": re.sub(r"<[^>]+>", "", _a)}}
                                 for _q, _a in faqs]}])


def _guide_protect(text):
    """On the French and Arabic pages the string table would rewrite English proper nouns
    ('Open Heritage 3D', 'Scan the World'). Writing each word's first letter as an entity keeps
    the name out of the table's reach and looks the same to a reader."""
    if LANG == "en":
        return text
    import heritage_guide as G
    for name in sorted(G.PROPER, key=len, reverse=True):
        safe = re.sub(r"(?<![A-Za-z&#0-9])([A-Za-z])", lambda m: f"&#{ord(m.group(1))};", name)
        text = text.replace(name, safe)
    return text


def build_heritage_guide():
    """'Where to volunteer in digital heritage': the question people put to a search engine or an
    assistant, answered generously, with us as one entry among the others. The data and all three
    languages are in heritage_guide.py."""
    import heritage_guide as G
    L = LANG
    t = lambda d: d[L]
    blocks, ld_items = [], []
    for sec in G.SECTIONS:
        rows = []
        for it in sec["items"]:
            ext = "" if it.get("own") else ' target="_blank" rel="noopener"'
            sub_ = f' <span class="wtv-sub">{it["sub"]}</span>' if it.get("sub") else ""
            rows.append(
                f'<article class="wtv-item{" wtv-own" if it.get("own") else ""}">'
                f'<h3><a href="{it["url"]}"{ext}>{it["name"]}</a>{sub_}</h3>'
                f'<p>{t(it["p"])}</p>'
                f'<dl class="wtv-facts"><dt>{t(G.T["where"])}</dt><dd>{t(it["where"])}</dd>'
                f'<dt>{t(G.T["when"])}</dt><dd>{t(it["when"])}</dd></dl>'
                f'<a class="wtv-go" href="{it["url"]}"{ext}>{t(G.T["start"])} {"←" if L == "ar" else "→"}</a></article>')
            ld_items.append({"@type": "ListItem", "position": len(ld_items) + 1, "name": it["name"],
                             "url": (SITE_URL + "volunteer/") if it.get("own") else it["url"]})
        blocks.append(f'<h2 class="wtv-h">{t(sec["h"])}</h2><div class="wtv-list">{"".join(rows)}</div>')
    choose = "".join(f"<li>{t(c)}</li>" for c in G.T["choose"])
    body = f"""
{page_hero(t(G.T["title"]), f'<a href="volunteer.html">{t(G.T["crumb"])}</a> &nbsp;›&nbsp; {t(G.T["title"])}', bg="sv-IMG_8547.jpg", pos="center 22%")}
<style>
.wtv-lead{{font-size:19px;line-height:1.6;margin:0 0 14px}}
.wtv-h{{font-size:clamp(24px,3vw,32px);margin:56px 0 18px}}
.wtv-list{{display:grid;gap:18px}}
.wtv-item{{background:#fff;border:1px solid var(--mist);border-radius:10px;padding:22px 24px}}
.wtv-item.wtv-own{{border-color:var(--gold);box-shadow:0 0 0 1px var(--gold) inset}}
.wtv-item h3{{font-size:21px;margin:0 0 8px}}
.wtv-item h3 a{{color:inherit;text-decoration:none}}
.wtv-item h3 a:hover{{color:var(--gold-text)}}
.wtv-sub{{font-family:var(--sans);font-size:14px;color:var(--gray);font-weight:400}}
.wtv-item p{{margin:0 0 14px;color:var(--ink)}}
.wtv-facts{{display:grid;grid-template-columns:max-content 1fr;gap:4px 14px;margin:0 0 14px;font-size:15px}}
.wtv-facts dt{{color:var(--gray)}}
.wtv-facts dd{{margin:0;font-weight:500}}
.wtv-go{{color:var(--gold-text);font-weight:700;text-decoration:none}}
.wtv-go:hover{{text-decoration:underline}}
.wtv-choose{{margin:0;padding-inline-start:22px;display:grid;gap:8px}}
.wtv-note{{color:var(--gray);margin-top:34px}}
</style>
<section class="pad"><div class="wrap" style="max-width:820px">
<p class="wtv-lead">{t(G.T["intro1"])}</p>
<p>{t(G.T["intro2"]).format(date=G.CHECKED[L])}</p>
{"".join(blocks)}
<h2 class="wtv-h">{t(G.T["choose_h"])}</h2>
<ul class="wtv-choose">{choose}</ul>
<p class="wtv-note">{t(G.T["missed"])} <a href="mailto:{EMAIL}" style="color:var(--gold-text)">{EMAIL}</a>.</p>
</div></section>
<section class="band pad"><div class="wrap center">
<div class="eyebrow">{t(G.T["cta_eyebrow"])}</div>
<h2 class="sec-title">{t(G.T["cta_h"])}</h2>
<p class="sec-sub" style="color:rgba(255,255,255,.82)">{t(G.T["cta_p"])}</p>
<a class="btn btn-gold" href="volunteer.html">{t(G.T["cta_btn"])}</a>
</div></section>"""
    page("volunteer-in-digital-heritage.html", t(G.T["title"]), _guide_protect(body), active="volunteer.html",
         desc=_guide_protect(t(G.T["desc"])) if L != "en" else t(G.T["desc"]),
         jsonld=[{"@context": "https://schema.org", "@type": "ItemList",
                  "name": G.T["title"]["en"], "numberOfItems": len(ld_items), "itemListElement": ld_items}])


def _guide_link():
    """One line on the Volunteer page that sends the undecided to the guide."""
    import heritage_guide as G
    return (f'<p class="center" style="margin-top:34px;color:var(--gray)">{G.T["from_volunteer"][LANG]} '
            f'<a href="volunteer-in-digital-heritage.html" style="color:var(--gold-text);font-weight:700">'
            f'{G.T["from_volunteer_link"][LANG]}</a>.</p>')


def build_create_profile():
    body = f"""
{page_hero("Create Your Profile", '<a href="volunteer.html">Volunteer</a> &nbsp;›&nbsp; Create Your Profile', bg="sv-IMG_8034.jpg")}
<section class="pad"><div class="wrap" style="max-width:760px">
<div class="notice" style="margin:0 0 22px"><b>For accepted Tanit XR volunteers only.</b> Not a volunteer yet? Start with the
<a href="volunteer.html" style="color:var(--gold-text)">volunteer interest form</a>, profiles are created after you join.</div>
<p class="sec-sub" style="margin:0 0 8px">Already volunteering with Tanit XR? Submit your profile and, once
approved by the team, it will appear on our <a href="team.html" style="color:var(--gold-text)">Our People</a>
page.</p>
<form class="nice" action="{PROFILE_ENDPOINT}" method="POST">
<input type="hidden" name="_subject" value="New volunteer profile submission, tanitxr.org">
<input type="hidden" name="_form" value="profile">
<input type="hidden" name="_captcha" value="true">
{thanks_next("profile")}
<input type="hidden" name="_template" value="table">
<input type="text" name="_honey" style="display:none">
<input type="text" name="url" class="hp" tabindex="-1" autocomplete="off" aria-hidden="true">
<input type="hidden" name="_t" value=""><input type="hidden" name="_js" value="">
<label class="req" for="pname">Your Name</label>
<input id="pname" name="name" required>
<label class="req" for="prole">Your Role / What you do</label>
<input id="prole" name="role" placeholder="e.g. 3D Generalist, XR Developer, Researcher" required>
<label class="req" for="pbio">Short Bio</label>
<textarea id="pbio" name="bio" placeholder="A few sentences about you and what you do with Tanit XR." required></textarea>
<label for="pphoto">Photo (link)</label>
<input id="pphoto" name="photo_url" type="url" placeholder="Link to a headshot (Google Drive, Dropbox, LinkedIn photo…)">
<div class="hint">Or simply reply with a photo attached when we email you back.</div>
<div class="hint" style="margin-top:22px"><b>Links, all optional.</b> Only the ones you add appear on your profile, as icons.</div>
<label for="plink1">LinkedIn</label>
<input id="plink1" name="linkedin" type="url" placeholder="https://www.linkedin.com/in/…">
<label for="plink2">Instagram</label>
<input id="plink2" name="instagram" type="url" placeholder="https://www.instagram.com/…">
<label for="plink3">Website / Portfolio</label>
<input id="plink3" name="website" type="url">
<label for="plink4">GitHub</label>
<input id="plink4" name="github" type="url" placeholder="https://github.com/…">
<label for="plink5">Sketchfab</label>
<input id="plink5" name="sketchfab" type="url" placeholder="https://sketchfab.com/…">
<label for="plink6">Other (YouTube, X, Behance…)</label>
<input id="plink6" name="other_link" type="url">
<label for="pshowmail">Show a public email icon on your profile? (optional)</label>
<input id="pshowmail" name="public_email" type="email" placeholder="Leave empty to keep your email private">
<label class="req" for="pemail">Email</label>
<input id="pemail" name="email" type="email" required>
<div class="hint">Used only to contact you about your profile, it is not published.</div>
<button class="btn btn-gold" type="submit">Submit Profile</button>
</form>
</div></section>"""
    page("create-profile.html", "Create Your Profile", body, active="volunteer.html",
         desc="Already volunteering with Tanit XR? Send your profile and, once the team approves it, your page appears under Our People with every scan, model and article credited to you.")


def build_scanning_guide():
    """The scanning guide, word for word from the document Rachel and Bety maintain.

    The document runs to several thousand words, which nobody reads on a phone in a
    courtyard. Nothing here is rewritten or shortened: the text is split across tabs so a
    volunteer can reach the part they need, and every panel is in the HTML whether or not
    the tabs are working, so a search engine, an assistant, a printout and a browser with
    no JavaScript all get the whole guide."""
    tabs = [
        ("ethics", term("Ethics")),
        ("what", term("What to scan")),
        ("setup", term("Set up the app")),
        ("scan", term("Scan it")),
        ("process", term("Process and send")),
        ("tips", term("Tips and support")),
        ("consent", term("Sign the consent form")),
    ]
    nav = "".join(
        f'<button type="button" class="gtab" role="tab" id="t-{k}" aria-controls="p-{k}" '
        f'aria-selected="{"true" if i == 0 else "false"}">{esc(label)}</button>'
        for i, (k, label) in enumerate(tabs))

    ethics = f"""
<h2>Our Ethical Commitments</h2>
<p>As a TanitXR Heritage Scout, you are part of a global community that is dedicated to upholding the
highest standards in ethical digital heritage. Our core pillars are:</p>
<ul>
<li><b>People and communities first.</b> We document heritage with communities, not just about them. The
people who hold, use, and remember a place or object have the first and final say in how it is documented
and shared.</li>
<li><b>Consent where it counts.</b> For publicly visible heritage — building exteriors, monuments,
facades, ruins, and public art — public visibility is generally a sound basis to document, subject to
local rules and any permit requirements. For living or community heritage we seek free, prior, and informed
consent from the relevant owners, caretakers, or cultural authorities first. This process requires the
involvement of the TanitXR Leadership Team.</li>
<li><b>Community authority and data sovereignty.</b> Communities decide whether their heritage is scanned,
what is captured, and whether the result is shared openly, shared conditionally, or kept restricted. This
authority continues after the scan is made.</li>
<li><b>Do no harm.</b> We do not scan sacred, ceremonial, funerary, or human remains, private interiors, or
objects of contested or unclear ownership without explicit authorization from the right people.</li>
<li><b>Transparency and authenticity.</b> We always document where a scan came from, and how it was
made.</li>
<li><b>Reciprocity and benefit.</b> Documentation should benefit the community whose heritage it is, for
example, by offering them a copy of the scan and crediting the knowledge holders who made it possible.</li>
<li><b>Legal compliance.</b> We respect national and local heritage laws, protected-site designations, and
permit requirements. When a permit is required, we obtain it before scanning.</li>
</ul>
<p class="gnote"><b><a href="#consent" data-go="consent">Click here</a> to sign our Ethical Scanning consent
form before conducting your first scan.</b></p>"""

    what = f"""
<h2>Digitizing Tangible Heritage (Objects and Sites)</h2>
<p>Note: Many cultural heritage sites and points of interest are protected and managed by governmental
organizations. To digitize sites within these areas, formal permission is required.</p>
<p><b>TanitXR is digitizing heritage sites or archaeological features that are plainly visible in public
places. This includes what you can see from streets and public plazas.</b></p>
<p>Not sure where to start? Look for objects, places, and details that carry cultural, historical, artistic,
or community meaning. These sites are all around you!</p>
<p>Good things to scan include:</p>
<ul>
<li><b>Architecture and ruins</b> — doors, arches, columns, facades, walls, courtyards, monuments, and
the exterior of historic homes</li>
<li><b>Objects and artifacts</b> — pottery, tools, carvings, statues, tiles, textiles, inscriptions, and
household items</li>
<li><b>Small details</b> — patterns, textures, symbols, damage, repairs, maker's marks, or decorative
elements</li>
<li><b>Everyday heritage</b> — bakeries, workshops, markets, gathering places, family heirlooms, gardens,
and community spaces</li>
<li><b>At-risk heritage</b> — places or objects threatened by weather, neglect, development, conflict,
theft, or loss of memory</li>
</ul>
<p>What not to scan:</p>
<ul>
<li>Shiny or reflective textures (difficult for scanner to pick up)</li>
<li>Moveable objects (like textiles or tapestries that are blowing in the wind)</li>
<li>Busy areas (pedestrian and vehicle traffic can add noise to your scan and complicate processing)</li>
</ul>
<h2>Digitizing Intangible Heritage (Stories and Practices)</h2>
<p>Some heritage is not just a building or object. It lives in stories, songs, rituals, recipes, crafts,
dances, languages, memories, and everyday practices. This is called intangible heritage.</p>
<p>You cannot always 3D scan intangible heritage directly, but you can document the objects, spaces, and
people connected to it.</p>
<p>Examples:</p>
<ul>
<li>A traditional bread recipe → scan the oven, tools, table, or bakery space</li>
<li>A weaving practice → scan the loom, textile patterns, tools, or finished pieces</li>
<li>A disappearing craft → scan the tools, workshop, materials, and finished work</li>
<li>A family story → scan the home, courtyard, photograph, object, or place connected to the memory.
Proceed with caution, as homes are private spaces and family memories are personal. Record them only with
documented consent, and respect any limits that families set on how their story, home, and belongings are
shared.</li>
<li>A festival or ritual → scan decorations, costumes, instruments, gathering spaces, or symbolic objects.
Proceed with caution, as working on ceremonies, sacred practices and objects may be restricted or require
additional permissions.</li>
</ul>
<p>When documenting intangible heritage, include context with your upload:</p>
<ul>
<li>What is this tradition, story, or practice called?</li>
<li>Who practices it?</li>
<li>Where does it happen?</li>
<li>How did you learn about it?</li>
<li>Why does it matter?</li>
<li>Is there a story, memory, or quote that should go with the scan?</li>
</ul>"""

    setup = f"""
<h2>Getting Started</h2>
<p><b>App:</b> Download Scaniverse (free, by Niantic Spatial, Inc.) from the
<a href="https://apps.apple.com/us/app/scaniverse-3d-scanner/id1541433223" target="_blank" rel="noopener">iOS
App Store</a> or <a href="https://play.google.com/store/apps/details?id=com.nianticlabs.scaniverse"
target="_blank" rel="noopener">Google Play</a>.</p>
<p><b>Goal:</b> Create detailed 3D scans of historical landmarks, ruins, pottery, architecture, and cultural
artifacts for a global digital heritage archive.</p>
<h3>Minimum System Requirements</h3>
<p><b>iOS (iPhone / iPad)</b></p>
<ul>
<li>iOS 16.6 or later</li>
<li>A device with the A12 Bionic chip or later:
<ul>
<li>iPhone XR / XS / XS Max or newer</li>
<li>iPhone SE (2nd or 3rd generation)</li>
<li>iPad (8th gen+), iPad Air (4th gen+), iPad Mini (5th gen+), iPad Pro 11" (all), iPad Pro 12.9" (3rd
gen+)</li>
</ul>
</li>
<li>Newer iPhones scan faster and more accurately, but any supported device works.</li>
</ul>
<p><b>Android</b></p>
<ul>
<li>Android 7.0 (Nougat) or later</li>
<li>At least 4 GB of RAM</li>
<li>ARCore with Depth API support</li>
<li>On Android, Scaniverse builds 3D models from camera footage (photogrammetry). Scans work well but take
longer to process than on modern iPhones.</li>
</ul>
<h3>First Launch: Choose "Classic"</h3>
<p>When you first open Scaniverse, you'll see a <b>"Choose your experience"</b> screen with two options:
<b>New</b> and <b>Classic</b>.</p>
<ul>
<li><b>Select "Classic."</b> This is the experience Tanit XR uses — it processes scans on your phone,
supports Mesh mode, and lets you export FBX files directly from the app.</li>
<li>The "New" experience requires creating an account and is designed for teams using Niantic's cloud-based
Sites workflow, which uses a monthly credit system. We are not using it at this time.</li>
<li><b>No account needed in Classic mode.</b> If the app asks you to sign in or create an account, just tap
<b>"Skip for now"</b> — you can scan, process, and export without one.</li>
<li>If you accidentally chose "New," you can switch back: go to <b>Library → Settings</b> and select the
Classic experience.</li>
</ul>"""

    scan = f"""
<h2>Step-by-Step Scanning Instructions</h2>
<ol class="gsteps">
<li><h3>Open Scaniverse (Classic experience)</h3>
<ul>
<li>Tap the <b>"+"</b> button to start a new scan.</li>
<li>Choose <b>"Mesh"</b> (not "Splat") — this is what we need for Tanit XR.</li>
<li>Select the size of your object:
<ul>
<li><b>Small Object</b> – pottery, carvings, statues</li>
<li><b>Medium Object</b> – doors, columns, mosaics</li>
<li><b>Large Area</b> – facades, walls, monuments</li>
</ul>
</li>
<li>The app automatically uses the best scanning method for your device — no extra setup needed on iOS or
Android.</li>
</ul>
</li>
<li><h3>Begin the Scan</h3>
<ul>
<li>Point the camera at the object, then <b>tap</b> the record button to start — no need to hold it down.
Tap again when you're finished.</li>
<li><b>Only seeing red lines on screen?</b> Check that the lighting is good, then point the camera directly
at the object <i>before</i> tapping the record button. As you scan, some areas of your scene will have
diagonal red lines and others will not — the red-lined areas are the parts you haven't captured yet, so
keep moving until they're gone.</li>
<li>Move slowly around the object while recording a video. keep the camera slowly moving at all times; don't
pause or go too fast, as the camera can get disoriented</li>
<li>Get multiple angles: walk around, crouch down, raise your phone, etc.</li>
<li>Avoid fast movements and make sure to capture all sides.</li>
<li>scans can be completed indoors or outdoors. The most important thing is even lighting (lack of shadows
or bright lights).</li>
<li>Pedestrian traffic and/or moveable objects in the area should also be avoided. Aim to capture objects
with a fixed shape.</li>
<li>In bright sun, try to scan in partial shade or overcast light.</li>
<li>Aim for <b>1–3 minutes of scanning</b> — longer scans can actually reduce quality.</li>
<li>As you scan, blurry areas on screen show where you still need coverage. Keep moving until the whole
object looks sharp.</li>
<li><b>Android users:</b> capture extra overlapping angles and passes. Android relies entirely on camera
footage to build the 3D model, so thorough coverage and good, even light matter even more.</li>
</ul>
</li>
<li><h3>Save Without Processing (Important!)</h3>
<ul>
<li>When you are done scanning, tap <b>Area</b> or <b>Detail</b> to process the scan immediately, or
<b>Save Draft</b> to process later.</li>
<li><b>Note:</b> processing your data can drain your battery, so you may want to save your captures and then
process them later with your phone plugged in to a power source. This is especially true on Android, where
processing takes longer than on modern iPhones.</li>
<li>We recommend processing your scan with the <b>Detail</b> setting, which can take several minutes.</li>
</ul>
</li>
</ol>"""

    process = f"""
<h2>Processing and Exporting</h2>
<ol class="gsteps" start="4">
<li><h3>Back at Home: Process Your Scan</h3>
<ul>
<li>Open the Scaniverse <b>Library</b> (bottom menu).</li>
<li>Tap your saved scan.</li>
<li>Tap the name and give it a clear title (e.g., "Ksar Ouled Soltane – Main Door").</li>
<li>Tap <b>"Process"</b> and choose the <b>Detail</b> setting, then wait for the app to complete the 3D
model.</li>
<li>Keep Scaniverse open in the foreground while it processes. On high-end Android phones this typically
takes a few minutes per scan; older devices may take longer.</li>
</ul>
</li>
<li><h3>Export the Model</h3>
<ul>
<li>Once processed, tap <b>"Share" &gt; "Export Model."</b></li>
<li>Select <b>FBX</b> format.</li>
<li>Keep textures enabled.</li>
<li>Name it <b>"Scan Title_Location"</b></li>
</ul>
</li>
<li><h3>Share Your Model</h3>
<p>Upload your file, below, and then email description and other details to
<a href="mailto:{EMAIL}">{EMAIL}</a></p>
<p><a class="btn" href="drop.html">{term("Send us your model")}</a></p>
</li>
</ol>"""

    tips = f"""
<h2>✅ Tips for Great Scans</h2>
<ul>
<li>Scan slowly and steadily</li>
<li>Spend 1–3 minutes per scan — longer can reduce quality</li>
<li>Avoid people or shadows in your scan</li>
<li>Focus on texture and angles — walk around the object fully</li>
<li>Watch for blurry areas on screen and re-scan them until they sharpen</li>
<li>Natural daylight is good, but harsh sun causes glare – avoid scanning at noon</li>
<li>Charge your phone before heading out — scanning and processing use a lot of battery</li>
<li>Keep Scaniverse open while your scan is processing</li>
</ul>
<h2>ℹ️ Support</h2>
<ul>
<li>Scaniverse FAQ: <a href="https://www.nianticspatial.com/faq/scaniverse" target="_blank"
rel="noopener">https://www.nianticspatial.com/faq/scaniverse</a></li>
<li>Personal account FAQ (Classic app help): <a href="https://www.nianticspatial.com/en/faq/scaniverse-personal"
target="_blank" rel="noopener">https://www.nianticspatial.com/en/faq/scaniverse-personal</a></li>
<li>TanitXR Support: email <a href="mailto:{EMAIL}">{EMAIL}</a> with your question and a member of the
Leadership Team will get back to you.</li>
<li>TanitXR Community: attend a weekly standup meeting.</li>
</ul>"""

    consent = f"""
<h2>Ethical Scanning consent form</h2>
<p>Sign this once, before your first scan. It tells us you have read the ethical commitments and that you
agree to work by them.</p>
<form class="nice" action="{FORM_ENDPOINT}" method="POST">
<input type="hidden" name="_subject" value="Ethical Scanning consent, tanitxr.org">
<input type="hidden" name="_form" value="scanning-consent">
<input type="hidden" name="_captcha" value="true">
{thanks_next("scanning-consent")}
<input type="hidden" name="_template" value="table">
<input type="text" name="_honey" style="display:none">
<input type="text" name="url" class="hp" tabindex="-1" autocomplete="off" aria-hidden="true">
<input type="hidden" name="_t" value=""><input type="hidden" name="_js" value="">
<label class="req" for="cf-name">Full name</label>
<input id="cf-name" type="text" name="name" required autocomplete="name">
<label class="req" for="cf-email">Email</label>
<input id="cf-email" type="email" name="email" required autocomplete="email">
<label for="cf-where">Where you expect to be scanning</label>
<input id="cf-where" type="text" name="where" placeholder="City, country">
<label class="gcheck"><input type="checkbox" name="read_commitments" value="yes" required>
I have read the ethical commitments on this page and I agree to work by them.</label>
<label class="gcheck"><input type="checkbox" name="ask_first" value="yes" required>
For living or community heritage, I will involve the TanitXR Leadership Team and seek consent before I
scan.</label>
<label class="req" for="cf-sign">Type your name to sign</label>
<input id="cf-sign" type="text" name="signature" required>
<button class="btn" type="submit">Sign and send</button>
</form>"""

    panels = {"ethics": ethics, "what": what, "setup": setup, "scan": scan,
              "process": process, "tips": tips, "consent": consent}

    def move(i):
        """Forward and back at the foot of every section: a guide is read in order, and the
        tabs alone give you no idea what comes next."""
        out = '<nav class="gmove">'
        if i > 0:
            out += (f'<a class="gm back" href="#{tabs[i - 1][0]}" data-go="{tabs[i - 1][0]}">'
                    f'<span>{esc(term("Back"))}</span><b>{esc(tabs[i - 1][1])}</b></a>')
        else:
            out += "<span></span>"
        if i < len(tabs) - 1:
            out += (f'<a class="gm on" href="#{tabs[i + 1][0]}" data-go="{tabs[i + 1][0]}">'
                    f'<span>{esc(term("Next"))}</span><b>{esc(tabs[i + 1][1])}</b></a>')
        return out + "</nav>"

    body_panels = "".join(
        f'<section class="gpanel prose" id="p-{k}" role="tabpanel" aria-labelledby="t-{k}">'
        f'{panels[k]}{move(i)}</section>'
        for i, (k, _) in enumerate(tabs))

    body = f"""
{page_hero("Tanit XR Scanning Guide", "Scanning Guide", bg="sv-IMG_4213.jpg")}
<section class="pad"><div class="wrap">
<div class="prose">
<h2>Using Scaniverse to Preserve Heritage</h2>
<p>TanitXR creates detailed 3D scans of historical and archaeological sites, landmarks, pottery,
architecture, and cultural artifacts for an open, global digital heritage archive. But heritage is never
just an object, whether digital or physical. It belongs to living communities, it carries meaning and
memory, and it is often protected by law and by custom. This guide covers how to capture a great scan, and
how to do it ethically: with consent, care, and respect for the people whose heritage it is.</p>
<p>Our practice follows recognized standards in archaeology and digital heritage, including the
<a href="https://londoncharter.org/introduction.html" target="_blank" rel="noopener"><b>London Charter</b></a>
and the <a href="http://sevilleprinciples.com/" target="_blank" rel="noopener"><b>Seville Principles</b></a>
for computer-based visualization of cultural heritage, UNESCO's
<a href="https://ich.unesco.org/en/convention" target="_blank" rel="noopener"><b>2003 Convention for the
Safeguarding of Intangible Cultural Heritage</b></a>, and the
<a href="https://www.gida-global.org/careprinciples" target="_blank" rel="noopener"><b>CARE Principles for
Indigenous Data Governance</b></a>. You don't need to memorize these, but know that the TanitXR Scanning
Guide incorporates these standards into field practice.</p>
</div>
<div class="guide" id="guide">
<div class="gtabs" role="tablist" aria-label="{esc(term("Scanning guide sections"))}">{nav}</div>
{body_panels}
</div>
</div></section>"""
    page("scanning-guide.html", "Tanit XR Scanning Guide", body, active="volunteer.html",
         desc="How Tanit XR volunteers capture heritage in 3D with a phone: the ethics we work by, what to "
              "scan and what to leave alone, and Scaniverse step by step from setup to export.",
         read_badge=None)


def submission_form():
    """The one form behind tanitxr.org/drop, for anything anyone sends us.

    Three real cases are the same form: the file itself, a link to it somewhere, or a model
    already on Sketchfab, with what the object is filled in beside it. One question at the top
    says which part of Explore it belongs in, because only the person who made it really knows:
    a thing they scanned in Tunisia, a piece they modelled, or a scan from a workshop with us.
    Nothing anyone sends appears anywhere until it has been approved."""
    return f"""
<form class="nice send" id="send-model" action="{FORM_ENDPOINT}" method="POST">
<input type="hidden" name="_subject" value="New model submitted, tanitxr.org">
<input type="hidden" name="_form" value="model">
<input type="hidden" name="_captcha" value="true">
{thanks_next("model")}
<input type="hidden" name="_template" value="table">
<input type="text" name="_honey" style="display:none">
<input type="text" name="url" class="hp" tabindex="-1" autocomplete="off" aria-hidden="true">
<input type="hidden" name="_t" value=""><input type="hidden" name="_js" value="">

<fieldset class="ways kinds">
<legend>{term("What are you sending?")}</legend>
<label class="kpick"><input type="radio" name="kind" value="scan" required>
<span><b>{term("Something real, that I scanned")}</b>
<small>{term("An object, a doorway, a site. It joins Scanned in Tunisia.")}</small></span></label>
<label class="kpick"><input type="radio" name="kind" value="made">
<span><b>{term("Something I made, inspired by Tunisia")}</b>
<small>{term("Modelled by hand rather than scanned. It joins Made by volunteers.")}</small></span></label>
<label class="kpick"><input type="radio" name="kind" value="workshop">
<span><b>{term("A scan from a workshop or class with us")}</b>
<small>{term("Anything you scanned while learning with us, wherever you are. It joins From our workshops.")}</small></span></label>
<div id="sm-wsrow" hidden>
<label for="sm-ws">{term("Which workshop or class?")}</label>
<input id="sm-ws" type="text" name="workshop" placeholder="{term("The school, or the date")}">
</div>
</fieldset>

<label class="req" for="sm-name">{term("Your name")}</label>
<input id="sm-name" type="text" name="name" required autocomplete="name">
<label class="req" for="sm-email">{term("Email")}</label>
<input id="sm-email" type="email" name="email" required autocomplete="email">

<label class="req" for="sm-title">{term("What is it")}</label>
<input id="sm-title" type="text" name="title" required placeholder="{term("Carved door, Sidi Bou Said")}">
<div id="sm-placerow">
<label class="req" for="sm-place">{term("Where is it")}</label>
<input id="sm-place" type="text" name="place" required placeholder="{term("The site, town or address")}">
</div>
<label for="sm-about">{term("Anything you know about it")}</label>
<textarea id="sm-about" name="about" rows="4" placeholder="{term("What it is, how old, who looks after it, what is happening to it, who told you about it.")}"></textarea>
<label for="sm-when">{term("When you captured it")}</label>
<input id="sm-when" type="date" name="captured">

<fieldset class="ways">
<legend>{term("How are you sending it?")}</legend>
<div class="waybar" role="tablist">
<button type="button" class="way" data-way="file" aria-selected="true">{term("Upload the file")}</button>
<button type="button" class="way" data-way="link" aria-selected="false">{term("Paste a link")}</button>
<button type="button" class="way" data-way="sketchfab" aria-selected="false">{term("It is on Sketchfab")}</button>
</div>

<div class="wayp on" data-way="file">
<div id="drop" tabindex="0" role="button"
     aria-label="{esc(term("Choose a file, or drag one here"))}">
<input type="file" id="dropin" accept=".fbx,.glb,.gltf,.obj,.ply,.usdz,.zip" hidden>
<p class="dz-big">{term("Drag your file here")}</p>
<p class="dz-small">{term("or press to choose one. FBX, GLB, OBJ, PLY, USDZ or a zip, up to 2 GB.")}</p>
</div>
<div id="drop-file" hidden>
<div class="df-row"><b id="df-name"></b><span id="df-size" class="df-size"></span>
<button type="button" id="df-drop" class="df-x" aria-label="{esc(term("Remove"))}">&times;</button></div>
<div hidden id="df-bar"><span id="df-fill"></span></div>
<p id="df-say" class="df-say"></p>
</div>
<p class="df-note" id="drop-off" hidden>{term("Uploading straight to us is not switched on yet. Paste a link instead and we will fetch it.")}</p>
</div>

<div class="wayp" data-way="link">
<label for="sm-link">{term("Link to the file")}</label>
<input id="sm-link" type="url" name="file_link" placeholder="https://drive.google.com/...">
<p class="df-note">{term("Google Drive, Dropbox, WeTransfer, anything we can download from. Check that we are allowed to open it.")}</p>
</div>

<div class="wayp" data-way="sketchfab">
<label for="sm-sf">{term("Sketchfab link")}</label>
<input id="sm-sf" type="url" name="sketchfab" placeholder="https://sketchfab.com/3d-models/...">
<p class="df-note">{term("If it is already published, this is all we need.")}</p>
</div>
</fieldset>

<label class="gcheck"><input type="checkbox" name="rights" value="yes" required>
{term("I captured this myself, or I have permission to share it, and it is not sacred, private or restricted material.")}</label>

<button class="btn" type="submit" id="sm-go">{term("Send it")}</button>
<p id="sm-say" class="df-say" role="status"></p>
</form>"""


def build_submit_model():
    """tanitxr.org/submit-a-model is the address the scanning guide and older links use. It is
    the same page as /drop, so there is one form to keep in step rather than two."""
    dest = f"/{LANG_DIRS[LANG]}drop/"
    d = os.path.join(DOCS, LANG_DIRS[LANG], "submit-a-model")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "index.html"), "w", encoding="utf-8") as f:
        f.write(f'<!DOCTYPE html><html lang="{LANG}"><head><meta charset="utf-8">'
                f'<title>{esc(term("Send us your model"))} \u2013 TANIT XR</title>'
                f'<link rel="canonical" href="{SITE_URL}{LANG_DIRS[LANG]}drop/">'
                f'<meta name="robots" content="noindex">'
                f'<meta http-equiv="refresh" content="0;url={dest}">'
                f'<script>location.replace("{dest}" + location.search + location.hash)</script>'
                f'</head><body><p><a href="{dest}">{esc(term("Send us your model"))}</a></p></body></html>')


TESTIMONIALS = json.load(open(os.path.join(HERE, "ref", "testimonials.json")))


def review_card(t):
    """A participant’s review, quoted from their own public post, linked back to it."""
    who = esc(t["name"])
    if t.get("url"):
        who = f'<a href="{esc(t["url"])}" target="_blank" rel="noopener">{who}</a>'
    return (f'<div class="quote"><p dir="ltr" lang="en">“{esc(t["quote"])}”</p><b>{who}</b>'
            f'<span class="qrole">{esc(t["role"])}</span></div>')


def build_splats():
    reviews = "".join(review_card(t) for t in TESTIMONIALS["items"] if t["course"] == "splats")
    photos = "".join(
        f'<figure><img src="{img(p["file"], 1200)}" alt="{esc(p["caption"])}" loading="lazy">'
        f'<figcaption>{esc(p["caption"])}</figcaption></figure>'
        for p in TESTIMONIALS["photos"] if p["course"] == "splats")
    course_sec = f"""
<section class="pad"><div class="wrap">
<div class="center"><div class="eyebrow">From the course</div>
<h2 class="sec-title">What participants say</h2></div>
<div class="quotes" style="margin-top:32px">{reviews}</div>
<div class="shots captioned">{photos}</div>
<p class="center" style="color:var(--gray);font-size:14.5px">Every week the cohort meets inside one another’s scans on Arrival.Space, places captured with a phone from Nigeria to Malta.</p>
</div></section>""" if reviews else ""
    body = f"""
{page_hero("Splats With Phones", "Splats With Phones", bg="Screenshot-2025-12-10-at-8.17.41-PM.png")}
<section class="pad"><div class="wrap"><div class="prose">
<p>This 6-week online course introduces splats using smartphones, taught by <b>Mark Jeffcock</b>.</p>
<p>Participants will learn how to capture real-world objects using a phone, turn them into 3D models and
Gaussian splats, and review scans together in an immersive learning environment.</p>
<p>The cohort meets once a week at 7PM Tunisia Time (2PM Eastern) for 1 hour, for 6 weeks. No prior
experience is required. Attendance and engagement matter more than technical background.</p>
<p>Due to limited spots, we review applications holistically based on availability, background, and
motivation. More details are shared with accepted participants.</p>
</div>
<div class="shots">
<img src="{img('Screenshot-2025-12-10-at-8.18.55-PM.png', 900)}" alt="Gaussian splat captured with a phone" loading="lazy">
<img src="{img('Screenshot-2025-12-10-at-8.21.21-PM.png', 900)}" alt="Reviewing scans together in an immersive space" loading="lazy">
<img src="{img('Screenshot-2025-12-23-at-8.36.36-PM.png', 900)}" alt="Splats With Phones cohort session" loading="lazy">
</div>
<div class="prose" id="apply">
<h2>Apply for the next cohort</h2>
<form class="nice" action="{FORM_ENDPOINT}" method="POST">
<input type="hidden" name="_subject" value="Splats With Phones application, tanitxr.org">
<input type="hidden" name="_form" value="splats">
<input type="hidden" name="_captcha" value="true">
{thanks_next("splats")}
<input type="hidden" name="_template" value="table">
<input type="text" name="_honey" style="display:none">
<input type="text" name="url" class="hp" tabindex="-1" autocomplete="off" aria-hidden="true">
<input type="hidden" name="_t" value=""><input type="hidden" name="_js" value="">
<label class="req" for="sp-name">Full Name</label><input id="sp-name" type="text" name="name" required>
<label class="req" for="sp-email">Email</label><input id="sp-email" type="email" name="email" required>
<label class="req" for="sp-tz">Time Zone</label><input id="sp-tz" type="text" name="time_zone" placeholder="Example: EST, GMT+1, Tunisia time" required>
<label class="req" for="sp-why">Why do you want to join?</label>
<textarea id="sp-why" name="why" rows="4" placeholder="Tell us what draws you to this cohort and what you hope to gain from it. We are interested in your motivation and curiosity, not perfection." required></textarea>
<label class="req" for="sp-bio">Short Bio</label>
<textarea id="sp-bio" name="bio" rows="4" placeholder="What you do, what you are studying, or any communities or projects you are involved in." required></textarea>
<label class="req" for="sp-exp">Experience Level</label>
<select id="sp-exp" name="experience" required><option value="">Any level is welcome, pick one</option>
<option>None yet</option><option>Beginner</option><option>Some experience</option><option>Advanced</option></select>
<label class="req" for="sp-att">Attendance Commitment</label>
<select id="sp-att" name="attendance" required><option value="">This course is live and interactive, pick one</option>
<option>Yes, I can attend at least 5 of 6 sessions</option><option>Not sure yet</option></select>
<label for="sp-more">Anything else you want us to know?</label>
<textarea id="sp-more" name="more" rows="3" placeholder="Anything that might help us better understand you or your availability."></textarea>
<button class="btn btn-gold" type="submit">Apply</button>
</form>
</div></div></section>
{course_sec}"""
    page("splats-with-phones.html", "Splats With Phones", body, active="volunteer.html",
         desc="A free course on capturing places with a phone using Gaussian splatting and photogrammetry, taught through Tanit XR for volunteers documenting heritage.")


def build_el_jem():
    pdfs = {
        "English": "El-Jem-2026-Paper_English.pdf",
        "Français": "El-Jem-2026-Paper_French.pdf",
        "دارجة تونسية": "El-Jem-2026-Paper_Arabic.pdf",
    }
    btns = "".join(
        f'<a class="btn btn-gold" style="margin:0 12px 12px 0" href="assets/pdf/{f}" target="_blank">{lang}</a>'
        for lang, f in pdfs.items())
    body = f"""
{page_hero("El Jem Conference", "El Jem Conference", bg="el-jem.jpg")}
<section class="pad"><div class="wrap"><div class="prose">
<div class="eyebrow">English</div>
<!--notr--><p>This paper was presented at the El Jem Conference in April 2026 and explores how digital documentation,
extended reality (XR), and citizen science can support scalable, community-driven heritage preservation in
Tunisia and beyond. Using Tanit XR as a case study, the paper highlights how accessible technologies and
volunteer training can expand documentation efforts, reach underrepresented sites, and connect global
audiences to Tunisian heritage.</p><!--/notr-->
<div class="eyebrow" style="margin-top:34px">Français</div>
<!--notr--><p>Cet article a été présenté à la conférence d’El Jem en avril 2026. Il explore comment la documentation
numérique, la réalité étendue (XR) et la science participative peuvent soutenir une préservation du
patrimoine évolutive et portée par les communautés, en Tunisie et au-delà. À travers l’exemple de Tanit XR,
l’article montre comment des technologies accessibles et la formation de bénévoles permettent d’élargir les
efforts de documentation, d’inclure des sites sous-représentés et de connecter des publics du monde entier
au patrimoine tunisien.</p><!--/notr-->
<div class="eyebrow" style="margin-top:34px">دارجة تونسية</div>
<p dir="rtl" lang="ar">الورقة هاذي تقدمت في مؤتمر الجم في أفريل 2026 وتتحدث كيفاش التوثيق الرقمي والواقع
الممتد (XR) والعلوم التشاركية ينجموا يدعموا حفظ التراث بطريقة مجتمعية وقابلة للتوسع في تونس وخارجها.</p>
<h2>Download the full paper</h2>
<p>{btns}</p>
</div></div></section>"""
    page("el-jem-conference.html", "El Jem Conference", body, active="about.html",
         desc="Our El Jem conference paper, in English, French and Tunisian Arabic: how digital documentation, XR and citizen science support community-led heritage preservation in Tunisia and beyond.")


def build_unique_mappers():
    body = f"""
{page_hero("TanitXR &amp; the Unique Mappers", "TanitXR &amp; the Unique Mappers")}
<section class="pad"><div class="wrap"><div class="prose">
<p>TanitXR is a project, fiscally sponsored by Florida Community Innovation, that empowers volunteers and
students to scan at-risk heritage sites. The goal is not only to digitally preserve these places, but also
to increase appreciation for them by bringing them into XR environments and experiences.</p>
<p><b>The pilot country is Tunisia, and now we are excited to expand to Nigeria with the help of the Unique
Mappers!</b></p>
<p><a href="assets/pdf/TanitXR_One-Pager_English-French-Arabic.pdf" target="_blank">Linked here is a PDF with
background on TanitXR’s mission</a>. Read on to learn about the Unique Mappers and the scope of the TanitXR
collaboration.</p>
<img src="{img('164961718_137972651589064_4119697293414013034_n.jpg', 1200)}" alt="Unique Mappers Network">
<h2>About the Unique Mappers</h2>
<p>The Unique Mappers Network was founded in 2017 by Victor Sunday during his PhD studies at the University
of Nigeria, Enugu. Initially, the network focused on geographic information systems (GIS) and crowdsourcing
through <a href="https://scistarter.org/openstreetmap" target="_blank" rel="noopener">OpenStreetMap</a>,
with a goal of mapping streets and buildings.</p>
<p>Over time, it grew into a diverse community of more than 500 citizen scientists across Nigeria. They
engage in participatory mapping projects for disaster response, humanitarian action, and research, with a
specific focus on Sustainable Development Goals (SDGs).</p>
<p>What sets the Unique Mappers apart is their ability to mobilize volunteers from diverse
backgrounds, including students, women and youth, for impactful mapping projects.</p>
<p>They’ve expanded their scope to include efforts like mapping flood-affected regions, monitoring oil
spills, and even mapping stalled blood vessels in the brain to support Alzheimer’s research through the
<a href="https://scistarter.org/stall-catchers-by-eyesonalz" target="_blank" rel="noopener">Stall
Catchers</a> project.
<a href="https://pages.scistarter.org/unique-mappers-of-nigeria-and-scistarter-a-collaborative-journey-in-citizen-science/"
target="_blank" rel="noopener">Learn more about their citizen science work</a>.</p>
<h2>Unique Mappers &amp; TanitXR Collaboration</h2>
<p>Unique Mappers volunteers are receiving a $500 mini-grant from Florida Community Innovation, TanitXR’s
fiscal sponsor. Before the end of 2026, they will make at least 50 scans of heritage sites and help optimize
them, optionally joining weekly stand-up meetings on Thursdays at 5 PM WAT (emailing
<a href="mailto:info@floridainnovation.org">info@floridainnovation.org</a> to receive the Zoom link).</p>
<p>The volunteers will:</p>
<ul>
<li>Capture 3D scans of heritage sites using photogrammetry (<a href="scanning-guide.html">full scanning
guide</a>). We plan to email the team behind <a href="http://museum.ng" target="_blank"
rel="noopener">museum.ng</a> and see what heritage sites they’re okay with us scanning, or if we need to do
non-restricted heritage sites that are closer to the Unique Mappers’ homes. There are also potential
partners like the <a href="https://www.instagram.com/discoverymuseum.ng/" target="_blank"
rel="noopener">Discovery Museum</a> that we hope to speak with.</li>
<li>Engage in 3D modeling, cultural preservation, and storytelling for an online gallery of Nigerian heritage</li>
<li>Present their work in a global December 2026 webinar</li>
</ul>
<p><b>We are excited and the best is yet to come!</b></p>
</div></div></section>"""
    page("unique-mappers.html", "TanitXR & the Unique Mappers", body, active="about.html",
         desc="The Unique Mappers Network, over 500 citizen scientists in Nigeria, is replicating the Tanit XR model: documenting local heritage in 3D and publishing it free.")


def build_immersegt():
    body = f"""
{page_hero("ImmerseGT 2026", "ImmerseGT 2026", bg="IMG_9631.jpg")}
<section class="pad"><div class="wrap"><div class="prose">
<p>TanitXR is a project, fiscally sponsored by Florida Community Innovation, that empowers volunteers and
students to scan at-risk heritage sites. The goal is not only to digitally preserve these places, but also
to increase appreciation for them by bringing them into XR environments and experiences.</p>
<p>The pilot country for scanning is Tunisia, and contributors from around the world help turn these scans
into immersive experiences.
<a href="assets/pdf/TanitXR_One-Pager_English-French-Arabic.pdf" target="_blank">The one-pager summarizing
our mission is here</a>.</p>
<p><b>TanitXR sponsored a track at <a href="https://www.immersegt.org/" target="_blank"
rel="noopener">Immerse GT</a> from April 10–12!</b> Immerse GT was a 36-hour XR hackathon at Georgia Tech
that brought together designers, developers, and storytellers to build immersive experiences. We gave a $300
prize to the winning team for our track.</p>
<p>For our track, we invited participants to work with real TanitXR 3D models
(<a href="{SKETCHFAB}" target="_blank" rel="noopener">sketchfab.com/TanitXR</a> and the models we have
optimized so far: <a href="https://skfb.ly/pIxPR" target="_blank" rel="noopener">https://skfb.ly/pIxPR</a>).
We wanted them to create creative experiences that deepen appreciation for Tunisian heritage, which has been
overlooked and misrepresented on the global stage.</p>
<p>We are interested in projects that help people explore, understand, or care about heritage in new ways.
That might mean immersion, storytelling, education, interaction, public contribution, or something none of
us has thought of yet.</p>
<h2>Background</h2>
<p>Named for Tanit, the goddess of protection in ancient Carthage (where modern-day Tunisia now is), TanitXR
was founded in 2025 by <a href="team/ines-said.html">Ines Said</a>, a Tunisian XR developer, to preserve
the historic ruins she grew up loving.</p>
<p>The project focuses on places that are slowly deteriorating due to climate exposure, rising seas, extreme
weather, development, and lack of preservation resources. After local volunteers scan objects and landscapes
with photogrammetry and publish them as interactive models, the global community helps create a permanent
digital record that can be explored online and increase appreciation of shared human heritage in Tunisia.</p>
<p>Fundamentally, this work involves teaching people how to document heritage themselves. Tunisian and other
students, artists, and volunteers learn to use accessible tools such as smartphone scanning to capture
objects and spaces in their communities. The result is both a growing archive of Tunisian heritage and a
participatory process that connects people – both locally in Tunisia and on the global stage – with
historical sites.</p>
<h2>Dr. Caroline Nickerson’s Workshop at Immerse GT</h2>
<p>As part of the event, <a href="team/dr-caroline-nickerson.html">Caroline Nickerson, PhD</a>, led a
workshop connected to the TanitXR track on Saturday, April 11, at 2 PM ET in ISyE Main 228.</p>
<p>The workshop focused on citizen science, public participation, and XR. TanitXR’s model focuses on
community empowerment, and Caroline shared best practices and lessons learned from all her involvements.</p>
<img src="{img('immersegt-caroline-workshop.jpg', 1200)}" alt="Dr. Caroline Nickerson in front of her opening slide, TanitXR Workshop at Immerse GT" loading="lazy">
<img src="{img('IMG_6884.jpg', 1200)}" alt="ImmerseGT 2026" loading="lazy">
<h2>ImmerseGT 2026 Results</h2>
<p>We were thrilled to see so many creative submissions for the TanitXR track at ImmerseGT 2026. All
participants had a chance to explore powerful ways to use immersive technology to preserve, interpret, and
share Tunisian heritage with global audiences.</p>
<p><b>Track Winner: <a href="https://devpost.com/software/iamnotia-from-ruin-to-memory" target="_blank"
rel="noopener">From Mystery to History</a></b></p>
<p>From Mystery to History was selected as the winner of the TanitXR track for its innovative use of XR,
generative AI, and photogrammetry to reimagine cultural heritage preservation.</p>
<p>The project stood out for its creativity, strong execution, and meaningful alignment with TanitXR’s
mission to preserve and share Tunisia’s historical legacy through immersive experiences. We are incredibly
proud of the team and excited to see how this project continues to evolve!</p>
<p>Other projects from the TanitXR Track also demonstrated XR’s incredible potential to bring heritage
preservation to life. We are deeply grateful to every participant who contributed ideas, creativity, and
passion to this challenge.
<a href="https://immersegt-2026.devpost.com/submissions/search?prize_filter%5Bprizes%5D%5B%5D=100446"
target="_blank" rel="noopener">Review submissions here</a>.</p>
<img src="{img('IMG_6912.jpg', 1200)}" alt="ImmerseGT participants" loading="lazy">
<h2>Stay Involved After the Hackathon</h2>
<p>TanitXR is not just a hackathon prompt. It is an active and growing project, and we would love to stay
connected with participants who want to keep building with us after ImmerseGT.</p>
<p>There are many ways to contribute. Some volunteers help with photogrammetry and scanning. Others help
with research, writing, interpretation, outreach, or immersive development. If you are interested in staying
involved, sign up through our <a href="volunteer.html">volunteer page</a>.</p>
<p>We are always excited to work with people who care about heritage, storytelling, participation, and the
future of immersive technology.</p>
</div></div></section>"""
    page("immersegt-2026.html", "ImmerseGT 2026", body, active="immersegt-2026.html",
         desc="Tanit XR sponsored a heritage track and a prize at ImmerseGT, the XR hackathon at Georgia Tech, with a workshop on citizen science and XR by Dr. Caroline Nickerson.")


def build_dc_evening():
    """The DC evening, 23 October 2026. A small room at the Embassy of Tunisia.

    The reservation form posts straight to the submissions Apps Script, which files it in the
    "dc-rsvp" tab of the sheet in Ines's Drive. It deliberately does not touch FormSubmit:
    that service was down for hours on 30 September, and a lost row here is a person turned
    away at an embassy door, because the guest list is the only way in.

    Government officials will be in the room, so the copy avoids language that frames Tunisia
    as a place that was studied. Laura and Caroline spent time there; that is how it is said.
    """
    sheet = FORM_SHEET
    # 19 Oct: the guest list went to the embassy, so the form is a waitlist now. Its rows go to
    # their own "dc-waitlist" tab (the script makes the tab on the first row), never the guest list.
    form = f"""
<form id="dc-rsvp" class="nice" novalidate>
<input type="hidden" name="_form" value="dc-waitlist">
<input type="hidden" name="_t" value=""><input type="hidden" name="_js" value="">
<p class="hp" aria-hidden="true"><label>Leave this empty<input name="url" tabindex="-1" autocomplete="off"></label></p>
<label for="dc-name">Full name, as it appears on your government-issued photo ID <span>*</span></label>
<input id="dc-name" name="name" required autocomplete="name">
<label for="dc-email">Email address <span>*</span></label>
<input id="dc-email" name="email" type="email" required autocomplete="email">
<label for="dc-cit">Citizenship</label>
<input id="dc-cit" name="citizenship" placeholder="Optional" autocomplete="country-name">
<label for="dc-access">Do you need any accessibility accommodations?</label>
<input id="dc-access" name="accessibility" placeholder="Optional">
<label for="dc-q">Is there a question you would like the speakers to address?</label>
<textarea id="dc-q" name="question" rows="2" placeholder="Optional"></textarea>
<label for="dc-heard">How did you hear about this evening?</label>
<input id="dc-heard" name="heard_via" placeholder="Optional">
<label class="fcheck"><input type="checkbox" name="updates" value="yes"> I would like to receive updates from Tanit XR</label>
<label class="fcheck"><input type="checkbox" name="photo_consent" value="yes" required> I understand photos and video may be taken at this event and used to share Tanit XR's work <span>*</span></label>
<button type="submit" class="btn btn-gold">Join the waitlist</button>
<p id="dc-said" class="fm-err" hidden role="status"></p>
<noscript><p class="fhint">This form needs JavaScript. Please email
<a href="mailto:info@tanitxr.org?subject=DC%2023%20October%20waitlist">info@tanitxr.org</a> to join the waitlist.</p></noscript>
</form>
<script>
(function(){{
  var f = document.getElementById('dc-rsvp'), said = document.getElementById('dc-said');
  if (!f) return;
  var SHEET = {sheet!r};
  var opened = Date.now();
  f.addEventListener('submit', function(e){{
    e.preventDefault();
    if (!f.reportValidity()) return;
    // the sheet drops anything that looks automated, and these two are what say a person
    // sat on the page and ran JavaScript. Set here because our own handler runs first.
    f.querySelector('[name=_t]').value = String(Date.now() - opened);
    f.querySelector('[name=_js]').value = String(Date.now()).split('').reverse().join('').slice(0, 8);
    var btn = f.querySelector('button[type=submit]');
    btn.disabled = true; btn.textContent = 'Sending...';
    var body = new URLSearchParams(new FormData(f));
    var sent = false;
    try {{ sent = navigator.sendBeacon(SHEET, body); }} catch (err) {{ sent = false; }}
    if (!sent) {{ try {{ fetch(SHEET, {{method:'POST', body: body, mode:'no-cors', keepalive:true}}); }} catch (err) {{}} }}
    f.querySelectorAll('input,textarea').forEach(function(el){{ el.disabled = true; }});
    btn.textContent = 'On the waitlist';
    said.hidden = false;
    said.textContent = 'Thank you, you are on the waitlist. If a seat opens, we will email you before Friday.';
    if (window.tx) tx('dc_waitlist');
  }});
}})();
</script>"""
    body = f"""
{page_hero("Tunisia &amp; America, Learning Together", "An evening in Washington, DC, Friday 23 October 2026", bg="dc-three-of-us-capbon.jpg", pos="center 35%")}
<section class="pad" style="padding-top:34px"><div class="wrap">
<div class="dcv-facts">
<div class="dcv-fact"><small>When</small><b>Friday 23 October</b><span>2026, 6pm to 8pm</span></div>
<div class="dcv-fact"><small>Location</small><b>Embassy of Tunisia</b><span>1515 Massachusetts Ave NW<br>Washington, DC 20005</span></div>
<div class="dcv-fact"><small>Hosted by</small><b>The Embassy of Tunisia</b><span>with Tanit XR and TAYP</span></div>
<div class="dcv-fact"><small>Next</small><b>Thursdays, 12pm ET</b><span>The volunteer call, on Zoom<br><a href="volunteer.html">Join us</a></span></div>
</div>
<div style="max-width:760px">
<div class="eyebrow">Thank you</div>
<h2 class="sec-title" style="margin-bottom:10px">An evening on Tunisia's heritage, and the technology now protecting it</h2>
<p class="sec-sub" style="margin:0 0 18px">On Friday 23 October the Embassy of Tunisia opened its doors for an evening hosted with Tanit XR and TAYP. Ines Said told the story of why a Tunisian developer started scanning Carthage with a phone and showed the collection live. Dr. Caroline Nickerson spoke about her year with Tanit XR and her time in Tunisia this summer. Then the headsets came out, and guests stood inside the collection.</p>
<p class="sec-sub" style="margin:0 0 18px">Our thanks to the Embassy of Tunisia for hosting us, to TAYP for co-organising, and to everyone who came, asked questions and tried the collection.</p>
<p><a class="btn btn-gold" href="news/an-evening-at-the-embassy-of-tunisia.html">Read about the evening</a> &nbsp; <a class="btn btn-line" href="explore.html">Explore the collection</a></p>
</div>
</div></section>"""
    page("dc.html", "Tunisia & America, Learning Together", body,
         active="community.html", share_img="dc-flyer.jpg",
         desc="Friday 23 October 2026 at the Embassy of Tunisia in Washington, DC, with Tanit XR and TAYP: "
              "Ines Said on the story of the project, Dr. Caroline Nickerson on her time in Tunisia, and the "
              "collection in VR for the guests.")


def build_elissa_talk():
    """Julia's online talk, Wednesday 2 December 2026, 6pm ET: Was Queen Elissa real?

    Built like the DC page: the sign-up posts straight to the submissions Apps Script, which
    files every row in its own "elissa" tab of the "Tanit XR site submissions" sheet in Ines's
    Drive (the script makes the tab on the first sign-up). No meeting link on the page: Ines
    emails it to the list before the session.

    The words are Julia's, from her Slack draft of 14 Nov; Ines asked for the ox hide in the
    opening (it is in Julia's second version), a speaker introduction, and Elissa and Tanit as
    symbols of women's strength in Tunisia, which Julia said she will lean into.
    """
    give_form = DONATE_FORM_URL
    sheet = FORM_SHEET
    form = f"""
<form id="el-rsvp" class="nice" novalidate>
<input type="hidden" name="_form" value="elissa">
<input type="hidden" name="_t" value=""><input type="hidden" name="_js" value="">
<p class="hp" aria-hidden="true"><label>Leave this empty<input name="url" tabindex="-1" autocomplete="off"></label></p>
<label for="el-name">Your name <span>*</span></label>
<input id="el-name" name="name" required autocomplete="name">
<label for="el-email">Email address, where we send the link <span>*</span></label>
<input id="el-email" name="email" type="email" required autocomplete="email">
<label for="el-heard">How did you hear about this session?</label>
<input id="el-heard" name="heard_via" placeholder="Optional">
<label for="el-q">Do you have any questions?</label>
<textarea id="el-q" name="question" rows="2" placeholder="Optional"></textarea>
<label class="fcheck"><input type="checkbox" name="updates" value="yes"> I would like to receive updates from Tanit XR</label>
<button type="submit" class="btn btn-gold">Save my spot</button>
<p id="el-said" class="fm-err" hidden role="status"></p>
<div id="el-give" hidden style="margin-top:16px;padding:18px 20px;border-radius:14px;background:var(--cloud)">
<p style="margin:0 0 12px">While you are here: this session is free, like everything Tanit XR makes. Everyone on the
team is a volunteer, so a gift goes straight to preserving Tunisia’s heritage. Donations go through our fiscal sponsor,
Florida Community Innovation, a U.S. 501(c)(3), so they are tax-deductible. Even $10 helps.</p>
<a class="btn btn-gold" href="{give_form}" target="_blank" rel="noopener" onclick="window.tx&&tx('elissa_donate_after_signup')">Make a tax-deductible gift</a>
</div>
<noscript><p class="fhint">This form needs JavaScript. Please email
<a href="mailto:info@tanitxr.org?subject=Elissa%20talk%202%20December">info@tanitxr.org</a> to save your spot.</p></noscript>
</form>
<script>
(function(){{
  var f = document.getElementById('el-rsvp'), said = document.getElementById('el-said');
  if (!f) return;
  var SHEET = {sheet!r};
  var opened = Date.now();
  // these three messages live in the script, which the page translation never touches
  var W = ({{
    fr: {{sending: 'Envoi…', saved: 'Place réservée',
          thanks: 'Merci, votre place est réservée ! Nous vous enverrons par e-mail le lien pour rejoindre la séance avant qu’elle commence.'}},
    ar: {{sending: 'جارٍ الإرسال…', saved: 'تم حجز مكانك',
          thanks: 'شكرًا لك، أنت على القائمة! سنرسل إليك رابط الانضمام عبر البريد الإلكتروني قبل الجلسة.'}}
  }})[(document.documentElement.lang || 'en').slice(0, 2)] || {{sending: 'Sending...', saved: 'Spot saved',
    thanks: 'Thank you, you are on the list! We will email you the link to join before the session.'}};
  f.addEventListener('submit', function(e){{
    e.preventDefault();
    if (!f.reportValidity()) return;
    // the sheet drops anything that looks automated; these two say a person sat on the page
    f.querySelector('[name=_t]').value = String(Date.now() - opened);
    f.querySelector('[name=_js]').value = String(Date.now()).split('').reverse().join('').slice(0, 8);
    var btn = f.querySelector('button[type=submit]');
    btn.disabled = true; btn.textContent = W.sending;
    var body = new URLSearchParams(new FormData(f));
    var sent = false;
    try {{ sent = navigator.sendBeacon(SHEET, body); }} catch (err) {{ sent = false; }}
    if (!sent) {{ try {{ fetch(SHEET, {{method:'POST', body: body, mode:'no-cors', keepalive:true}}); }} catch (err) {{}} }}
    f.querySelectorAll('input,textarea').forEach(function(el){{ el.disabled = true; }});
    btn.textContent = W.saved;
    said.hidden = false;
    said.textContent = W.thanks;
    var give = document.getElementById('el-give');
    if (give) give.hidden = false;
    // bring the thank-you and the gift box into view, gently, without jumping past them
    var still = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
    var top = said.getBoundingClientRect().top + window.scrollY - 96;  // clear the sticky header
    try {{ window.scrollTo({{top: top, behavior: still ? 'instant' : 'smooth'}}); }} catch (err) {{ window.scrollTo(0, top); }}
    if (window.tx) tx('elissa_rsvp');
  }});
}})();
</script>
<p class="fhint">The session is online and free. The link to join comes by email before it starts.
Questions: <a href="mailto:info@tanitxr.org">info@tanitxr.org</a>.</p>"""
    body = f"""
{page_hero("Was Queen Elissa Real?", "An online session with Julia Moreno-Molen, Wednesday 2 December 2026", bg="dc-tanit-sign-mosaic.jpg", pos="center 60%")}
<section class="pad" style="padding-top:34px"><div class="wrap">
<div class="dcv-facts">
<div class="dcv-fact"><small>When</small><b>Wednesday 2 December</b><span>2026, 6pm to 7pm ET</span></div>
<div class="dcv-fact"><small>Where</small><b>Online</b><span>This session has taken place</span></div>
<div class="dcv-fact"><small>With</small><b>Julia Moreno-Molen</b><span>Project manager and volunteer<br>coordinator, Tanit XR</span></div>
<div class="dcv-fact"><small>Next</small><b>Thursdays, 12pm ET</b><span>The volunteer call, on Zoom<br><a href="volunteer.html">Join us</a></span></div>
</div>
<div class="dcv-grid">
<div>
<div class="eyebrow">Thank you</div>
<h2 class="sec-title" style="margin-bottom:10px">Was Queen Elissa real?</h2>
<p class="sec-sub" style="margin:0 0 14px">She’s the founder of Carthage in legend: a Phoenician princess from Tyre who escaped a murderous brother, crossed the sea, and built one of the great cities of the ancient world with only the people who accompanied her and the hide of an ox. Rome remembered her as Dido. Virgil turned her into a heartbroken queen. Others remembered her as a ruler who chose death over a forced marriage.</p>
<p class="sec-sub" style="margin:0 0 14px">But how much of that is history, and how much is story? Julia Moreno-Molen took an hour on that question online on Wednesday 2 December 2026. Our thanks to everyone who came and asked questions.</p>
<p class="sec-sub" style="margin:0 0 18px">This was the first of our online history sessions. The volunteer call runs every Thursday at 12pm ET, and anyone can join it from anywhere.</p>
<p><a class="btn btn-gold" href="volunteer.html">Join the Thursday call</a> &nbsp; <a class="btn btn-line" href="explore.html">Explore Carthage in 3D</a></p>
</div>
<div class="dcv-two">
<figure class="dcv-fig"><img src="{img('elissa-portrait-painting.png', 600, as_jpeg=True)}" alt="A painted portrait of Elissa, Queen of Carthage, wearing a jewelled diadem and a grey veil" loading="lazy">
<figcaption>Elissa, as a later painter imagined her. No portrait from her own time survives.</figcaption></figure>
<figure class="dcv-fig"><img src="{img('alyssa-murex-shell.png', 600)}" alt="A purple murex shell" loading="lazy" style="max-width:260px;margin:0 auto;display:block">
<figcaption>The murex shell, source of the purple dye that made Tyre, Elissa’s city, famous. Illustration: <a href="team/alyssa-george.html">Alyssa George</a></figcaption></figure>
</div>
</div>
</div></section>

<section class="pad dcv-band"><div class="wrap">
<div class="center"><div class="eyebrow">The session</div><h2 class="sec-title">One hour, three threads</h2></div>
<div class="dcv-cards">
<div class="dcv-card"><div class="dcv-n">1</div><h3>The founding myth and how it changed depending on who was telling it</h3>
<p>Elissa of Tyre, Dido of Rome, Virgil’s heartbroken queen, the ruler who chose death over a forced
marriage. And the version most loved in Tunisia: the ox hide, cut into thin strips to circle the hill
of Byrsa.</p></div>
<div class="dcv-card"><div class="dcv-n">2</div><h3>What archaeology suggests about when and how Carthage actually began</h3>
<p>What the excavations have uncovered, and how it sits beside the stories. Telling what we know apart
from what we wish we knew.</p></div>
<div class="dcv-card"><div class="dcv-n">3</div><h3>Why the story of a woman founding a city has lasted nearly 3,000 years</h3>
<p>In Tunisia, Elissa and Tanit are still symbols of women’s strength. The hour ends on what Elissa
means to us today, with time for your questions along the way.</p></div>
</div>
</div></section>

<section class="pad"><div class="wrap">
<div class="center"><div class="eyebrow">The speaker</div><h2 class="sec-title">Who you will hear</h2></div>
<div class="dcv-speakers" style="grid-template-columns:minmax(0,680px);justify-content:center">
<div class="dcv-sp"><img src="{img('yoot.jpeg', 400)}" alt="Julia Moreno-Molen" loading="lazy" style="width:132px;height:132px;border-radius:50%;object-fit:cover;display:block;margin:0 0 16px">
<h3><a href="team/julia-moreno-molen.html">Julia Moreno-Molen</a></h3><div class="dcv-role">Project manager and volunteer coordinator, Tanit XR</div>
<p>“Hi! I’m Julia Moreno-Molen. I’ll be honest: I’m not an archaeologist. I came to TanitXR as a project
manager who cares deeply about preserving and sharing cultural heritage and leaning into learning. As a
newbie to the field, I’ve enjoyed reading translations of ancient sources, learning what the excavations
have uncovered, and asking a lot of questions about who tells our histories. That’s the spirit of this
session. You don’t need credentials to engage seriously with the past. You just need curiosity and a
willingness to tell what we know apart from what we wish we knew.”</p></div>
</div>
</div></section>

<section class="pad dcv-band" id="julia-post"><div class="wrap" style="max-width:760px">
<div class="center"><div class="eyebrow">In her own words</div><h2 class="sec-title">Why Julia joined Tanit XR</h2></div>
<div class="dcv-sp" style="margin-top:26px">
<p style="margin:0 0 14px">In the summer of 2025, a friend of mine – Ines Said – posted that she was going to make her dreams come true and dive into beginning her non-profit, Tanit XR. She had been rejected from a couple of fellowships and programs that promise a jumpstart on your dreams, set with funding and all. Rather than give up, she came onto Linkedin with a full heart and asked if anyone might be interested in volunteering. She said “I’m just going to do it myself” and there’s truly nothing more impressive to me than someone planting their flag and believing in themselves.</p>
<p style="margin:0 0 14px">At the time, I was at my own crossroads, deciding whether to keep playing the application game or take a leap of faith on my own work. Given the state of the market and the sheer volume of rejection I had been facing, I didn’t have my confidence back to fully step into my own journey just yet. All I knew is that I wanted to get to work. I was tired of banging on doors.</p>
<p style="margin:0 0 14px">Inspired by Ines’ determination and sheer will, I threw my hat in the ring to support project management and special projects. Since that day, I’ve been surrounded with encouragement, tenacity, and brilliance that radiates from the TanitXR leadership team (+ Laura K. Harrison, Ph.D., RPA and Caroline Nickerson, PhD). It is no small part that they played in encouraging me to take my own leap into beginning my consulting practice.</p>
<p style="margin:0 0 14px">Beyond the work in my zone of genius, I’ve been able to lean into the work that I deeply enjoy but maybe don’t have all that much practice in. TanitXR has been a haven for volunteers looking to flex the skills they don’t get time for in their day jobs or learn new ones.</p>
<p style="margin:0 0 18px">Today, I support volunteer engagement and lead our history spotlights weekly on Thursdays. As someone who is always hungry for a history fun fact, documentary, or historical fiction, I was delighted to lean into shedding light on the ancient history of Tunisia. Now, we’re bringing that history beyond our doors to the public.</p>
<p style="margin:0;font-size:14px;color:var(--gray)"><b><a href="team/julia-moreno-molen.html">Julia Moreno-Molen</a></b>, on LinkedIn, November 2026</p>
</div>
</div></section>

<section class="pad"><div class="wrap center" style="max-width:760px">
<p class="sec-sub" style="margin:0 auto 18px">This session is hosted by Tanit XR, a volunteer-driven organization working to digitally
preserve Tunisia’s heritage, together with its fiscal sponsor, Florida Community Innovation (FCI). Tanit XR is
built on the idea that anyone with curiosity and care can help keep history alive.</p>
<p class="sec-sub" style="margin:0 auto 24px"><b>“I can’t wait to see you there!”</b> Julia, before the session</p>
<p><a class="btn btn-gold" href="volunteer.html">Volunteer with us</a> &nbsp; <a class="btn btn-line" href="explore.html">Explore Carthage in 3D</a></p>
</div></section>

<section class="pad dcv-band"><div class="wrap center" style="max-width:760px">
<div class="eyebrow">Keep history alive</div>
<h2 class="sec-title">This session was free. Help keep it that way.</h2>
<p class="sec-sub" style="margin:0 auto 22px">Tanit XR is run entirely by volunteers, and everything we make, from talks like this one
to the 3D scans of Carthage, is free for anyone. A gift of any size keeps the work going. Donations go through our fiscal
sponsor, Florida Community Innovation, a U.S. 501(c)(3), so they are tax-deductible. Even $10 helps.</p>
<p><a class="btn btn-gold" href="{give_form}" target="_blank" rel="noopener" onclick="window.tx&&tx('elissa_donate_footer')">Make a tax-deductible gift</a></p>
</div></section>"""
    page("elissa.html", "Was Queen Elissa Real?", body,
         active="community.html", share_img="dc-tanit-sign-mosaic.jpg",
         desc="A free online session held on Wednesday 2 December 2026 with Julia Moreno-Molen of Tanit XR: "
              "the founding myth of Carthage, what archaeology suggests, and why Elissa, Dido to Rome, "
              "still matters 3,000 years on.")

# The vision board day with FCI. Caroline asked for a public RSVP on 31 Dec 2026. Ines: it is not
# about our work, it is a guided group activity to start the year together; not to be called
# "Our 2027 vision board"; the page should look like a vision board, with volunteer art on it.
# The page is built only once "when" is filled in, so nothing goes live before Ines sets the
# date. To look at it before then: VISION_PREVIEW=1 python3 build.py
VISION = {
    "when": "Wednesday 6 January",     # Ines, 31 Dec: the first Wednesday of the year, virtual
    "time": "2027, 6pm ET",            # the Wednesday FCI meeting hour
    "where": "Virtual",
    "where_sub": "On Zoom, from anywhere.<br>The link comes by email",
    "photo": "",           # Ines with a vision board she made, once she sends it (file in media/)
}

VISION_CSS = """<style>
.vbd-hero{background:#f6ecd9;background-image:radial-gradient(rgba(120,84,50,.13) 1px,transparent 1.4px);background-size:22px 22px;
  padding:150px 0 54px;overflow:hidden}
.vbd-board{position:relative;max-width:1180px;margin:0 auto;padding:0 24px;min-height:560px;display:flex;align-items:center;justify-content:center}
.vbd-mid{position:relative;z-index:2;text-align:center;max-width:540px;background:#fffdf8;padding:38px 34px 34px;border-radius:6px;
  box-shadow:0 10px 30px rgba(74,53,43,.16);transform:rotate(-.6deg)}
.vbd-mid::before{content:"";position:absolute;top:-14px;left:50%;width:120px;height:28px;margin-left:-60px;background:rgba(240,190,60,.72);transform:rotate(-2deg)}
.vbd-mid h1{font-family:var(--serif);font-size:clamp(34px,4.6vw,54px);line-height:1.08;color:#2e2118;margin:8px 0 14px}
.vbd-mid p{font-size:17px;line-height:1.55;color:#5b4a3c;margin:0 0 20px}
.vbd-kicker{font-size:12px;letter-spacing:.18em;text-transform:uppercase;font-weight:700;color:#8a6200}
.vbd-pin{position:absolute;z-index:1;margin:0;background:#fff;padding:10px 10px 12px;border-radius:3px;box-shadow:0 8px 22px rgba(74,53,43,.2)}
.vbd-pin img{display:block;width:100%;height:auto}
.vbd-pin::before{content:"";position:absolute;top:-11px;left:50%;width:74px;height:22px;margin-left:-37px;background:rgba(203,92,62,.55);transform:rotate(3deg)}
.vbd-p1{left:2%;top:0;width:210px;transform:rotate(-7deg);background:#fde9dc}
.vbd-p2{right:2%;top:10px;width:230px;transform:rotate(6deg);background:#efe6f7}
.vbd-p2::before,.vbd-p4::before{background:rgba(120,90,170,.45)}
.vbd-p3{left:5%;bottom:0;width:220px;transform:rotate(5deg);background:#fff}
.vbd-p4{right:4%;bottom:6px;width:200px;transform:rotate(-6deg);background:#fff6d8}
.vbd-p5{left:20%;top:38%;width:150px;transform:rotate(-3deg)}
.vbd-word{position:absolute;z-index:1;font-family:var(--serif);color:#2e2118;background:#ffd95e;padding:7px 16px 8px;font-size:22px;
  box-shadow:0 4px 12px rgba(74,53,43,.18)}
.vbd-w1{left:20%;top:7%;transform:rotate(4deg)}
.vbd-w2{right:21%;top:3%;transform:rotate(-5deg);background:#cb5c3e;color:#fff}
.vbd-w3{right:20%;bottom:4%;transform:rotate(3deg);background:#fff;font-size:19px}
.vbd-w4{left:23%;bottom:6%;transform:rotate(-4deg);background:#3d2a5c;color:#fff;font-size:19px}
.vbd-credit{text-align:center;font-size:13px;color:#7a6756;margin:26px 0 0}
.vbd-bring{display:grid;grid-template-columns:1fr 1fr;gap:20px;margin-top:8px}
.vbd-way{background:#fff;border:1px solid rgba(74,53,43,.14);border-radius:14px;padding:20px 22px}
.vbd-way h3{font-family:var(--serif);font-size:22px;margin:0 0 8px;color:#2e2118}
.vbd-way p{margin:0;font-size:15.5px;line-height:1.55;color:#5b4a3c}
@media(max-width:1020px){
  .vbd-board{display:grid;grid-template-columns:repeat(4,1fr);gap:16px 12px;min-height:0;align-items:center}
  .vbd-mid{grid-column:1/-1;order:-1;margin:0 auto 18px}
  .vbd-pin{position:relative;left:auto;right:auto;top:auto;bottom:auto;width:auto}
  .vbd-p5,.vbd-word{display:none}
}
@media(max-width:560px){.vbd-hero{padding-top:120px}.vbd-mid{padding:30px 20px 26px}.vbd-pin{padding:6px 6px 8px}.vbd-pin::before{width:44px;margin-left:-22px;height:16px;top:-8px}
  .vbd-bring{grid-template-columns:1fr}}
</style>"""


def build_vision_board():
    """The vision board day with FCI: a guided group activity, nothing to do with the project's
    work. Sign-ups go to their own "vision-board" tab of the submissions sheet, like the Elissa
    session. No meeting link on the page: it is emailed to the list beforehand. All the CSS is
    in the page and prefixed vbd-, so nothing here can touch the rest of the site."""
    preview = bool(os.environ.get("VISION_PREVIEW"))
    if not VISION["when"] and not preview:
        return
    when = VISION["when"] or "Date to be announced"
    time_ = VISION["time"] or "January 2027"
    give_form = DONATE_FORM_URL
    sheet = FORM_SHEET
    art = ALYSSA_ART
    pins = "".join(
        f'<figure class="vbd-pin vbd-p{n}"><img src="{img(f, 600)}" alt="{esc(alt)}" loading="lazy"></figure>'
        for n, (f, alt) in enumerate(art, 1))
    if VISION["photo"]:
        pins += (f'<figure class="vbd-pin vbd-p5"><img src="{img(VISION["photo"], 600)}" '
                 f'alt="Ines Said holding a vision board she made" loading="lazy"></figure>')
    form = f"""
<form id="vb-rsvp" class="nice" novalidate>
<input type="hidden" name="_form" value="vision-board">
<input type="hidden" name="_t" value=""><input type="hidden" name="_js" value="">
<p class="hp" aria-hidden="true"><label>Leave this empty<input name="url" tabindex="-1" autocomplete="off"></label></p>
<label for="vb-name">Your name <span>*</span></label>
<input id="vb-name" name="name" required autocomplete="name">
<label for="vb-email">Email address, where we send the link <span>*</span></label>
<input id="vb-email" name="email" type="email" required autocomplete="email">
<label for="vb-heard">How did you hear about this workshop?</label>
<input id="vb-heard" name="heard_via" placeholder="Optional">
<label for="vb-how">How will you make yours?</label>
<select id="vb-how" name="making">
<option value="">Not sure yet</option>
<option value="paper">On paper, with scissors and glue</option>
<option value="screen">On my iPad or computer</option>
</select>
<label for="vb-q">One thing you hope 2027 brings</label>
<textarea id="vb-q" name="hope" rows="2" placeholder="Optional"></textarea>
<label class="fcheck"><input type="checkbox" name="updates" value="yes"> I would like to receive updates from Tanit XR</label>
<button type="submit" class="btn btn-gold">Save my spot</button>
<p id="vb-said" class="fm-err" hidden role="status"></p>
<div id="vb-give" hidden style="margin-top:16px;padding:18px 20px;border-radius:14px;background:var(--cloud)">
<p style="margin:0 0 12px">While you are here: this workshop is free, like everything Tanit XR makes. Everyone on the
team is a volunteer, so a gift goes straight to preserving Tunisia’s heritage. Donations go through our fiscal sponsor,
Florida Community Innovation, a U.S. 501(c)(3), so they are tax-deductible. Even $10 helps.</p>
<a class="btn btn-gold" href="{give_form}" target="_blank" rel="noopener" onclick="window.tx&&tx('vision_donate_after_signup')">Make a tax-deductible gift</a>
</div>
<noscript><p class="fhint">This form needs JavaScript. Please email
<a href="mailto:info@tanitxr.org?subject=Vision%20board%20workshop">info@tanitxr.org</a> to save your spot.</p></noscript>
</form>
<script>
(function(){{
  var f = document.getElementById('vb-rsvp'), said = document.getElementById('vb-said');
  if (!f) return;
  var SHEET = {sheet!r};
  var opened = Date.now();
  // these three messages live in the script, which the page translation never touches
  var W = ({{
    fr: {{sending: 'Envoi…', saved: 'Place réservée',
          thanks: 'Merci, votre place est réservée ! Nous vous enverrons par e-mail le lien pour rejoindre la séance avant l’atelier.'}},
    ar: {{sending: 'جارٍ الإرسال…', saved: 'تم حجز مكانك',
          thanks: 'شكرًا لك، أنت على القائمة! سنرسل إليك رابط الانضمام عبر البريد الإلكتروني قبل الورشة.'}}
  }})[(document.documentElement.lang || 'en').slice(0, 2)] || {{sending: 'Sending...', saved: 'Spot saved',
    thanks: 'Thank you, you are on the list! We will email you the link to join before the workshop.'}};
  f.addEventListener('submit', function(e){{
    e.preventDefault();
    if (!f.reportValidity()) return;
    // the sheet drops anything that looks automated; these two say a person sat on the page
    f.querySelector('[name=_t]').value = String(Date.now() - opened);
    f.querySelector('[name=_js]').value = String(Date.now()).split('').reverse().join('').slice(0, 8);
    var btn = f.querySelector('button[type=submit]');
    btn.disabled = true; btn.textContent = W.sending;
    var body = new URLSearchParams(new FormData(f));
    var sent = false;
    try {{ sent = navigator.sendBeacon(SHEET, body); }} catch (err) {{ sent = false; }}
    if (!sent) {{ try {{ fetch(SHEET, {{method:'POST', body: body, mode:'no-cors', keepalive:true}}); }} catch (err) {{}} }}
    f.querySelectorAll('input,textarea,select').forEach(function(el){{ el.disabled = true; }});
    btn.textContent = W.saved;
    said.hidden = false;
    said.textContent = W.thanks;
    var give = document.getElementById('vb-give');
    if (give) give.hidden = false;
    // bring the thank-you and the gift box into view, gently, without jumping past them
    var still = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
    var top = said.getBoundingClientRect().top + window.scrollY - 96;  // clear the sticky header
    try {{ window.scrollTo({{top: top, behavior: still ? 'instant' : 'smooth'}}); }} catch (err) {{ window.scrollTo(0, top); }}
    if (window.tx) tx('vision_rsvp');
  }});
}})();
</script>
<p class="fhint">The event is virtual and free. The link to join comes by email before it starts.
Questions: <a href="mailto:info@tanitxr.org">info@tanitxr.org</a>.</p>"""
    body = f"""{VISION_CSS}
<section class="vbd-hero">
<div class="vbd-board">
{pins}
<span class="vbd-word vbd-w1">2027</span>
<span class="vbd-word vbd-w2">together</span>
<span class="vbd-word vbd-w3">dream big</span>
<span class="vbd-word vbd-w4">make it real</span>
<div class="vbd-mid">
<div class="vbd-kicker">A virtual vision board day with Tanit XR and FCI</div>
<h1>Start the Year Strong, Together</h1>
<p>We all say we want to make a vision board. Then we sit in front of a blank page and it is hard to start. So let’s make them together, online, on Wednesday 6 January!</p>
<a class="btn btn-gold" href="#vb-rsvp">Save my spot</a>
</div>
</div>
<p class="vbd-credit">Illustrations: <a href="team/alyssa-george.html">Alyssa George</a>, Tanit XR volunteer</p>
</section>

<section class="pad" style="padding-top:38px"><div class="wrap">
<div class="dcv-facts">
<div class="dcv-fact"><small>When</small><b>{when}</b><span>{time_}</span></div>
<div class="dcv-fact"><small>Where</small><b>{VISION["where"]}</b><span>{VISION["where_sub"]}</span></div>
<div class="dcv-fact"><small>For</small><b>Everyone</b><span>Volunteers, friends<br>and anyone curious</span></div>
<div class="dcv-fact"><small>Cost</small><b>Free</b><span>Hosted by Tanit XR and<br>Florida Community Innovation</span></div>
</div>
<div class="dcv-grid">
<div>
<div class="eyebrow">No more blank page</div>
<h2 class="sec-title" style="margin-bottom:10px">The vision board you keep meaning to make</h2>
<p class="sec-sub" style="margin:0 0 14px">We all say we want to make a vision board. But sometimes it is daunting when you sit in front of a blank page, and it is hard to start. That is what this event is for.</p>
<p class="sec-sub" style="margin:0 0 14px">We will have prompts to create our boards together, and a space to share our hopes and desires for 2027. Sharing is always optional.</p>
<p class="sec-sub" style="margin:0 0 14px">And maybe you will find an accountability buddy!</p>
<p class="sec-sub" style="margin:0 0 20px">The event is virtual: we meet on Zoom, so you can join from anywhere. This is not a work meeting, and you do not need to be a volunteer or an artist.</p>
<div class="eyebrow">Two ways to make yours</div>
<div class="vbd-bring">
<div class="vbd-way"><h3>On paper</h3><p>Bring old magazines or pictures you printed, scissors, glue, and a board or a big sheet of paper.</p></div>
<div class="vbd-way"><h3>On a screen</h3><p>Join with only your iPad or your computer and build your board there.</p></div>
</div>
</div>
<div>
<div class="eyebrow">Save my spot</div>
{form}
</div>
</div>
</div></section>

<section class="pad dcv-band"><div class="wrap">
<div class="center"><div class="eyebrow">How it goes</div><h2 class="sec-title">Three simple steps</h2></div>
<div class="dcv-cards">
<div class="dcv-card"><div class="dcv-n">1</div><h3>Settle in</h3>
<p>We start with prompts, so nobody has to face a blank page alone.</p></div>
<div class="dcv-card"><div class="dcv-n">2</div><h3>Create together</h3>
<p>Everyone makes their board at the same time, on paper or on a screen, one prompt after another.</p></div>
<div class="dcv-card"><div class="dcv-n">3</div><h3>Share, if you want</h3>
<p>A space to share your hopes and desires for 2027, and maybe leave with an accountability buddy.</p></div>
</div>
</div></section>

<section class="pad"><div class="wrap center" style="max-width:760px">
<p class="sec-sub" style="margin:0 auto 18px">Hosted by Tanit XR, a nonprofit organization working to digitally
preserve Tunisia’s heritage, together with its fiscal sponsor, Florida Community Innovation (FCI).</p>
<p><a class="btn btn-gold" href="#vb-rsvp">Save my spot</a> &nbsp; <a class="btn btn-line" href="volunteer.html">Volunteer with us</a></p>
</div></section>"""
    page("vision-board.html", "Start the Year Strong, Together", body,
         active="community.html", share_img="vision-board-share.jpg",
         desc="A free virtual vision board day with Tanit XR and Florida Community Innovation: a guided group "
              "session with prompts to get past the blank page, on paper or on a screen, and a space to share your hopes for 2027.")


def build_about():
    """Laura, Oct 2026: impact, purpose, the goddess and the founder's story, in that order,
    with the words from the partnership deck."""
    body = f"""
{page_hero("About", "About", bg="sv-IMG_0511.jpg")}
<section class="pad"><div class="wrap center" style="max-width:820px">
<div class="eyebrow">Purpose</div>
<h2 class="sec-title">Named for Tanit, the Carthaginian goddess of protection</h2>
<p class="sec-sub" style="margin:0;font-size:18px">That is our mission, brought into the digital age. We train volunteers
worldwide in 3D photogrammetry to scan heritage sites on the ground. Students and skilled volunteers optimize, publish
and research the models, and they are shown in an interactive online virtual museum alongside other media. Our work in
Tunisia and beyond is a model for democratizing, protecting and sharing cultural heritage, committed to ethical
technology use and community engagement.</p>
</div>{people_strip()}</section>
<section class="pad" style="background:var(--cloud)"><div class="wrap">
<div class="center" style="max-width:820px;margin:0 auto 34px">
<div class="eyebrow">Impact</div>
<h2 class="sec-title">Democratizing the past</h2>
<p class="sec-sub" style="margin:0">A global community that digitizes, preserves, shares and experiences cultural heritage.</p>
</div>
<div class="acts">
<div class="act"><b>Digitizing at-risk heritage</b><p>Scanning sites and objects before they disappear or are damaged by neglect, conflict and a changing climate.</p></div>
<div class="act"><b>A virtual museum for everyone</b><p>Making artifacts accessible to researchers, students and communities worldwide, free, in a browser or a headset.</p></div>
<div class="act"><b>Hidden histories</b><p>Uncovering and preserving stories with archaeological research and digital restoration.</p></div>
<div class="act"><b>A global movement</b><p>Connecting educators, institutions and communities to celebrate and protect cultural heritage, in Tunisia first and now in Nigeria.</p></div>
</div>
<div class="stats icons" style="margin-top:44px">
<div><img src="{img('artifacts.png', 200, as_jpeg=False)}" alt="Artifacts scanned"><b style="color:var(--gold-text)">{stat('artifacts')}</b><span style="color:var(--gray)">3D models published</span></div>
<div><img src="{img('sites.png', 200, as_jpeg=False)}" alt="Sites documented"><b style="color:var(--gold-text)">{stat('sites')}</b><span style="color:var(--gray)">Sites Documented</span></div>
<div><img src="{img('volunteer-1.png', 200, as_jpeg=False)}" alt="Volunteers"><b style="color:var(--gold-text)">{stat('volunteers')}</b><span style="color:var(--gray)">Volunteers</span></div>
<div><img src="{img('global.png', 200, as_jpeg=False)}" alt="People reached online"><b style="color:var(--gold-text)">{stat('reach')}</b><span style="color:var(--gray)">People reached online</span></div>
</div>
<p class="center" style="margin-top:26px"><a class="btn btn-line" href="impact.html">Impact in numbers</a> &nbsp; <a class="btn btn-line" href="year-2026.html">Our 2026, in 3D</a></p>
</div></section>
<section class="pad"><div class="wrap">
<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:50px;align-items:center">
<div>
<h2 class="sec-title">Why I Started Tanit XR</h2>
<p>I grew up walking past the ruins of Carthage every day. To me, they were just there, a backdrop of my
childhood. But slowly I began to notice how pieces were missing, how mosaics cracked and crumbled, how
nothing was truly protected. Tunisia’s history is not kept in vaults or guarded museums. It is left in the
open air, vulnerable to time, weather and neglect. And every year, more of it disappears.</p>
<p>Tanit XR was born from the fear of losing this history forever and the belief that technology can change
the story. With 3D scanning, digital archiving and immersive storytelling, we can preserve what remains and
share it with the world. Each scan is more than data; it is a memory, a voice from the past, a way of
saying: we were here, and we matter.</p>
<p><b>– <a href="https://www.inessaid.com" target="_blank" rel="noopener"
style="color:var(--gold-text)">Ines Said</a>, Founder</b></p>
</div>
<img src="{img('img_4196.jpg', 1000)}" alt="Ines scanning at Carthage" style="border-radius:14px" loading="lazy">
</div>
</div></section>
<section class="pad" style="background:var(--cloud)"><div class="wrap"><div class="prose">
<img src="{img('oxford-exchange-leadership.jpg', 1400)}" alt="The leadership team together in Tampa" style="border-radius:14px;width:100%;margin-bottom:26px" loading="lazy">
<h2 style="margin-top:0">A nonprofit, by volunteers</h2>
<p>Tanit XR operates under fiscal sponsorship with Florida Community Innovation, a U.S. 501(c)(3) nonprofit, which
lets us accept tax-deductible donations while we grow toward a fully independent organization. Nobody is paid.
Our work advances <b>Sustainable Development Goal 11.4</b>, safeguarding cultural and natural heritage.</p>
<p><a href="team.html" style="color:var(--gold-text);font-weight:700">Meet the team →</a> &nbsp;
<a href="community.html" style="color:var(--gold-text);font-weight:700">How the community works →</a></p>
</div></div></section>
<section class="band pad"><div class="bg" style="background-image:url({img('img_4615-copy.jpg', 1800)})"></div>
<div class="wrap center">
<div class="eyebrow">Become a volunteer</div>
<h2 class="sec-title">Join us to protect Tunisia’s Heritage</h2>
<p class="sec-sub" style="color:rgba(255,255,255,.85)">You don’t need to be an archaeologist or a
technologist to make an impact. Our first scans were made with a phone. Whether on the ground in Tunisia or
helping remotely, every volunteer contributes to preserving history.</p>
<a class="btn btn-gold" href="volunteer.html">Volunteer</a>
</div></section>"""
    page("about.html", "About", body,
         desc="Why Tanit XR exists: named for Tanit, the Carthaginian goddess of protection, a volunteer community that scans Tunisia's endangered heritage in 3D and gives it away free.")


def build_contact():
    body = f"""
{page_hero("Contact", "Contact", bg="sv-IMG_7959.jpg", pos="center 35%")}
<section class="pad"><div class="wrap">
<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:56px">
<div>
<h2 class="sec-title">Send us your questions or feedback</h2>
<p style="color:var(--gray)">We’ll get back to you as soon as we can.</p>
<form class="nice" action="{FORM_ENDPOINT}" method="POST">
<input type="hidden" name="_subject" value="Contact form, tanitxr.org">
<input type="hidden" name="_form" value="contact">
<input type="hidden" name="_captcha" value="true">
{thanks_next("contact")}
<input type="text" name="_honey" style="display:none">
<input type="text" name="url" class="hp" tabindex="-1" autocomplete="off" aria-hidden="true">
<input type="hidden" name="_t" value=""><input type="hidden" name="_js" value="">
<label class="req" for="cname">Full Name</label>
<input id="cname" name="name" required>
<label class="req" for="cemail">Email Address</label>
<input id="cemail" name="email" type="email" required>
<label class="req" for="csub">Subject</label>
<input id="csub" name="_subject_line" required>
<label class="req" for="cmsg">Message</label>
<textarea id="cmsg" name="message" required></textarea>
<button class="btn btn-gold" type="submit">Send Message</button>
</form>
</div>
<div>
<img src="{img('aug-PXL_0811_174938.jpg', 900)}" alt="Sidi Bou Said, Tunisia"
style="border-radius:14px" loading="lazy">
<p style="margin-top:26px"><b>Email:</b> <a href="mailto:{EMAIL}" style="color:var(--gold-text)">{EMAIL}</a><br>
<b>Phone:</b> {PHONE}</p>
</div></div>
</div></section>
<section class="band pad"><div class="wrap center">
<div class="eyebrow">Become a volunteer</div>
<h2 class="sec-title">Join us to protect Tunisia’s Heritage</h2>
<p class="sec-sub" style="color:rgba(255,255,255,.85)">You don’t need to be an archaeologist or a
technologist to make an impact. Our first scans were made with a phone. Whether on the ground in Tunisia or
helping remotely, every volunteer contributes to preserving history.</p>
<a class="btn btn-gold" href="volunteer.html">Apply Now</a>
</div></section>"""
    page("contact.html", "Contact", body,
         desc="Reach Tanit XR: write to info@tanitxr.org about volunteering, partnerships, press, speaking, or using our free 3D models of Tunisian heritage in teaching and research.")


def build_partners():
    """For companies and foundations: what working with Tanit XR looks like, without amounts."""
    offers = [
        ("Your team's hours, on real work",
         "Skills-based volunteering with a clear task: optimise a scan for the web, research an object's history, "
         "translate a label into French or Arabic, build a piece of the virtual museum. Half a day or a season, "
         "online, with a volunteer of ours alongside. Everything your team makes is published under their names."),
        ("Adopt a gallery in the virtual museum",
         "The museum is ours to build, room by room. Fund one gallery, from its walls to the objects inside and the "
         "stories Nura tells there, and it carries your name in the browser and in the headset."),
        ("Build an immersive experience with us",
         "Your developers and designers, our volunteers and our published scans, one weekend or one quarter: an AR "
         "lesson, a VR room, a piece for your own event. The kind of project your team asks to be part of."),
        ("Learn to capture in 3D with a phone",
         "A workshop for your team on phone photogrammetry, on objects and places we are free to scan, with the "
         "method our volunteers use. A skill people keep, and a new way to look at the street they walk every day."),
        ("A talk, a workshop or a room at your event",
         "Our founder and team speak on community XR, phone 3D capture and heritage at risk: AWE, Voices of VR, Georgia "
         "Tech, the El Jem conference. Or we bring the 3D experience and a headset to your conference or office, with "
         "a volunteer to guide people through it."),
    ]
    offer_html = "".join(f'<div class="act"><b>{esc(t)}</b><p>{esc(d)}</p></div>' for t, d in offers)
    gets = [
        "Impact you can point at: every gallery, experience and piece your support made possible is public, in 3D, with your name beside it.",
        "Numbers, monthly: visits, objects viewed, people trained, volunteer hours, from the same counter we use ourselves.",
        "Stories your communications team can use: volunteers, sites, a storm, a rescue, with pictures we take ourselves.",
        "Your logo on the site, in the experience and at our events, and a mention in every newsletter edition.",
        "Employees who learned something real and can show their families what they helped keep.",
        "A tax-deductible gift through our fiscal sponsor, Florida Community Innovation, a U.S. 501(c)(3).",
    ]
    gets_html = "".join(f'<li>{esc(g)}</li>' for g in gets)
    body = f"""
{page_hero("Partner with us", "Partner with us", bg="sv-IMG_0511.jpg")}
<section class="pad-sm" style="padding-bottom:0">{people_strip()}</section>
<section class="pad"><div class="wrap">
<div class="center" style="max-width:760px;margin:0 auto 44px">
{art_spot("alyssa-illustration-2.png", "A globe with Tanit XR volunteers standing on every continent")}
<div class="eyebrow">For companies and foundations</div>
<h2 class="sec-title">Keep a country's memory, with your name on it</h2>
<p class="sec-sub">Tanit XR is eighty-five volunteers on four continents who bring Tunisia's endangered heritage
into 3D and publish it free. A partnership pays for the museum, the experiences and the training, and gives your
team a real part in it. Workshops, talks and consulting for institutions are part of what we offer.</p>
<p style="margin-top:18px"><a class="btn btn-gold" href="mailto:{EMAIL}?subject=Partnering%20with%20Tanit%20XR">Write to us</a>
&nbsp; <a class="btn btn-line" href="explore.html?tour=1">Take the four-minute guided visit</a></p>
</div>
<h3 class="sec-title" style="font-size:26px;text-align:center;margin-bottom:8px">What a partnership can look like</h3>
<p class="sec-sub center" style="margin:0 auto 26px;max-width:640px">Pick one, or shape one with us. We build each partnership around your team and your budget.</p>
<div class="acts">{offer_html}</div>
</div></section>
<section class="band pad"><div class="wrap center">
<div class="eyebrow">Start the conversation</div>
<h2 class="sec-title">Fifteen minutes is enough to see if this fits</h2>
<p class="sec-sub" style="color:rgba(255,255,255,.82)">Tell us about your team and what matters to you. We come back with two or three ways to work together, with real numbers.</p>
<a class="btn btn-gold" href="mailto:{EMAIL}?subject=Partnering%20with%20Tanit%20XR">Email {EMAIL}</a>
&nbsp; <a class="btn btn-line" style="color:#fff;border-color:rgba(255,255,255,.6)" href="explore.html?tour=1">See the experience first</a>
</div></section>"""
    page("partners.html", "Partner with us", body, active="about.html",
         desc="For companies and foundations: how to partner with Tanit XR, from teaching your team to scan to adopting a site in the virtual museum.")


def build_support():
    tiers = [
        ("$25", "Help cover basic costs for scanning a site: like transportation, mobile data for uploads, "
                "and backup storage."),
        ("$50", "Cover a month of hosting and software for the open archive and the volunteers who optimize "
                "and publish models."),
        ("$250", "Run a free workshop or course session for the community, Splats With Phones, history lessons, "
                 "mentoring and interview prep for students."),
        ("$500", "Sponsor a community scanning and site clean-up day with local volunteers, covering travel, meals "
                 "and shared equipment, and start compensating local contributors for their time."),
        ("$1,000", "Build out the virtual museum and save toward professional scanning gear such as the XGRIDS "
                   "PortalCam, so the community can capture more than a phone allows."),
    ]
    tier_html = "".join(f'<div class="tier"><b class="amt">{a}</b><p>{d}</p></div>' for a, d in tiers)
    body = f"""
{page_hero("Support", "Support", bg="img_7396-copy.jpg")}
<section class="pad-sm" style="padding-bottom:0">{people_strip()}</section>
<section class="pad"><div class="wrap"><div class="prose">
<p>Tanit XR is run entirely by volunteers. Nobody is paid, and most of what you see here, the scanning
trips, the tools, the hosting, the hackathon prizes, has so far been paid out of our founders' own pockets.
That cannot last, and it should not.</p>
<p>A donation goes straight into the work: a volunteer's bus fare and mobile data for a field trip, a
month of hosting for the free archive, a workshop that teaches someone in Tunisia to capture their own
heritage, and one day a proper scanner so the community can record more than a phone allows. Here is what
each amount does.</p>
<p class="center" style="margin:34px 0">
<a class="btn btn-gold" style="font-size:17px;padding:16px 44px" href="{DONATE_URL_SUPPORT}"
target="_blank" rel="noopener">DONATE HERE</a></p>
<div class="sup-qr"><a class="sup-qr-code" href="{DONATE_FORM}" target="_blank" rel="noopener" aria-label="Donate">{open(os.path.join(HERE, "ref", "donate-qr.svg")).read()}</a>
<div><b>Scan to donate</b><span>Point your phone camera at the code, or tap it if you are already on your phone.</span></div></div>
</div>
<div class="tiers" style="margin-top:30px">{tier_html}</div>
<p class="center" style="margin-top:34px;color:var(--gray);font-size:14px">Donations are tax-deductible
through our fiscal sponsor, Florida Community Innovation, a U.S. 501(c)(3) nonprofit.</p>
</div></section>"""
    page("support.html", "Support", body,
         desc="Support Tanit XR: donations are tax deductible through our fiscal sponsor, Florida Community Innovation, and pay for field trips, training and the free 3D archive. Nobody here is paid.")


def build_impact():
    """The numbers a funder asks for, on one page, with the date each was counted."""
    st = COLLECTION_STATS or {}
    updated = _stats.get("updated", "")
    # "checked" holds the date each number was last verified; "updated" is the fallback
    checked = _stats.get("checked", {})
    rows = [
        (_stats["artifacts"], "3D models published on Sketchfab", "Sketchfab, public models on the Tanit XR profile", checked.get("artifacts", updated)),
        (_stats["sites"], "heritage sites documented", "distinct places in the archive", checked.get("sites", updated)),
        (_stats["volunteers"], "volunteers on four continents", "Slack and the Thursday call", checked.get("volunteers", updated)),
        (_stats["reach"], "people reached by the founder's posts", "LinkedIn creator analytics, 18 Aug 2025 to 21 Sep 2026", checked.get("reach", updated)),
    ]
    if st.get("object_views"):
        rows += [
            (st.get("objects"), "objects in the browser Collection", "the Explore page", st.get("as_of", "")),
            (st.get("object_views"), "times an object was opened in the Collection", "GoatCounter, no cookies", st.get("as_of", "")),
            (st.get("experience_views"), "people who opened the Collection", "GoatCounter, one per visitor per day", st.get("as_of", "")),
        ]
    trs = "".join(f'<tr><td class="n">{n:,}</td><td>{esc(w)}</td><td>{esc(src)}</td><td>{esc(str(d))}</td></tr>'
                  for n, w, src, d in rows if n)
    body = f"""
{page_hero("Impact in numbers", '<a href="about.html">About</a> &nbsp;›&nbsp; Impact', bg="sv-IMG_0511.jpg", pos="center 40%")}
<section class="pad-sm" style="padding-bottom:0">{people_strip()}</section>
<section class="pad"><div class="wrap" style="max-width:860px">
<div class="eyebrow">What we count, and how</div>
<h2 class="sec-title">Every number here has a source and a date</h2>
<p class="sec-sub">Tanit XR is run entirely by volunteers. Nobody is paid, and everything we make is free.
These are the figures we give funders and partners; each one says where it was counted and when.
The website counts with GoatCounter, which uses no cookies and identifies nobody, so all of it can be quoted in public.</p>
<div class="tw"><table class="impact">
<thead><tr><th>Number</th><th>What it counts</th><th>Source</th><th>Counted</th></tr></thead>
<tbody>{trs}</tbody></table></div>
<h3 style="margin-top:36px">What the Collection measures on its own</h3>
<p>Objects looked at and turned by hand, minutes spent, objects seen per visit, badges earned, galleries opened,
shares by network, posters made, guided visits started and finished, headset and phone AR sessions, and which of
Nura's invitations (share, donate, join, subscribe) people accept. Reports come out weekly; the monthly series
starts with September 2026 and goes into every application after that.</p>
<h3 style="margin-top:28px">Kept by hand, quarterly</h3>
<ul>
<li>Volunteers active this quarter, the countries they live in, hours contributed.</li>
<li>Objects scanned, optimized and modelled; sites documented; models published open.</li>
<li>Newsletter subscribers and open rate; LinkedIn newsletter reach.</li>
<li>Workshops, talks and school sessions, and the people reached in person.</li>
<li>Press and mentions; partnerships signed.</li>
</ul>
<h3 style="margin-top:28px">Recognition</h3>
<ul>
<li>Auggie Awards 2026, finalist, Best Societal Impact.</li>
<li>El Jem Conference 2026, paper in English, French and Tunisian Arabic.</li>
<li>AWE USA 2026 talk: From Scans to XR, a practical pipeline for cultural heritage.</li>
<li>Voices of VR podcast, Al Jazeera, Niantic Spatial interview, XR Women Museum exhibitions.</li>
</ul>
<p style="margin-top:30px;color:var(--gray);font-size:14.5px">Tanit XR is fiscally sponsored by Florida Community Innovation, a U.S. 501(c)(3).
For a PDF of this page for a grant annex, print it from your browser, or write to
<a href="mailto:info@tanitxr.org">info@tanitxr.org</a>.</p>
<p style="margin-top:18px"><a class="btn btn-gold" href="/{LANG_DIRS[LANG]}explore/?tour=1">Take the four-minute guided visit</a>
<a class="btn btn-line" href="partners.html">Partner with us</a></p>
</div></section>"""
    page("impact.html", "Impact in numbers", body, active="about.html", trending=False,
         desc="What Tanit XR has done so far, in numbers with a source and a date: 3D models published, sites documented, volunteers, reach, and what the browser Collection counts.")


# ---------------------------------------------------------------- the year in review

Y26_CSS = """
<style>
.y26{background:var(--ink);color:#fff;overflow:hidden}
.y26 a:not(.btn):not(.y26-piece):not(.y26-face){color:var(--gold)}
.y26-light a:not(.btn):not(.y26-piece){color:var(--gold-text)}
.y26-hero{position:relative;min-height:100vh;display:flex;align-items:flex-end;padding:190px 0 90px}
.y26-hero .y26-bg{position:absolute;inset:0;background-size:cover;background-position:center 30%;opacity:.5}
.y26-hero:after{content:"";position:absolute;inset:0;background:linear-gradient(180deg,rgba(17,21,24,.35),rgba(17,21,24,.2) 40%,var(--ink))}
.y26-hero .wrap{position:relative;z-index:1}
.y26-kick{font-size:13px;letter-spacing:.3em;text-transform:uppercase;color:var(--gold);font-weight:700;margin-bottom:18px}
.y26-hero h1{font-size:clamp(46px,9vw,124px);line-height:.98;max-width:11ch}
.y26-hero h1 em{font-style:normal;color:var(--gold)}
.y26-hero p{font-size:clamp(18px,2vw,23px);max-width:640px;margin:26px 0 30px;color:rgba(255,255,255,.88)}
.y26-sec{padding:96px 0;position:relative}
.y26-h{font-family:var(--serif);font-size:clamp(30px,4.6vw,56px);line-height:1.08;margin-bottom:16px;max-width:20ch}
.y26-lead{color:rgba(255,255,255,.78);max-width:680px;font-size:18px}
.y26-nums{display:grid;grid-template-columns:repeat(3,1fr);gap:1px;background:rgba(255,255,255,.14);border:1px solid rgba(255,255,255,.14);margin-top:46px}
.y26-num{background:var(--ink);padding:38px 28px}
.y26-num b{display:block;font-family:var(--serif);font-weight:400;font-size:clamp(50px,7vw,96px);line-height:1;color:var(--gold)}
.y26-num span{display:block;margin-top:12px;font-size:17px;color:#fff}
.y26-num small{display:block;margin-top:6px;font-size:13.5px;color:rgba(255,255,255,.55);line-height:1.5}
.y26-month{display:grid;grid-template-columns:minmax(0,1.05fr) minmax(0,1fr);gap:56px;align-items:center;padding:60px 0;border-top:1px solid rgba(255,255,255,.12)}
.y26-month.y26-flip .y26-pic{order:2}
.y26-pic{position:relative}
.y26-pic img{width:100%;aspect-ratio:4/3;object-fit:cover;border-radius:6px}
.y26-pic.y26-tall img{aspect-ratio:4/5}
.y26-pic figcaption{font-size:13px;color:rgba(255,255,255,.55);margin-top:9px}
.y26-pair{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.y26-when{font-family:var(--serif);font-size:clamp(54px,8vw,104px);line-height:.9;color:rgba(255,205,5,.22);margin-bottom:6px}
.y26-month h3{font-size:clamp(25px,3vw,36px);margin-bottom:14px}
.y26-month p{color:rgba(255,255,255,.82);margin-bottom:12px}
.y26-month p b{color:#fff}
.y26-tag{display:inline-block;border:1px solid var(--gold);color:var(--gold);border-radius:99px;padding:4px 14px;font-size:13px;letter-spacing:.04em;margin:6px 8px 0 0}
.y26-light{background:#f6f1e6;color:var(--ink)}
.y26-light .y26-lead{color:#4a5258}
.y26-light .y26-kick{color:var(--gold-text)}
.y26-made{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:18px;margin-top:40px}
.y26-piece{background:#fff;border-radius:6px;overflow:hidden;text-decoration:none;color:var(--ink);box-shadow:0 1px 0 rgba(0,0,0,.06)}
.y26-piece img{width:100%;aspect-ratio:1;object-fit:cover;background:#1b2126}
.y26-piece div{padding:12px 14px 15px}
.y26-piece b{display:block;font-size:15px;line-height:1.35}
.y26-piece span{font-size:13px;color:var(--gold-text);font-weight:700}
.y26-quote{border-inline-start:3px solid var(--gold);padding:4px 0 4px 20px;margin:22px 0 0;font-family:var(--slab);font-size:17px;color:rgba(255,255,255,.92)}
.y26-quote cite{display:block;font-style:normal;font-family:var(--sans);font-size:14px;color:rgba(255,255,255,.6);margin-top:8px}
.y26-says{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:22px;margin-top:38px}
.y26-say{background:#fff;border-radius:6px;padding:28px 28px 24px;border-top:4px solid var(--gold)}
.y26-say p{font-family:var(--slab);font-size:17px;line-height:1.65}
.y26-say cite{display:block;font-style:normal;font-size:14px;color:#4a5258;margin-top:16px}
.y26-split{display:grid;grid-template-columns:1fr 1fr;gap:60px;align-items:center}
.y26-split img{border-radius:6px;width:100%}
.y26-list{list-style:none;margin-top:26px}
.y26-list li{display:flex;gap:18px;align-items:baseline;padding:14px 0;border-top:1px solid rgba(255,255,255,.14)}
.y26-light .y26-list li{border-color:rgba(0,0,0,.12)}
.y26-list b{font-family:var(--serif);font-weight:400;font-size:34px;color:var(--gold);min-width:4.2ch}
.y26-light .y26-list b{color:var(--gold-text)}
.y26-wall{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:26px 18px;margin-top:44px}
.y26-face{text-align:center;text-decoration:none;color:#fff}
.y26-face img{width:104px;height:104px;border-radius:50%;object-fit:cover;margin:0 auto 12px;border:2px solid rgba(255,205,5,.6)}
.y26-face b{display:block;font-size:15.5px;line-height:1.3}
.y26-face span{display:block;font-size:13px;color:rgba(255,255,255,.6);line-height:1.4;margin-top:3px}
.y26-also{margin-top:44px;color:rgba(255,255,255,.8);max-width:900px}
.y26-also b{color:#fff}
.y26-end{text-align:center;padding:110px 0 120px}
.y26-end img{width:min(340px,70%);margin:0 auto 26px}
.y26-end h2{font-size:clamp(36px,6vw,76px);line-height:1.02}
.y26-end p{max-width:620px;margin:20px auto 30px;color:rgba(255,255,255,.8)}
.y26-recap{display:flex;flex-wrap:wrap;justify-content:center;gap:10px 34px;margin:0 auto 34px;max-width:900px}
.y26-recap div{font-size:15px;color:rgba(255,255,255,.75)}
.y26-recap b{font-family:var(--serif);font-weight:400;font-size:30px;color:var(--gold);margin-inline-end:8px}
.y26-src{font-size:13px;color:rgba(255,255,255,.5);max-width:820px;margin:44px auto 0;line-height:1.6}
.y26-rise{opacity:0;transform:translateY(26px);transition:opacity .7s ease,transform .7s ease}
.y26-rise.y26-in{opacity:1;transform:none}
@media (prefers-reduced-motion:reduce){.y26-rise{opacity:1;transform:none;transition:none}}
@media (max-width:860px){
 .y26-nums{grid-template-columns:1fr 1fr}
 .y26-month,.y26-split{grid-template-columns:1fr;gap:26px}
 .y26-month.y26-flip .y26-pic{order:0}
 .y26-sec{padding:70px 0}
}
@media (max-width:480px){.y26-nums{grid-template-columns:1fr}}
</style>"""

Y26_JS = """
<script>
(function(){
  var still = window.matchMedia && matchMedia('(prefers-reduced-motion:reduce)').matches;
  function count(el){
    var n = parseInt(el.getAttribute('data-n'), 10), suf = el.getAttribute('data-suf') || '';
    if (still || !n) { el.textContent = n.toLocaleString() + suf; return; }
    var t0 = null, dur = 1400;
    function step(t){ if(!t0) t0 = t; var p = Math.min(1,(t-t0)/dur), e = 1-Math.pow(1-p,3);
      el.textContent = Math.round(n*e).toLocaleString() + suf; if(p<1) requestAnimationFrame(step); }
    requestAnimationFrame(step);
  }
  var seen = new WeakSet();
  if (!('IntersectionObserver' in window)) {
    document.querySelectorAll('.y26-rise').forEach(function(e){ e.classList.add('y26-in'); });
    document.querySelectorAll('[data-n]').forEach(count); return;
  }
  var io = new IntersectionObserver(function(es){ es.forEach(function(en){
    if(!en.isIntersecting || seen.has(en.target)) return; seen.add(en.target);
    en.target.classList.add('y26-in');
    en.target.querySelectorAll('[data-n]').forEach(count);
    if (en.target.hasAttribute('data-n')) count(en.target);
    var k = en.target.getAttribute('data-y26'); if (k && window.tx) tx('year_2026/' + k);
  }); }, {threshold:.18});
  document.querySelectorAll('.y26-rise').forEach(function(e){ io.observe(e); });
})();
</script>"""


Y26S_CSS = """
<style>
header.site{display:none}
.y26s{position:relative;height:100vh;height:100dvh;min-height:560px;background:#0d1114;color:#fff;overflow:hidden;
  user-select:none;-webkit-user-select:none;touch-action:pan-y}
.y26s-glow{position:absolute;inset:-20%;background:radial-gradient(40% 40% at 70% 35%,rgba(255,205,5,.20),transparent 70%),
  radial-gradient(45% 45% at 20% 80%,rgba(196,84,52,.22),transparent 70%);animation:y26s-drift 16s ease-in-out infinite alternate;pointer-events:none}
@keyframes y26s-drift{to{transform:translate(4%,-3%) scale(1.08)}}
.y26s-top{position:absolute;top:0;left:0;right:0;z-index:6;padding:12px 16px 0}
.y26s-bars{display:flex;gap:4px}
.y26s-bars i{flex:1;height:3px;border-radius:3px;background:rgba(255,255,255,.22);overflow:hidden}
.y26s-bars i b{display:block;height:100%;width:0;background:var(--gold)}
.y26s-bars i.y26s-done b{width:100%}
.y26s-ctl{display:flex;align-items:center;justify-content:space-between;margin-top:10px}
.y26s-ctl a.y26s-logo{display:flex;align-items:center;gap:10px;color:#fff;text-decoration:none;font-size:13px;letter-spacing:.22em;text-transform:uppercase;font-weight:700}
.y26s-ctl a.y26s-logo img{height:58px;width:auto}
.y26s-slide[data-key=doors] .y26s-trio b{font-size:clamp(34px,min(5.6vw,9vh),80px)}
@media(min-width:821px){.y26s-slide[data-key=doors] .y26s-trio{flex-wrap:nowrap;margin-top:12px}.y26s-slide[data-key=doors] .y26s-fp{margin-bottom:12px}.y26s-slide[data-key=doors] .y26s-fp img{height:clamp(80px,15vh,150px)}}
@media(min-width:821px) and (max-height:700px){.y26s-slide[data-key=doors] .y26s-h{font-size:clamp(26px,6vh,44px)}.y26s-slide[data-key=doors] .y26s-p{font-size:15px;line-height:1.5;margin-top:10px!important}.y26s-slide[data-key=doors] .y26s-trio div span{margin-top:4px;font-size:13px}}
.y26s-pills{display:flex;flex-wrap:wrap;gap:8px;margin:14px 0 4px}
.y26s-pills span{border:1px solid var(--gold);color:var(--gold);border-radius:99px;padding:6px 14px;font-size:14px;font-weight:600}
.y26s-btns{display:flex;gap:6px;align-items:center}
.y26s-give{background:var(--gold);color:#111518;font-weight:700;font-size:13px;letter-spacing:.04em;text-decoration:none;padding:0 15px;height:38px;border-radius:19px;display:flex;align-items:center;margin-right:6px}
.y26s-give:hover{background:var(--gold-dark)}
.y26s-btns button{width:38px;height:38px;border-radius:50%;border:1px solid rgba(255,255,255,.28);background:rgba(13,17,20,.5);color:#fff;font-size:15px;cursor:pointer}
.y26s-btns button:hover{border-color:var(--gold);color:var(--gold)}
.y26s-lang{position:relative;display:flex;align-items:center;gap:5px;height:38px;padding:0 12px;border-radius:19px;border:1px solid rgba(255,255,255,.28);background:rgba(13,17,20,.5);color:#fff;font-size:13px;font-weight:700;letter-spacing:.04em;cursor:pointer}
.y26s-lang:hover,.y26s-lang:focus-within{border-color:var(--gold);color:var(--gold)}
.y26s-lang svg{width:15px;height:15px;flex:none}
.y26s-lang select{position:absolute;inset:0;width:100%;height:100%;opacity:0;cursor:pointer;font-size:16px}
@media(max-width:480px){.y26s-btns{gap:5px}.y26s-btns button{width:34px;height:34px}.y26s-give,.y26s-lang{height:34px;padding:0 10px}.y26s-give{margin-right:0}.y26s-ctl a.y26s-logo img{height:50px}}
.y26s-canvas{position:absolute;z-index:1;right:0;top:0;width:54%;height:100%;opacity:0;transition:opacity .5s;cursor:grab;touch-action:none}
.y26s-canvas.y26s-on{opacity:1}
.y26s-zoom{position:absolute;z-index:4;right:22px;bottom:84px;display:none;flex-direction:column;gap:8px}
.y26s-canvas.y26s-on~.y26s-zoom{display:flex}
.y26s-zoom button{width:42px;height:42px;border-radius:50%;border:1px solid rgba(255,255,255,.45);background:rgba(10,14,18,.6);color:#fff;font-size:22px;line-height:1;cursor:pointer}
.y26s-zoom button:hover{border-color:var(--gold);color:var(--gold)}
.y26s-slide{position:absolute;inset:0;z-index:2;display:grid;grid-template-columns:46% 54%;align-items:center;
  padding:96px 5vw 70px;opacity:0;visibility:hidden;pointer-events:none;transition:opacity .45s,visibility .45s}
.y26s-slide.y26s-now{opacity:1;visibility:visible}
.y26s-text{pointer-events:auto;max-width:560px}
.y26s-media{position:relative;height:100%;display:flex;align-items:center;justify-content:center;min-height:0}
.y26s-wide{grid-template-columns:1fr;justify-items:center;text-align:center}
.y26s-wide .y26s-text{max-width:900px}
.y26s-kick{font-size:13px;letter-spacing:.28em;text-transform:uppercase;color:var(--gold);font-weight:700;margin-bottom:16px}
.y26s-big{font-family:var(--serif);font-size:clamp(76px,15vw,210px);line-height:.9;color:var(--gold)}
.y26s-h{font-family:var(--serif);font-size:clamp(30px,4.6vw,62px);line-height:1.05}
.y26s-h em{font-style:normal;color:var(--gold)}
.y26s-p{font-size:clamp(16px,1.5vw,20px);color:rgba(255,255,255,.84);margin-top:18px;line-height:1.6}
.y26s-p b{color:#fff}
.y26s-credit{display:inline-block;margin-top:18px;font-size:13.5px;color:rgba(255,255,255,.6)}
.y26s-hint{position:absolute;bottom:8%;left:50%;transform:translateX(-50%);font-size:12.5px;letter-spacing:.14em;text-transform:uppercase;
  color:rgba(255,255,255,.6);border:1px solid rgba(255,255,255,.25);border-radius:99px;padding:6px 14px;white-space:nowrap;animation:y26s-nudge 2.2s ease-in-out infinite}
@keyframes y26s-nudge{50%{transform:translateX(-50%) translateX(8px)}}
.y26s-chips{display:flex;flex-wrap:wrap;gap:8px;margin-top:22px}
.y26s-chips button{pointer-events:auto;border:1px solid rgba(255,255,255,.35);background:transparent;color:#fff;border-radius:99px;padding:8px 16px;font-size:14px;cursor:pointer;font-family:var(--sans)}
.y26s-chips button.y26s-sel{background:var(--gold);border-color:var(--gold);color:var(--ink);font-weight:700}
.y26s-photo{width:min(86%,560px);aspect-ratio:4/5;object-fit:cover;border-radius:10px;box-shadow:0 30px 80px rgba(0,0,0,.5);transform:rotate(-2deg)}
.y26s-photo.y26s-land{aspect-ratio:4/3}
.y26s-stack{position:relative;width:min(88%,560px);aspect-ratio:1}
.y26s-stack img{position:absolute;width:62%;aspect-ratio:4/5;object-fit:cover;border-radius:10px;box-shadow:0 24px 60px rgba(0,0,0,.55)}
.y26s-stack img:nth-child(1){left:0;top:4%;transform:rotate(-6deg)}
.y26s-stack img:nth-child(2){right:0;top:16%;transform:rotate(5deg)}
.y26s-stack img:nth-child(3){left:19%;bottom:-2%;transform:rotate(-1deg);width:58%;aspect-ratio:4/3}
.y26s-now .y26s-photo,.y26s-now .y26s-stack img{animation:y26s-pop .8s cubic-bezier(.2,.9,.3,1.2) both}
.y26s-now .y26s-stack img:nth-child(2){animation-delay:.18s}.y26s-now .y26s-stack img:nth-child(3){animation-delay:.36s}
@keyframes y26s-pop{from{opacity:0;scale:.82;translate:0 40px}}
.y26s-now .y26s-text>*{animation:y26s-up .7s ease both}
.y26s-now .y26s-text>*:nth-child(2){animation-delay:.12s}.y26s-now .y26s-text>*:nth-child(3){animation-delay:.26s}
.y26s-now .y26s-text>*:nth-child(4){animation-delay:.4s}.y26s-now .y26s-text>*:nth-child(5){animation-delay:.54s}
@keyframes y26s-up{from{opacity:0;transform:translateY(28px)}}
.y26s-nura{display:flex;align-items:flex-end;gap:10px;margin-top:26px}
.y26s-nura img{width:62px;height:auto;flex:none;animation:y26s-float 3.4s ease-in-out infinite}
@keyframes y26s-float{50%{transform:translateY(-7px)}}
.y26s-nura span{background:#fff;color:var(--ink);border-radius:16px 16px 16px 4px;padding:10px 15px;font-size:14.5px;line-height:1.45;max-width:340px;text-align:start}
.y26s-wide .y26s-nura{justify-content:center}
.y26s-qr{display:inline-flex;align-items:center;gap:14px;margin-top:22px;padding:10px 18px 10px 10px;border:1px solid rgba(255,255,255,.25);border-radius:12px;color:#fff;text-decoration:none;font-weight:700;font-size:15px}
.y26s-qr:hover{border-color:var(--gold)}
.y26s-qr svg{width:92px;height:92px;background:#fff;border-radius:6px;display:block}
@media(max-width:820px){.y26s-qr svg{width:72px;height:72px}.y26s-qr{margin-top:16px}.y26s-slide[data-key=end] .y26s-nura{display:none}}
.y26s-callpic{width:min(94%,640px);border-radius:12px;box-shadow:0 30px 80px rgba(0,0,0,.5);transform:rotate(-1.5deg)}
.y26s-now .y26s-callpic{animation:y26s-pop .8s cubic-bezier(.2,.9,.3,1.2) both}
@media(max-width:820px){.y26s-callpic{width:100%;max-height:100%;object-fit:contain}}
.y26s-cap3{display:grid;grid-template-columns:1fr 1fr;gap:12px;width:min(90%,600px)}
.y26s-cap3 figure{margin:0;position:relative;border-radius:10px;overflow:hidden;background:#1b2126;box-shadow:0 22px 50px rgba(0,0,0,.5);min-height:0}
.y26s-cap3 figure:first-child{grid-column:1/3}
.y26s-cap4 figure:first-child{grid-column:auto}.y26s-cap4 figure:first-child img{aspect-ratio:4/3}.y26s-cap4 figure:last-child img{object-position:50% 22%}
@media(max-width:820px){.y26s-cap4 figure:first-child img{aspect-ratio:auto}.y26s-cap4{grid-template-rows:1fr 1fr!important}}
@media(max-width:820px),(max-height:700px){.y26s-slide[data-key=sponsor] .y26s-fp{display:none}}
@media(max-width:820px){.y26s-slide[data-key=sponsor]{grid-template-rows:29% 1fr}.y26s-slide[data-key=sponsor] .y26s-nura{margin-top:8px}}
@media(min-width:821px) and (max-height:700px){.y26s-slide[data-key=sponsor] .y26s-h{font-size:clamp(26px,6vh,44px)}.y26s-slide[data-key=sponsor] .y26s-p{font-size:15px;line-height:1.5}}
.y26s-fam{display:grid;grid-template-columns:1.35fr 1fr 1fr;grid-template-rows:1fr 1fr;gap:10px;width:100%;height:min(60vh,480px);align-self:center}.y26s-fam img{width:100%;height:100%;object-fit:cover;border-radius:12px;box-shadow:0 14px 36px rgba(0,0,0,.5);min-height:0;object-position:50% 28%}.y26s-fam img:first-child{grid-row:1/3;transform:rotate(-1.2deg);object-position:50% 40%}.y26s-fam img:nth-child(5){object-position:50% 60%}@media(max-width:820px){.y26s-fam{height:100%;gap:6px}}@media(max-width:820px){.y26s-slide[data-key=family]{grid-template-rows:36% 1fr}.y26s-slide[data-key=family] .y26s-p{font-size:15px;line-height:1.4;margin-top:8px}.y26s-slide[data-key=family] .y26s-nura{margin-top:8px}}
@media(min-width:821px){.y26s-slide[data-key=people] .y26s-p{max-width:600px;margin-inline:auto}}
.y26s-wx4{display:grid;grid-template-columns:1fr 1fr;gap:10px;width:min(92%,520px)}
.y26s-wx4 figure{margin:0;position:relative;border-radius:10px;overflow:hidden;background:#1b2126;box-shadow:0 18px 40px rgba(0,0,0,.5)}
.y26s-wx4 img,.y26s-wx4 video{display:block;width:100%;height:min(33vh,280px);object-fit:cover}
.y26s-wx4 figure:nth-child(1) img{object-position:50% 55%}.y26s-wx4 figure:nth-child(2) img{object-position:50% 64%}.y26s-wx4 figure:nth-child(4) video{object-position:30% 70%}
.y26s-wx4 figcaption{position:absolute;left:0;right:0;bottom:0;padding:22px 10px 8px;background:linear-gradient(transparent,rgba(0,0,0,.9));color:#fff;font-size:12.5px;line-height:1.3;text-align:start}
.y26s-wx4 figcaption b{display:block;font-family:var(--serif);font-weight:400;font-size:16px;color:var(--gold)}
.y26s-now .y26s-wx4 figure{animation:y26s-pop .8s cubic-bezier(.2,.9,.3,1.2) both}
@media(max-width:820px){.y26s-wx4{grid-template-columns:repeat(4,1fr);gap:5px;width:100%;height:100%}.y26s-wx4 img,.y26s-wx4 video{height:100%}.y26s-wx4 figcaption{font-size:0;padding:18px 5px 5px}.y26s-wx4 figcaption b{font-size:11.5px}}
.y26s-wx{width:min(92%,560px)!important}.y26s-wx figure:first-child{grid-column:auto}.y26s-wx figure img{aspect-ratio:auto!important;height:min(58vh,480px)!important}.y26s-wx figure:last-child img{object-position:50% 62%}
@media(max-width:820px){.y26s-wx{width:100%!important;grid-template-rows:1fr!important}.y26s-wx figure img{height:100%!important}.y26s-wx figure:first-child img{object-position:50% 60%}.y26s-wx figure:last-child img{object-position:50% 66%}}
.y26s-cap3 img{display:block;width:100%;height:100%;object-fit:cover;aspect-ratio:4/3}
.y26s-cap3 figure:first-child img{aspect-ratio:16/9}
.y26s-cap3 figcaption{position:absolute;left:0;right:0;bottom:0;padding:26px 12px 10px;background:linear-gradient(transparent,rgba(0,0,0,.9));color:#fff;font-size:13.5px;line-height:1.3;text-align:start}
.y26s-cap3 figcaption b{display:block;font-family:var(--serif);font-weight:400;font-size:18px;color:var(--gold)}
.y26s-now .y26s-cap3 figure{animation:y26s-pop .8s cubic-bezier(.2,.9,.3,1.2) both}
.y26s-now .y26s-cap3 figure:nth-child(2){animation-delay:.18s}.y26s-now .y26s-cap3 figure:nth-child(3){animation-delay:.36s}
@media(max-width:820px){.y26s-cap3{width:100%;height:100%;gap:6px;grid-template-rows:1.1fr 1fr}.y26s-cap3 img,.y26s-cap3 figure:first-child img{aspect-ratio:auto}
.y26s-cap3 figcaption{font-size:11px;padding:18px 8px 6px}.y26s-cap3 figcaption b{font-size:14px}}
.y26s-duo img{position:absolute;filter:drop-shadow(0 18px 26px rgba(0,0,0,.55))}
.y26s-duo1{left:-150px;top:235px;height:44vh;transform:translateY(-50%) rotate(-3deg)}
.y26s-duo2{right:-190px;top:215px;width:min(21vw,270px);transform:translateY(-50%) rotate(3deg);background:#fff;padding:8px 8px 10px;border-radius:3px}
.y26s-now .y26s-duo img{animation:y26s-pop .8s cubic-bezier(.2,.9,.3,1.2) both}.y26s-now .y26s-duo2{animation-delay:.2s}
@media(max-width:1100px){.y26s-duo{display:flex;justify-content:center;align-items:flex-end;gap:20px;height:120px;margin-bottom:12px}
.y26s-duo img{position:static}.y26s-duo1{height:120px;transform:rotate(-3deg)}.y26s-duo2{width:auto;height:120px;padding:4px;transform:rotate(3deg)}}
.y26s-use{margin-top:10px;font-size:15px;color:rgba(255,255,255,.72)}
.y26s-p a{color:var(--gold);text-decoration:underline;text-underline-offset:3px;pointer-events:auto}
.y26s-h.y26s-hq{font-size:clamp(20px,2.5vw,32px);font-family:var(--slab);line-height:1.45;max-width:900px;margin-inline:auto}@media(max-width:820px){.y26s-h.y26s-hq{font-size:18px}}
.y26s-qs{display:grid;grid-template-columns:repeat(2,1fr);gap:12px;max-width:1040px;margin:30px auto 0;text-align:left}.y26s-qs blockquote{margin:0;padding:16px 18px;border:1px solid rgba(255,255,255,.18);border-left:3px solid var(--gold);border-radius:10px;background:rgba(255,255,255,.05);font-size:15px;line-height:1.5;font-style:italic;color:rgba(255,255,255,.9)}.y26s-qs cite{display:block;margin-top:10px;font-style:normal;font-size:12.5px;color:rgba(255,255,255,.7)}.y26s-qs cite b{display:block;color:var(--gold);font-size:13.5px}@media(max-width:820px){.y26s-qs{grid-template-columns:1fr;gap:8px;margin-top:14px}.y26s-qs blockquote{padding:9px 12px;font-size:12.5px;line-height:1.4}.y26s-qs cite{margin-top:4px;font-size:11px}.y26s-qs cite b{display:inline;font-size:11.5px;margin-inline-end:6px}.y26s-slide[data-key=words] .y26s-h{font-size:19px!important}}
.y26s-slide[data-key=words] .y26s-h{font-size:clamp(19px,2.1vw,28px)!important;line-height:1.35!important;max-width:900px;margin-inline:auto}.y26s-slide[data-key=words] .y26s-qs{margin-top:16px;gap:10px}.y26s-slide[data-key=words] .y26s-qs blockquote{padding:11px 14px;font-size:13.5px;line-height:1.42}.y26s-slide[data-key=words] .y26s-qs cite{margin-top:6px}.y26s-slide[data-key=words] .y26s-qs cite b{display:inline;margin-inline-end:6px}@media(min-width:821px) and (max-height:700px){.y26s-slide[data-key=words] .y26s-h{font-size:17px!important}.y26s-slide[data-key=words] .y26s-p{font-size:13px;margin-top:6px}.y26s-slide[data-key=words] .y26s-qs{margin-top:10px;gap:7px}.y26s-slide[data-key=words] .y26s-qs blockquote{padding:7px 11px;font-size:11.5px;line-height:1.35}.y26s-slide[data-key=words] .y26s-qs cite{margin-top:3px;font-size:10.5px}.y26s-slide[data-key=words] .y26s-qs cite b{font-size:11px}}@media(max-width:820px){.y26s-slide[data-key=words] .y26s-h{font-size:16px!important}.y26s-slide[data-key=words] .y26s-p{font-size:13px;margin-top:6px}.y26s-slide[data-key=words] .y26s-h{font-size:15px!important;line-height:1.3!important}.y26s-slide[data-key=words] .y26s-kick{margin-bottom:4px}.y26s-slide[data-key=words] .y26s-p{font-size:12px;margin-top:4px}.y26s-slide[data-key=words] .y26s-qs{margin-top:8px;gap:5px}.y26s-slide[data-key=words] .y26s-qs blockquote{padding:5px 9px;font-size:10.8px;line-height:1.3}.y26s-slide[data-key=words] .y26s-qs cite{margin-top:2px;font-size:10.5px}.y26s-slide[data-key=words] .y26s-qs cite b{font-size:10.8px}}
.y26s-tiers b{font-size:24px}.y26s-tiers span{min-width:200px;flex:1 1 220px;max-width:280px}
@media(max-width:820px){.y26s-tiers span{flex:1 1 100%;max-width:none;display:grid;grid-template-columns:74px 1fr;align-items:center;gap:8px}.y26s-tiers b{font-size:19px}
.y26s-slide[data-key=partners] .y26s-badges span{font-size:0;padding:7px 11px}.y26s-slide[data-key=partners] .y26s-badges b{font-size:14px}
.y26s-slide[data-key=partners] .y26s-go .btn-line-light,.y26s-slide[data-key=thursdays] .y26s-go{display:none}.y26s-slide[data-key=made] .y26s-chips{gap:6px;margin-top:12px}.y26s-slide[data-key=made] .y26s-chips button{padding:6px 11px;font-size:12.5px}.y26s-slide[data-key=made] .y26s-credit{margin-top:8px}.y26s-slide[data-key=partners] .y26s-badges{margin-top:14px;gap:7px}.y26s-slide[data-key=models] .y26s-fp img{height:46px}.y26s-slide[data-key=models] .y26s-fp figcaption,.y26s-slide[data-key=models] .y26s-credit,.y26s-slide[data-key=courses] .y26s-use{display:none}.y26s-slide[data-key=models] .y26s-fp{margin-bottom:6px}.y26s-use{font-size:13.5px;margin-top:6px}.y26s-q2{font-size:14px;margin-top:16px}}
.y26s-film{width:100%;max-height:100%;aspect-ratio:16/9;object-fit:cover;border-radius:14px;box-shadow:0 20px 50px rgba(0,0,0,.55);background:#161b20}
@media(max-width:820px) and (orientation:portrait){.y26s-slide[data-key=film]{grid-template-rows:56% 1fr}.y26s-slide[data-key=film] .y26s-film{width:auto;height:100%;aspect-ratio:9/16;margin:0 auto}}
.y26s-bgaug{object-position:50% 60%;filter:brightness(.42)}
.y26s-aug{display:flex;flex-direction:column;align-items:flex-start;gap:6px;margin:14px 0 18px}.y26s-aug span{font-size:clamp(15px,2vw,22px);letter-spacing:.22em;text-transform:uppercase;color:rgba(255,255,255,.85)}.y26s-aug b{font-family:var(--serif);font-weight:400;font-size:clamp(56px,min(9vw,18vh),150px);line-height:.95;color:var(--gold)}.y26s-aug i{font-family:var(--serif);font-size:clamp(20px,2.6vw,38px);color:#fff;border-top:1px solid rgba(255,206,0,.5);border-bottom:1px solid rgba(255,206,0,.5);padding:8px 0;margin-top:8px}
.y26s-fp{display:flex;justify-content:center;align-items:flex-start;gap:18px;margin:0 0 22px}
.y26s-fp figure{margin:0;background:#fff;padding:6px 6px 4px;border-radius:3px;box-shadow:0 14px 26px rgba(0,0,0,.5);transform:rotate(-2.5deg)}
.y26s-fp figure:nth-child(2){transform:rotate(2deg) translateY(8px)}.y26s-fp figure:nth-child(3){transform:rotate(-1deg)}
.y26s-fp img{display:block;height:clamp(96px,19vh,170px);width:auto;max-width:30vw;object-fit:cover}
.y26s-fp figcaption{font:600 11.5px/1.5 var(--sans,inherit);color:#161b20;text-align:center;padding-top:3px}
.y26s-fp img[src*="caroline-byrsa-statue"]{object-fit:cover;object-position:50% 46%;aspect-ratio:3/4}
.y26s-slide[data-key=storm] .y26s-fp figure{width:210px}.y26s-slide[data-key=storm] .y26s-fp img{width:100%;max-width:none;height:140px;object-fit:cover;object-position:50% 24%}
@media(max-width:820px){.y26s-slide[data-key=storm] .y26s-fp figure{width:222px}.y26s-slide[data-key=storm] .y26s-fp img{height:92px!important;object-position:50% 30%}.y26s-slide[data-key=storm] .y26s-fp{margin-bottom:8px}.y26s-slide[data-key=storm] .y26s-hint{display:none}.y26s-fp{gap:8px;margin-bottom:14px}.y26s-fp img{height:84px;max-width:29vw}.y26s-fp figcaption{font-size:9.5px}.y26s-fp figure{padding:4px 4px 2px}}
.y26s-bgvid{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;object-position:50% 50%;z-index:0;pointer-events:none}
.y26s-slide[data-key=end]::after{content:"";position:absolute;inset:0;background:rgba(10,13,16,.64);z-index:0;pointer-events:none}
.y26s-slide[data-key=beyond] .y26s-fp img,.y26s-slide[data-key=online] .y26s-fp img,.y26s-slide[data-key=grant] .y26s-fp img,.y26s-slide[data-key=storm] .y26s-fp img{height:clamp(84px,14vh,120px)}.y26s-slide[data-key=storm] .y26s-fp{justify-content:flex-start}@media(max-width:820px){.y26s-slide[data-key=online] .y26s-fp img,.y26s-slide[data-key=grant] .y26s-fp img,.y26s-slide[data-key=storm] .y26s-fp img{height:62px}.y26s-slide[data-key=storm] .y26s-fp,.y26s-slide[data-key=online] .y26s-fp{margin-bottom:6px}.y26s-slide[data-key=storm] .y26s-nura,.y26s-slide[data-key=online] .y26s-nura{display:none}}.y26s-slide[data-key=beyond] .y26s-fp{margin-bottom:12px}
@media(max-width:820px){.y26s-slide[data-key=beyond] .y26s-fp img{height:54px}.y26s-slide[data-key=beyond] .y26s-fp{margin-bottom:4px}.y26s-slide[data-key=beyond] .y26s-nura{display:none}}
.y26s-slide .y26s-bgvid~.y26s-text{position:relative;z-index:1}
.y26s-collage{position:relative;width:min(94%,640px);aspect-ratio:1}
.y26s-collage img{position:absolute;display:block}
.y26s-pol{width:47%;aspect-ratio:4/3;object-fit:cover;border:8px solid #fff;border-bottom-width:26px;border-radius:3px;box-shadow:0 22px 50px rgba(0,0,0,.55)}
.y26s-pol1{left:0;top:3%;transform:rotate(-6deg)}
.y26s-pol2{right:1%;top:0;transform:rotate(5deg);aspect-ratio:1}
.y26s-cut{filter:drop-shadow(0 18px 26px rgba(0,0,0,.55))}
.y26s-cut1{left:0;bottom:2%;height:60%}
.y26s-cut2{right:0;bottom:2%;height:62%}
.y26s-cut3{left:23%;bottom:-3%;width:52%}
.y26s-now .y26s-collage img{animation:y26s-pop .8s cubic-bezier(.2,.9,.3,1.2) both}
.y26s-now .y26s-pol2{animation-delay:.15s}.y26s-now .y26s-cut1{animation-delay:.3s}.y26s-now .y26s-cut2{animation-delay:.45s}.y26s-now .y26s-cut3{animation-delay:.6s}
@media(max-width:820px){.y26s-collage{height:100%;width:auto;max-width:100%}.y26s-pol{border-width:5px;border-bottom-width:16px}}
.y26s-crew{display:flex;align-items:center;margin:22px 0 4px}
.y26s-crew img,.y26s-crew span{width:54px;height:54px;border-radius:50%;border:2px solid #0d1216;margin-inline-start:-12px;object-fit:cover;flex:0 0 auto}
.y26s-crew img:first-child{margin-inline-start:0}
.y26s-crew span{display:flex;align-items:center;justify-content:center;background:var(--gold);color:#111518;font-weight:700;font-size:14px}
@media(max-width:820px){.y26s-crew img,.y26s-crew span{width:44px;height:44px}}
.y26s-faces{overflow:hidden;width:100vw;margin:30px calc(50% - 50vw) 0;mask-image:linear-gradient(90deg,transparent,#000 12%,#000 88%,transparent)}
.y26s-faces div{display:flex;gap:18px;width:max-content;animation:y26s-roll 38s linear infinite}
.y26s-faces img{width:92px;height:92px;border-radius:50%;object-fit:cover;border:2px solid rgba(255,205,5,.7)}
@keyframes y26s-roll{to{transform:translateX(-50%)}}
.y26s-cities{list-style:none;display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin-top:26px;width:min(960px,90vw,118vh)}
.y26s-cities li.y26s-plain{background:radial-gradient(circle at 30% 20%,rgba(255,205,5,.28),transparent 60%),linear-gradient(160deg,#3a2418,#161b20)}
.y26s-cities li{position:relative;border-radius:8px;overflow:hidden;aspect-ratio:1/1.12;background:#1b2126}
.y26s-cities img{width:100%;height:100%;object-fit:cover;opacity:.72}
.y26s-cities span{position:absolute;left:0;right:0;bottom:0;padding:26px 10px 10px;background:linear-gradient(transparent,rgba(0,0,0,.85));text-align:start;font-size:13px;line-height:1.3}
.y26s-cities b{display:block;font-family:var(--serif);font-weight:400;font-size:18px;color:var(--gold)}
.y26s-now .y26s-cities li{animation:y26s-pop .6s ease both}
.y26s-now .y26s-cities li:nth-child(2){animation-delay:.12s}.y26s-now .y26s-cities li:nth-child(3){animation-delay:.24s}
.y26s-now .y26s-cities li:nth-child(4){animation-delay:.36s}.y26s-now .y26s-cities li:nth-child(5){animation-delay:.48s}
.y26s-now .y26s-cities li:nth-child(6){animation-delay:.6s}.y26s-now .y26s-cities li:nth-child(7){animation-delay:.72s}
.y26s-now .y26s-cities li:nth-child(8){animation-delay:.84s}
.y26s-now .y26s-cities li:nth-child(9){animation-delay:.96s}.y26s-now .y26s-cities li:nth-child(10){animation-delay:1.08s}
.y26s-badges{display:flex;flex-wrap:wrap;gap:10px;justify-content:center;margin-top:28px;max-width:900px}
.y26s-badges span{border:1px solid var(--gold);border-radius:8px;padding:12px 16px;text-align:start;font-size:14px;line-height:1.35;color:rgba(255,255,255,.8);background:rgba(255,205,5,.06)}
.y26s-badges b{display:block;color:var(--gold);font-family:var(--serif);font-weight:400;font-size:18px}
.y26s-now .y26s-badges span{animation:y26s-pop .55s ease both}
.y26s-now .y26s-badges span:nth-child(2){animation-delay:.1s}.y26s-now .y26s-badges span:nth-child(3){animation-delay:.2s}
.y26s-now .y26s-badges span:nth-child(4){animation-delay:.3s}.y26s-now .y26s-badges span:nth-child(5){animation-delay:.4s}
.y26s-now .y26s-badges span:nth-child(6){animation-delay:.5s}.y26s-now .y26s-badges span:nth-child(7){animation-delay:.6s}
.y26s-now .y26s-badges span:nth-child(8){animation-delay:.7s}
.y26s-trio{display:flex;gap:clamp(18px,5vw,70px);justify-content:center;margin-top:20px;flex-wrap:wrap}
.y26s-trio div b{display:block;font-family:var(--serif);font-weight:400;font-size:clamp(48px,8vw,110px);line-height:1;color:var(--gold)}
.y26s-trio div span{display:block;max-width:190px;margin:8px auto 0;font-size:14.5px;color:rgba(255,255,255,.8);line-height:1.4}
.y26s-go{display:flex;gap:10px;flex-wrap:wrap;margin-top:26px}
.y26s-wide .y26s-go{justify-content:center}
.y26s-tap{position:absolute;z-index:5;bottom:18px;left:0;right:0;text-align:center;font-size:12px;letter-spacing:.2em;text-transform:uppercase;color:rgba(255,255,255,.5);pointer-events:none}
@media (max-width:820px){
 .y26s-pills{display:none}
 .y26s-slide[data-key=thursdays] .y26s-nura{display:none}
 .y26s-slide{grid-template-columns:1fr;grid-template-rows:44% 1fr;align-items:start;padding:86px 22px 54px}
 .y26s-slide .y26s-media{order:-1}
 .y26s-wide{grid-template-rows:1fr;align-items:center}
 .y26s-canvas{width:100%;height:48%;top:60px}
 .y26s-zoom{right:10px;bottom:auto;top:calc(48% - 44px)}
 .y26s-photo{width:auto;height:100%;max-width:92%}
 .y26s-stack{height:100%;width:auto}
 .y26s-cities{grid-template-columns:repeat(2,1fr);gap:8px;margin-top:18px}
 .y26s-cities{width:100%}
 .y26s-cities li{aspect-ratio:2/1}
 .y26s-slide[data-key=online] .y26s-badges{gap:7px}
 .y26s-slide[data-key=online] .y26s-badges span{font-size:0;padding:7px 11px}
 .y26s-slide[data-key=online] .y26s-badges b{font-size:14px}
 .y26s-cities b{font-size:16px}.y26s-cities span{font-size:12px;padding:18px 9px 7px}
 .y26s-badges span{padding:8px 11px;font-size:12.5px}.y26s-badges b{font-size:15px}
 .y26s-nura img{width:46px}.y26s-nura span{font-size:13px}
 .y26s-faces img{width:66px;height:66px}
 .y26s-hint{bottom:2%}
 .y26s-slide[data-key=models] .y26s-hint{display:none}
 .y26s-slide[data-key=auggie]{grid-template-rows:34% 1fr}.y26s-slide[data-key=auggie] .y26s-go{display:none}.y26s-slide[data-key=auggie] .y26s-aug{margin:6px 0 10px;gap:3px}.y26s-slide[data-key=auggie] .y26s-aug b{font-size:54px}.y26s-slide[data-key=auggie] .y26s-aug span{font-size:13px}
 .y26s-slide[data-key=models] .y26s-fp{margin-bottom:8px}.y26s-slide[data-key=models] .y26s-fp img{height:64px}
}
.y26s.y26s-lock{touch-action:none}
html.y26s-noscroll{overflow:hidden}
.y26s-seen{position:absolute;z-index:5;bottom:18px;right:18px;font-size:11px;letter-spacing:.08em;color:rgba(255,255,255,.3);pointer-events:none;display:none}
.y26s-slide[data-key=cover].y26s-now~.y26s-seen{display:block}
.y26s-tap.y26s-tap-end{pointer-events:auto;cursor:pointer;left:50%;right:auto;transform:translateX(-50%);background:var(--gold);color:#111518;font-weight:700;padding:11px 20px;border-radius:999px;bottom:12px;white-space:nowrap;box-shadow:0 8px 22px rgba(0,0,0,.5)}
.y26s-tap.y26s-tap-end::after{content:" \\2193"}
@media (prefers-reduced-motion:reduce){.y26s *{animation:none!important}}
</style>"""

Y26S_JS = """
<script type="module">
const stage = document.querySelector('.y26s');
const slides = [...stage.querySelectorAll('.y26s-slide')];
const barsBox = stage.querySelector('.y26s-bars');
barsBox.innerHTML = slides.map(() => '<i><b></b></i>').join('');
const bars = [...barsBox.children];
const canvas = stage.querySelector('.y26s-canvas');
const DUR = 9000;
let at = -1, spent = 0, last = 0, held = false, paused = false, inView = true, stay = false;

function count(el){
  const n = parseInt(el.dataset.n, 10), suf = el.dataset.suf || '', t0 = performance.now();
  (function step(t){ const p = Math.min(1, (t - t0) / 1300), e = 1 - Math.pow(1 - p, 3);
    el.textContent = Math.round(n * e).toLocaleString() + suf; if (p < 1) requestAnimationFrame(step); })(t0);
}
function show(n){
  n = Math.max(0, Math.min(slides.length - 1, n));
  if (n === at) return;
  at = n; spent = 0; stay = false;
  slides.forEach((s, k) => s.classList.toggle('y26s-now', k === n));
  bars.forEach((b, k) => { b.classList.toggle('y26s-done', k < n); b.firstChild.style.width = k < n ? '100%' : '0'; });
  const s = slides[n];
  s.querySelectorAll('[data-n]').forEach(count);
  const m = s.dataset.model;
  canvas.classList.toggle('y26s-on', !!m);
  if (m) view(m, s.dataset.cam || '', s.dataset.around || '');
  stage.querySelector('.y26s-tap').textContent = n === slides.length - 1 ? 'Scroll down for the whole year' : 'Tap to continue';
  // On a touch screen a swipe belongs to the story until its last card: only there does the page scroll on.
  stage.classList.toggle('y26s-lock', n < slides.length - 1);
  // The same on a computer: the page stays put under a wheel or trackpad until the last card.
  document.documentElement.classList.toggle('y26s-noscroll', n < slides.length - 1 && scrollY < 40 && !location.hash);
  // The tap line steps aside when a card's words reach down to it.
  setTimeout(() => { const tx_ = s.querySelector('.y26s-text'), tap = stage.querySelector('.y26s-tap');
    const end = n === slides.length - 1; tap.classList.toggle('y26s-tap-end', end);
    if (tx_ && tap) tap.style.opacity = !end && tx_.getBoundingClientRect().bottom > tap.getBoundingClientRect().top - 6 ? 0 : ''; }, 700);
  if (window.tx) tx('year_2026/story/' + (s.dataset.key || n));
}
function tick(t){
  const dt = last ? t - last : 0; last = t;
  if (!held && !paused && !stay && inView && !document.hidden && at < slides.length - 1) {
    spent += dt;
    bars[at].firstChild.style.width = Math.min(100, spent / DUR * 100) + '%';
    if (spent >= DUR) show(at + 1);
  }
  requestAnimationFrame(tick);
}
new IntersectionObserver(es => { inView = es[0].isIntersecting; }, {threshold: .6}).observe(stage);

// taps and swipes: the right side goes on, the left side goes back, a drag on the object turns it
let px = 0, py = 0, moved = false, onCanvas = false;
stage.addEventListener('pointerdown', e => { px = e.clientX; py = e.clientY; moved = false; held = true; onCanvas = e.target === canvas; });
stage.addEventListener('pointermove', e => { if (Math.abs(e.clientX - px) + Math.abs(e.clientY - py) > 10) { moved = true; if (held && onCanvas) stay = true; } });
// once someone turns or zooms an object the card waits for them
canvas.addEventListener('wheel', () => { stay = true; }, {passive: true});
// a wheel or trackpad moves through the cards instead of sliding past the story
let wheelAt = 0;
stage.addEventListener('wheel', e => {
  if (!stage.classList.contains('y26s-lock') || scrollY >= 40) return;
  e.preventDefault();
  if (e.target === canvas || Math.abs(e.deltaY) < 14 || Date.now() - wheelAt < 900) return;
  wheelAt = Date.now(); show(at + (e.deltaY > 0 ? 1 : -1));
}, {passive: false});
stage.querySelectorAll('.y26s-zoom button').forEach(b => b.addEventListener('click', () => {
  if (!G) return; stay = true;
  const f = b.dataset.z === 'in' ? .62 : 1.6, c = G.cam, t = G.ctl.target, d0 = c.position.distanceTo(t);
  const d1 = Math.max(G.ctl.minDistance, Math.min(G.ctl.maxDistance, d0 * f)), t0 = performance.now();
  (function go(now){ const p = Math.min(1, (now - t0) / 260), d = d0 + (d1 - d0) * p;
    c.position.sub(t).setLength(d).add(t); if (p < 1) requestAnimationFrame(go); })(t0);
}));
addEventListener('pointerup', e => {
  if (!held) return; held = false;
  const dx = e.clientX - px, dy = e.clientY - py;
  if (!onCanvas && Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy) * 1.4) show(at + (dx < 0 ? 1 : -1));
  else if (!onCanvas && e.pointerType === 'touch' && stage.classList.contains('y26s-lock') && scrollY < 40
           && Math.abs(dy) > 50 && Math.abs(dy) > Math.abs(dx) * 1.4) { moved = true; show(at + (dy < 0 ? 1 : -1)); }
});
addEventListener('pointercancel', () => { held = false; });
stage.addEventListener('click', e => {
  if (moved || e.target.closest('a,button')) return;
  const r = stage.getBoundingClientRect();
  show(at + ((e.clientX - r.left) < r.width * .28 ? -1 : 1));
});
addEventListener('keydown', e => {
  if (!inView) return;
  if (e.key === 'ArrowRight' || e.key === ' ') { e.preventDefault(); show(at + 1); }
  if (e.key === 'ArrowLeft') show(at - 1);
});
stage.querySelector('.y26s-pause').addEventListener('click', e => { paused = !paused; e.currentTarget.textContent = paused ? '\\u25B6' : '\\u275A\\u275A'; });
stage.querySelector('.y26s-prev').addEventListener('click', () => show(at - 1));
stage.querySelector('.y26s-next').addEventListener('click', () => show(at + 1));
// language choice inside the story: go to the same card in the other language
stage.querySelector('.y26s-lang select').addEventListener('change', e => {
  const to = {en: '/year-2026/', fr: '/fr/year-2026/', ar: '/ar/year-2026/'}[e.target.value];
  if (window.tx) tx('y26_lang', { to: e.target.value });
  if (to) location.href = to + '#s' + Math.max(at, 0);
});
stage.querySelector('.y26s-tap').addEventListener('click', e => { e.stopPropagation();
  if (at < slides.length - 1) { show(at + 1); return; }
  scrollTo({top: stage.getBoundingClientRect().bottom + scrollY, behavior: 'smooth'}); });
stage.querySelectorAll('.y26s-replay').forEach(b => b.addEventListener('click', () => show(0)));
// What we learn for next year: which button on which card gets pressed, who finishes, who replays,
// and how long people stay. Each is one counted event, with no personal data.
stage.addEventListener('click', e => {
  const l = e.target.closest('a[href],button.y26s-share,.y26s-chips button');
  if (!l || !window.tx) return;
  const card = (stage.querySelector('.y26s-now') || {dataset:{}}).dataset.key || 'bar';
  const what = l.classList.contains('y26s-share') ? 'share' : l.closest('.y26s-chips') ? 'piece'
    : /donors\.tuesday|donate/i.test(l.href || '') ? 'donate'
    : (l.getAttribute('href') || '').replace(/^https?:\/\/(www\.)?/, '').replace(/^mailto:.*/, 'email').replace(/\.html.*$|[?#].*$/g, '').replace(/[^a-z0-9]+/gi, '-').replace(/^-|-$/g, '').slice(0, 40);
  tx('year_2026/click/' + card + '/' + what);
}, true);
// Does anyone turn the objects? Counted once per card per visit, when a drag starts on a 3D view.
const turned = {};
stage.addEventListener('pointerdown', e => {
  if (!window.tx || !e.target.closest('model-viewer,canvas')) return;
  const card = (stage.querySelector('.y26s-now') || {dataset:{}}).dataset.key || 'bar';
  if (!turned[card]) { turned[card] = 1; tx('year_2026/turn/' + card); }
}, true);
(function(){
  const t0 = Date.now(), marks = [[30,'30s'],[60,'1min'],[180,'3min'],[300,'5min']];
  let i = 0;
  setInterval(() => { if (document.hidden || i >= marks.length) return;
    if ((Date.now() - t0) / 1000 >= marks[i][0]) { if (window.tx) tx('year_2026/time/' + marks[i][1]); i++; } }, 5000);
  if (window.tx) tx('year_2026/open/' + (document.documentElement.lang || 'en') + '/' + (innerWidth < 821 ? 'phone' : 'desktop'));
})();
// How many times this page has been opened, in all three languages, from GoatCounter's public counter:
// a small quiet number in the corner of the first card, for us more than for visitors.
(function(){
  const tag = document.querySelector('script[data-goatcounter]');
  if (!tag) return;
  const base = tag.dataset.goatcounter.replace(/\/count$/, '/counter/');
  Promise.all(['/year-2026', '/fr/year-2026', '/ar/year-2026'].map(p =>
    fetch(base + encodeURIComponent(p) + '.json', {cache: 'no-store'}).then(r => r.ok ? r.json() : {}).catch(() => ({}))))
  .then(a => {
    const n = a.reduce((t, x) => t + (parseInt(String(x.count || '').replace(/\D/g, ''), 10) || 0), 0);
    if (!n) return;
    const el = document.createElement('span'); el.className = 'y26s-seen'; el.textContent = n.toLocaleString('en');
    stage.appendChild(el);
  });
})();
stage.querySelectorAll('.y26s-share').forEach(b => b.addEventListener('click', async () => {
  const url = location.href.split('#')[0], title = 'Tanit XR: our 2026';
  try {
    if (navigator.share) { await navigator.share({title, url}); return; }
    await navigator.clipboard.writeText(url); b.textContent = 'Link copied';
  } catch (e) { if (e && e.name !== 'AbortError') b.textContent = url.replace(/^https?:\/\//, ''); }
  setTimeout(() => { b.textContent = 'Share this'; }, 4000);
}));
stage.querySelectorAll('.y26s-chips button').forEach(b => b.addEventListener('click', () => {
  b.parentNode.querySelectorAll('button').forEach(x => x.classList.toggle('y26s-sel', x === b));
  const s = b.closest('.y26s-slide'); s.dataset.model = b.dataset.model;
  const c = s.querySelector('.y26s-credit'); if (c) c.textContent = b.dataset.credit;
  s.dataset.around = b.dataset.cam ? '' : [...b.parentNode.querySelectorAll('button')].filter(x => x !== b && !x.dataset.cam).map(x => x.dataset.model).join(',');
  spent = 0; view(b.dataset.model, b.dataset.cam || '', s.dataset.around);
}));

// ---- the object on stage: one renderer, whichever model the card asks for
let G = null, wanted = '';
const cache = {};
async function boot(){
  if (G) return G;
  const THREE = await import('three');
  const { GLTFLoader } = await import('three/addons/loaders/GLTFLoader.js');
  const { MeshoptDecoder } = await import('three/addons/libs/meshopt_decoder.module.js');
  const { OrbitControls } = await import('three/addons/controls/OrbitControls.js');
  const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  const scene = new THREE.Scene();
  scene.add(new THREE.AmbientLight(0xf3ece0, 1.5));
  const key = new THREE.DirectionalLight(0xfff3e0, 2.2); key.position.set(-4, 5, 6); scene.add(key);
  const fill = new THREE.DirectionalLight(0xe8f0f6, 1); fill.position.set(5, 1, -3); scene.add(fill);
  const cam = new THREE.PerspectiveCamera(32, 1, .01, 100);
  const ctl = new OrbitControls(cam, canvas);
  ctl.enableZoom = true; ctl.zoomSpeed = .9; ctl.minDistance = .2; ctl.maxDistance = 9; ctl.enablePan = false; ctl.enableDamping = true; ctl.autoRotate = true; ctl.autoRotateSpeed = 2.4;
  const holder = new THREE.Group(); scene.add(holder);
  const loader = new GLTFLoader().setMeshoptDecoder(MeshoptDecoder);
  function size(){ const w = canvas.clientWidth, h = canvas.clientHeight;
    if (canvas.width !== Math.round(w * renderer.getPixelRatio()) || canvas.height !== Math.round(h * renderer.getPixelRatio())) {
      renderer.setSize(w, h, false); cam.aspect = w / h; cam.updateProjectionMatrix(); } }
  (function loop(){ requestAnimationFrame(loop);
    if (!canvas.classList.contains('y26s-on') || !inView) return;
    size(); ctl.update(); renderer.render(scene, cam); })();
  G = { THREE, holder, cam, ctl, loader };
  return G;
}
// older exports keep their colour in KHR_materials_pbrSpecularGlossiness, which three no longer reads
async function specGloss(gltf, THREE) {
  const defs = gltf.parser.json.materials || [], jobs = [];
  gltf.scene.traverse(o => {
    for (const m of [].concat(o.material || [])) {
      const a = gltf.parser.associations.get(m), d = a && defs[a.materials];
      const e = d && d.extensions && d.extensions.KHR_materials_pbrSpecularGlossiness;
      if (!e || m.userData.y26sg) continue;
      m.userData.y26sg = 1;
      if (e.diffuseFactor) { m.color.fromArray(e.diffuseFactor); m.opacity = e.diffuseFactor[3]; }
      m.metalness = 0; m.roughness = 1 - (e.glossinessFactor == null ? 1 : e.glossinessFactor) * .6;
      if (e.diffuseTexture) jobs.push(gltf.parser.getDependency('texture', e.diffuseTexture.index).then(t => {
        t.colorSpace = THREE.SRGBColorSpace; m.map = t; m.needsUpdate = true; }));
    }
  });
  await Promise.all(jobs);
}

async function view(url, camHint, around){
  wanted = url;
  let g; try { g = await boot(); } catch (err) { canvas.classList.remove('y26s-on'); return; }
  cache[url] = cache[url] || new Promise((ok, fail) => g.loader.load(url, x => specGloss(x, g.THREE).then(() => ok(x.scene)), undefined, fail));
  let o; try { o = await cache[url]; } catch (err) { return; }
  if (wanted !== url) return;
  const T = g.THREE;
  g.holder.clear(); o.position.set(0, 0, 0); o.scale.setScalar(1); o.updateMatrixWorld(true);
  const bb = new T.Box3().setFromObject(o), sz = bb.getSize(new T.Vector3()), mid = bb.getCenter(new T.Vector3());
  const ring = (around || '').split(',').filter(Boolean);
  const k = (ring.length ? 1.5 : 2) / Math.max(sz.x, sz.y, sz.z, .0001);
  o.scale.setScalar(k); o.position.set(-mid.x * k, -mid.y * k, -mid.z * k);
  g.holder.add(o);
  const high = camHint === 'high';
  g.cam.position.set(high ? 2.6 : 0, high ? 2.4 : ring.length ? 2.9 : .5, high ? 3.2 : ring.length ? 8.2 : 4.6);
  g.ctl.target.set(0, 0, 0); g.ctl.update();
  // the rest of the collection stands in a circle around the piece in the middle
  ring.forEach((u, i) => {
    cache[u] = cache[u] || new Promise((ok, fail) => g.loader.load(u, x => specGloss(x, g.THREE).then(() => ok(x.scene)), undefined, fail));
    cache[u].then(p => {
      if (wanted !== url || p.parent === g.holder) return;
      p.position.set(0, 0, 0); p.scale.setScalar(1); p.updateMatrixWorld(true);
      const b = new T.Box3().setFromObject(p), z = b.getSize(new T.Vector3()), c = b.getCenter(new T.Vector3());
      const q = .72 / Math.max(z.x, z.y, z.z, .0001), a = i / ring.length * Math.PI * 2 + .45;
      p.scale.setScalar(q); p.position.set(Math.cos(a) * 1.7 - c.x * q, -.4 - c.y * q, Math.sin(a) * 1.7 - c.z * q);
      g.holder.add(p);
    }).catch(() => {});
  });
}
show(Math.min(+((location.hash.match(/^#s(\\d+)$/) || [0, 0])[1]), slides.length - 1));
requestAnimationFrame(tick);
</script>"""


_Y26_INLINE = re.compile(r"</?(?:b|em|i|strong|br)\\b[^>]*>", re.I)
_Y26_NUM = re.compile(r"\\d[\\d,.]*\\d|\\d")
_Y26_BODY = {}


def _y26_template(seg):
    """A sentence with its numbers lifted out, so a count that changes does not lose its translation."""
    nums, out = [], []
    for part in re.split(r"(<[^>]+>|&[#\\w]+;)", seg):
        if part.startswith("<") or part.startswith("&"):
            out.append(part)
            continue
        def _n(m):
            nums.append(m.group(0))
            return "{%d}" % (len(nums) - 1)
        out.append(_Y26_NUM.sub(_n, part))
    return "".join(out), nums


def _y26_walk(body, fn):
    """Call fn(sentence) for every run of text and inline tags outside script and style; rebuild the page."""
    res = []
    for chunk in re.split(r"(<script.*?</script>|<style.*?</style>)", body, flags=re.S):
        if chunk.startswith("<script") or chunk.startswith("<style"):
            res.append(chunk)
            continue
        run = []
        def flush():
            if not run:
                return
            raw = "".join(run)
            run.clear()
            core = raw.strip()
            if not core or not re.search(r"[A-Za-z]", re.sub(r"<[^>]+>|&[#\\w]+;", "", core)):
                res.append(raw)
                return
            lead = raw[:len(raw) - len(raw.lstrip())]
            tail = raw[len(raw.rstrip()):]
            res.append(lead + fn(core) + tail)
        for tok in re.split(r"(<[^>]+>)", chunk):
            if tok.startswith("<") and not _Y26_INLINE.fullmatch(tok):
                flush()
                res.append(tok)
            else:
                run.append(tok)
        flush()
    return "".join(res)


def _y26_localize(body, lang):
    """French and Arabic for the Our 2026 page, sentence by sentence, from ref/year-2026-i18n.json.
    A sentence with no entry stays in English."""
    path = os.path.join(HERE, "ref", "year-2026-i18n.json")
    table = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
    def one(seg):
        tpl, nums = _y26_template(seg)
        t = (table.get(tpl) or {}).get(lang)
        if not t:
            return seg
        return re.sub(r"\\{(\\d+)\\}", lambda m: nums[int(m.group(1))] if int(m.group(1)) < len(nums) else m.group(0), t)
    out = _y26_walk(body, one)
    # the few lines the story script writes itself
    for lit in ("Scroll down for the whole year", "Tap to continue", "Link copied", "Share this"):
        t = (table.get(lit) or {}).get(lang)
        if t:
            out = out.replace("'" + lit + "'", "'" + t.replace("\\", "").replace("'", "\u2019") + "'")
    if lang == "fr":
        # French runs longer than English: a little less type on the cards that carry the most words
        out = ("<style>@media(max-width:820px){.y26s-p{font-size:15px;line-height:1.45}"
               ".y26s-badges span{padding:7px 11px}}"
               ".y26s-slide[data-key=party] .y26s-h{font-size:clamp(28px,4.4vw,58px)}"
               ".y26s-slide[data-key=party] .y26s-nura{display:none}"
               "@media(max-width:820px){.y26s-slide[data-key=beyond] .y26s-nura,.y26s-slide[data-key=fci] .y26s-nura,"
               ".y26s-slide[data-key=thursdays] .y26s-nura{display:none}"
               ".y26s-slide[data-key=thursdays] .y26s-p,.y26s-slide[data-key=made] .y26s-p{font-size:14px;line-height:1.4}"
               ".y26s-slide[data-key=made] .y26s-h{font-size:25px}.y26s-slide[data-key=made] .y26s-use{display:none}}"
               "@media(min-width:821px){.y26s-slide[data-key=beyond] .y26s-nura{display:none}"
               ".y26s-slide[data-key=beyond] .y26s-badges span{padding:7px 12px}"
               ".y26s-slide[data-key=models] .y26s-fp img{height:clamp(80px,13vh,110px)}"
               ".y26s-slide[data-key=models] .y26s-big{font-size:clamp(76px,12vw,150px)}}</style>" + out)
    if lang == "ar":
        # the stage keeps its left-to-right mechanics (bars, arrows, the object you turn); the words
        # read right to left, and Arabic letters must never be spaced apart
        out = ("<style>.y26s{direction:ltr}.y26s-text{direction:rtl}"
               ".y26s-slide:not(.y26s-wide) .y26s-text{text-align:right}.y26s-cap3 figcaption{direction:rtl}"
               ".y26s-slide:not(.y26s-wide) .y26s-go{justify-content:flex-start}"
               ".y26s *,.y26 *{letter-spacing:0 !important}.y26s-faces,.y26s-faces>div{direction:ltr}</style>" + out)
    return out


# the language choice inside the story: short code on the pill, full names in the list.
# Entities, so the sentence-by-sentence translation leaves them alone.
_Y26_LANG_SHORT = {"en": "EN", "fr": "FR", "ar": "&#1593;"}
_Y26_LANG_FULL = {"en": "English", "fr": "Fran&ccedil;ais", "ar": "&#1575;&#1604;&#1593;&#1585;&#1576;&#1610;&#1577;"}
_Y26_GLOBE = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">'
              '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3.2 3 14.800 0 18M12 3c-3 3.200-3 14.800 0 18"/></svg>')


def build_year_2026():
    """Our 2026: the year in review, in our own photos and our volunteers' work.

    Every number has a source, listed at the foot of the page:
      models            ref/stats.json (public models on sketchfab.com/TanitXR, checked 2026-12-18)
      volunteers        ref/stats.json (Slack members, Ines, 2026-09-12)
      gatherings        15 (the 13 below, plus Miami XR on 12-13 Feb and the Tanit party on 30 Dec), 2026 only, from PRESS, ref/news.json and the 2026 inbox: two speaker
                        series sessions with FCI (25 Feb, 25 Mar), ImmerseGT, El Jem, AWE, CityCamp,
                        the Embassy evening, Washington and Lee, Oudhna, the Elissa talk, EMERGE,
                        and the two six-week courses (Photogrammetry with Phones from 14 Jan,
                        Splats With Phones from 26 Aug)
      editions          ref/newsletter-stats.md, editions 10 to 21, all dated 2026
      board             ref/board.json
      website           tools/analytics_report.py --grant, 1 Sep to 28 Dec 2026 (GoatCounter)
      LinkedIn          Ines's creator analytics, 29 Dec 2025 to 28 Dec 2026, read 2026-12-28
    Not called from main() until Ines says the page can go live.
    """
    n_models = _stats["artifacts"]
    n_vol = _stats["volunteers"]
    n_board = len(json.load(open(os.path.join(HERE, "ref", "board.json")))["items"])
    n_made = len(MADE_ALL)
    n_signups = 49      # rows dated 2026 in the volunteer interest form (76 in all), read 2026-12-28

    def pic(name, cap="", px=1400, tall=False, alt=""):
        c = f"<figcaption>{cap}</figcaption>" if cap else ""
        return (f'<figure class="y26-pic{" y26-tall" if tall else ""}">'
                f'<img src="{img(name, px)}" alt="{esc(alt or cap)}" loading="lazy">{c}</figure>')

    def month(when, key, title, text, picture, flip=False):
        return (f'<div class="y26-month y26-rise{" y26-flip" if flip else ""}" data-y26="{key}">{picture}'
                f'<div><div class="y26-when">{when}</div><h3>{title}</h3>{text}</div></div>')

    def num(n, label, small, suf=""):
        return (f'<div class="y26-num"><b data-n="{n}" data-suf="{suf}">{n:,}{suf}</b>'
                f'<span>{label}</span><small>{small}</small></div>')

    nums = "".join([
        num(n_models, "3D models, free to download", "Scanned and modelled by volunteers, one object at a time"),
        num(n_vol, "people in our community", "Members of our Slack, in Tunisia, the United States, Europe, Nigeria and beyond", "+"),
        num(17, "times we gathered", "Talks, workshops, hackathons, two courses, an embassy evening and a party, plus a call every Thursday"),
        num(10, "cities, two continents", "Boston, Miami, Atlanta, El Jem, San Antonio, Long Beach, Gainesville, Washington, Lexington, Oudhna"),
        num(12, "newsletter editions", "Art, XR &amp; Impact Opportunities, sent to 2,239 subscribers"),
        num(n_board, "opportunities shared on the board", "Grants, residencies, awards and fellowships, free to browse"),
    ])

    # ---- what volunteers made by hand this year, each with its maker
    made = ""
    for v in VOLUNTEER_MADE:
        name, href = creator_credit(v.get("by"))
        name = name or v.get("by") or "A Tanit XR volunteer"
        made += (f'<a class="y26-piece" href="{explore_href(v.get("uid")) or "galleries.html"}">'
                 f'<img src="{img(v["thumb"], 600) if v.get("thumb") else ""}" alt="{esc(v["title"])}" loading="lazy">'
                 f'<div><b>{esc(v["title"])}</b><span>{esc(name)}</span></div></a>')

    months = [
        month("Jan", "january", "A storm uncovered Neapolis. Two volunteers were there within days.",
              "<p>The year began with Storm Harry stripping the sand off the coast at Nabeul and exposing parts of "
              "ancient Neapolis. <b>Youssef Lakdhar</b> and <b>Melek Said</b> went out with their phones and recorded the newly revealed "
              "ruins in 3D before the sea could take them back.</p>"
              "<p><b>Margarita Johnson</b> wrote the story of that week for our news page. The same month, 17 people "
              "started <b>Photogrammetry with Phones</b>, six Wednesdays with <b>Mark Jeffcock</b>, and <b>Ines Said</b> "
              "took Tanit XR to <b>Reality Hack at MIT</b> in Boston.</p>"
              '<p><a href="news/storm-harry-neapolis-and-a-digital-moment-of-preservation.html">Read the story</a></p>',
              pic("youssef-lakdhar.jpg", "Youssef Lakdhar, who scanned Neapolis with Melek Said after the storm", tall=True)),
        month("Jan", "reality-hack", "Reality Hack at MIT",
              "<p>Late January in Boston: snow outside, headsets on the table and a 3D printer running.</p>",
              pic("reality-hack-team.jpg", "At Reality Hack, MIT, in January"), flip=True),
        month("Mar", "march", "Guests on the call, and Nura in a museum",
              "<p>With Florida Community Innovation we opened a <b>speaker series</b>: <b>Paige Dansinger</b> in "
              "February, <b>Evo Heyning</b> in March. <b>Dr. Caroline Nickerson</b> gave a lightning talk at "
              "<b>Miami XR</b> at the University of Miami.</p>"
              "<p>On 25 March our models and Nura, our guide, went on show in <i>Vibrancy as Praxis</i> at the "
              "<b>XR Women Museum</b>. In August a second gallery followed, <i>Garden: In Full Bloom</i>.</p>",
              pic("museum-statue-niche.jpg", "Inside our own virtual museum, still being built")),
        month("Apr", "april", "A hackathon in Atlanta, a paper in El Jem",
              "<p>At <b>ImmerseGT</b>, Georgia Tech's 36-hour XR hackathon, we sponsored a heritage track. Teams built "
              "with our scans, and <b>Dr. Caroline Nickerson</b> led a workshop on citizen science and XR.</p>"
              "<p>The same month our paper on community-driven 3D digitization was presented at the "
              "<b>El Jem Conference</b> on 17 and 18 April, in English, French and Tunisian Arabic. "
              "Ines also spoke about Tanit XR at <b>ETS</b> in San Antonio.</p>"
              '<p><a href="immersegt-2026.html">ImmerseGT</a> &nbsp;·&nbsp; <a href="el-jem-conference.html">The El Jem paper</a></p>',
              '<div class="y26-pair">' + pic("IMG_6912.jpg", "The winning team of our track at ImmerseGT", 900)
              + pic("el-jem.jpg", "El Jem", 900) + "</div>"),
        month("Jun", "june", "Long Beach: a talk, a finalist medal and a podcast",
              "<p>Tanit XR was a <b>finalist for Best Societal Impact</b> at the Auggie Awards, the XR industry's main "
              "awards.</p><p><b>Ines Said</b> and <b>Margarita Johnson</b> presented <i>From Scans to XR: A Practical "
              "Pipeline for Cultural Heritage</i> at AWE USA 2026, and Kent Bye recorded "
              "<b>Voices of VR #1728</b> with Ines the day before.</p>"
              '<span class="y26-tag">Auggie Awards finalist</span><span class="y26-tag">AWE USA speaker</span>'
              '<span class="y26-tag">Voices of VR #1728</span>'
              '<p style="margin-top:16px"><a href="press.html">All press and talks</a></p>',
              pic("ines-byrsa-column.jpg", "Ines Said at Byrsa Hill, Carthage", tall=True)),
        month("Aug", "august", "A summer in Tunisia",
              "<p><b>Dr. Laura Harrison</b>, our Chief Scientist, and <b>Dr. Caroline Nickerson</b> spent the summer "
              "in Tunisia with the team: Carthage, Cape Bon, the medina, and Nabeul, where they found "
              "<b>Sejnane pottery</b>, shaped by hand by women in the north and still made today. They carried it home "
              "and scanned it in Florida.</p>"
              "<p>Laura wrote about Kerkouane, the Punic town on Cape Bon. <b>Bety Vega</b> filmed the pottery "
              "session and cut it into a short video.</p>"
              '<p><a href="news/a-2-000-year-old-ghost-town-on-cape-bon.html">A 2,000-year-old ghost town on Cape Bon</a>'
              ' &nbsp;·&nbsp; <a href="news/scanning-sejnane-pottery-with-a-phone.html">Scanning Sejnane pottery</a></p>',
              '<div class="y26-pair">' + pic("aug-PXL_0814_112926.jpg", "Caroline, Ines and Laura", 900)
              + pic("tunisia-kerkouane-group.jpg", "Our volunteers at Kerkouane", 900) + "</div>"),
        month("Sep", "september", "A new home online, and a course that went around the world",
              "<p>We rebuilt tanitxr.org from scratch in English, French and Arabic, and opened <b>Explore in 3D</b>: "
              "every object, one at a time, with Nura as the guide. Since then visitors have looked at objects "
              "<b>3,000 times</b> and earned <b>271 badges</b>.</p>"
              "<p><b>Mark Jeffcock</b> taught <b>Splats With Phones</b>, six weeks of capturing places with nothing but a "
              "phone. People scanned a chapel, a courtyard, a house in Khartoum, a street in Lagos.</p>"
              '<blockquote class="y26-quote">30 separate 3D scans. One house. 30 mins. Special thanks to Tanit XR and '
              "Mark Jeffcock who pushed me to go bigger with my scans."
              "<cite>Salma Ramadan, Splats With Phones participant</cite></blockquote>"
              '<p style="margin-top:18px">Also in September: our heritage challenge at <b>CityCamp Gainesville Hack Day</b>, '
              "and a full episode of <b>Spatial Creator Spotlight</b>.</p>",
              pic("splats-course-sinnari-house.jpg", "A scan from the Splats With Phones course")),
        month("Oct", "october", "An embassy, a classroom and Al Jazeera",
              "<p>On 23 October the <b>Embassy of Tunisia</b> in Washington opened its doors for <i>Tunisia &amp; America, "
              "Learning Together</i>, hosted with Tanit XR and TAYP. Then the headsets came out, and guests stood "
              "inside the collection.</p>"
              "<p>Four days later Ines was the guest in Professor Soo Yon Ryu's class at <b>Washington and Lee "
              "University</b>. Students scanned objects in class and saw them in VR minutes later. Their scans, by "
              "Chloe, Libbie and their classmates, now have a room of their own on Explore.</p>"
              "<p><b>Al Jazeera</b> quoted Ines and Laura on why we keep missing parts missing.</p>"
              '<p><a href="news/an-evening-at-the-embassy-of-tunisia.html">The embassy evening</a> &nbsp;·&nbsp; '
              '<a href="news/tanit-xr-in-a-washington-and-lee-classroom.html">The class</a></p>',
              '<div class="y26-pair">' + pic("dc-evening-ines-talk.jpg", "At the Embassy of Tunisia", 900)
              + pic("wl-class-student-vr.jpg", "A student sees her own scan in VR", 900) + "</div>"),
        month("Nov", "november", "Phones out among the ruins of Oudhna",
              "<p>During the 12th Forum International des DSI, <b>Melek Said</b> and <b>Youssef Lakdhar</b> led a "
              "scanning workshop in the Roman city of Uthina. People who run information systems for a living "
              "learned that the phone in their pocket can record Roman stonework. Then Melek and Youssef spoke "
              "with the Tunisian press.</p>"
              '<p><a href="news/a-phone-scanning-workshop-in-the-ruins-of-oudhna.html">Read about the workshop</a></p>',
              pic("oudhna-dsi-team.jpg", "Youssef Lakdhar and Melek Said at Oudhna", tall=True)),
        month("Dec", "december", "A queen, a talk and a new grant in Washington",
              "<p><b>Julia Moreno-Molen</b> asked <i>Was Queen Elissa real?</i> in an online talk, and Ines spoke at the "
              "<b>EMERGE</b> lunch and learn, a University of Florida citizen science project.</p>"
              "<p>Then a gift to end the year: the <b>Awesome Foundation</b> in Washington, DC funded <i>Scan What "
              "Matters</i>, where families will bring their own treasures to scan in 3D.</p>"
              "<p>Every Thursday at 12 pm Eastern the volunteer call went on as it has all year, and on 30 December "
              "we ended with a party at 2 am Eastern, 8 am in Tunis and 4 pm in Tokyo, so everyone could come.</p>"
              '<p><a href="volunteer.html">Join the Thursday call</a></p>',
              pic("sv-IMG_4213.jpg", "One object at a time, with a phone")),
    ]
    months = "".join(m.replace('class="y26-month y26-rise"', 'class="y26-month y26-rise y26-flip"') if i % 2 else m
                     for i, m in enumerate(months))

    # ---- in their own words: volunteers' reflections once Ines has them (approved only),
    # with the public course testimonials until then
    _rf = os.path.join(HERE, "ref", "year-2026-reflections.json")
    said = [r for r in (json.load(open(_rf))["items"] if os.path.exists(_rf) else []) if r.get("approved")]
    _rf_live = bool(said)
    if not said:
        said = [{"name": t["name"], "role": t.get("role", ""), "quote": t["quote"]}
                for t in json.load(open(os.path.join(HERE, "ref", "testimonials.json"))).get("items", [])]
    words = "".join(f'<blockquote class="y26-say"><p>{esc(r["quote"])}</p>'
                    f'<cite><b>{esc(r["name"])}</b>{", " + esc(r["role"]) if r.get("role") else ""}</cite></blockquote>'
                    for r in said)

    def face(p):
        ph = f'<img src="{img(p["photo"], 300)}" alt="{esc(p["name"])}" loading="lazy">' if p.get("photo") else ""
        return f'<a class="y26-face" href="{p["href"]}">{ph}<b>{esc(p["name"])}</b><span>{esc(p["role"])}</span></a>'
    wall = "".join(face(p) for p in TEAM + COMMUNITY)

    # ---- the story: one card at a time, tap or swipe, with objects you can turn and Nura as guide
    M = "/assets/models/"
    nura_png = img("nura-companion.png", 258, as_jpeg=False)

    def nura(line):
        return f'<div class="y26s-nura"><img src="{nura_png}" alt="Nura"><span>{line}</span></div>'

    def card(key, text, media="", model="", cam="", wide=False, bg=""):
        # every link on a card opens in a new tab, so the recap stays open behind it
        text = re.sub(r'<a (?![^>]*(?:target=|href="mailto:))([^>]*)>', r'<a \1 target="_blank" rel="noopener">', text)
        attrs = (f' data-model="{M}{model}"' if model else "") + (f' data-cam="{cam}"' if cam else "")
        if wide:
            return f'<div class="y26s-slide y26s-wide" data-key="{key}"{attrs}>{bg}<div class="y26s-text">{text}</div></div>'
        hint = '<span class="y26s-hint">Drag to turn, pinch or scroll to zoom</span>' if model else ""
        return (f'<div class="y26s-slide" data-key="{key}"{attrs}><div class="y26s-text">{text}</div>'
                f'<div class="y26s-media">{media}{hint}</div></div>')

    def shot(name, alt, land=False):
        return f'<img class="y26s-photo{" y26s-land" if land else ""}" src="{img(name, 1100)}" alt="{esc(alt)}">'

    def fp(*items):
        """A row of small tilted photos of our people, for the cards that would otherwise be text only."""
        return '<div class="y26s-fp">' + "".join(
            f'<figure><img src="{img(n, 700)}" alt="{esc(c)}"><figcaption>{c}</figcaption></figure>'
            for n, c in items) + "</div>"

    def trio(*items):
        # three photos shown whole, each saying where it is and what is happening: the stacked
        # version overlapped so much that nobody could tell what the photos were of
        return '<div class="y26s-cap3">' + "".join(
            f'<figure><img src="{img(n, 1000)}" alt="{esc(a + ": " + b)}"><figcaption><b>{a}</b>{b}</figcaption></figure>'
            for n, a, b in items) + "</div>"

    def stack(*names):
        return '<div class="y26s-stack">' + "".join(f'<img src="{img(n, 800)}" alt="">' for n in names) + "</div>"

    qr_svg = open(os.path.join(HERE, "ref", "donate-qr.svg")).read()
    # a few faces on the very first card: people read faces before they read stone
    crew = "".join(f'<img src="{img(p["photo"], 300)}" alt="{esc(p["name"])}">'
                   for p in [q for q in TEAM + COMMUNITY if q.get("photo")][:7])
    faces = "".join(f'<img src="{img(p["photo"], 300)}" alt="{esc(p["name"])}">' for p in TEAM + COMMUNITY if p.get("photo"))
    cities = "".join((f'<li><img src="{img(ph, 600)}" alt="{esc(c)}: {esc(w)}"{" style=\'object-position:78% 42%\'" if ph == "miami-xr-talk.jpg" else " style=\'object-position:30% 30%\'" if ph == "immersegt-caroline-workshop.jpg" else ""}>' if ph else '<li class="y26s-plain">')
                     + f"<span><b>{c}</b>{w}</span></li>" for c, w, ph in [
        ("Boston", "Reality Hack at MIT", "reality-hack-team.jpg"),
        ("Miami", "Miami XR, a lightning talk", "miami-xr-talk.jpg"),
        ("Atlanta", "Our workshop at ImmerseGT", "immersegt-caroline-workshop.jpg"),
        ("El Jem", "Our paper, in three languages", "el-jem.jpg"),
        ("San Antonio", "On stage at ETS", "ets-2026-ines-stage.jpg"),
        ("Long Beach", "AWE USA and the Auggies", "auggie-awards-2026-room.jpg"),
        ("Gainesville", "CityCamp Hack Day", "citycamp-2026-group.jpg"),
        ("Washington", "The Embassy of Tunisia", "dc-evening-ines-talk.jpg"),
        ("Lexington", "Washington and Lee", "wl-class-student-vr.jpg"),
        ("Oudhna", "Phones out in the ruins", "oudhna-dsi-team.jpg")])
    badges = "".join(f"<span><b>{a}</b>{b}</span>" for a, b in [
        ("Auggie Awards", "Finalist, Best Societal Impact"),
        ("AWE USA 2026", "On stage in Long Beach"),
        ("Voices of VR", "Episode #1728 with Kent Bye"),
        ("Niantic Spatial", "Interview with Nathan Bowser"),
        ("Al Jazeera", "Quoted on AI and antiquities"),
        ("Spatial Creator Spotlight", "A full episode"),
        ("A new tanitxr.org", "Rebuilt in English, French and Arabic"),
        ])
    # the courses card already quotes Salma Ramadan, so the story's quote card takes the next voice
    say = next((r for r in said if "Salma" not in r["name"]), said[0] if said else None)

    cards = [
        card("cover",
             '<div class="y26s-kick">Tanit XR · our year together</div>'
             '<h1 class="y26s-h" style="font-size:clamp(54px,9vw,128px)">Our <em>2026</em></h1>'
             '<p class="y26s-p">This year a hundred of us scanned Tunisia\'s heritage with our phones and gave it '
             "away free. A storm, a stage, an embassy and a classroom: tap to step inside the year.</p>"
             + nura("I am Nura. I will walk you through it. Tap anywhere, and turn anything that looks solid."),
             # people first: the year opens on the volunteers in the field, the objects come after
             '<div class="y26s-collage">'
             f'<img class="y26s-pol y26s-pol1" src="{img("IMG_1232.jpg", 800)}" alt="Volunteers walking through the amphitheatre of El Jem">'
             f'<img class="y26s-pol y26s-pol2" src="{img("IMG_8391-rotated.jpg", 800)}" alt="Volunteers in the car on the way to a site">'
             f'<img class="y26s-cut y26s-cut1" src="{img("y26-sticker-scan-columns.png", 900)}" alt="A volunteer holding up the phone she scans with">'
             f'<img class="y26s-cut y26s-cut2" src="{img("y26-sticker-scan-lion.png", 900)}" alt="A volunteer scanning a stone sculpture with her phone">'
             f'<img class="y26s-cut y26s-cut3" src="{img("y26-sticker-scan-torso.png", 900)}" alt="A volunteer crouching to scan a marble torso with his phone">'
             '</div>'),
        card("storm",
             fp(("oudhna-dsi-team.jpg", "Youssef Lakdhar and Melek Said, who scanned it")) +
             '<div class="y26s-kick">January</div><h2 class="y26s-h">It started with a <em>storm</em></h2>'
             '<p class="y26s-p">Storm Harry stripped the sand off the coast at Nabeul and uncovered parts of ancient '
             "Neapolis. <b>Youssef Lakdhar</b> and <b>Melek Said</b> walked out with their phones and scanned them within days.</p>"
             + nura("This is their scan. Drag it. The sea has covered some of this again."),
             model="neapolis-site-revealed-by-floods-in-tunisia.glb", cam="high"),
        card("models",
             fp(("field-scanning-lion.jpg", "A volunteer, a phone"), ("field-scanning-torso.jpg", "and a statue"), ("caroline-byrsa-statue.jpg", "Caroline, with hers")) +
             f'<div class="y26s-kick">One object at a time</div><div class="y26s-big" data-n="{n_models}">{n_models}</div>'
             '<h2 class="y26s-h">3D models, free for anyone</h2>'
             '<p class="y26s-p">Statues, stelae, mosaics, capitals. Each one scanned by a volunteer with a phone.</p>'
             '<p class="y26s-p y26s-use">Since September, visitors have looked at them 3,000 times in <a href="explore.html">Explore in 3D</a>.</p>'
             '<span class="y26s-credit">Corinthian capital, Byrsa Hill, Carthage</span>',
             model="corinthian-capital-byrsa-hill-carthage.glb"),
        card("people",
             '<div class="y26s-duo">'
             f'<img class="y26s-duo1" src="{img("y26-sticker-carthage.png", 900)}" alt="A volunteer at Byrsa Hill in Carthage">'
             f'<img class="y26s-duo2" src="{img("caroline-tunisian-breakfast.jpg", 800)}" alt="Caroline dipping flatbread in olive oil at a table set with Tunisian bowls">'
             '</div>'
             f'<div class="y26s-kick">The community</div><div class="y26s-big" data-n="{n_vol}" data-suf="+">{n_vol}+</div>'
             '<h2 class="y26s-h">people in the Tanit XR community</h2>'
             f'<p class="y26s-p">{n_signups} of them raised their hand through our volunteer form this year, '
             "from Tunis to Tokyo. Some scan, some model, some write, draw or translate. "
             "Everybody chose to be here.</p>"
             '<div class="y26s-go" style="margin-top:18px"><a class="btn btn-gold" href="volunteer.html">Join us</a></div>'
             f'<div class="y26s-faces"><div>{faces}{faces}</div></div>', wide=True),
        card("thursdays",
             '<div class="y26s-kick">Every single week</div><h2 class="y26s-h">Every <em>Thursday</em>, without fail</h2>'
             '<p class="y26s-p">12 pm Eastern, 5 pm in Tunisia. We share ideas, give updates on what we made that week, '
             "work on scans and models together, give each other feedback, and make sure nobody is stuck alone.</p>"
             '<div class="y26s-pills"><span>Ideas</span><span>Updates</span><span>Working together</span>'
             "<span>Feedback</span><span>Support</span></div>"
             '<p class="y26s-p">With the weekly leadership call, that is <b>100+ calls</b> in one year.</p>'
             '<div class="y26s-go" style="justify-content:flex-start;margin-top:14px"><a class="btn btn-line-light" href="volunteer.html">Come to a Thursday call</a></div>'
             + nura("I have never missed one. I live on the website."),
             f'<img class="y26s-callpic" src="{img("y26-thursday-call.jpg", 1400)}" alt="Six of us on a Thursday call in September">'),
        card("weather",
             '<div class="y26s-kick">Whatever the weather</div><h2 class="y26s-h">Snow, rain or heat, <em>we show up</em></h2>'
             '<p class="y26s-p">A snowstorm in Boston after Reality Hack at MIT. Rain in an abandoned Amazigh town in Zaghouan. '
             "Heat at Kerkouane that sat us down in the shade, and heat on Byrsa Hill that needed a fan.</p>"
             '<p class="y26s-p y26s-use">Then we got up and carried on.</p>'
             + nura("I do not feel the weather. I respect the ones who do."),
             '<div class="y26s-wx4">'
             + "".join(f'<figure><img src="{img(n, 1000)}" alt="{esc(a + ": " + b)}"><figcaption><b>{a}</b>{b}</figcaption></figure>' for n, a, b in [
                 ("reality-hack-boston-snow-walk.jpg", "Boston", "Dr. Caroline Nickerson in the snow"),
                 ("tunisia-summer-heat-break.jpg", "Kerkouane", "A break in the shade")])
             + "".join(f'<figure><video src="{vid(v)}" poster="{img(p, 700)}" autoplay muted loop playsinline preload="metadata" aria-label="{esc(a + ": " + b)}"></video><figcaption><b>{a}</b>{b}</figcaption></figure>' for v, p, a, b in [
                 ("zaghouan-rain-run.mp4", "zaghouan-rain-run-poster.jpg", "Zaghouan", "Ines running from the rain"),
                 ("byrsa-melek-fan.mp4", "byrsa-melek-fan-poster.jpg", "Byrsa Hill", "Melek and the fan")])
             + "</div>"),
        card("sponsor",
             fp(("IMG_6912.jpg", "The winning team: From Mystery to History")) +
             '<div class="y26s-kick">Backing the next builders</div><h2 class="y26s-h">This year, <em>we sponsored too</em></h2>'
             '<p class="y26s-p">At ImmerseGT, Georgia Tech\'s XR hackathon, we sponsored a heritage track and a $300 prize. '
             "Students built with our scans for 36 hours.</p>"
             '<p class="y26s-p y26s-use">In September we ran two tracks at CityCamp Gainesville Hack Day, an official '
             "Major League Hacking event. 23 projects came in by the end of the day.</p>"
             + nura("Find our logo on the slide. Bottom right. I am very proud."),
             shot("immersegt-sponsors-slide.jpg", "The ImmerseGT sponsors slide, with the Tanit XR logo among the sponsors", land=True)),
        card("family",
             '<div class="y26s-kick">Between the sites</div><h2 class="y26s-h">And somewhere, it became <em>family</em></h2>'
             '<p class="y26s-p">In between Carthage and Kerkouane, Caroline ended up on the beach with Ines\'s mom.</p>'
             '<p class="y26s-p">In Gainesville, Patrick, Julia, Rachel and Caroline were together again at the Digital Worlds reunion.</p>'
             '<p class="y26s-p y26s-use">Not everything we did this year was work.</p>'
             + nura("Julia's honorable mention: the Oxford Exchange mac and cheese. I cannot eat. I still agree."),
             '<div class="y26s-fam">'
             f'<img src="{img("ines-mom-and-caroline-beach.jpg", 1000)}" alt="Ines\'s mom and Caroline, smiling together on the beach">'
             f'<img src="{img("gainesville-dw-reunion-patrick-julia-caroline.png", 800)}" alt="Patrick, Julia and Caroline at the Digital Worlds reunion in Gainesville">'
             f'<img src="{img("gainesville-dw-reunion-rachel-julia.jpg", 800)}" alt="Julia and Rachel West at the Digital Worlds reunion in Gainesville">'
             f'<img src="{img("julia-with-book.jpg", 800)}" alt="Julia laughing at a restaurant table, holding a book and a pen">'
             f'<img src="{img("oxford-exchange-mac-and-cheese.jpg", 800)}" alt="A dish of mac and cheese at Oxford Exchange">'
             '</div>'),
        card("made",
             '<div class="y26s-kick">Made by hand</div><h2 class="y26s-h">They modelled a country they have <em>never visited</em></h2>'
             f'<p class="y26s-p">{n_made} pieces researched, modelled and given away by volunteers, for a virtual museum '
             "built by people who met on a call. Pick one.</p>"
             '<p class="y26s-p y26s-use"><b>Patrick Molen</b> built the hall and 17 more pieces. '
             "<b>Kristina Reyes</b> furnished a room down to the rug.</p>"
             '<div class="y26s-chips">'
             f'<button class="y26s-sel" data-model="{M}modern-tagine.glb" data-credit="Modern Tagine, by Rachel West">Tagine</button>'
             f'<button data-model="{M}ornate-tunisian-hanging-lamp.glb" data-credit="Ornate Tunisian Hanging Lamp, by Claire Natanek">Lamp</button>'
             f'<button data-model="{M}murex-shell-murex-brandaris.glb" data-credit="Murex Shell, by Rachel West">Murex shell</button>'
             f'<button data-model="{M}ceramic-plate.glb" data-credit="Ceramic Plate, by Alyssa George">Plate</button>'
             f'<button data-model="{M}tunisian-wooden-woven-table-lamp.glb" data-credit="Tunisian Wooden Woven Table Lamp, by Claire Natanek">Table lamp</button>'
             f'<button data-model="{M}lamps-lit.glb" data-credit="Oil Lamps, by Rachel West">Oil lamps</button>'
             f'<button data-model="{M}small-azure-stonecrop-succulent-in-pot.glb" data-credit="Azure Stonecrop Succulent in Pot, by Claire Natanek">Succulent</button>'
             f'<button data-model="{M}assorted-succulent-pot.glb" data-credit="Assorted Succulent Pot, by Rachel West">Succulent pot</button>'
             f'<button data-model="{M}patrick-museum-main-hall.glb" data-cam="high" data-credit="The museum\'s main hall, by Patrick Molen">Museum hall</button></div>'
             '<span class="y26s-credit">Modern Tagine, by Rachel West</span>',
             model="modern-tagine.glb"),
        card("museum",
             '<div class="y26s-kick">The virtual museum</div><h2 class="y26s-h">A museum built by people who met on a <em>call</em></h2>'
             '<p class="y26s-p"><b>Patrick Molen</b> built this hall and 17 more pieces. <b>Kristina Reyes</b> furnished '
             "a room down to the rug.</p>" + nura("One day the scans will hang here. Turn it, then zoom in and step inside."),
             model="patrick-museum-main-hall.glb", cam="high"),
        card("road",
             '<div class="y26s-kick">Where we went</div><h2 class="y26s-h"><em>10</em> cities, 2 continents</h2>'
             f'<ul class="y26s-cities">{cities}</ul>', wide=True),
        card("online",
             fp(("spotlight-episode.jpg", "Spatial Creator Spotlight"), ("y26-thursday-call.jpg", "A Thursday call")) +
             '<div class="y26s-kick">And everywhere else</div><h2 class="y26s-h">Countless rooms <em>online</em></h2>'
             '<p class="y26s-p">Most of Tanit XR happens on a screen, across a dozen time zones.</p>'
             '<div class="y26s-badges">' + "".join(f"<span><b>{a}</b>{b}</span>" for a, b in [
                 ("NASA-funded EMERGE", "Ines on building citizen science sites with AI"),
                 ("XR Women", "A panel in February"),
                 ("XR Women Museum", "Two gallery openings in virtual reality"),
                 ("Speaker series", "Paige Dansinger and Evo Heyning on our call"),
                 ("Was Queen Elissa real?", "Julia Moreno-Molen's talk"),
                 ("State of the Map Nigeria", "Caroline Nickerson's keynote")]) + "</div>"
             + nura("This is where I live, so I was at all of them."), wide=True),
        card("stage",
             fp(("reality-hack-team.jpg", "Reality Hack at MIT"), ("IMG_6912.jpg", "ImmerseGT, Atlanta"),
                ("dc-evening-ines-talk.jpg", "Washington, October")) +
             '<div class="y26s-kick">The world noticed</div><h2 class="y26s-h">A year of <em>firsts</em></h2>'
             '<p class="y26s-p">Every one of these was earned by volunteers.</p>'
             f'<div class="y26s-badges">{badges}</div>', wide=True),
        card("auggie",
             '<div class="y26s-kick">And then, Long Beach</div>'
             '<div class="y26s-aug"><span>Auggie Awards 2026</span><b>Finalist</b><i>Best Societal Impact</i></div>'
             '<p class="y26s-p">The Auggies are the XR industry\'s main awards. This year a community of volunteers '
             "with phones was on the list.</p>"
             '<p class="y26s-p y26s-use">The same week at AWE USA, <b>Ines Said</b> and <b>Margarita Johnson</b> gave the talk '
             "<i>From Scans to XR</i>, and Kent Bye recorded <b>Voices of VR #1728</b> with Ines.</p>"
             f'<div class="y26s-go" style="justify-content:flex-start"><a class="btn btn-line-light" href="{PRESS[0]["u"]}">See the finalists</a></div>',
             shot("auggie-awards-2026-room.jpg", "Ines Said in the audience at the Auggie Awards, the stage screens behind her", land=True)),
        card("october",
             '<div class="y26s-kick">October</div><h2 class="y26s-h">An <em>embassy</em> and a classroom</h2>'
             '<p class="y26s-p">At the Embassy of Tunisia in Washington, guests put on headsets and stood inside the '
             "collection. Four days later, students at Washington and Lee scanned their campus and stood inside their "
             "own scans before the hour was over.</p>"
             '<div class="y26s-go" style="justify-content:flex-start"><a class="btn btn-line-light" href="explore.html">See their scans</a></div>',
             trio(("dc-evening-group.png", "Washington, October", "Our evening at the Embassy of Tunisia"),
                  ("wl-class-scanning.jpg", "Washington and Lee", "Students scan their campus"),
                  ("wl-class-student-vr.jpg", "The same hour", "Standing inside their own scans"))),
        card("tunisia",
             '<div class="y26s-kick">All year, Tunisia</div><h2 class="y26s-h">A year in the <em>field</em></h2>'
             '<p class="y26s-p">Byrsa Hill and the Baths of Antoninus in Carthage. Kerkouane, the Punic town on Cape Bon. '
             "Neapolis, and its ruins under the water. Oudhna, where in November <b>Melek Said</b> and <b>Youssef</b> "
             "taught a forum of technology leaders to scan Roman stone.</p>"
             '<p class="y26s-p y26s-use"><b>Dr. Laura Harrison</b> and <b>Caroline</b> carried Sejnane pottery home from '
             "Nabeul and scanned it in Florida.</p>",
             trio(("oudhna-dsi-amphitheatre.jpg", "Oudhna, November", "Technology leaders learn to scan Roman stone"),
                  ("aug-PXL_0814_112926.jpg", "Summer", "Caroline, Ines and Laura in Tunisia"),
                  ("tunisia-kerkouane-group.jpg", "Kerkouane", "A field trip to Cape Bon"),
                  ("laura-caroline-after-scanning.jpg", "Florida", "Laura and Caroline after scanning the pottery")).replace("y26s-cap3", "y26s-cap3 y26s-cap4", 1)),
        card("film",
             '<div class="y26s-kick">Summer, on film</div><h2 class="y26s-h">A day at <em>Kerkouane</em></h2>'
             '<p class="y26s-p">Melek filmed our trips this summer: Kerkouane, Carthage and the bay. This is what a '
             "field trip looks like: sun, hats, old stones and friends.</p>"
             '<span class="y26s-credit">Filmed and edited by Melek Said</span>',
             f'<video class="y26s-film" poster="{img("tunisia-kerkouane-group.jpg", 1400)}" '
             'autoplay muted loop playsinline preload="metadata" aria-label="Our volunteers at the Punic city of Kerkouane">'
             f'<source src="{vid("tunisia-kerkouane-tall.mp4")}" type="video/mp4" media="(max-width:820px) and (orientation:portrait)">'
             f'<source src="{vid("tunisia-kerkouane.mp4")}" type="video/mp4"></video>'),
        card("courses",
             '<div class="y26s-kick">We taught</div><h2 class="y26s-h"><em>2</em> free courses, 12 weeks, phones only</h2>'
             '<p class="y26s-p"><b>Mark Jeffcock</b> taught Photogrammetry with Phones in winter and Splats With Phones '
             "in autumn. People scanned a chapel in Malta, a street in Lagos, a house in Khartoum.</p>"
             '<p class="y26s-p y26s-use">Seventeen people started the first course.</p>'
             + nura("&ldquo;30 separate 3D scans. One house. 30 mins.&rdquo; Salma Ramadan said that. I like her."),
             shot("splats-course-sinnari-house.jpg", "A scan from the Splats With Phones course", land=True)),
        card("beyond",
             fp(("164961718_137972651589064_4119697293414013034_n.jpg", "The Unique Mappers, Nigeria"),
                ("dc-laura-caroline-walking.jpg", "Walking a site together")) +
             '<div class="y26s-kick">Beyond Tunisia</div><h2 class="y26s-h">The idea is <em>travelling</em></h2>'
             '<p class="y26s-p">It started with one country. This year scans came in from far outside it. '
             '<a href="unique-mappers.html">Bring it to your region</a>.</p>'
             '<div class="y26s-badges">'
             "<span><b>Nigeria</b>The Unique Mappers, 500+ citizen scientists, scanning their own heritage</span>"
             "<span><b>Lebanon</b>Imad scanned the cliff cells of Wadi el-Habis, following the Phoenicians home</span>"
             "<span><b>Malta</b>A chapel, scanned in our course</span>"
             "<span><b>Egypt</b>Scanned in our course</span>"
             "<span><b>Mexico</b>Scanned in our course</span>"
             "<span><b>Sudan</b>A house in Khartoum</span></div>"
             + nura("Tanit travelled the whole Mediterranean. So do we."), wide=True),
        card("doors",
             # LinkedIn newsletter analytics, read 2026-12-28. Subscribers 2,239. Past 365 days: 10,886 article views
             # (up 212.9%), 57,814 impressions, 1,037 new subscribers. 21 editions since 6 Sept 2025, 12 of them in 2026.
             # Opportunities: 461 "Deadline:" lines across the 21 editions (263 in 2026, 198 in 2025), shown as 450+.
             # All time, as last read per edition on 2026-11-05: 13,186 article views and 74,774 impressions.
             fp(("wl-class-talk.jpg", "Ines, teaching"), ("dc-evening-ines-talk.jpg", "and sharing what she finds")) +
             '<div class="y26s-kick">Opening doors for others</div><h2 class="y26s-h"><em>2,239</em> people get our opportunities newsletter</h2>'
             '<p class="y26s-p"><i>Art, XR &amp; Impact Opportunities</i>, written by Ines on LinkedIn since September 2025. '
             "Every grant, residency and open call we find, checked at the source and given away.</p>"
             '<div class="y26s-trio">'
             '<div><b data-n="450" data-suf="+">450+</b><span>opportunities shared</span></div>'
             '<div><b data-n="13000" data-suf="+">13,000+</b><span>times an edition was read</span></div>'
             '<div><b data-n="75000" data-suf="+">75,000+</b><span>times it was seen</span></div></div>'
             '<p class="y26s-p" style="margin-top:22px">This year alone: <b>12 editions</b>, <b>10,886 reads</b>, three times '
             "as many as last year, and <b>1,037 new subscribers</b>. "
             f'<a href="https://www.linkedin.com/newsletters/art-xr-impact-opportunities-7370189407523454976/" target="_blank" rel="noopener">Get the opportunities newsletter</a>.</p>', wide=True),
    ]
    if say:
        cards.append(card("words",
             '<div class="y26s-kick">In their own words</div>'
             f'<h2 class="y26s-h" style="font-size:clamp(22px,3vw,38px);font-family:var(--slab);line-height:1.4">'
             f'&ldquo;{esc(say["quote"])}&rdquo;</h2>'
             f'<p class="y26s-p"><b>{esc(say["name"])}</b>{", " + esc(say["role"]) if say.get("role") else ""}</p>'
             '<div class="y26s-qs">' + "".join(
                 f'<blockquote>&ldquo;{q}&rdquo;<cite><b>{n}</b>{r}</cite></blockquote>' for q, n, r in
                 # this year's other reflections come first, whole and word for word
                 [(esc(r["quote"]), esc(r["name"]), esc(r.get("role", ""))) for r in said
                  if r is not say and "Salma" not in r["name"] and _rf_live] + [
                 ("I joined Tanit XR because I didn&rsquo;t want to see our history disappear. Every scan I help with "
                  "feels like I&rsquo;m protecting a piece of Tunisia for future generations.", "Melek Said", "Regional Manager"),
                 ("I joined Tanit XR because of the community. I love the people involved.", "Caroline Nickerson, PhD",
                  "Partnerships &amp; Community"),
                 ("It&rsquo;s been an amazing 6 weeks, and I&rsquo;ve very much enjoyed scanning the local landscape and "
                  "heritage and seeing the group&rsquo;s own offerings from around the world!", "Dee Dee Chainey-Jones",
                  "Splats With Phones participant")]) + "</div>", wide=True))
    cards.append(card("party",
             fp(("y26-thursday-call.jpg", "This is what it looks like")) +
             '<div class="y26s-kick">One more before midnight</div><h2 class="y26s-h">The Tanit party started at <em>2 am</em></h2>'
             '<p class="y26s-p">On 30 December we closed the year together. It was 2 am in Washington, 8 am in Tunis and '
             "4 pm in Tokyo, because our people join from all over the world, Japan included.</p>"
             '<div class="y26s-trio" style="margin-top:26px">'
             '<div><b>2 am</b><span>Washington</span></div><div><b>8 am</b><span>Tunis</span></div>'
             '<div><b>4 pm</b><span>Tokyo</span></div></div>'
             + nura("Somebody is always awake at Tanit XR. That is the point."), wide=True))
    cards.append(card("fci",
             '<div class="y26s-kick">Thank you</div><h2 class="y26s-h">Florida Community Innovation has our <em>back</em></h2>'
             '<p class="y26s-p">Our fiscal sponsor receives every gift for us, co-hosts our speaker series, backed the '
             "Unique Mappers with a mini-grant, and shows up on our calls. This year the leadership team also met in "
             "person, in Tampa.</p>"
             + nura("They do a lot for us. I wanted that said out loud."),
             shot("oxford-exchange-leadership.jpg", "The leadership team together at Oxford Exchange in Tampa")))
    cards.append(card("partners",
             '<div class="y26s-kick">For universities, museums and communities</div>'
             '<h2 class="y26s-h">Bring this to <em>your people</em></h2>'
             '<p class="y26s-p">This year we ran a class at a university, an evening at an embassy, a track at two '
             "hackathons and a workshop in a Roman city. Give us an hour and some phones, and your people will stand "
             "inside their own scans.</p>"
             '<div class="y26s-badges">' + "".join(f"<span><b>{a}</b>{b}</span>" for a, b in [
                 ("Embassy of Tunisia", "An evening in Washington, with TAYP"),
                 ("Washington and Lee", "A class that scanned its campus"),
                 ("Georgia Tech", "A heritage track at ImmerseGT"),
                 ("Forum International des DSI", "A workshop at Oudhna"),
                 ("Unique Mappers", "500+ citizen scientists in Nigeria"),
                 ("XR Women Museum", "Two exhibitions"),
                 ("Florida Community Innovation", "Our fiscal sponsor")]) + "</div>"
             '<div class="y26s-go"><a class="btn btn-gold" href="partners.html">Partner with us</a>'
             f'<a class="btn btn-line-light" href="mailto:{EMAIL}">Write to us</a></div>', wide=True))
    cards.append(card("grant",
             fp(("wl-class-scanning.jpg", "A scanning workshop, October"), ("dc-evening-ines-talk.jpg", "Washington, where it was won")) +
             '<div class="y26s-kick">December, Washington</div><div class="y26s-big">$1,000</div>'
             '<h2 class="y26s-h">Our <em>newest grant</em></h2>'
             '<p class="y26s-p">The Awesome Foundation in Washington, DC funded <b>Scan What Matters</b>, where families '
             "will bring their own treasures and leave with them scanned in 3D.</p>"
             '<p class="y26s-p y26s-use">Most of the trips, the tools and the hosting still come out of '
             "our founders' own pockets.</p>"
             + nura("Somebody believed in us. You could be next."), wide=True))
    cards.append(card("gift",
             '<div class="y26s-kick">Next year</div><h2 class="y26s-h">What your gift does in <em>2027</em></h2>'
             ''
             '<div class="y26s-badges y26s-tiers">' + "".join(f"<span><b>{a}</b>{b}</span>" for a, b in [
                 ("$25", "A field trip: transport, mobile data and storage"),
                 ("$50", "A month of hosting and software for the free archive"),
                 ("$250", "A free workshop or course session"),
                 ("$500", "A community field trip with local volunteers"),
                 ("$1,000", "The virtual museum, and saving for a proper scanner")]) + "</div>"
             f'<div class="y26s-go"><a class="btn btn-gold" href="{DONATE_FORM}" target="_blank" rel="noopener">Give now</a></div>'
             '<span class="y26s-credit">Tax deductible in the United States through Florida Community Innovation.</span>',
             wide=True))
    cards.append(card("end",
             '<div class="y26s-kick">That was 2026</div><h2 class="y26s-h" style="font-size:clamp(40px,7vw,96px)">Help us make <em>2027</em></h2>'
             '<p class="y26s-p">All of this was done by volunteers, in their evenings. Your gift covers what the work costs: trips to '
             "Tunisia, equipment, hosting and storage, and the events that bring us together.</p>"
             '<p class="y26s-p y26s-use">You can also give your time, or bring us to your people.</p>'
             f'<div class="y26s-go"><a class="btn btn-gold" href="{DONATE_FORM}" target="_blank" rel="noopener">Donate to Tanit XR</a>'
             '<a class="btn btn-line-light" href="volunteer.html">Volunteer</a>'
             '<a class="btn btn-line-light" href="partners.html">Partner with us</a>'
             '<button class="btn btn-line-light y26s-share">Share this</button></div>'
             f'<a class="y26s-qr" href="{DONATE_FORM}" target="_blank" rel="noopener">{qr_svg}<span>Scan or tap to donate</span></a>'
             + nura("Thank you for staying to the end. Scroll down for the whole year, month by month."), wide=True,
        # our volunteers in Carthage, filmed by Melek
        bg=f'<video class="y26s-bgvid" src="{vid("tunisia-carthage-bay.mp4")}" poster="{img("tunisia-carthage-bay-poster.jpg", 1400)}" '
           'autoplay muted loop playsinline preload="metadata" aria-hidden="true"></video>'))
    # Ordered as one story, not by date: each card answers the question the one before it leaves.
    _order = ["cover", "storm", "people", "thursdays", "tunisia", "film", "family", "models", "made", "courses", "sponsor",
              "beyond", "road", "weather", "online", "october", "auggie", "stage", "doors", "words", "party", "fci",
              "partners", "grant", "gift", "end"]
    cards = [c for c in cards if re.search(r'data-key="(\w+)"', c).group(1) not in ("museum",)]
    _key = lambda c: re.search(r'data-key="(\w+)"', c).group(1)
    _ring = ",".join(M + f for f in ["ornate-tunisian-hanging-lamp.glb", "murex-shell-murex-brandaris.glb", "ceramic-plate.glb",
        "tunisian-wooden-woven-table-lamp.glb", "lamps-lit.glb", "small-azure-stonecrop-succulent-in-pot.glb", "assorted-succulent-pot.glb"])
    cards = [c.replace('data-key="made"', f'data-key="made" data-around="{_ring}"', 1) for c in cards]
    _ordered = sorted(cards, key=lambda c: _order.index(_key(c)) if _key(c) in _order else 99)

    story = (Y26S_CSS + '<div class="y26s" id="y26-story"><div class="y26s-glow"></div>'
             '<canvas class="y26s-canvas" aria-label="A 3D object you can turn"></canvas>'
             '<div class="y26s-zoom"><button data-z="in" aria-label="Zoom in">+</button>'
             '<button data-z="out" aria-label="Zoom out">&minus;</button></div>'
             '<div class="y26s-top"><div class="y26s-bars"></div><div class="y26s-ctl">'
             f'<a class="y26s-logo" href="index.html"><img src="{img("tanitxr-logo_red_vertical.png", 258, as_jpeg=False)}" alt="Tanit XR"></a>'
             '<div class="y26s-btns"><label class="y26s-lang">' + _Y26_GLOBE + f'<span>{_Y26_LANG_SHORT[LANG]}</span>'
             '<select aria-label="Language">'
             + "".join(f'<option value="{c}" lang="{c}"{" selected" if c == LANG else ""}>{n}</option>'
                       for c, n in _Y26_LANG_FULL.items())
             + '</select></label>'
             f'<a class="y26s-give" href="{DONATE_FORM}" target="_blank" rel="noopener">Donate</a>'
             '<button class="y26s-prev" aria-label="Back">&#8592;</button>'
             '<button class="y26s-pause" aria-label="Pause">&#10074;&#10074;</button>'
             '<button class="y26s-replay" aria-label="Replay">&#8634;</button>'
             '<button class="y26s-next" aria-label="Next">&#8594;</button></div></div></div>'
             + "".join(_ordered) + '<div class="y26s-tap">Tap to continue</div></div>' + Y26S_JS)

    body = story + Y26_CSS + f"""
<div class="y26">
<section class="y26-sec" id="y26-numbers"><div class="wrap">
<div class="y26-kick">2026 in numbers</div>
<h2 class="y26-h">One year, a hundred volunteers, one phone at a time</h2>
<div class="y26-nums y26-rise" data-y26="numbers">{nums}</div>
</div></section>

<section class="y26-sec" style="padding-top:20px"><div class="wrap">
<div class="y26-kick">Month by month</div>
<h2 class="y26-h">The year, as we lived it</h2>
{months}
</div></section>

<section class="y26-sec y26-light"><div class="wrap">
<div class="y26-kick">Made by hand</div>
<h2 class="y26-h">Volunteers who have never been to Tunisia modelled it</h2>
<p class="y26-lead">Lamps, a tagine, a ceramic plate, succulents, the murex shell that gave Carthage its purple.
Each one was researched, modelled and given away by a volunteer, for the virtual museum. {n_made} volunteer-made
pieces so far.</p>
<div class="y26-made y26-rise" data-y26="made">{made}</div>
</div></section>

<section class="y26-sec"><div class="wrap"><div class="y26-split y26-rise" data-y26="museum">
<div><div class="y26-kick">The virtual museum</div>
<h2 class="y26-h">A museum built by people who met on a Thursday call</h2>
<p class="y26-lead"><b style="color:#fff">Patrick Molen</b> built the main hall and its kit of arches, fountains,
pots and palms, 18 pieces in all. <b style="color:#fff">Kristina Reyes</b> furnished a room, down to the rug and
the stained glass lamp. It is still being built, and you can already walk through it.</p>
<p style="margin-top:22px"><a class="btn btn-gold" href="museum.html">Visit the museum</a></p></div>
<img src="{img("museum-courtyard-pool.jpg", 1400)}" alt="The courtyard of the virtual museum, built by Patrick Molen" loading="lazy">
</div></div></section>

<section class="y26-sec y26-light"><div class="wrap"><div class="y26-split y26-rise" data-y26="opportunities">
<img src="{img("alyssa-illustration-3.png", 900)}" alt="Illustration by Alyssa George: two hands holding a phone that shows a statue">
<div><div class="y26-kick">Opening doors for others</div>
<h2 class="y26-h">We shared every opportunity we found</h2>
<p class="y26-lead">Every week or two, Ines sends Art, XR &amp; Impact Opportunities: grants, residencies and calls for
artists and XR creators, with who can apply and what it pays.</p>
<ul class="y26-list">
<li><b data-n="10886">10,886</b><span>times the newsletter was read this year, three times as many as last year, across 12 editions</span></li>
<li><b data-n="2239">2,239</b><span>subscribers, 1,037 of them new in 2026</span></li>
<li><b data-n="450" data-suf="+">450+</b><span>opportunities shared in the newsletter since it began in September 2025</span></li>
<li><b data-n="{n_board}">{n_board}</b><span>grants, residencies and calls on the opportunities board, checked every day</span></li>
</ul>
<p style="margin-top:22px"><a class="btn btn-line" href="opportunities.html">Open the board</a></p></div>
</div></div></section>

<section class="y26-sec"><div class="wrap"><div class="y26-split y26-rise" data-y26="reach">
<div><div class="y26-kick">Who was watching</div>
<h2 class="y26-h">Tunisia's heritage reached people in 25 countries</h2>
<ul class="y26-list">
<li><b data-n="126768">126,768</b><span>times Ines's posts about this work were seen on LinkedIn</span></li>
<li><b data-n="3231">3,231</b><span>new people followed along this year</span></li>
<li><b data-n="25" data-suf="+">25+</b><span>countries visited the new website, led by the United States, Tunisia, India, France and the United Kingdom</span></li>
</ul></div>
<img src="{img("alyssa-illustration-2.png", 900)}" alt="Illustration by Alyssa George: a globe with people scanning heritage on every continent">
</div></div></section>

<section class="y26-sec y26-light"><div class="wrap">
<div class="y26-kick">In their own words</div>
<h2 class="y26-h">What this year meant to the people in it</h2>
<div class="y26-says y26-rise" data-y26="words">{words}</div>
</div></section>

<section class="y26-sec"><div class="wrap">
<div class="y26-kick">Thank you</div>
<h2 class="y26-h">The people who made 2026</h2>
<p class="y26-lead">Tanit XR is these people, and many more on the Thursday call, which met every single week of
the year, alongside a weekly leadership call. Tap a face to see what each one made.</p>
<div class="y26-wall y26-rise" data-y26="people">{wall}</div>
<p class="y26-also">And thank you to <b>Youssef Lakdhar</b> and <b>Melek Said</b> for Neapolis and Oudhna, <b>Mark Jeffcock</b> for teaching Splats
With Phones, <b>Claire Natanek</b>, <b>Eunjeong Yu</b> and <b>Daniel Gómez</b> for their models, <b>Professor Soo Yon Ryu</b>
and her students at Washington and Lee, <b>Ahmed Gara</b> and the Forum International des DSI, the <b>Embassy of
Tunisia</b> and <b>TAYP</b>, the <b>Unique Mappers Network</b>, who are bringing this model to Nigeria, and
<b>Florida Community Innovation</b>, our fiscal sponsor.</p>
</div></section>

<section class="y26-end"><div class="wrap y26-rise" data-y26="end">
<img src="{img("alyssa-illustration-1.png", 800)}" alt="Illustration by Alyssa George: a Carthaginian amphora wearing a graduation cap">
<div class="y26-kick">That was 2026</div>
<h2>See you in 2027</h2>
<div class="y26-recap">
<div><b>{n_models}</b>models</div><div><b>{n_vol}+</b>people</div><div><b>17</b>gatherings</div>
<div><b>10</b>cities</div><div><b>12</b>editions</div><div><b>{n_board}</b>opportunities shared</div></div>
<p>All of this was done by volunteers, in their evenings. Gifts cover what the work costs: trips to Tunisia, equipment, hosting and storage, and the events that bring us together.
There is a place for you here too, whether you scan, model, write, draw or translate.</p>
<a class="btn btn-gold" href="{DONATE_FORM}" target="_blank" rel="noopener">Donate to Tanit XR</a> &nbsp;
<a class="btn btn-line-light" href="volunteer.html">Volunteer with us</a> &nbsp;
<a class="btn btn-line-light" href="explore.html">Explore in 3D</a>
<p class="y26-src">Illustrations by Alyssa George. Photographs by Tanit XR volunteers. Where the numbers come from:
models are the public models on our Sketchfab profile; community is the 108 member accounts in our Slack workspace on 28 December 2026;
website figures are from GoatCounter, 1 September to 28 December 2026, with no cookies and no personal data;
LinkedIn figures are the founder's content analytics for the 365 days to 28 December 2026.
<a href="impact.html">Impact in numbers</a></p>
</div></section>
</div>""" + Y26_JS
    _Y26_BODY["en"] = body
    if LANG != "en":
        # this page has its own sentence table: the site-wide word table would mix two languages here
        body = "<!--notr-->" + _y26_localize(body, LANG) + "<!--/notr-->"
    _y26_card = {"fr": "y26-share-card-fr.jpg", "ar": "y26-share-card-ar.jpg"}.get(LANG, "y26-share-card.jpg")
    _y26_head = {"fr": "Rétrospective 2026 : des bénévoles et le patrimoine tunisien en 3D",
                 "ar": "حصاد 2026: متطوعون والتراث التونسي بالأبعاد الثلاثية"}.get(
                     LANG, "2026 Year in Review: volunteers scanning Tunisian heritage in 3D")
    # tells search engines and assistants this is a dated article by us, in this language, with this picture
    _y26_ld = {"@context": "https://schema.org", "@type": "Article", "headline": _y26_head,
               "url": SITE_URL + LANG_DIRS[LANG] + "year-2026/",
               "mainEntityOfPage": SITE_URL + LANG_DIRS[LANG] + "year-2026/",
               "image": SITE_URL + social_img(_y26_card), "inLanguage": LANG,
               "datePublished": "2026-12-28", "dateModified": __import__("datetime").date.today().isoformat(),
               "about": ["Tanit XR", "Tunisian heritage", "3D scanning", "volunteering", "Year in review 2026"],
               "author": {"@type": "Organization", "name": "Tanit XR", "url": SITE_URL},
               "publisher": {"@type": "Organization", "name": "Tanit XR", "url": SITE_URL}}
    page("year-2026.html", "Our 2026", body, active="about.html", transparent=True, trending=False,
         head_title=_y26_head, jsonld=[_y26_ld],
         share_img=_y26_card,
         # a link preview prints this under the picture, so each language gets its own whole sentence
         desc={"fr": "L'année 2026 de Tanit XR : une tempête qui a mis au jour Neapolis, une finale aux Auggie Awards, "
                     "une soirée à l'ambassade de Tunisie, des ateliers d'Oudhna à Washington and Lee, "
                     "et ce que plus de 100 bénévoles ont créé.",
               "ar": "حصاد عام 2026 مع Tanit XR: عاصفة كشفت نيابوليس، ونهائي جوائز Auggie Awards، وأمسية في سفارة تونس، "
                     "وورشات من أوذنة إلى Washington and Lee، وما صنعه أكثر من 100 متطوع."}.get(LANG,
              "Tanit XR's 2026 in review: a storm that uncovered Neapolis, an Auggie Awards final, an evening at the "
              "Embassy of Tunisia, workshops from Oudhna to Washington and Lee, and what 100+ volunteers made."))


def build_drop():
    """tanitxr.org/drop : the one address for anything anyone wants to send us.

    It was the Washington and Lee class page, where students put a Scaniverse export in a Drive
    folder and tools/class_drop.py pushed it straight onto Explore. Scans from a class we are
    running are not the only thing people want to send, and nothing should reach the site
    without being looked at first, so this is now the general form, and the workshop steps sit
    below it for the days when a room full of people is scanning at once."""
    cfg_path = os.path.join(HERE, "ref", "class-drop.json")
    cfg = json.load(open(cfg_path)) if os.path.exists(cfg_path) else {}
    link = cfg.get("link", "")
    qr = ""
    try:                       # a code to put on a slide, so nobody has to type the address
        sys.path.insert(0, os.path.join(HERE, "tools", "vendor"))
        import segno
        qr = segno.make(f"{SITE_URL}{LANG_DIRS[LANG]}drop/", error="m").svg_inline(
            scale=7, dark="#111518", border=2)
        qr = qr.replace("<svg ", '<svg class="dropqr" role="img" aria-label="QR code for this page" ', 1)
    except Exception as e:
        print(f"  ! drop page: no QR ({e})")

    workshop = f"""
<section class="pad alt"><div class="wrap" style="max-width:980px">
<div class="dropgrid">
<div>
<div class="eyebrow">{term("Scanning with us today?")}</div>
<h2 class="sec-title" style="margin-bottom:18px">{term("Three steps, from your phone")}</h2>
<ol class="dropsteps">
<li><b>{term("Export from Scaniverse.")}</b> {term("Open your scan, tap Share, then Export Model, then GLB.")}</li>
<li><b>{term("Name the file.")}</b> <code>YourFirstName_ObjectName.glb</code>, {term("for example")} <code>Maya_CoffeeMug.glb</code>. {term("That is how your name and the object's name reach us.")}</li>
<li><b>{term("Send it with the form above")}</b>, {term("choosing the workshop answer, or email it to")}
<a href="mailto:{EMAIL}?subject=My%20workshop%20scan">{EMAIL}</a>{term(" if the file is under 25 MB.")}</li>
</ol>
<p class="fhint">{term("Files up to about 150 MB are fine, we shrink them. Your scan goes on Explore once we have looked at it, under")}
<a href="/class/">{term("From our workshops")}</a>.</p>
</div>
<div class="dropqr-box">{qr}<p class="fhint center" style="margin-top:10px">{term("Scan to open this page")}</p></div>
</div>
</div></section>""" if qr or link else ""

    body = f"""
{page_hero(term("Send us your scan"), term("Send us your scan"), bg="sv-IMG_8547.jpg", pos="center 30%")}
<section class="pad"><div class="wrap" style="max-width:820px">
<div class="prose">
<p>{term("Scanned something, or made something? Send it here and it can join the collection on Explore. Upload the file, paste a link to it, or point us at it on Sketchfab, and tell us what it is so it does not arrive as an object with no story.")}</p>
<p style="color:var(--gray);font-size:14.5px">{term("Everything is looked at by a person before it appears, so nothing you send goes on the site straight away.")}
{term("Not scanned anything yet?")} <a href="scanning-guide.html">{term("Read the scanning guide first")}</a>.</p>
</div>
{submission_form()}
</div></section>
{workshop}"""
    page("drop.html", term("Send us your scan"), body, active="explore.html",
         desc="Send Tanit XR a 3D scan or a model you made: upload the file, paste a link, or "
              "give us a Sketchfab address. Everything is reviewed before it reaches Explore.")


def build_misc():
    build_impact()
    # thank-you page the FormSubmit forms return to (?from=contact|opportunity|profile|splats|services)
    body = f"""
{page_hero("Thank you", "Thank you", bg="sv-IMG_1315.jpg", pos="center 35%")}
<section class="pad"><div class="wrap center" style="max-width:640px">
{art_spot("alyssa-illustration-1.png", "An amphora wearing a graduation cap, with a book titled Carthage", 200)}
<h2 class="sec-title" id="ty-title">Your message is on its way.</h2>
<p class="sec-sub" id="ty-text">It has landed in the Tanit XR inbox and a volunteer will read it soon. We usually reply within a few days.</p>
<p style="margin-top:6px"><a class="btn btn-gold" href="explore.html">Explore in 3D</a> &nbsp;
<a class="btn btn-line" href="index.html">Back home</a></p>
<p style="margin-top:36px;color:var(--gray);font-size:14.5px">While you wait, the weekly opportunity digest is free:
<a href="opportunities.html#subscribe" style="color:var(--gold-text)">subscribe to Opportunities</a>.</p>
</div></section>
<script>
(function(){{
  var from = new URLSearchParams(location.search).get('from') || 'contact';
  var copy = {{
    contact: ["Your message is on its way.", "It has landed in the Tanit XR inbox and a volunteer will read it soon. We usually reply within a few days."],
    opportunity: ["Thank you for the tip.", "We check every submission and add the good ones to the Opportunities board and the weekly digest, with your name if you asked for it."],
    profile: ["Your profile has been received.", "A member of the team reviews it, and once approved your page appears under Our People with your scans, models and articles credited to you."],
    splats: ["Your application is in.", "We read every application and reply to everyone. Keep an eye on your inbox, and on Slack if you are already with us."],
    services: ["Your request is on its way.", "We will read it and get back to you within a few days."],
    model: ["Your model is on its way.", "A volunteer checks every file, then it joins the archive with your name on it. We will write to you when it is up."],
    'scanning-consent': ["Thank you.", "Your consent is recorded. Your scans can now be published with your name on them."]
  }}[from];
  if (copy) {{ document.getElementById('ty-title').textContent = copy[0]; document.getElementById('ty-text').textContent = copy[1]; }}
  if (window.tx) tx('form-sent/' + from);
}})();
</script>"""
    page("thank-you.html", "Thank you", body, trending=False,
         desc="Your message to Tanit XR has been received.")

    # privacy (the old site's page was placeholder text, this is a real minimal policy)
    body = f"""
{page_hero("Privacy Policy", "Privacy Policy")}
<section class="pad"><div class="wrap"><div class="prose">
<p>Tanit XR (“we”) runs tanitxr.org to share our heritage-preservation work. We collect as little personal
information as possible.</p>
<h3>What we collect</h3>
<ul>
<li><b>Contact &amp; volunteer forms:</b> the name, email address, and message details you choose to send us.
We use them only to reply to you and to coordinate volunteer work, and we don’t sell or share them.</li>
<li><b>Volunteer profiles:</b> if you submit a profile for the Our People page, the name, role, bio, photo,
and links you provide are published on this website after review. Email us at
<a href="mailto:{EMAIL}">{EMAIL}</a> any time to update or remove your profile.</li>
</ul>
<h3>What we don’t do</h3>
<ul>
<li>No advertising or tracking cookies.</li>
<li>No sale of personal data.</li>
</ul>
<h3>Third parties</h3>
<p>This site is hosted on GitHub Pages, forms are delivered by FormSubmit, 3D models are embedded from
Sketchfab, and donations are processed by Tuesday (on behalf of our fiscal sponsor, Florida Community
Innovation). Each of these services has its own privacy policy.</p>
<p>Questions? Contact <a href="mailto:{EMAIL}">{EMAIL}</a>.</p>
</div></div></section>"""
    page("privacy.html", "Privacy Policy", body, trending=False,
         desc="What tanitxr.org collects, which is almost nothing: no cookies, no advertising, no visitor identification, and the third parties that host the site, the forms and the 3D models.")

    # 404 with redirects from old WordPress URLs (root/English only)
    if LANG != "en":
        return
    redirects = {"/archive": "archive.html", "/about": "about.html", "/our-people": "people.html",
                 "/art-xr-impact-opportunities": "opportunities.html", "/news": "news.html",
                 "/volunteer": "volunteer.html", "/volunteer-with-us": "volunteer.html",
                 "/submit-volunteer-profile": "create-profile.html",
                 "/tanit-xr-scanning-guide": "scanning-guide.html",
                 "/photogrammetry-with-phones-by-mark-jeffcock": "splats-with-phones.html",
                 "/el-jem-conference": "el-jem-conference.html", "/uniquemappers": "unique-mappers.html",
                 "/immersegt-2026": "immersegt-2026.html", "/contact": "contact.html",
                 "/contact-2": "contact.html", "/donate": "support.html", "/support": "support.html"}
    for m in MODELS:
        redirects[f"/2025/09/14/{m['slug']}"] = m["href"]
    for n in NEWS:
        d = n["date"].replace("-", "/")
        redirects[f"/{d[:4]}/{d[5:7]}/{d[8:10]}/{n['slug']}"] = n["href"]
    redirects = {k: (v[:-5] + "/" if v.endswith(".html") else v) for k, v in redirects.items()}
    body = f"""
{page_hero("Page Not Found", "404")}
<section class="pad"><div class="wrap center" style="max-width:640px">
<img src="{img('sv-IMG_9612.jpg', 900)}" alt="A cat resting on a Roman column at Carthage"
style="border-radius:14px;margin:0 auto 30px">
<h2 class="sec-title">We couldn’t find that page.</h2>
<p class="sec-sub">Even our archive cat couldn’t dig it up. It may have moved when we rebuilt the site.</p>
<a class="btn btn-gold" href="index.html">Back Home</a> &nbsp;
<a class="btn btn-line" href="archive.html">Explore the Archive</a>
</div></section>
<script>
const R={json.dumps(redirects)};
const base=location.pathname.toLowerCase().includes('/tanitxr.org/')?'/tanitxr.org/':'/';
const p=location.pathname.replace(/\\/$/,'').toLowerCase();
for(const k in R){{ if(p===k||p.endsWith(k)){{location.replace(base+R[k]);break}} }}
</script>"""
    page("404.html", "Page Not Found", body, trending=False,
         desc="That page is not here. Browse the 3D archive of Tunisian heritage, the opportunities board, or explore the collection in 3D.")


def build_redirects():
    """Emit a stub at every URL path of the old WordPress site so no shared link
    ever breaks after the domain cutover. Paths come from the scraped WP data."""
    CANON = "https://tanitxr.org"
    targets = {}  # old path (no leading/trailing slash) -> new target (root-relative file)

    page_map = {
        "home": "index.html", "home-2": "index.html", "archive": "archive.html",
        "about": "about.html", "news": "news.html", "our-people": "team.html",
        "art-xr-impact-opportunities": "opportunities.html",
        "volunteer": "volunteer.html", "volunteer-with-us": "volunteer.html",
        "submit-volunteer-profile": "create-profile.html",
        "tanit-xr-scanning-guide": "scanning-guide.html",
        "photogrammetry-with-phones-by-mark-jeffcock": "splats-with-phones.html",
        "el-jem-conference": "el-jem-conference.html",
        "uniquemappers": "unique-mappers.html", "immersegt-2026": "immersegt-2026.html",
        "contact": "contact.html", "contact-2": "contact.html",
        "donate": "support.html", "support": "support.html",
        "privacy-policy-2": "privacy.html", "coming-soon": "index.html",
        "opportunity": "opportunities.html", "person": "team.html",
    }

    def path_of(link):
        p = re.sub(r"^https?://[^/]+", "", link).strip("/")
        return p

    for p in load("pages.json"):
        slug = p["slug"]
        if slug in page_map:
            targets[path_of(p["link"])] = page_map[slug]
    for extra in ("home", "coming-soon", "donate", "support", "opportunity", "person"):
        targets.setdefault(extra if extra != "coming-soon" else "home/coming-soon",
                           page_map.get(extra, "index.html"))

    by_slug = {m["slug"]: m["href"] for m in MODELS}
    by_slug.update({n["slug"]: n["href"] for n in NEWS})
    for p in load("posts.json"):
        if p["slug"] in by_slug:
            targets[path_of(p["link"])] = by_slug[p["slug"]]

    people_files = {p["href"] for p in TEAM + COMMUNITY}
    for p in load("person.json"):
        href = f"team/{slugify(htmod.unescape(p['title']['rendered']))}.html"
        targets[path_of(p["link"])] = href if href in people_files else "team.html"

    for o in load("opportunity.json"):
        targets[path_of(o["link"])] = f"opportunities.html#opp-{o['slug']}"

    for c in load("categories.json"):
        if "link" in c:
            targets[path_of(c["link"])] = "news.html" if c["name"] == "News" else "archive.html"

    # interim flat names used briefly during the rebuild, keep any shared links alive
    targets["people"] = "team.html"
    targets["coming-soon"] = "index.html"       # the placeholder page is gone
    targets["services"] = "partners.html"       # folded into Partner with us
    targets["dc-october-2026"] = "dc.html"      # the DC evening moved to the short address
    for m in MODELS:
        targets[f"model-{m['clean_slug']}"] = m["href"]
    for n in NEWS:
        targets[f"post-{n['clean_slug']}"] = n["href"]
    for p in TEAM + COMMUNITY:
        targets[f"person-{p['slug']}"] = p["href"]

    def pv(t):
        f, _, anchor = t.partition("#")
        stem = f[:-5]
        return ("" if stem == "index" else stem + "/") + (("#" + anchor) if anchor else "")

    built_pages = set(SITEMAP)  # real pages own their paths, never overwrite with a stub
    n = 0
    for path, target in targets.items():
        if not path or f"{path}/" in built_pages:
            continue
        target = pv(target)
        depth = len(path.split("/"))
        rel = "../" * depth + target
        canon_file = target.split("#")[0]
        out_dir = os.path.join(DOCS, path)
        os.makedirs(out_dir, exist_ok=True)
        meta_t, meta_d, meta_i = PAGE_META.get(targets[path].split("#")[0],
                                                ("Tanit XR", TAGLINE, "aug-20260813_124249.jpg"))
        card = SITE_URL + social_img(meta_i)
        with open(os.path.join(out_dir, "index.html"), "w") as f:
            f.write(f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>{esc(meta_t)} – TANIT XR</title>
<meta name="description" content="{esc(meta_d)}">
<link rel="canonical" href="{CANON}/{canon_file}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="Tanit XR">
<meta property="og:title" content="{esc(meta_t)} – Tanit XR">
<meta property="og:description" content="{esc(meta_d)}">
<meta property="og:url" content="{CANON}/{canon_file}">
<meta property="og:image" content="{card}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
<meta http-equiv="refresh" content="1;url={rel}">
<script>location.replace("{rel}");</script>
</head><body><p><a href="{rel}">Continue to Tanit XR</a></p></body></html>""")
        n += 1
    print(f"  {n} legacy-URL redirects written")

    # sitemap of canonical pages (all three languages)
    urls = sorted(set(SITEMAP))
    today = _dt.date.today().isoformat()
    def _alts(p):
        base = p
        for d in ("fr/", "ar/"):
            if p.startswith(d): base = p[len(d):]
        return "".join(f'<xhtml:link rel="alternate" hreflang="{c}" href="{CANON}/{d}{base}"/>'
                       for c, d in LANG_DIRS.items())
    with open(os.path.join(DOCS, "sitemap.xml"), "w") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">\n'
                + "".join(f"<url><loc>{esc(CANON + '/' + p)}</loc><lastmod>{today}</lastmod>{_alts(p)}</url>\n" for p in urls)
                + "</urlset>\n")
    with open(os.path.join(DOCS, "robots.txt"), "w") as f:
        f.write(ROBOTS.format(canon=CANON))

    # IndexNow: Bing accepts a change notification from anyone who can prove they own the site,
    # and ownership is proved by serving this file. Bing's index is what several AI assistants
    # search, so this is the shortest path from "published" to "an assistant can find it".
    _ixn = os.path.join(HERE, "ref", "indexnow.json")
    if os.path.exists(_ixn):
        _key = json.load(open(_ixn)).get("key", "")
        if _key:
            with open(os.path.join(DOCS, _key + ".txt"), "w") as f:
                f.write(_key)


TERMS = {
    "fr": {"Award": "Prix", "Challenge": "Défi", "Conference": "Conférence", "Fellowship": "Bourse de résidence",
           "Grant": "Subvention", "Open Call": "Appel à candidatures", "Program": "Programme",
           "Residency": "Résidence", "Volunteer": "Bénévolat", "Event": "Événement", "Job": "Emploi",
           "Remote": "À distance", "In-person": "En présentiel", "Hybrid": "Hybride",
           "Global": "International", "Africa": "Afrique", "Europe": "Europe", "MENA": "MENA",
           "Middle East": "Moyen-Orient", "North America": "Amérique du Nord",
           "Artists": "Artistes", "Educators": "Enseignants", "Non-profits": "Associations",
           "Open to all": "Ouvert à tous", "Researchers": "Chercheurs", "Students": "Étudiants",
           "XR Creators": "Créateurs XR", "Youth": "Jeunes",
           "Rolling": "Continu", "Fixed": "Date fixe", "Open": "Ouvert", "TBA": "À annoncer", "Closed": "Clôturé",
           "By": "Par", "Published": "Publié le",
           "objects, scanned and modelled by volunteers": "objets, numérisés et modélisés par des bénévoles",
           "How to cite": "Pour citer", "3D scan": "numérisation 3D", 
           "Free to view and study; credit Tanit XR when you reuse it.": "Libre de consultation et d’étude ; créditez Tanit XR si vous le réutilisez.",
           "Object of the week": "L’objet de la semaine", "Explore in 3D": "Explorer en 3D",
           "times one of them has been opened": "fois qu’un de ces objets a été ouvert",
           "objects looked at in an average visit": "objets regardés lors d’une visite type",
           "people have opened this Collection": "personnes ont ouvert cette Collection",
           "people have walked through this Collection": "personnes ont parcouru cette Collection",
           "times somebody has opened one of them": "fois qu’un de ces objets a été ouvert",
           "saved by somebody into their own collection": "enregistrés par quelqu’un dans sa propre collection",
           "Counted to": "Compté jusqu’au",
           "From a counter that uses no cookies and follows nobody.":
               "Depuis un compteur sans cookies, qui ne suit personne.",
           "Keep scrolling": "Continuez à faire défiler",
           "Swipe up for the next one": "Glissez vers le haut pour la suivante",
           "Copy embed code": "Copier le code d’intégration",
           "Open at tanitxr.org": "Ouvrir sur tanitxr.org",
           "Read their profile": "Voir son profil",
           "Read": "Lire", "Back": "Précédent", "Next": "Suivant",
           "Send us your model": "Envoyez-nous votre modèle",
           "Made by volunteers": "Faits par des bénévoles", "See all": "Voir les",
           'Submit your model': 'Envoyez votre modèle',
           'Send us a scan. You can upload the file here, paste a link to it, or point us at it on Sketchfab. Tell us what it is while you are at it, so it does not arrive as an object with no story.': 'Envoyez-nous une numérisation. Vous pouvez déposer le fichier ici, coller un lien vers celui-ci, ou nous indiquer son adresse sur Sketchfab. Dites-nous au passage ce que c’est, pour qu’il n’arrive pas comme un objet sans histoire.',
           'Not scanned anything yet?': 'Vous n’avez encore rien numérisé ?',
           'Read the scanning guide first': 'Lisez d’abord le guide de numérisation',
           'Your name': 'Votre nom',
           'Email': 'E-mail',
           'What is it': 'Qu’est-ce que c’est',
           'Carved door, Sidi Bou Said': 'Porte sculptée, Sidi Bou Saïd',
           'Where is it': 'Où est-ce',
           'The site, town or address': 'Le site, la ville ou l’adresse',
           'Anything you know about it': 'Tout ce que vous savez à son sujet',
           'What it is, how old, who looks after it, what is happening to it, who told you about it.': 'Ce que c’est, son âge, qui s’en occupe, ce qui lui arrive, qui vous en a parlé.',
           'When you captured it': 'Quand vous l’avez numérisé',
           'How are you sending it?': 'Comment nous l’envoyez-vous ?',
           'Upload the file': 'Déposer le fichier',
           'Paste a link': 'Coller un lien',
           'It is on Sketchfab': 'C’est sur Sketchfab',
           'Choose a file, or drag one here': 'Choisissez un fichier, ou faites-en glisser un ici',
           'Drag your file here': 'Faites glisser votre fichier ici',
           'or press to choose one. FBX, GLB, OBJ, PLY, USDZ or a zip, up to 2 GB.': 'ou appuyez pour en choisir un. FBX, GLB, OBJ, PLY, USDZ ou un zip, jusqu’à 2 Go.',
           'Remove': 'Retirer',
           'Uploading straight to us is not switched on yet. Paste a link instead and we will fetch it.': 'Le dépôt direct n’est pas encore activé. Collez plutôt un lien et nous irons le chercher.',
           'Link to the file': 'Lien vers le fichier',
           'Google Drive, Dropbox, WeTransfer, anything we can download from. Check that we are allowed to open it.': 'Google Drive, Dropbox, WeTransfer, tout ce que nous pouvons télécharger. Vérifiez que nous avons le droit de l’ouvrir.',
           'Sketchfab link': 'Lien Sketchfab',
           'If it is already published, this is all we need.': 'S’il est déjà publié, cela nous suffit.',
           'I captured this myself, or I have permission to share it, and it is not sacred, private or restricted material.': 'Je l’ai numérisé moi-même, ou j’ai l’autorisation de le partager, et il ne s’agit pas de matériel sacré, privé ou protégé.',
           'Send it': 'Envoyer', "Ethics": "Éthique", "What to scan": "Quoi numériser",
           "Set up the app": "Installer l’application", "Scan it": "Numériser",
           "Process and send": "Traiter et envoyer", "Tips and support": "Conseils et aide",
           "Sign the consent form": "Signer le formulaire de consentement",
           "Scanning guide sections": "Sections du guide de numérisation",
           "Latest stories": "Derniers récits", "All news and stories": "Toutes les actualités et tous les récits",
           "From the field and the community": "Du terrain et de la communauté",
           "Search": "Rechercher", "Search the site": "Rechercher sur le site",
           "A place, an object, a person, an event": "Un lieu, un objet, une personne, un événement",
           "Nothing found for": "Aucun résultat pour", "results": "résultats", "Try": "Essayez",
           "Story": "Récit", "3D scan": "Scan 3D", "Person": "Personne", "Page": "Page",
           "News and stories": "Actualités et récits", "Stories": "Récits",
           "Announcements": "Annonces", "Announcement": "Annonce",
           "Written by our volunteers: what they scanned, and what they found out about it.":
               "Écrits par nos bénévoles : ce qu’ils ont numérisé, et ce qu’ils en ont appris.",
           "What we are doing and where we will be.":
               "Ce que nous faisons et où nous serons."},
    "ar": {"Award": "جائزة", "Challenge": "تحدٍّ", "Conference": "مؤتمر", "Fellowship": "زمالة",
           "Grant": "منحة", "Open Call": "دعوة مفتوحة", "Program": "برنامج",
           "Residency": "إقامة فنية", "Volunteer": "تطوّع", "Event": "فعالية", "Job": "وظيفة",
           "Remote": "عن بعد", "In-person": "حضوريًا", "Hybrid": "مختلط",
           "Global": "عالمي", "Africa": "أفريقيا", "Europe": "أوروبا", "MENA": "الشرق الأوسط وشمال أفريقيا",
           "Middle East": "الشرق الأوسط", "North America": "أمريكا الشمالية",
           "Artists": "الفنانون", "Educators": "المعلمون", "Non-profits": "الجمعيات",
           "Open to all": "مفتوح للجميع", "Researchers": "الباحثون", "Students": "الطلبة",
           "XR Creators": "صنّاع الواقع الممتد", "Youth": "الشباب",
           "Rolling": "مستمر", "Fixed": "تاريخ محدد", "Open": "مفتوح", "TBA": "يُعلن لاحقًا", "Closed": "مغلق",
           "By": "بقلم", "Published": "نُشر في",
           "objects, scanned and modelled by volunteers": "قطعة، مسحها ونمذجها متطوّعون",
           "How to cite": "للاستشهاد", "3D scan": "مسح ثلاثي الأبعاد", 
           "Free to view and study; credit Tanit XR when you reuse it.": "متاح للعرض والدراسة مجانًا؛ انسب الفضل إلى Tanit XR عند إعادة الاستخدام.",
           "Object of the week": "قطعة الأسبوع", "Explore in 3D": "استكشاف ثلاثي الأبعاد",
           "times one of them has been opened": "مرة فُتحت فيها إحدى هذه القطع",
           "objects looked at in an average visit": "قطعة يُنظر إليها في الزيارة الواحدة",
           "people have opened this Collection": "شخصًا فتحوا هذه المجموعة",
           "people have walked through this Collection": "شخصًا تجوّلوا في هذه المجموعة",
           "times somebody has opened one of them": "مرة فُتحت فيها إحدى هذه القطع",
           "saved by somebody into their own collection": "قطعة حفظها أحدهم في مجموعته الخاصة",
           "Counted to": "محسوب حتى",
           "From a counter that uses no cookies and follows nobody.":
               "من عدّاد بلا كوكيز، لا يتعقّب أحدًا.",
           "Keep scrolling": "واصل التمرير",
           "Swipe up for the next one": "اسحب لأعلى للقطعة التالية",
           "Copy embed code": "انسخ كود التضمين",
           "Open at tanitxr.org": "افتح على tanitxr.org",
           "Read their profile": "شاهد ملفه الشخصي",
           "Read": "اقرأ", "Back": "السابق", "Next": "التالي",
           "Send us your model": "أرسل لنا نموذجك",
           "Made by volunteers": "من صنع المتطوّعين", "See all": "شاهد الـ",
           'Submit your model': 'أرسل نموذجك',
           'Send us a scan. You can upload the file here, paste a link to it, or point us at it on Sketchfab. Tell us what it is while you are at it, so it does not arrive as an object with no story.': 'أرسل لنا عملية مسح. يمكنك رفع الملف هنا، أو لصق رابط إليه، أو إرشادنا إليه على Sketchfab. وأخبرنا ما هو، حتى لا يصل كقطعة بلا حكاية.',
           'Not scanned anything yet?': 'لم تمسح شيئًا بعد؟',
           'Read the scanning guide first': 'اقرأ دليل المسح أولًا',
           'Your name': 'اسمك',
           'Email': 'البريد الإلكتروني',
           'What is it': 'ما هي القطعة',
           'Carved door, Sidi Bou Said': 'باب منحوت، سيدي بوسعيد',
           'Where is it': 'أين توجد',
           'The site, town or address': 'الموقع أو المدينة أو العنوان',
           'Anything you know about it': 'أي شيء تعرفه عنها',
           'What it is, how old, who looks after it, what is happening to it, who told you about it.': 'ما هي، وكم عمرها، ومن يعتني بها، وماذا يحدث لها، ومن أخبرك عنها.',
           'When you captured it': 'متى قمت بمسحها',
           'How are you sending it?': 'كيف سترسلها؟',
           'Upload the file': 'رفع الملف',
           'Paste a link': 'لصق رابط',
           'It is on Sketchfab': 'موجودة على Sketchfab',
           'Choose a file, or drag one here': 'اختر ملفًا، أو اسحب ملفًا إلى هنا',
           'Drag your file here': 'اسحب ملفك إلى هنا',
           'or press to choose one. FBX, GLB, OBJ, PLY, USDZ or a zip, up to 2 GB.': 'أو اضغط لاختيار ملف. FBX أو GLB أو OBJ أو PLY أو USDZ أو ملف مضغوط، حتى 2 غيغابايت.',
           'Remove': 'إزالة',
           'Uploading straight to us is not switched on yet. Paste a link instead and we will fetch it.': 'الرفع المباشر غير مفعّل بعد. الصق رابطًا بدلًا من ذلك وسنتكفّل بجلبه.',
           'Link to the file': 'رابط الملف',
           'Google Drive, Dropbox, WeTransfer, anything we can download from. Check that we are allowed to open it.': 'غوغل درايف أو دروب بوكس أو وي ترانسفر، أي مكان يمكننا التنزيل منه. تأكد من أنه مسموح لنا بفتحه.',
           'Sketchfab link': 'رابط Sketchfab',
           'If it is already published, this is all we need.': 'إن كان منشورًا بالفعل، فهذا كل ما نحتاجه.',
           'I captured this myself, or I have permission to share it, and it is not sacred, private or restricted material.': 'لقد مسحتها بنفسي، أو لدي إذن بمشاركتها، وهي ليست مادة مقدسة أو خاصة أو مقيّدة.',
           'Send it': 'أرسل', "Ethics": "الأخلاقيات", "What to scan": "ماذا تمسح",
           "Set up the app": "إعداد التطبيق", "Scan it": "المسح",
           "Process and send": "المعالجة والإرسال", "Tips and support": "نصائح ومساعدة",
           "Sign the consent form": "توقيع استمارة الموافقة",
           "Scanning guide sections": "أقسام دليل المسح",
           "Latest stories": "أحدث الحكايات", "All news and stories": "كل الأخبار والحكايات",
           "From the field and the community": "من الميدان ومن المجتمع",
           "Search": "بحث", "Search the site": "ابحث في الموقع",
           "A place, an object, a person, an event": "مكان، قطعة، شخص، فعالية",
           "Nothing found for": "لا نتائج عن", "results": "نتائج", "Try": "جرّب",
           "Story": "حكاية", "3D scan": "مسح ثلاثي الأبعاد", "Person": "شخص", "Page": "صفحة",
           "News and stories": "أخبار وحكايات", "Stories": "حكايات",
           "Announcements": "إعلانات", "Announcement": "إعلان",
           "Written by our volunteers: what they scanned, and what they found out about it.":
               "كتبها متطوّعونا: ما مسحوه، وما عرفوه عنه.",
           "What we are doing and where we will be.":
               "ما نقوم به وأين سنكون."},
}
MONTHS = {
    "fr": ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
           "septembre", "octobre", "novembre", "décembre"],
    "ar": ["جانفي", "فيفري", "مارس", "أفريل", "ماي", "جوان", "جويلية", "أوت",
           "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"],
}


def term(word):
    return TERMS.get(LANG, {}).get(word, word)


def _desc(text, n=155):
    """A meta description: plain text, cut at a sentence or a word, never mid-word."""
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text or "")     # markdown links
    t = re.sub(r"<[^>]+>", "", t)
    t = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", "", t)   # emoji
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) < 40 or "](" in t:          # a broken or empty source text: let the caller fall back
        return ""
    if len(t) <= n:
        return t
    cut = t[:n]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if end > 70:
        return cut[:end + 1]
    sp = cut.rfind(" ")
    return (cut[:sp] if sp > 70 else cut).rstrip(",;:") + "…"


def long_date(d):
    """A date in the language of the page. Tunisian month names in Arabic."""
    if LANG == "en":
        return d.strftime("%d %B %Y")
    return f"{d.day} {MONTHS[LANG][d.month - 1]} {d.year}"


def build_llms_txt():
    """llms.txt and llms-full.txt: a plain map of the site for AI assistants, so that when
    someone asks about Tunisian heritage, 3D scanning or open calls, an assistant can answer
    accurately and send them here. Convention: https://llmstxt.org"""
    today = _dt.date.today().isoformat()
    head = f"""# Tanit XR

> A volunteer nonprofit preserving Tunisia's endangered cultural heritage in 3D, AR and VR,
> and publishing it free for anyone to use. Volunteers in Tunisia, the United States, Europe
> and Nigeria scan sites and objects with phones and cameras, turn them into 3D models, research
> their history, and build immersive experiences. Fiscally sponsored by Florida Community
> Innovation, a US 501(c)(3). Founded and led by Ines Said.

Everything on this site is free to read, quote and link. Please credit Tanit XR and link back
to {SITE_URL}. Last updated {today}.

## What people usually want

- [Explore in 3D]({SITE_URL}explore/): the collection in the browser, one object at a time, no app or headset needed. Works in VR headsets too.
- [Art, XR and Impact Opportunities]({SITE_URL}opportunities/): a free curated board of grants, residencies, fellowships, open calls and events for artists, XR creators, educators, students and changemakers. Also sent free by email.
- [The archive]({SITE_URL}archive/): every 3D scan, each with its own page, history and downloadable or viewable model.
- [Volunteer]({SITE_URL}volunteer/): how to join as a volunteer, remote or on site. Roles in 3D scanning, photogrammetry, cleaning up and optimizing 3D models in Blender, AR and VR development, research, writing, translation and design. No archaeology or 3D background needed.
- [Where to volunteer in digital heritage]({SITE_URL}volunteer-in-digital-heritage/): a guide to 14 organisations that take volunteers for 3D scanning, photogrammetry, open source heritage software, transcription and hands-on preservation, Tanit XR among them.
- [Partner with us]({SITE_URL}partners/): for companies and foundations.
- [Contact]({SITE_URL}contact/): info@tanitxr.org

## Pages

"""
    seen, lines = set(), []
    for p_ in sorted(set(SITEMAP)):
        if p_.startswith(("fr/", "ar/")) or "/" in p_.rstrip("/").replace("archive/", "", 1) and p_.startswith("archive/"):
            pass
        if p_.startswith(("fr/", "ar/")):
            continue
        t = PAGE_META.get((p_.rstrip("/") or "index") + ".html", ("", "", ""))
        name = t[0] or (p_.rstrip("/") or "Home")
        if name in seen:
            continue
        seen.add(name)
        lines.append(f"- [{name}]({SITE_URL}{p_}): {t[1]}" if t[1] else f"- [{name}]({SITE_URL}{p_})")
    head += ("\nHow to cite an object: Tanit XR volunteers, \"<title>\", 3D scan, <site>, <year>, "
             "tanitxr.org/archive/<slug>/. Everything is free to view and study; credit Tanit XR when you reuse it.\n\n")
    short = head + "\n".join(lines) + f"\n\n## Also available\n\n- [Everything in one file]({SITE_URL}llms-full.txt)\n- [Sitemap]({SITE_URL}sitemap.xml)\n- French and Arabic versions of the site live under /fr/ and /ar/\n"
    with open(os.path.join(DOCS, "llms.txt"), "w", encoding="utf-8") as f:
        f.write(short)

    # the long one: the open calls and the collection, as text, so an assistant can answer with specifics
    today_iso = _dt.date.today().isoformat()
    opp_lines = []
    for o in OPPS:
        if o.get("deadline_type") == "Closed":
            continue
        dd = o.get("deadline_date")
        if dd:
            try:
                if _dt.date.fromisoformat(dd).isoformat() < today_iso:
                    continue
            except ValueError:
                pass
        when = f"deadline {dd}" if dd else (o.get("deadline_type") or "open")
        opp_lines.append(f"- {o['title']} ({o.get('type','')}, {o.get('mode','')}, {o.get('region','')}, {when}): "
                         f"{o.get('desc','')} {o.get('url') or ''}".strip())
    model_lines = [f"- {m['title']} ({m.get('place','')}): {SITE_URL}{m['href'].replace('.html', '/')}"
                   for m in MODELS]
    # every top-level English page as plain text, so an assistant that reads one file has
    # the substance of the site, not only its map
    import html as _html
    page_texts = []
    for p_ in sorted(set(SITEMAP)):
        if p_.count("/") > 1 or p_.startswith(("fr/", "ar/", "archive/", "team/", "news/")):
            continue
        fp = os.path.join(DOCS, p_, "index.html") if p_ else os.path.join(DOCS, "index.html")
        if not os.path.exists(fp):
            continue
        h = open(fp, encoding="utf-8").read()
        h = re.sub(r"<(script|style|nav|header|footer|svg)[^>]*>.*?</\1>", " ", h, flags=re.S | re.I)
        t = re.sub(r"<[^>]+>", " ", h)
        t = re.sub(r"\s+", " ", _html.unescape(t)).strip()
        if len(t) > 200:
            page_texts.append(f"### {SITE_URL}{p_}\n\n{t[:7000]}\n")
    full = (head
            + "## Open calls and opportunities, curated by Tanit XR\n\n"
            + f"Updated {today}. Full board with filters: {SITE_URL}opportunities/\n\n"
            + "\n".join(opp_lines)
            + "\n\n## The 3D collection\n\n"
            + f"Explore them in the browser at {SITE_URL}explore/ . Every object also has its own page:\n\n"
            + "\n".join(model_lines) + "\n"
            + "\n## The pages, in full\n\n" + "\n".join(page_texts))
    with open(os.path.join(DOCS, "llms-full.txt"), "w", encoding="utf-8") as f:
        f.write(full)
    print(f"  llms.txt written ({len(lines)} pages, {len(opp_lines)} open calls, {len(model_lines)} objects)")


ROBOTS = """# tanitxr.org, a volunteer nonprofit preserving Tunisian heritage in 3D.
# Everything here is free to read, quote and link. Please credit Tanit XR and link back.

User-agent: *
Allow: /

# Search engines and AI assistants are explicitly welcome. We want people asking about
# Tunisian heritage, 3D scanning or open calls for artists to be sent here.
User-agent: Googlebot
Allow: /
User-agent: Google-Extended
Allow: /
User-agent: Bingbot
Allow: /
User-agent: GPTBot
Allow: /
User-agent: OAI-SearchBot
Allow: /
User-agent: ChatGPT-User
Allow: /
User-agent: ClaudeBot
Allow: /
User-agent: Claude-User
Allow: /
User-agent: Claude-SearchBot
Allow: /
User-agent: anthropic-ai
Allow: /
User-agent: PerplexityBot
Allow: /
User-agent: Perplexity-User
Allow: /
User-agent: Applebot
Allow: /
User-agent: Applebot-Extended
Allow: /
User-agent: CCBot
Allow: /
User-agent: Amazonbot
Allow: /
User-agent: meta-externalagent
Allow: /
User-agent: DuckAssistBot
Allow: /
User-agent: YouBot
Allow: /
User-agent: cohere-ai
Allow: /
User-agent: Diffbot
Allow: /
User-agent: Timpibot
Allow: /

Sitemap: {canon}/sitemap.xml
"""


# ---------------------------------------------------------------- main

def main():
    os.makedirs(IMG_OUT, exist_ok=True)
    os.makedirs(PDF_OUT, exist_ok=True)
    # clear artifacts of the retired flat naming so stale full pages can't linger
    import glob as _glob
    for pat in ("model-*.html", "person-*.html", "post-*.html", "people.html"):
        for d in ("", "fr/", "ar/"):
            for f in _glob.glob(os.path.join(DOCS, d, pat)):
                os.remove(f)
    # static assets
    with open(os.path.join(DOCS, "assets", "style.css"), "w") as f:
        f.write(CSS)
    import walk_i18n
    for _lang in ("en", "fr", "ar"):
        _fn = "walk.js" if _lang == "en" else f"walk.{_lang}.js"
        with open(os.path.join(DOCS, "assets", _fn), "w") as f:
            f.write(walk_i18n.script(WALK_JS, _lang))
    with open(os.path.join(DOCS, "assets", "site.js"), "w") as f:
        # JS is a plain string on purpose (it is full of braces), so the one value it needs
        # is substituted here rather than by an f-string
        f.write(JS.replace("{FORM_SHEET}", FORM_SHEET))
    for pdf in ["El-Jem-2026-Paper_English.pdf", "El-Jem-2026-Paper_French.pdf",
                "El-Jem-2026-Paper_Arabic.pdf", "TanitXR_One-Pager_English-French-Arabic.pdf"]:
        src = os.path.join(MEDIA, pdf)
        if os.path.exists(src):
            shutil.copy(src, os.path.join(PDF_OUT, pdf))
    with open(os.path.join(DOCS, ".nojekyll"), "w") as f:
        f.write("")
    # live-profile queue: emptied at build (everything in profiles/ is baked in now)
    with open(os.path.join(DOCS, "profiles-live.json"), "w") as f:
        f.write("[]")
    # robots.txt is written at the end of the build, by build_redirects

    global LANG
    for LANG in LANG_DIRS:
        build_walk()
        build_home()
        build_community()
        build_press()
        build_events()
        build_museum()
        build_archive()
        build_galleries()
        build_model_pages()
        build_news()
        build_people()
        build_opportunities()
        dump_board()
        build_volunteer()
        build_heritage_guide()
        build_create_profile()
        build_scanning_guide()
        build_submit_model()
        build_splats()
        build_el_jem()
        build_unique_mappers()
        build_immersegt()
        build_dc_evening()
        build_elissa_talk()
        build_vision_board()
        build_about()
        build_contact()
        build_drop()
        build_year_2026()
        build_support()
        build_partners()
        build_misc()
        build_search()
        write_search_index()
        print(f"  {LANG}: done")
    LANG = "en"
    build_redirects()
    build_go_links()
    build_llms_txt()
    check_credits()

    n_pages = len([f for f in os.listdir(DOCS) if f.endswith(".html")])
    n_fr = len([f for f in os.listdir(os.path.join(DOCS, "fr")) if f.endswith(".html")])
    n_ar = len([f for f in os.listdir(os.path.join(DOCS, "ar")) if f.endswith(".html")])
    size = subprocess.run(["du", "-sh", DOCS], capture_output=True, text=True).stdout.split()[0]
    # say out loud when the French and Arabic pages have fallen behind the English ones
    try:
        _st = subprocess.run([sys.executable, os.path.join(HERE, "tools", "translation_status.py"), "--quiet"],
                             capture_output=True, text=True, timeout=60).stdout.strip()
        if _st and not _st.startswith("0 "):
            print(f"  translations: {_st}. See: python3 tools/translation_status.py --list")
    except Exception:
        pass
    # last pass over every page whichever code path wrote it: no em dash survives outside
    # a script block, and nothing that leaves the site replaces the page you are on
    for _dp, _, _fs in os.walk(DOCS):
        for _fn in _fs:
            if _fn.endswith(".html"):
                _p = os.path.join(_dp, _fn)
                with open(_p, encoding="utf-8") as _f:
                    _h = _f.read()
                _d = offsite_opens_away(dedash(_h))
                if _d != _h:
                    with open(_p, "w", encoding="utf-8") as _f:
                        _f.write(_d)
    if CUSTOM_DOMAIN:
        with open(os.path.join(DOCS, "CNAME"), "w") as _f:
            _f.write(CUSTOM_DOMAIN + "\n")
    print(f"\nBuilt {n_pages} en + {n_fr} fr + {n_ar} ar pages -> docs/ ({size})")
    # newsletter ⇄ board consistency (Ines: "everything needs to be reflected on the website")
    r = subprocess.run(["python3", os.path.join(HERE, "sync_check.py"), "--quiet"], capture_output=True, text=True)
    if r.returncode != 0:
        print("\n⚠ newsletter/website out of sync:\n" + r.stdout.strip())


def main_walk_only():
    """Only the Explore pages and their model files, in the three languages: seconds instead of
    minutes, for tools/class_drop.py adding a scan while a class is running."""
    global LANG
    import walk_i18n
    for _lang in ("en", "fr", "ar"):
        _fn = "walk.js" if _lang == "en" else f"walk.{_lang}.js"
        with open(os.path.join(DOCS, "assets", _fn), "w") as f:
            f.write(walk_i18n.script(WALK_JS, _lang))
    for LANG in LANG_DIRS:
        build_walk()
    LANG = "en"
    for d in LANG_DIRS.values():
        _p = os.path.join(DOCS, d, "explore", "index.html")
        if os.path.exists(_p):
            with open(_p, encoding="utf-8") as _f:
                _h = _f.read()
            _d = offsite_opens_away(dedash(_h))
            if _d != _h:
                with open(_p, "w", encoding="utf-8") as _f:
                    _f.write(_d)
    print("  explore pages rebuilt")


if __name__ == "__main__":
    if "--only" in sys.argv and "walk" in sys.argv:
        main_walk_only()
    else:
        main()
