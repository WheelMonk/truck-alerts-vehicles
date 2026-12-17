#!/usr/bin/env python3
"""Builds facts/: one small plain-text fact sheet per make and model, for the app's chatbot.

Each sheet (facts/<make>/<model>.txt) holds only facts, never manual prose:
  * Hand-entered Q&A specs from manual/facts.csv (fluids and capacities, torque, tire pressures,
    service intervals...), grouped by model generation, each with its source.
  * Per model year, what data/<make>.json already has: fuel (Gas/Diesel/Electric), EPA mpg, curb weight,
    fuel tank, GVWR, known problems and the most-reported NHTSA owner complaints.
facts/general.txt is general guidance written for this repo (manual/general.md), not taken
from any manual. facts/index.json lists every sheet.

Sheets are keyed by NHTSA vPIC model names, the same names the app's model dropdown shows.
EPA, Transport Canada and NHTSA spell models their own way ("F150 Pickup 4WD",
"TACOMA DOUBLE CAB 4WD"), so each is matched to the vPIC model that is its longest prefix
once case, spaces and punctuation are dropped. Names no prefix can catch ("C300 4matic" is
vPIC's "C-Class", "B4000 2WD" is "B-Series") are mapped by the rules in manual/aliases.csv.

Run after scripts/build.py. Standard library only.
Usage: python3 scripts/build_facts.py [--makes Toyota,Ford] [--offline]
"""
import argparse
import csv
import datetime as dt
import json
import os
import re
import shutil
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build import ROOT, DATA, get, slug  # noqa: E402

FACTS = os.path.join(ROOT, "facts")
MODELS_CACHE = os.path.join(FACTS, "models.json")
VPIC_MODELS = "https://vpic.nhtsa.dot.gov/api/vehicles/GetModelsForMake/"
SCHEMA = 1
HEADER = ("Facts only, gathered from public data and owner's manual specification tables. "
          "When a figure differs from the label on your vehicle (door jamb, under the hood) or your "
          "owner's manual, trust the label and the manual.")


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


# ---------- model names ----------

def load_vpic_models(makes, offline):
    """{make: [vPIC model names]}; falls back to the cached list when vPIC can't be reached."""
    try:
        with open(MODELS_CACHE, encoding="utf-8") as f:
            cached = json.load(f)
    except (OSError, ValueError):
        cached = {}
    out, notes = {}, []
    for make in makes:
        names = None
        if not offline:
            try:
                raw = get(VPIC_MODELS + urllib.parse.quote(make) + "?format=json", tries=3, timeout=60)
                names = sorted({r["Model_Name"].strip() for r in json.loads(raw)["Results"]
                                if (r.get("Model_Name") or "").strip()})
                time.sleep(0.2)
            except Exception as e:
                notes.append(f"{make}: vPIC model list failed ({e}), used the saved list")
        out[make] = names or cached.get(make, [])
    return out, notes


def load_aliases():
    """{make (lower): [(compiled pattern, model template)]} from manual/aliases.csv, in file order."""
    path = os.path.join(ROOT, "manual", "aliases.csv")
    out = {}
    if not os.path.exists(path):
        return out
    with open(path, newline="", encoding="utf-8") as f:
        for n, row in enumerate(csv.DictReader(f), start=2):
            make, pat, model = (row.get(k, "").strip() for k in ("make", "pattern", "model"))
            if not make or not pat or not model:
                sys.exit(f"manual/aliases.csv line {n}: make, pattern and model are all needed")
            try:
                rx = re.compile(pat, re.IGNORECASE)
            except re.error as e:
                sys.exit(f"manual/aliases.csv line {n}: bad pattern ({e})")
            out.setdefault(make.lower(), []).append((rx, model))
    return out


class Matcher:
    """Maps any spelling of a model to a vPIC model name: a rule from manual/aliases.csv first,
    else the longest normalized prefix."""

    def __init__(self, names, make="", aliases=()):
        self.make = make
        self.aliases = list(aliases)
        self.cache = {}
        self.by_norm = {}
        for n in names:
            k = norm(n)
            if k and (k not in self.by_norm or len(n) < len(self.by_norm[k])):
                self.by_norm[k] = n
        self.keys = sorted(self.by_norm, key=len, reverse=True)

    def __call__(self, text):
        if text not in self.cache:
            self.cache[text] = self._match(text)
        return self.cache[text]

    def _match(self, text):
        for rx, template in self.aliases:
            m = rx.match(text.strip())
            if m:
                name = m.expand(template)
                # vPIC's spelling when it has the name ("740Le" falls back to its prefix "740");
                # otherwise the alias names a sheet of its own.
                return self.by_norm.get(norm(name)) or self._prefix(name) or name
        found = self._prefix(text)
        if found:
            return found
        # "3 4-Door" is vPIC's "Mazda3"; "HUMMER H2 4DR SUV" is "H2"; "1500 EXPRESS CARGO VAN" is "Express".
        found = self._prefix(f"{self.make} {text}")
        tokens = text.split()
        for i in range(1, min(len(tokens), 3)):
            if found:
                break
            found = self._prefix(" ".join(tokens[i:]))
        return found

    def _prefix(self, text):
        t = norm(text)
        if not t:
            return None
        # Whole words first: "ES 300 4DR" -> "ES", "Silverado C15 2WD" -> "Silverado".
        tokens = re.findall(r"[a-z0-9]+", text.lower())
        best = None
        for i in range(1, len(tokens) + 1):
            k = "".join(tokens[:i])
            if k in self.by_norm:
                best = k
        for k in self.keys:
            if best and len(k) <= len(best):
                break
            # Run-together names: "F150PICKUP" -> "F-150", "CT200h" -> "CT". A short model must be
            # followed by a digit, so "C10" doesn't swallow "Corolla".
            if t.startswith(k) and (len(k) >= 3 or t[len(k):len(k) + 1].isdigit()):
                best = k
                break
        return self.by_norm[best] if best else None


# ---------- hand-entered facts ----------

def load_facts():
    """[{make, model, y0, y1, variant, topic, q, a, source}] from manual/facts.csv, in file order."""
    path = os.path.join(ROOT, "manual", "facts.csv")
    out = []
    if not os.path.exists(path):
        return out
    with open(path, newline="", encoding="utf-8") as f:
        for n, row in enumerate(csv.DictReader(f), start=2):
            try:
                y0 = int(row["year_from"])
                y1 = int(row.get("year_to") or y0)
            except (ValueError, TypeError):
                sys.exit(f"manual/facts.csv line {n}: year_from/year_to must be years")
            q, a = (row.get("question") or "").strip(), (row.get("answer") or "").strip()
            if not q or not a:
                sys.exit(f"manual/facts.csv line {n}: question and answer are both needed")
            out.append({
                "make": row["make"].strip(), "model": row["model"].strip(), "y0": y0, "y1": y1,
                "variant": (row.get("variant") or "").strip(), "topic": (row.get("topic") or "").strip(),
                "q": q, "a": a, "source": (row.get("source") or "").strip(),
            })
    return out


# ---------- per-year lines from data/<make>.json ----------

def fmt_lb(lo, hi):
    return f"{lo:,} lb" if lo == hi else f"{lo:,}-{hi:,} lb"


def fmt_num(x):
    return f"{x:g}"


def year_lines(make, model, match, entry):
    lines = []
    # EPA mpg: one range per engine/transmission, across the drive and body versions.
    per_label = {}
    fuels = set()
    for epa_model, versions in (entry.get("mpg") or {}).items():
        if match(epa_model) != model:
            continue
        for v in versions:
            per_label.setdefault(v["label"], []).append(v["mpg"])
            if v.get("fuel"):
                fuels.add(v["fuel"])
    for s in entry.get("specs") or []:
        if s.get("fuel") and (match(s["model"]) == model or norm(s["model"]) == norm(model)):
            fuels.add(s["fuel"])
    if fuels:
        lines.append("Fuel: " + (" or ".join(sorted(fuels, key=["Gas", "Diesel", "Electric"].index))
                                 + (", by version" if len(fuels) > 1 else "") + "."))
    if per_label:
        parts = []
        for label, vals in sorted(per_label.items(), key=lambda kv: (min(kv[1]), kv[0])):
            lo, hi = min(vals), max(vals)
            parts.append(f"{label}: {fmt_num(lo)}" if lo == hi else f"{label}: {fmt_num(lo)}-{fmt_num(hi)}")
        lines.append("Fuel economy, EPA combined mpg: " + "; ".join(parts) + ".")
    curb = [c["lb"] for c in entry.get("curb") or [] if match(c["label"]) == model]
    if curb:
        lines.append(f"Curb weight: {fmt_lb(min(curb), max(curb))} (Transport Canada, across cab, bed and drive versions).")
    for s in entry.get("specs") or []:
        if match(s["model"]) != model and norm(s["model"]) != norm(model):
            continue
        bits = []
        if "tankGal" in s:
            bits.append(f"fuel tank {fmt_num(s['tankGal'])} gal")
        if "gvwrLb" in s:
            bits.append(f"GVWR {s['gvwrLb']:,} lb")
        if bits:
            who = f" ({s['variant']})" if s.get("variant") else ""
            lines.append(f"Size{who}: " + ", ".join(bits) + ".")
    fails = [f for f in entry.get("failures") or []
             if match(f["model"]) == model or norm(f["model"]) == norm(model)]
    if fails:
        lines.append("Known problems: " + "; ".join(
            f"{f['part']} ({f['note']})" if f.get("note") else f["part"] for f in fails) + ".")
    counts = {}
    for cmodel, items in (entry.get("complaints") or {}).items():
        if match(cmodel) != model:
            continue
        for it in items:
            counts[it["part"]] = counts.get(it["part"], 0) + it["count"]
    if counts:
        top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
        lines.append("Most-reported owner complaints (NHTSA): " + "; ".join(f"{p} {c}" for p, c in top) + ".")
    return lines


# ---------- sheets ----------

def render(make, model, facts, years):
    out = [f"# {make} {model} fact sheet", "", HEADER, ""]
    if facts:
        gens = {}
        for f in facts:
            gens.setdefault((f["y0"], f["y1"]), []).append(f)
        for (y0, y1), items in sorted(gens.items()):
            span = str(y0) if y0 == y1 else f"{y0}-{y1}"
            out += [f"## {span} {make} {model}: specifications", ""]
            for f in items:
                q = f["q"] if not f["variant"] else f"{f['q']} ({f['variant']})"
                a = f["a"] + (f" [Source: {f['source']}]" if f["source"] else "")
                out += [f"Q: {q}", f"A: {a}", ""]
    if years:
        out += ["## By model year", ""]
        for y, lines in years:
            out.append(f"### {y} {make} {model}")
            out += [f"- {line}" for line in lines]
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def model_slug(model):
    return slug(model) or norm(model) or "model"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--makes", help="comma-separated subset of makes.json")
    ap.add_argument("--offline", action="store_true", help="don't download vPIC model lists; use facts/models.json")
    a = ap.parse_args()

    cfg = json.load(open(os.path.join(ROOT, "makes.json"), encoding="utf-8"))
    makes = cfg["makes"]
    if a.makes:
        want = {m.strip().lower() for m in a.makes.split(",")}
        makes = [m for m in makes if m.lower() in want]

    os.makedirs(FACTS, exist_ok=True)
    vpic, notes = load_vpic_models(makes, a.offline)
    all_facts = load_facts()
    aliases = load_aliases()
    try:
        with open(os.path.join(FACTS, "index.json"), encoding="utf-8") as f:
            old_index = {m["make"]: m for m in json.load(f).get("makes", [])}
    except (OSError, ValueError):
        old_index = {}

    index = []
    for make in makes:
        try:
            with open(os.path.join(DATA, f"{slug(make)}.json"), encoding="utf-8") as f:
                data = json.load(f).get("years", {})
        except (OSError, ValueError):
            data = {}
        facts = [f for f in all_facts if f["make"].lower() == make.lower()]
        # Hand-entered model names join the vPIC list, so a typo or a missing vPIC model still gets a sheet.
        match = Matcher(list(vpic.get(make, [])) + [f["model"] for f in facts], make,
                        aliases.get(make.lower(), []))
        models = {}
        for f in facts:
            models.setdefault(match(f["model"]), {"facts": [], "years": []})["facts"].append(f)
        names = set(models)
        for entry in data.values():
            for m in entry.get("mpg") or {}:
                names.add(match(m))
            for c in entry.get("curb") or []:
                names.add(match(c["label"]))
            for s in (entry.get("specs") or []) + (entry.get("failures") or []):
                names.add(match(s["model"]))
        names.discard(None)
        for model in names:
            slot = models.setdefault(model, {"facts": [], "years": []})
            for ys in sorted(data, key=int):
                lines = year_lines(make, model, match, data[ys])
                if lines:
                    slot["years"].append((ys, lines))

        out_dir = os.path.join(FACTS, slug(make))
        if os.path.isdir(out_dir):
            shutil.rmtree(out_dir)
        if not models:
            if make in old_index:
                notes.append(f"{make}: no data, sheets dropped")
            continue
        os.makedirs(out_dir)
        entries, used = [], set()
        for model in sorted(models, key=str.lower):
            slot = models[model]
            if not slot["facts"] and not slot["years"]:
                continue
            name = model_slug(model)
            while name in used:
                name += "-2"
            used.add(name)
            text = render(make, model, slot["facts"], slot["years"])
            with open(os.path.join(out_dir, f"{name}.txt"), "w", encoding="utf-8") as f:
                f.write(text)
            yrs = [int(y) for y, _ in slot["years"]] + [y for f in slot["facts"] for y in (f["y0"], f["y1"])]
            entries.append({
                "model": model, "file": f"{slug(make)}/{name}.txt", "bytes": len(text.encode("utf-8")),
                "years": [min(yrs), max(yrs)], "specs": len(slot["facts"]),
            })
        index.append({"make": make, "models": entries})

    # Keep makes outside a partial run.
    done = {m["make"] for m in index}
    index += [m for name, m in old_index.items() if name not in done and name in cfg["makes"]]
    index.sort(key=lambda m: cfg["makes"].index(m["make"]))

    shutil.copyfile(os.path.join(ROOT, "manual", "general.md"), os.path.join(FACTS, "general.txt"))
    try:
        with open(MODELS_CACHE, encoding="utf-8") as f:
            cached = json.load(f)
    except (OSError, ValueError):
        cached = {}
    cached.update({m: names for m, names in vpic.items() if names})
    with open(MODELS_CACHE, "w", encoding="utf-8") as f:
        json.dump(cached, f, indent=0, sort_keys=True)
        f.write("\n")
    doc = {
        "schema": SCHEMA,
        "updated": dt.date.today().isoformat(),
        "general": "general.txt",
        "makes": index,
    }
    with open(os.path.join(FACTS, "index.json"), "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1)
        f.write("\n")

    sheets = sum(len(m["models"]) for m in index)
    size = sum(e["bytes"] for m in index for e in m["models"])
    print(f"{sheets} sheets, {size / 1024:.0f} KB total")
    for n in notes:
        print("NOTE:", n)


if __name__ == "__main__":
    main()
