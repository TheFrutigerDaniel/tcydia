#!/usr/bin/env python3
"""
Build a static Cydia/APT repository from one or more .deb files.

    mkrepo.py --out repo/ --url https://user.github.io/awg-ios6 build/*.deb

Produces:
    repo/debs/<pkg>_<ver>_<arch>.deb
    repo/Packages, Packages.bz2, Packages.gz      (Cydia reads .bz2; APT any)
    repo/Release                                  (with checksums)
    repo/index.html                               (human instructions, deb links)
    repo/CydiaIcon.png                            (if an icon is found in the deb)

Pure Python: parses the ar/tar deb itself so it works on a Mac without dpkg.
Re-running keeps older debs already in repo/debs/, so the repo accumulates
versions and Cydia offers upgrades.
"""
import argparse, bz2, gzip, hashlib, io, os, shutil, sys, tarfile, time, html


def read_ar(path):
    """Yield (name, bytes) for members of an ar archive."""
    with open(path, "rb") as f:
        if f.read(8) != b"!<arch>\n":
            raise SystemExit(f"{path}: not an ar archive")
        while True:
            hdr = f.read(60)
            if len(hdr) < 60:
                return
            name = hdr[0:16].decode().strip().rstrip("/")
            size = int(hdr[48:58].decode().strip())
            data = f.read(size)
            if size % 2:
                f.read(1)
            yield name, data


def deb_control(path):
    """Return (control_text, icon_bytes|None) from a .deb."""
    control, icon = None, None
    for name, data in read_ar(path):
        if name.startswith("control.tar"):
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as t:
                for m in t.getmembers():
                    if os.path.basename(m.name) == "control":
                        control = t.extractfile(m).read().decode("utf-8")
        elif name.startswith("data.tar"):
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as t:
                for m in t.getmembers():
                    if m.name.endswith("Icon-72.png") or m.name.endswith("Icon.png"):
                        icon = t.extractfile(m).read()
                        if m.name.endswith("Icon-72.png"):
                            break
    if not control:
        raise SystemExit(f"{path}: no control file")
    return control.strip(), icon


def field(control, key):
    for line in control.splitlines():
        if line.startswith(key + ":"):
            return line.split(":", 1)[1].strip()
    return ""


def hashes(data):
    return {"MD5sum": hashlib.md5(data).hexdigest(),
            "SHA1": hashlib.sha1(data).hexdigest(),
            "SHA256": hashlib.sha256(data).hexdigest()}


def vercmp_key(v):
    # good enough for x.y.z[-n]
    parts = []
    for tok in v.replace("-", ".").split("."):
        parts.append((0, int(tok)) if tok.isdigit() else (1, tok))
    return parts


# --- iOS 6-style pages ------------------------------------------------------
# Plain CSS that renders in iOS 6 Safari / Cydia's UIWebView: -webkit- gradient
# syntax first, no flexbox, no external resources.
def _g(stops, direction="top"):
    legacy = f"background-image:-webkit-linear-gradient({direction},{stops});"
    deg = {"top": "180deg", "left": "90deg"}[direction]
    return legacy + f"background-image:linear-gradient({deg},{stops});"

CSS = ("""
html{-webkit-text-size-adjust:100%}
body{margin:0;font:17px/1.3 "Helvetica Neue",Helvetica,Arial,sans-serif;color:#000;background-color:#c5ccd4;
background-image:-webkit-repeating-linear-gradient(left,#c5ccd4 0,#c5ccd4 3px,#cdd3da 3px,#cdd3da 6px);
background-image:repeating-linear-gradient(90deg,#c5ccd4 0,#c5ccd4 3px,#cdd3da 3px,#cdd3da 6px)}
.nav{height:43px;border-bottom:1px solid #2f3a4a;box-shadow:0 1px 3px rgba(0,0,0,.45);text-align:center;"""
 + _g("#b4c3d8 0%,#8ea4c3 49%,#7088ab 50%,#6580a6 100%") + """}
.nav h1{margin:0;font-size:20px;line-height:43px;color:#fff;text-shadow:0 -1px 0 rgba(0,0,0,.5)}
.wrap{max-width:620px;margin:0 auto;padding:14px 10px 24px}
.hdr{margin:14px 10px 4px;font-size:14px;font-weight:bold;color:#4c566c;text-shadow:0 1px 0 #fff;text-transform:uppercase}
.group{background:#fff;border:1px solid #abadb0;border-radius:10px;overflow:hidden;box-shadow:0 1px 0 rgba(255,255,255,.7)}
.row{display:block;padding:10px 12px;border-top:1px solid #cbcbcb;overflow:hidden;color:#000;text-decoration:none}
.group .row:first-child{border-top:0}
a.row:active{background:#d8e6fa}
.row .chev{float:right;font-size:26px;line-height:38px;color:#a3a3a3;font-weight:bold}
.row .ic{float:left;width:57px;height:57px;margin-right:12px;border-radius:12px;border:1px solid rgba(0,0,0,.35);box-shadow:0 1px 2px rgba(0,0,0,.3)}
.t{font-weight:bold;font-size:17px}
.s{font-size:12px;color:#7f7f7f;margin-top:2px}
.kv{overflow:hidden}.kv b{float:left}.kv span{float:right;color:#385487;font-size:15px}
.txt{font-size:15px;color:#333}
.code{font-family:Courier,monospace;font-size:13px;word-wrap:break-word;color:#385487}
.btn{display:block;height:46px;line-height:46px;margin:14px 0 0;border:1px solid #1e6b1b;border-radius:8px;text-align:center;
font-size:20px;font-weight:bold;color:#fff;text-decoration:none;text-shadow:0 -1px 0 rgba(0,0,0,.5);
box-shadow:inset 0 1px 0 rgba(255,255,255,.5),0 1px 2px rgba(0,0,0,.45);"""
 + _g("#7bd36f 0%,#3fae3a 49%,#2a8f26 50%,#37a233 100%") + """}
.btn:active{opacity:.8}
.foot{margin:14px 20px 0;font-size:12px;line-height:15px;text-align:center;color:#4c566c;text-shadow:0 1px 0 #fff}
""")

def _e(x): return html.escape(x, quote=True)

def _first(desc):
    d = desc.strip()
    return d.split(". ")[0].rstrip(".") + "." if d else ""

def write_pages(out, a, latest, debdir):
    base = a.url.rstrip("/")
    os.makedirs(os.path.join(out, "depictions"), exist_ok=True)
    os.makedirs(os.path.join(out, "icons"), exist_ok=True)
    open(os.path.join(out, "style.css"), "w", encoding="utf-8").write(CSS)
    head = lambda title, css: ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{_e(title)}</title><link rel="stylesheet" href="{css}"></head><body>')
    rows, dls = [], []
    for pkg, (ver, fn, c, icon) in latest.items():
        name = field(c, "Name") or pkg
        has_icon = bool(icon)
        if has_icon:
            open(os.path.join(out, "icons", pkg + ".png"), "wb").write(icon)
        size = os.path.getsize(os.path.join(debdir, fn))
        img = lambda p: f'<img class="ic" src="{p}icons/{_e(pkg)}.png" alt="">' if has_icon else ""
        rows.append(f'<a class="row" href="depictions/{_e(pkg)}.html">{img("")}<span class="chev">&rsaquo;</span>'
                    f'<div class="t">{_e(name)}</div><div class="s">{_e(ver)} &middot; {_e(_first(field(c,"Description")))}</div></a>')
        dls.append(f'<a class="row" href="debs/{_e(fn)}"><span class="chev">&rsaquo;</span><div class="t">{_e(fn)}</div>'
                   f'<div class="s">{size/1024/1024:.1f} MB</div></a>')
        # Cydia depiction (shown inside the package view, so no navigation bar)
        kv = lambda k, v: f'<div class="row kv"><b>{_e(k)}</b><span>{_e(v)}</span></div>' if v else ""
        home = field(c, "Homepage")
        dep = (head(name, "../style.css") + '<div class="wrap" style="padding-top:10px">'
            f'<div class="group"><div class="row">{img("../")}<div class="t" style="font-size:20px;padding-top:6px">{_e(name)}</div>'
            f'<div class="s">Version {_e(ver)}</div></div></div>'
            f'<div class="hdr">Description</div><div class="group"><div class="row txt">{_e(field(c,"Description"))}</div></div>'
            '<div class="hdr">Details</div><div class="group">'
            + kv("Version", ver) + kv("Section", field(c, "Section")) + kv("Author", field(c, "Author") or field(c, "Maintainer"))
            + kv("Size", f"{size/1024/1024:.1f} MB") + kv("Identifier", pkg) + '</div>'
            + (f'<div class="hdr">Links</div><div class="group"><a class="row" href="{_e(home)}"><span class="chev">&rsaquo;</span><div class="t">Source code</div></a></div>' if home else "")
            + f'<div class="foot">{_e(a.label)}</div></div></body></html>')
        open(os.path.join(out, "depictions", pkg + ".html"), "w", encoding="utf-8").write(dep)

    cydia_link = f"cydia://url/https://cydia.saurik.com/api/share#?source={_e(a.url)}"
    page = (head(a.label, "style.css") + f'<div class="nav"><h1>{_e(a.label)}</h1></div><div class="wrap">'
        f'<div class="foot" style="margin-top:0;font-size:14px;line-height:18px">{_e(a.intro)}</div>'
        f'<a class="btn" href="{cydia_link}">Add to Cydia</a>'
        '<div class="hdr">Packages</div><div class="group">' + "".join(rows) + '</div>'
        '<div class="hdr">Add manually</div><div class="group"><div class="row txt">Cydia &rarr; Sources &rarr; Edit &rarr; Add, then enter</div>'
        f'<div class="row code">{_e(a.url)}</div></div>'
        '<div class="hdr">Direct download</div><div class="group">' + "".join(dls) + '</div>'
        '<div class="foot">Open a .deb in Filza or iFile and tap Install, or copy it to the device and run dpkg -i.</div></div></body></html>')
    open(os.path.join(out, "index.html"), "w", encoding="utf-8").write(page)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--url", default="https://example.com/repo")
    ap.add_argument("--label", default="AmneziaWG for iOS 6")
    ap.add_argument("--origin", default="awg-ios6")
    ap.add_argument("--codename", default="ios")
    ap.add_argument("--intro", default="Packages for jailbroken iOS devices, including old ones (iOS 6+).")
    ap.add_argument("--no-pages", action="store_true", help="skip the iOS 6-style index.html / depictions / style.css")
    ap.add_argument("debs", nargs="*")
    a = ap.parse_args()

    out = os.path.abspath(a.out)
    debdir = os.path.join(out, "debs")
    os.makedirs(debdir, exist_ok=True)

    for d in a.debs:
        control, _ = deb_control(d)
        dst = os.path.join(debdir, f"{field(control,'Package')}_{field(control,'Version')}_{field(control,'Architecture')}.deb")
        if os.path.abspath(d) != dst:
            shutil.copy2(d, dst)

    entries, icon_bytes, latest = [], None, {}
    for fn in sorted(os.listdir(debdir)):
        if not fn.endswith(".deb"):
            continue
        path = os.path.join(debdir, fn)
        control, icon = deb_control(path)
        data = open(path, "rb").read()
        h = hashes(data)
        dep = ""
        if not a.no_pages and "\nDepiction:" not in "\n" + control:   # keep a hand-written Depiction if the deb has one
            dep = f"\nDepiction: {a.url.rstrip('/')}/depictions/{field(control,'Package')}.html"
        stanza = control + dep + f"\nFilename: debs/{fn}\nSize: {len(data)}\n" + "".join(f"{k}: {v}\n" for k, v in h.items())
        entries.append(stanza)
        pkg, ver = field(control, "Package"), field(control, "Version")
        if pkg not in latest or vercmp_key(ver) > vercmp_key(latest[pkg][0]):
            latest[pkg] = (ver, fn, control, icon)
    if not entries:
        raise SystemExit("no .deb files")

    packages = "\n".join(entries) + "\n"
    open(os.path.join(out, "Packages"), "w", encoding="utf-8", newline="\n").write(packages)
    pb = packages.encode()
    open(os.path.join(out, "Packages.bz2"), "wb").write(bz2.compress(pb))
    with gzip.GzipFile(os.path.join(out, "Packages.gz"), "wb", mtime=0) as g:
        g.write(pb)

    rel = [f"Origin: {a.origin}", f"Label: {a.label}", "Suite: stable", f"Version: 1.0", f"Codename: {a.codename}",
           "Architectures: iphoneos-arm", "Components: main", f"Description: {a.label} — {a.url}",
           "Date: " + time.strftime("%a, %d %b %Y %H:%M:%S UTC", time.gmtime())]
    for algo, key in [("MD5Sum", "MD5sum"), ("SHA1", "SHA1"), ("SHA256", "SHA256")]:
        rel.append(f"{algo}:")
        for fn in ["Packages", "Packages.bz2", "Packages.gz"]:
            data = open(os.path.join(out, fn), "rb").read()
            rel.append(f" {hashes(data)[key]} {len(data)} {fn}")
    open(os.path.join(out, "Release"), "w", encoding="utf-8", newline="\n").write("\n".join(rel) + "\n")

    for pkg, (ver, fn, control, icon) in latest.items():
        if icon and not icon_bytes:
            icon_bytes = icon
    if icon_bytes and not os.path.exists(os.path.join(out, "CydiaIcon.png")):   # never overwrite a custom one
        open(os.path.join(out, "CydiaIcon.png"), "wb").write(icon_bytes)

    if not a.no_pages:
        write_pages(out, a, latest, debdir)
    open(os.path.join(out, ".nojekyll"), "w").close()   # GitHub Pages: serve files verbatim
    print(f"repo written to {out}:")
    for pkg, (ver, fn, *_r) in latest.items():
        print(f"  {pkg} {ver}  ({fn})")
    print(f"  source URL: {a.url}")


if __name__ == "__main__":
    main()
