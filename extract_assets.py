"""Extract NP18E assets from the overview-map PDF and build the dashboard.

Usage:
    python extract_assets.py [path-to-pdf]

With no argument it looks for the NP18E overview map PDF in the parent folder.
Writes public/index.html (the app served by Firebase Hosting). The Firebase web
config is read from firebase_config.json. Status, splicer, dates and notes live
in Firestore (collection "assets", one document per asset name), so re-running
this after a PDF revision keeps them. Deploy with: firebase deploy
"""

import datetime
import glob
import json
import os
import re
import sys

import fitz  # PyMuPDF

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "dashboard_template.html")
OUTPUT = os.path.join(HERE, "public", "index.html")
FIREBASE_CONFIG = os.path.join(HERE, "firebase_config.json")

EXPECTED = {"enclosures": 30, "terminals": 141, "facilities": 1}

SPLITTER_RE = re.compile(r"^(?P<parent>\S+?)_FTTX_CO_(?P<inp>\d+)X(?P<out>\d+)_SPL_(?P<n>\d+)$")
SFP_RE = re.compile(r"^\S+_ENTRA_SF_4X_SFP_\d+$")
NAME_RE = re.compile(r"(?:NP18E|NWPHOHDC)_(?:SE|FT)_\d+")
REVISION_COLOR = 0xDB3226  # red labels on the map


def find_pdf():
    if len(sys.argv) > 1:
        return sys.argv[1]
    hits = glob.glob(os.path.join(HERE, "..", "NP18E*OVERVIEW MAP*.pdf"))
    if not hits:
        sys.exit("PDF not found: pass its path as the first argument.")
    return hits[0]


def table_lines(doc):
    """Text lines of the table pages (2..end), in reading order."""
    lines = []
    for page in doc.pages(1, len(doc)):
        lines.extend(l.strip() for l in page.get_text().splitlines() if l.strip())
    return lines


def parse_tables(lines):
    enclosures, terminals, facilities, actives = {}, {}, {}, {}
    current = None  # the record that splitter blocks attach to
    i = 0
    while i < len(lines):
        line = lines[i]
        if re.fullmatch(r"FE\d+", line):
            tag = line
            name, mfg, model = lines[i + 1 : i + 4]
            current = enclosures.setdefault(
                name,
                {
                    "tag": tag,
                    "name": name,
                    "mfg": mfg,
                    "model": model,
                    "role": "Trunk" if model.endswith("_TRUNK") else "Distribution",
                    "splitters": [],
                },
            )
            i += 4
            continue
        if re.fullmatch(r"FT\d+", line):
            name, mfg, model, ports = lines[i + 1 : i + 5]
            m = re.search(r"_CO_([A-Z])_(\d+)_OTE", model)
            terminals.setdefault(
                name,
                {
                    "tag": line,
                    "name": name,
                    "mfg": mfg,
                    "model": model,
                    "variant": m.group(1) if m else "",
                    "ports": int(ports),
                },
            )
            current = None
            i += 5
            continue
        if re.fullmatch(r"FA\d+", line):
            name, mfg, model = lines[i + 1 : i + 4]
            current = facilities.setdefault(
                name,
                {"tag": line, "name": name, "mfg": mfg, "model": model, "splitters": []},
            )
            i += 4
            continue
        m = SPLITTER_RE.match(line)
        if m and current is not None and "role" in current:
            if all(s["name"] != line for s in current["splitters"]):
                current["splitters"].append(
                    {"name": line, "type": f"1x{int(m['out'])}", "outputs": int(m["out"])}
                )
        elif SFP_RE.match(line) and current is not None and "role" not in current:
            if all(s["name"] != line for s in current["splitters"]):
                current["splitters"].append({"name": line, "type": "SFP", "outputs": 2})
        if line == "ACTIVES - 1":
            current = None
            rest = lines[i:]
            a = rest.index("A1")
            ps = next(j for j in range(a, len(rest)) if rest[j].endswith("_A"))
            actives[rest[a + 1]] = {
                "tag": "A1",
                "name": rest[a + 1],
                "mfg": "",
                "model": rest[a + 2],
                "powerSupply": rest[ps],
                "voltage": rest[ps + 1],
                "current": rest[ps + 2],
            }
            break
        i += 1
    return enclosures, terminals, facilities, actives


def revision_names(doc):
    """Asset names whose map label (page 1) is drawn in red."""
    names = set()
    for block in doc[0].get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                if span["color"] == REVISION_COLOR:
                    names.update(NAME_RE.findall(span["text"]))
    return names


def main():
    pdf_path = find_pdf()
    doc = fitz.open(pdf_path)
    enclosures, terminals, facilities, actives = parse_tables(table_lines(doc))
    red = revision_names(doc)

    got = {"enclosures": len(enclosures), "terminals": len(terminals), "facilities": len(facilities)}
    if got != EXPECTED:
        sys.exit(f"Unexpected counts {got}, expected {EXPECTED}. Check the PDF layout.")

    for group in (enclosures, terminals):
        for rec in group.values():
            rec["revision"] = rec["name"] in red

    meta = doc.metadata or {}
    mod = meta.get("modDate", "")
    data = {
        "project": "NP18E",
        "prism": "3989724",
        "source": os.path.basename(pdf_path),
        "author": meta.get("author", ""),
        "pdfModified": f"{mod[2:6]}-{mod[6:8]}-{mod[8:10]}" if len(mod) >= 10 else "",
        "generated": datetime.date.today().isoformat(),
        "enclosures": list(enclosures.values()),
        "terminals": list(terminals.values()),
        "facilities": list(facilities.values()),
        "actives": list(actives.values()),
    }

    with open(TEMPLATE, encoding="utf-8") as f:
        html = f.read()
    payload = json.dumps(data, indent=1).replace("<", "\\u003c")
    html = html.replace("/*__DATA__*/null", payload)
    firebase = None
    if os.path.exists(FIREBASE_CONFIG):
        with open(FIREBASE_CONFIG, encoding="utf-8") as f:
            firebase = json.load(f)
    else:
        print("WARNING: firebase_config.json not found; the app will open view-only.")
    html = html.replace("/*__FIREBASE__*/null", json.dumps(firebase).replace("<", "\\u003c"))
    os.makedirs(os.path.dirname(OUTPUT), exist_ok=True)
    with open(OUTPUT, "w", encoding="utf-8") as f:
        f.write(html)

    print(f"Source: {data['source']}")
    print(f"Enclosures: {len(enclosures)}  Terminals: {len(terminals)}  "
          f"Facilities: {len(facilities)}  Actives: {len(actives)}")
    for e in enclosures.values():
        if e["splitters"]:
            print(f"  {e['name']}: " + " + ".join(s["type"] for s in e["splitters"]))
    print(f"Terminal ports: {sum(t['ports'] for t in terminals.values())}")
    print(f"Red (revision) labels: {', '.join(sorted(red))}")
    print(f"Wrote {OUTPUT}")


if __name__ == "__main__":
    main()
