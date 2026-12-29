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


@app.route("/api/search")
def search():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify([])
    params = {
        "q": f"({q}) AND mediatype:movies AND {LICENSE_FILTER}",
        "fl[]": ["identifier", "title", "licenseurl"],
        "rows": 30,
        "output": "json",
    }
    try:
        r = requests.get(IA_SEARCH, params=params, timeout=25)
        r.raise_for_status()
        docs = r.json().get("response", {}).get("docs", [])
    except Exception as e:
        return jsonify(error=f"Search failed: {e}"), 502
    return jsonify([
        {
            "id": d["identifier"],
            "title": d.get("title", d["identifier"]),
            "license": d.get("licenseurl", ""),
            "thumb": f"https://archive.org/services/img/{d['identifier']}",
        }
        for d in docs
    ])


@app.route("/api/download", methods=["POST"])
def download():
    ident = (request.json or {}).get("id", "")
    if not re.fullmatch(r"[A-Za-z0-9._-]+", ident):
        return jsonify(error="bad id"), 400
    meta = requests.get(IA_META + ident, timeout=20).json()
    files = [f for f in meta.get("files", []) if f["name"].lower().endswith(VIDEO_EXT)]
    if not files:
        return jsonify(error="no downloadable video file"), 404
    # Prefer browser-playable mp4, smallest first.
    files.sort(key=lambda f: (not f["name"].lower().endswith(".mp4"), int(f.get("size", 0) or 0)))
    f = files[0]
    out = safe_name(f"{ident}__{os.path.basename(f['name'])}")
    path = os.path.join(LIB, out)
    if not os.path.exists(path):
        url = f"https://archive.org/download/{ident}/{requests.utils.quote(f['name'])}"
        with requests.get(url, stream=True, timeout=30) as resp:
            resp.raise_for_status()
            with open(path + ".part", "wb") as fh:
                for chunk in resp.iter_content(1 << 20):
                    fh.write(chunk)
        os.rename(path + ".part", path)
    return jsonify(file=out)


@app.route("/api/library")
def library():
    return jsonify(sorted(f for f in os.listdir(LIB) if f.lower().endswith(VIDEO_EXT)))


@app.route("/media/<path:name>")
def media(name):
    return send_from_directory(LIB, name, conditional=True)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000)
