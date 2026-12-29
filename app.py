import os
import re
import requests
from flask import Flask, jsonify, render_template, request, send_from_directory

app = Flask(__name__)
LIB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "library")
os.makedirs(LIB, exist_ok=True)

IA_SEARCH = "https://archive.org/advancedsearch.php"
IA_META = "https://archive.org/metadata/"
# Only public-domain / Creative Commons items are returned.
LICENSE_FILTER = (
    '(licenseurl:*creativecommons.org* OR licenseurl:*publicdomain*)'
)
VIDEO_EXT = (".mp4", ".webm", ".ogv", ".m4v")


def safe_name(s):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s)[:150]


PASSWORD = os.environ.get("SITE_PASSWORD")


@app.before_request
def require_password():
    if not PASSWORD:
        return None
    auth = request.authorization
    if auth and auth.password == PASSWORD:
        return None
    return ("Password required", 401, {"WWW-Authenticate": 'Basic realm="Library"'})


@app.route("/")
def index():
    return render_template("index.html")


HEADERS = {"User-Agent": "OpenVideoLibrary/1.0 (personal project)"}
COMMONS_API = "https://commons.wikimedia.org/w/api.php"


def search_commons(q):
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"{q} filetype:video", "gsrnamespace": 6, "gsrlimit": 30,
        "prop": "imageinfo", "iiprop": "url|extmetadata", "iiurlwidth": 200,
    }
    r = requests.get(COMMONS_API, params=params, headers=HEADERS, timeout=25)
    r.raise_for_status()
    out = []
    for page in r.json().get("query", {}).get("pages", {}).values():
        info = (page.get("imageinfo") or [{}])[0]
        if not info.get("url"):
            continue
        out.append({
            "id": "commons:" + page["title"],
            "title": page["title"].removeprefix("File:"),
            "license": info.get("extmetadata", {}).get("LicenseShortName", {}).get("value", ""),
            "thumb": info.get("thumburl", ""),
        })
    return out


def search_archive(q):
    params = {
        "q": f"({q}) AND mediatype:movies AND {LICENSE_FILTER}",
        "fl[]": ["identifier", "title", "licenseurl"],
        "rows": 30,
        "output": "json",
    }
    r = requests.get(IA_SEARCH, params=params, headers=HEADERS, timeout=15)
    r.raise_for_status()
    return [
        {
            "id": d["identifier"],
            "title": d.get("title", d["identifier"]),
            "license": d.get("licenseurl", ""),
            "thumb": f"https://archive.org/services/img/{d['identifier']}",
        }
        for d in r.json().get("response", {}).get("docs", [])
    ]


@app.route("/api/search")
def search():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify([])
    results, notes = [], []
    for name, fn in (("Wikimedia Commons", search_commons), ("Internet Archive", search_archive)):
        try:
            found = fn(q)
            results += found
            notes.append(f"{name}: {len(found)}")
        except Exception as e:
            notes.append(f"{name}: error ({str(e)[:120]})")
    return jsonify(results=results, notes=notes)


def save_stream(url, path):
    with requests.get(url, headers=HEADERS, stream=True, timeout=30) as resp:
        resp.raise_for_status()
        with open(path + ".part", "wb") as fh:
            for chunk in resp.iter_content(1 << 20):
                fh.write(chunk)
    os.rename(path + ".part", path)


@app.route("/api/download", methods=["POST"])
def download():
    ident = (request.json or {}).get("id", "")
    try:
        if ident.startswith("commons:"):
            title = ident[len("commons:"):]
            params = {"action": "query", "format": "json", "titles": title,
                      "prop": "imageinfo", "iiprop": "url"}
            r = requests.get(COMMONS_API, params=params, headers=HEADERS, timeout=20)
            page = next(iter(r.json()["query"]["pages"].values()))
            url = page["imageinfo"][0]["url"]
            if not url.startswith("https://upload.wikimedia.org/"):
                return jsonify(error="unexpected file location"), 400
            out = safe_name(os.path.basename(url))
            path = os.path.join(LIB, out)
            if not os.path.exists(path):
                save_stream(url, path)
            return jsonify(file=out)
        if not re.fullmatch(r"[A-Za-z0-9._-]+", ident):
            return jsonify(error="bad id"), 400
        meta = requests.get(IA_META + ident, headers=HEADERS, timeout=20).json()
        files = [f for f in meta.get("files", []) if f["name"].lower().endswith(VIDEO_EXT)]
        if not files:
            return jsonify(error="no downloadable video file"), 404
        files.sort(key=lambda f: (not f["name"].lower().endswith(".mp4"), int(f.get("size", 0) or 0)))
        f = files[0]
        out = safe_name(f"{ident}__{os.path.basename(f['name'])}")
        path = os.path.join(LIB, out)
        if not os.path.exists(path):
            save_stream(f"https://archive.org/download/{ident}/{requests.utils.quote(f['name'])}", path)
        return jsonify(file=out)
    except Exception as e:
        return jsonify(error=f"Download failed: {e}"), 502


@app.route("/api/adult_search")
def adult_search():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify(results=[])
    try:
        r = requests.get(
            "https://www.pornhub.com/webmasters/search",
            params={"search": q, "thumbsize": "medium", "page": 1},
            headers=HEADERS, timeout=20,
        )
        r.raise_for_status()
        vids = r.json().get("videos", [])
    except Exception as e:
        return jsonify(error=f"Search failed: {str(e)[:150]}"), 502
    return jsonify(results=[
        {"id": v["video_id"], "title": v.get("title", ""), "thumb": v.get("default_thumb", "")}
        for v in vids if re.fullmatch(r"[A-Za-z0-9]+", str(v.get("video_id", "")))
    ])


def search_commons_pdf(q):
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"{q} filetype:office", "gsrnamespace": 6, "gsrlimit": 40,
        "prop": "imageinfo", "iiprop": "url|extmetadata", "iiurlwidth": 200,
    }
    r = requests.get(COMMONS_API, params=params, headers=HEADERS, timeout=12)
    r.raise_for_status()
    out = []
    for page in r.json().get("query", {}).get("pages", {}).values():
        info = (page.get("imageinfo") or [{}])[0]
        if not info.get("url", "").lower().endswith(".pdf"):
            continue
        out.append({"id": "commons:" + page["title"], "title": page["title"].removeprefix("File:"),
                    "thumb": info.get("thumburl", "")})
    return out


def search_archive_pdf(q):
    params = {
        "q": f"({q}) AND mediatype:texts AND {LICENSE_FILTER}",
        "fl[]": ["identifier", "title"], "rows": 30, "output": "json",
    }
    r = requests.get(IA_SEARCH, params=params, headers=HEADERS, timeout=8)
    r.raise_for_status()
    return [{"id": d["identifier"], "title": d.get("title", d["identifier"]),
             "thumb": f"https://archive.org/services/img/{d['identifier']}"}
            for d in r.json().get("response", {}).get("docs", [])]


ALLOWED_HOSTS = ("gutenberg.org", "loc.gov", "upload.wikimedia.org", "archive.org")


def host_ok(url):
    from urllib.parse import urlparse
    u = urlparse(url)
    h = (u.hostname or "").lower()
    return u.scheme == "https" and any(h == a or h.endswith("." + a) for a in ALLOWED_HOSTS)


def search_gutenberg(q):
    r = requests.get("https://gutendex.com/books", params={"search": q}, headers=HEADERS, timeout=12)
    r.raise_for_status()
    out = []
    for b in r.json().get("results", []):
        fm = b.get("formats", {})
        url = fm.get("application/epub+zip") or fm.get("application/pdf")
        if url:
            out.append({"id": "url:" + url, "title": b.get("title", ""),
                        "thumb": fm.get("image/jpeg", "")})
    return out


def search_loc(q):
    r = requests.get("https://www.loc.gov/search/",
                     params={"q": q, "fo": "json", "fa": "online-format:pdf", "c": 25},
                     headers=HEADERS, timeout=12)
    r.raise_for_status()
    out = []
    for it in r.json().get("results", []):
        pdf = None
        for res in it.get("resources", []) or []:
            if isinstance(res, dict) and str(res.get("pdf", "")).startswith("https://"):
                pdf = res["pdf"]
                break
        if pdf:
            thumb = (it.get("image_url") or [""])[0] if isinstance(it.get("image_url"), list) else ""
            out.append({"id": "url:" + pdf, "title": it.get("title", ""), "thumb": thumb})
    return out


@app.route("/api/magazine_search")
def magazine_search():
    from concurrent.futures import ThreadPoolExecutor
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify(results=[], notes=[])
    sources = (("Wikimedia Commons", search_commons_pdf), ("Internet Archive", search_archive_pdf),
               ("Project Gutenberg", search_gutenberg), ("Library of Congress", search_loc))

    def run(item):
        name, fn = item
        try:
            found = fn(q)
            return found, f"{name}: {len(found)}"
        except Exception as e:
            return [], f"{name}: error ({str(e)[:80]})"

    with ThreadPoolExecutor(len(sources)) as ex:
        outs = list(ex.map(run, sources))
    return jsonify(results=[r for f, _ in outs for r in f], notes=[n for _, n in outs])


@app.route("/api/download_pdf", methods=["POST"])
def download_pdf():
    ident = (request.json or {}).get("id", "")
    try:
        if ident.startswith("url:"):
            url = ident[4:]
            if not host_ok(url):
                return jsonify(error="source not allowed"), 400
            out = safe_name(os.path.basename(url.split("?")[0]) or "document")
            if not out.lower().endswith((".pdf", ".epub")):
                out += ".epub" if "epub" in url else ".pdf"
        elif ident.startswith("commons:"):
            params = {"action": "query", "format": "json", "titles": ident[8:],
                      "prop": "imageinfo", "iiprop": "url"}
            r = requests.get(COMMONS_API, params=params, headers=HEADERS, timeout=20)
            url = next(iter(r.json()["query"]["pages"].values()))["imageinfo"][0]["url"]
            if not url.startswith("https://upload.wikimedia.org/") or not url.lower().endswith(".pdf"):
                return jsonify(error="unexpected file"), 400
            out = safe_name(os.path.basename(url))
        else:
            if not re.fullmatch(r"[A-Za-z0-9._-]+", ident):
                return jsonify(error="bad id"), 400
            meta = requests.get(IA_META + ident, headers=HEADERS, timeout=20).json()
            files = [f for f in meta.get("files", []) if f["name"].lower().endswith(".pdf")]
            if not files:
                return jsonify(error="no PDF in this item"), 404
            f = files[0]
            url = f"https://archive.org/download/{ident}/{requests.utils.quote(f['name'])}"
            out = safe_name(f"{ident}__{os.path.basename(f['name'])}")
        path = os.path.join(LIB, out)
        if not os.path.exists(path):
            save_stream(url, path)
        return jsonify(file=out)
    except Exception as e:
        return jsonify(error=f"Download failed: {e}"), 502


@app.route("/api/pdfs")
def pdfs():
    return jsonify(sorted(f for f in os.listdir(LIB) if f.lower().endswith((".pdf", ".epub"))))


@app.route("/api/web_search")
def web_search():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify(results=[])
    key = os.environ.get("BRAVE_API_KEY")
    if not key:
        return jsonify(error="Web search is not set up yet: add BRAVE_API_KEY on Render."), 503
    try:
        r = requests.get(
            "https://api.search.brave.com/res/v1/web/search",
            params={"q": q, "count": 20},
            headers={"X-Subscription-Token": key, "Accept": "application/json"},
            timeout=20,
        )
        r.raise_for_status()
        items = r.json().get("web", {}).get("results", [])
    except Exception as e:
        return jsonify(error=f"Search failed: {str(e)[:150]}"), 502
    return jsonify(results=[
        {"title": i.get("title", ""), "url": i.get("url", ""), "desc": i.get("description", "")}
        for i in items if str(i.get("url", "")).startswith(("http://", "https://"))
    ])


@app.route("/api/library")
def library():
    return jsonify(sorted(f for f in os.listdir(LIB) if f.lower().endswith(VIDEO_EXT)))


@app.route("/media/<path:name>")
def media(name):
    return send_from_directory(LIB, name, conditional=True)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000)
