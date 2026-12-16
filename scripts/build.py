#!/usr/bin/env python3
"""Builds data/<make>.json for the Truck Alerts app from public US and Canadian government data.

Sources (all public domain or government open data):
  * EPA / DOE fueleconomy.gov bulk file vehicles.csv: combined mpg (comb08) per version.
  * Transport Canada's Canadian Vehicle Specifications, served by NHTSA vPIC: curb weight (CW, kg).
  * manual/specs.csv in this repo: fuel tank size and GVWR typed in by hand.

If a source can't be reached, the values already in data/ are kept, so an outage never
empties the published files. Standard library only.

Usage: python3 scripts/build.py [--makes Toyota,Ford] [--years 2005-2007] [--epa-csv path]
"""
import argparse
import csv
import datetime as dt
import io
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
EPA_ZIP = "https://www.fueleconomy.gov/feg/epadata/vehicles.csv.zip"
VPIC = "https://vpic.nhtsa.dot.gov/api/vehicles/GetCanadianVehicleSpecifications/"
UA = "TruckAlertsVehicleData/1.0 (+https://github.com/WheelMonk/truck-alerts-vehicles)"
LB_PER_KG = 2.2046226
SCHEMA = 1


def slug(make):
    return re.sub(r"[^a-z0-9]+", "-", make.lower()).strip("-")


def get(url, tries=4, timeout=120):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # network errors, 5xx
            last = e
            time.sleep(5 * (i + 1))
    raise last


# ---------- EPA ----------

def trany_text(t):
    """'Automatic 5-spd' -> 'Auto 5-spd', 'Manual 6-spd' -> 'Man 6-spd' (as fueleconomy.gov menus show it)."""
    t = (t or "").strip()
    t = re.sub(r"^Automatic", "Auto", t)
    t = re.sub(r"^Manual", "Man", t)
    return t


def epa_label(row):
    parts = [trany_text(row.get("trany"))]
    cyl = (row.get("cylinders") or "").strip()
    if cyl and cyl not in ("0", "NA"):
        parts.append(f"{cyl} cyl")
    displ = (row.get("displ") or "").strip()
    try:
        if displ and float(displ) > 0:
            parts.append(f"{float(displ):.1f} L")
    except ValueError:
        pass
    fuel = (row.get("fuelType") or "").strip()
    if fuel and fuel not in ("Regular", "Premium", "Midgrade"):
        parts.append(fuel)
    return ", ".join(p for p in parts if p) or "Standard"


def load_epa(path=None):
    """{(make_lower, year): {model: [{label, mpg}]}} from vehicles.csv (zip or plain)."""
    if path:
        raw = open(path, "rb").read()
    else:
        raw = get(EPA_ZIP)
    if raw[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            name = next(n for n in z.namelist() if n.lower().endswith(".csv"))
            raw = z.read(name)
    text = raw.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    need = {"year", "make", "model", "comb08", "trany"}
    if not reader.fieldnames or not need.issubset(reader.fieldnames):
        # fueleconomy.gov answers 200 with an HTML "down for maintenance" page when it's down.
        raise ValueError(f"EPA file doesn't look like vehicles.csv (columns: {(reader.fieldnames or [])[:8]})")
    out = {}
    for row in reader:
        try:
            year = int(row["year"])
            mpg = float(row["comb08"])
        except (ValueError, TypeError):
            continue
        if mpg <= 0:
            continue
        model = row["model"].strip()
        bucket = out.setdefault((row["make"].strip().lower(), year), {}).setdefault(model, [])
        v = {"label": epa_label(row), "mpg": round(mpg, 1)}
        if v not in bucket:
            bucket.append(v)
    for models in out.values():
        for vs in models.values():
            vs.sort(key=lambda v: (v["label"], v["mpg"]))
    return out


# ---------- Transport Canada via vPIC ----------

def canadian_specs(make, year):
    """[{label, lb}] for every version of [make] in [year], or raises on network failure."""
    q = urllib.parse.urlencode({"Year": year, "Make": make, "Model": "", "units": "Metric", "format": "json"})
    js = json.loads(get(f"{VPIC}?{q}", timeout=60))
    out = []
    for r in js.get("Results") or []:
        specs = r.get("Specs")
        pairs = [(s.get("Name", ""), s.get("Value", "")) for s in specs] if isinstance(specs, list) else list(r.items())
        f = {str(k).upper(): str(v).strip() for k, v in pairs if k and v}
        try:
            kg = float(f.get("CW", "").replace(",", ""))
        except ValueError:
            continue
        lb = round(kg * LB_PER_KG)
        if not 800 <= lb <= 20000:
            continue
        v = {"label": f.get("MODEL") or make, "lb": lb}
        if v not in out:
            out.append(v)
    return sorted(out, key=lambda v: (v["label"], v["lb"]))


# ---------- hand-entered ----------

def load_manual():
    """{(make_lower, year): [{model, variant?, tankGal?, gvwrLb?, source}]}"""
    out = {}
    path = os.path.join(ROOT, "manual", "specs.csv")
    with open(path, newline="", encoding="utf-8") as f:
        for n, row in enumerate(csv.DictReader(f), start=2):
            try:
                y0 = int(row["year_from"])
                y1 = int(row.get("year_to") or y0)
            except (ValueError, TypeError):
                sys.exit(f"manual/specs.csv line {n}: year_from/year_to must be years")
            spec = {"model": row["model"].strip()}
            if (row.get("variant") or "").strip():
                spec["variant"] = row["variant"].strip()
            for col, key in (("tank_gal", "tankGal"), ("gvwr_lb", "gvwrLb")):
                val = (row.get(col) or "").strip()
                if val:
                    try:
                        spec[key] = float(val) if key == "tankGal" else int(float(val))
                    except ValueError:
                        sys.exit(f"manual/specs.csv line {n}: {col} must be a number")
            if (row.get("source") or "").strip():
                spec["source"] = row["source"].strip()
            if "tankGal" not in spec and "gvwrLb" not in spec:
                continue
            for y in range(y0, y1 + 1):
                out.setdefault((row["make"].strip().lower(), y), []).append(spec)
    return out


# ---------- assemble ----------

def previous(make):
    try:
        with open(os.path.join(DATA, f"{slug(make)}.json"), encoding="utf-8") as f:
            return json.load(f).get("years", {})
    except (OSError, ValueError):
        return {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--makes", help="comma-separated subset of makes.json")
    ap.add_argument("--years", help="range like 2005-2007 (default: first_year to next year)")
    ap.add_argument("--epa-csv", help="use a local vehicles.csv or vehicles.csv.zip instead of downloading")
    ap.add_argument("--skip-canada", action="store_true", help="keep the curb weights already in data/")
    a = ap.parse_args()

    cfg = json.load(open(os.path.join(ROOT, "makes.json"), encoding="utf-8"))
    makes = cfg["makes"]
    if a.makes:
        want = {m.strip().lower() for m in a.makes.split(",")}
        makes = [m for m in makes if m.lower() in want]
    this_year = dt.date.today().year
    y0, y1 = cfg.get("first_year", 1981), this_year + 1
    if a.years:
        y0, y1 = (int(x) for x in a.years.split("-"))

    notes = []
    try:
        epa = load_epa(a.epa_csv)
        epa_ok = True
    except Exception as e:
        epa, epa_ok = {}, False
        notes.append(f"EPA download failed, kept previous mpg: {e}")
    manual = load_manual()

    os.makedirs(DATA, exist_ok=True)
    index = []
    for make in makes:
        old = previous(make)
        years = {}
        canada_fail = 0
        for year in range(y0, y1 + 1):
            ys = str(year)
            prev = old.get(ys, {})
            entry = {}
            mpg = epa.get((make.lower(), year)) if epa_ok else prev.get("mpg")
            if mpg:
                entry["mpg"] = mpg
            if a.skip_canada:
                curb = prev.get("curb")
            else:
                try:
                    curb = canadian_specs(make, year)
                    time.sleep(0.2)  # be gentle with vPIC
                except Exception:
                    curb = prev.get("curb")
                    canada_fail += 1
            if curb:
                entry["curb"] = curb
            specs = manual.get((make.lower(), year))
            if specs:
                entry["specs"] = specs
            if entry:
                years[ys] = entry
        # Keep years outside the range asked for (a partial run must not drop them).
        for ys, entry in old.items():
            if not (y0 <= int(ys) <= y1):
                years[ys] = entry
        if canada_fail:
            notes.append(f"{make}: {canada_fail} Canadian spec lookups failed, kept previous")
        years = dict(sorted(years.items(), key=lambda kv: int(kv[0])))
        doc = {"schema": SCHEMA, "make": make, "years": years}
        path = os.path.join(DATA, f"{slug(make)}.json")
        body = json.dumps(doc, separators=(",", ":"), ensure_ascii=False, sort_keys=False)
        with open(path, "w", encoding="utf-8") as f:
            f.write(body + "\n")
        index.append({"make": make, "file": f"{slug(make)}.json", "bytes": len(body.encode()), "years": len(years)})
        print(f"{make}: {len(years)} years, {len(body)//1024} KB", flush=True)

    # Merge into the existing index so a partial run keeps the other makes.
    idx_path = os.path.join(DATA, "index.json")
    try:
        old_idx = {m["make"]: m for m in json.load(open(idx_path, encoding="utf-8")).get("makes", [])}
    except (OSError, ValueError):
        old_idx = {}
    for m in index:
        old_idx[m["make"]] = m
    with open(idx_path, "w", encoding="utf-8") as f:
        json.dump({
            "schema": SCHEMA,
            "updated": dt.date.today().isoformat(),
            "sources": {
                "mpg": "US EPA / DOE fueleconomy.gov vehicles.csv (comb08), public domain",
                "curb": "Transport Canada Canadian Vehicle Specifications via NHTSA vPIC (CW, kg to lb)",
                "specs": "Hand-entered in manual/specs.csv",
            },
            "makes": sorted(old_idx.values(), key=lambda m: m["make"]),
        }, f, indent=1, ensure_ascii=False)
        f.write("\n")
    for n in notes:
        print("NOTE:", n, flush=True)
    if not epa_ok and not any(old for old in (previous(m) for m in makes)):
        sys.exit("No EPA data and nothing published before; try again later.")


if __name__ == "__main__":
    main()
