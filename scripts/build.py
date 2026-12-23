#!/usr/bin/env python3
"""Builds data/<make>.json for the Truck Alerts app from public US and Canadian government data.

Sources (all public domain or government open data):
  * EPA / DOE fueleconomy.gov bulk file vehicles.csv: combined mpg (comb08), fuel type
    (fuelType1: Gas, Diesel or Electric) and size class (VClass) per version.
  * Transport Canada's Canadian Vehicle Specifications, served by NHTSA vPIC: curb weight (CW, kg).
  * manual/specs.csv in this repo: fuel tank size, GVWR and fuel type typed in by hand.
  * manual/failures.csv in this repo: known common part failures, typed in by hand from web searches.
  * manual/oil.csv in this repo: engine oil grade and capacity per engine, from the makers' own charts.
  * manual/redline.csv in this repo: redline (maximum engine speed) per engine, mostly from makers' spec sheets.
  * manual/tires.csv in this repo: factory tire sizes per trim, mostly from makers' spec sheets and brochures.
  * NHTSA's owner complaints flat file (FLAT_CMPL.zip): complaint counts per component, the
    fallback for vehicles without hand-entered failures.

If a source can't be reached, the values already in data/ are kept, so an outage never
empties the published files. Standard library only.

Usage: python3 scripts/build.py [--makes Toyota,Ford] [--years 2005-2007] [--epa-csv path]
                                [--complaints-file path] [--skip-canada] [--skip-complaints]
"""
import argparse
import csv
import datetime as dt
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
EPA_ZIP = "https://www.fueleconomy.gov/feg/epadata/vehicles.csv.zip"
# When fueleconomy.gov is down (it answers with a "down for maintenance" page), the Internet
# Archive's saved copies of the same file are used, newest first.
ARCHIVE_CDX = ("https://web.archive.org/cdx/search/cdx?url=fueleconomy.gov/feg/epadata/vehicles.csv.zip"
               "&output=json&fl=timestamp,statuscode&filter=statuscode:200&limit=-6")
ARCHIVE_RAW = "https://web.archive.org/web/{ts}id_/https://www.fueleconomy.gov/feg/epadata/vehicles.csv.zip"
VPIC = "https://vpic.nhtsa.dot.gov/api/vehicles/GetCanadianVehicleSpecifications/"
NHTSA_CMPL_ZIP = "https://static.nhtsa.gov/odi/ffdd/cmpl/FLAT_CMPL.zip"
UA = "TruckAlertsVehicleData/1.0 (+https://github.com/WheelMonk/truck-alerts-vehicles)"
LB_PER_KG = 2.2046226
SCHEMA = 1
FUELS = {"gas": "Gas", "diesel": "Diesel", "electric": "Electric"}  # allowed values of manual/specs.csv's fuel column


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


def download(url, tries=4, timeout=300):
    """Streams a large file to a temp file and returns its path (the caller deletes it)."""
    last = None
    for i in range(tries):
        fd, path = tempfile.mkstemp(suffix=".download")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r, os.fdopen(fd, "wb") as f:
                shutil.copyfileobj(r, f, 1 << 20)
            return path
        except Exception as e:
            last = e
            os.unlink(path)
            time.sleep(10 * (i + 1))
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


def fuel_kind(row):
    """'Gas', 'Diesel' or 'Electric' from vehicles.csv's primary fuel (fuelType1), or None for
    natural gas and hydrogen vehicles. Flex-fuel and plug-in hybrids burn gasoline, so they're Gas."""
    f = ((row.get("fuelType1") or row.get("fuelType") or "").strip()).lower()
    if "diesel" in f:
        return "Diesel"
    if "gasoline" in f or f in ("regular", "premium", "midgrade"):
        return "Gas"
    if f == "electricity":
        return "Electric"
    return None


def load_epa(path=None):
    """{(make_lower, year): {model: [{label, mpg, fuel?, class?}]}} from vehicles.csv (zip or plain).

    Without [path], downloads from fueleconomy.gov, then falls back to the Internet Archive's copies.
    """
    if path:
        return parse_epa(open(path, "rb").read())
    errors = []
    try:
        return parse_epa(get(EPA_ZIP))
    except Exception as e:
        errors.append(f"fueleconomy.gov: {e}")
    try:
        rows = json.loads(get(ARCHIVE_CDX, tries=2))
        stamps = [r[0] for r in rows[1:]][::-1]  # first row is the header; newest first
    except Exception as e:
        stamps = []
        errors.append(f"archive list: {e}")
    for ts in stamps:
        try:
            out = parse_epa(get(ARCHIVE_RAW.format(ts=ts), tries=2, timeout=300))
            print(f"EPA site unavailable; used the Internet Archive copy from {ts}")
            return out
        except Exception as e:
            errors.append(f"archive {ts}: {e}")
    raise ValueError("; ".join(errors) or "no EPA source")


def parse_epa(raw):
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
        fuel = fuel_kind(row)
        if fuel:
            v["fuel"] = fuel
        size = (row.get("VClass") or "").strip()
        if size:
            v["class"] = size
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


# ---------- NHTSA owner complaints ----------

# Field positions in NHTSA's tab-separated complaints file (static.nhtsa.gov/odi/ffdd/cmpl/CMPL.txt).
C_ODINO, C_MAKE, C_MODEL, C_YEAR, C_COMP, C_PROD = 1, 3, 4, 5, 11, 45
COMPLAINT_TOP = 5     # components kept per model and year
COMPLAINT_MIN = 3     # a component needs at least this many complaints to be listed
SKIP_COMPONENTS = {"UNKNOWN OR OTHER", ""}


def component_label(comp):
    """'POWER TRAIN:AUTOMATIC TRANSMISSION' -> 'Automatic transmission (power train)'."""
    parts = [p.strip() for p in comp.split(":") if p.strip()]
    if not parts:
        return ""
    last, first = parts[-1].capitalize(), parts[0].lower()
    return last if len(parts) == 1 or first == last.lower() else f"{last} ({first})"


def count_complaints(lines, makes, y0, y1):
    """{(make_lower, year): {MODEL: [{part, count}]}} from the complaints file's lines.

    A complaint (ODINO) can name several components; each counts once per component.
    Only vehicle complaints (product type V) for [makes] in [y0, y1] are counted.
    """
    seen = {}
    for line in lines:
        f = line.rstrip("\r\n").split("\t")
        if len(f) <= C_COMP:
            continue
        if len(f) > C_PROD and f[C_PROD].strip() not in ("V", ""):
            continue
        make = f[C_MAKE].strip().lower()
        if make not in makes:
            continue
        try:
            year = int(f[C_YEAR])
        except ValueError:
            continue
        if not y0 <= year <= y1:
            continue
        comp = f[C_COMP].strip().upper()
        model = f[C_MODEL].strip().upper()
        if comp in SKIP_COMPONENTS or not model:
            continue
        seen.setdefault((make, year, model, comp), set()).add(f[C_ODINO].strip())
    out = {}
    for (make, year, model, comp), ids in seen.items():
        if len(ids) >= COMPLAINT_MIN:
            out.setdefault((make, year), {}).setdefault(model, []).append((comp, len(ids)))
    for models in out.values():
        for model, comps in models.items():
            comps.sort(key=lambda c: (-c[1], c[0]))
            models[model] = [{"part": component_label(c), "count": n} for c, n in comps[:COMPLAINT_TOP]]
    return {k: dict(sorted(v.items())) for k, v in out.items()}


def load_complaints(makes, y0, y1, path=None):
    """Counts from a local FLAT_CMPL.zip / .txt, or downloads NHTSA's (large: hundreds of MB)."""
    tmp = None
    if not path:
        path = tmp = download(NHTSA_CMPL_ZIP)
    try:
        with open(path, "rb") as f:
            is_zip = f.read(2) == b"PK"
        if is_zip:
            with zipfile.ZipFile(path) as z:
                name = next(n for n in z.namelist() if n.lower().endswith(".txt"))
                with z.open(name) as raw:
                    out = count_complaints(io.TextIOWrapper(raw, encoding="latin-1", newline=""), makes, y0, y1)
        else:
            with open(path, encoding="latin-1", newline="") as f:
                out = count_complaints(f, makes, y0, y1)
    finally:
        if tmp:
            os.unlink(tmp)
    if not out:
        raise ValueError("no complaints counted; the file doesn't look like NHTSA's FLAT_CMPL")
    return out


# ---------- hand-entered ----------

def load_manual():
    """{(make_lower, year): [{model, variant?, tankGal?, gvwrLb?, fuel?, source}]}"""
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
            fuel = (row.get("fuel") or "").strip()
            if fuel:
                if fuel.lower() not in FUELS:
                    sys.exit(f"manual/specs.csv line {n}: fuel must be Gas, Diesel or Electric (or blank)")
                spec["fuel"] = FUELS[fuel.lower()]
            if (row.get("source") or "").strip():
                spec["source"] = row["source"].strip()
            if not {"tankGal", "gvwrLb", "fuel"} & spec.keys():
                continue
            for y in range(y0, y1 + 1):
                out.setdefault((row["make"].strip().lower(), y), []).append(spec)
    return out


def load_failures():
    """{(make_lower, year): [{model, part, note?, source}]} from manual/failures.csv, in file order."""
    out = {}
    path = os.path.join(ROOT, "manual", "failures.csv")
    if not os.path.exists(path):
        return out
    with open(path, newline="", encoding="utf-8") as f:
        for n, row in enumerate(csv.DictReader(f), start=2):
            try:
                y0 = int(row["year_from"])
                y1 = int(row.get("year_to") or y0)
            except (ValueError, TypeError):
                sys.exit(f"manual/failures.csv line {n}: year_from/year_to must be years")
            part = (row.get("part") or "").strip()
            if not part:
                sys.exit(f"manual/failures.csv line {n}: part is empty")
            item = {"model": row["model"].strip(), "part": part}
            if (row.get("note") or "").strip():
                item["note"] = row["note"].strip()
            if (row.get("source") or "").strip():
                item["source"] = row["source"].strip()
            for y in range(y0, y1 + 1):
                out.setdefault((row["make"].strip().lower(), y), []).append(item)
    return out


OIL_GRADE = re.compile(r"^\d{1,2}W-\d{2}( or \d{1,2}W-\d{2})?$")


def load_oil():
    """{(make_lower, year): [{model, engine, liters, diesel?, turbo?, drive?, variant?, grade, qt, spec?, source}]}
    from manual/oil.csv. A wrong oil figure can ruin an engine, so any odd-looking line stops the build."""
    out = {}
    path = os.path.join(ROOT, "manual", "oil.csv")
    if not os.path.exists(path):
        return out
    seen = set()
    with open(path, newline="", encoding="utf-8") as f:
        for n, row in enumerate(csv.DictReader(f), start=2):
            row = {k: (v or "").strip() for k, v in row.items()}

            def bad(why):
                sys.exit(f"manual/oil.csv line {n}: {why}")
            try:
                y0, y1 = int(row["year_from"]), int(row["year_to"] or row["year_from"])
                liters, qt = float(row["liters"]), float(row["quarts"])
            except ValueError:
                bad("year_from, year_to, liters and quarts must be numbers")
            if not (row["make"] and row["model"] and row["engine"] and row["source"]):
                bad("make, model, engine and source are all needed")
            if y1 < y0:
                bad("year_to is before year_from")
            if not 0.5 <= liters <= 10 or not 2 <= qt <= 20:
                bad("liters or quarts out of range")
            if not OIL_GRADE.match(row["grade"]):
                bad("grade must look like 5W-30 or 5W-20 or 0W-20")
            if row["fuel"] not in ("", "Gas", "Diesel") or row["turbo"] not in ("", "yes", "no") or row["drive"] not in ("", "2WD", "4WD"):
                bad("fuel is blank, Gas or Diesel; turbo is blank, yes or no; drive is blank, 2WD or 4WD")
            item = {"model": row["model"], "engine": row["engine"], "liters": liters}
            if row["fuel"] == "Diesel":
                item["diesel"] = True
            if row["turbo"]:
                item["turbo"] = row["turbo"] == "yes"
            for k in ("drive", "variant"):
                if row[k]:
                    item[k] = row[k]
            item["grade"], item["qt"] = row["grade"], qt
            if row["spec"]:
                item["spec"] = row["spec"]
            item["source"] = row["source"]
            for y in range(y0, y1 + 1):
                key = (row["make"].lower(), row["model"].lower(), y, row["engine"], row["drive"], row["variant"])
                if key in seen:
                    bad(f"{y} is already covered by another line for the same engine")
                seen.add(key)
                out.setdefault((row["make"].lower(), y), []).append(item)
    return out


def load_redline():
    """{(make_lower, year): [{model, engine, liters, diesel?, turbo?, drive?, variant?, rpm, source}]}
    from manual/redline.csv. An odd-looking line stops the build."""
    out = {}
    path = os.path.join(ROOT, "manual", "redline.csv")
    if not os.path.exists(path):
        return out
    seen = set()
    with open(path, newline="", encoding="utf-8") as f:
        for n, row in enumerate(csv.DictReader(f), start=2):
            row = {k: (v or "").strip() for k, v in row.items()}

            def bad(why):
                sys.exit(f"manual/redline.csv line {n}: {why}")
            try:
                y0, y1 = int(row["year_from"]), int(row["year_to"] or row["year_from"])
                liters, rpm = float(row["liters"]), int(row["rpm"])
            except ValueError:
                bad("year_from, year_to, liters and rpm must be numbers")
            if not (row["make"] and row["model"] and row["engine"] and row["source"]):
                bad("make, model, engine and source are all needed")
            if y1 < y0:
                bad("year_to is before year_from")
            if not 0.5 <= liters <= 10 or not 2500 <= rpm <= 10000:
                bad("liters or rpm out of range")
            if row["fuel"] not in ("", "Gas", "Diesel") or row["turbo"] not in ("", "yes", "no") or row["drive"] not in ("", "2WD", "4WD"):
                bad("fuel is blank, Gas or Diesel; turbo is blank, yes or no; drive is blank, 2WD or 4WD")
            item = {"model": row["model"], "engine": row["engine"], "liters": liters}
            if row["fuel"] == "Diesel":
                item["diesel"] = True
            if row["turbo"]:
                item["turbo"] = row["turbo"] == "yes"
            for k in ("drive", "variant"):
                if row[k]:
                    item[k] = row[k]
            item["rpm"], item["source"] = rpm, row["source"]
            for y in range(y0, y1 + 1):
                key = (row["make"].lower(), row["model"].lower(), y, row["engine"], row["drive"], row["variant"])
                if key in seen:
                    bad(f"{y} is already covered by another line for the same engine")
                seen.add(key)
                out.setdefault((row["make"].lower(), y), []).append(item)
    return out


TIRE_SIZE = re.compile(r"^(?:(?:LT)?\d{3}/\d{2}R\d{2}(?:\.5)?|\d{2}x\d{1,2}(?:\.\d{1,2})?R\d{2})$")


def load_tires():
    """{(make_lower, year): [{model, size, trims?, drive?, variant?, optional?, source}]} from manual/tires.csv.
    A wrong size skews the app's speed and mileage, so an odd-looking line stops the build."""
    out = {}
    path = os.path.join(ROOT, "manual", "tires.csv")
    if not os.path.exists(path):
        return out
    seen = set()
    with open(path, newline="", encoding="utf-8") as f:
        for n, row in enumerate(csv.DictReader(f), start=2):
            row = {k: (v or "").strip() for k, v in row.items()}

            def bad(why):
                sys.exit(f"manual/tires.csv line {n}: {why}")
            try:
                y0, y1 = int(row["year_from"]), int(row["year_to"] or row["year_from"])
            except ValueError:
                bad("year_from and year_to must be years")
            if not (row["make"] and row["model"] and row["source"]):
                bad("make, model and source are all needed")
            if y1 < y0:
                bad("year_to is before year_from")
            if not TIRE_SIZE.match(row["size"]):
                bad("size must look like 265/70R16, LT265/70R17 or 37x12.5R17")
            if row["drive"] not in ("", "2WD", "4WD") or row["optional"] not in ("", "yes"):
                bad("drive is blank, 2WD or 4WD; optional is blank or yes")
            trims = [t.strip() for t in row["trims"].split(";") if t.strip()]
            item = {"model": row["model"], "size": row["size"]}
            if trims:
                item["trims"] = trims
            for k in ("drive", "variant"):
                if row[k]:
                    item[k] = row[k]
            if row["optional"]:
                item["optional"] = True
            item["source"] = row["source"]
            for y in range(y0, y1 + 1):
                for t in trims or [""]:
                    key = (row["make"].lower(), row["model"].lower(), y, t.lower(), row["drive"], row["variant"], row["size"])
                    if key in seen:
                        bad(f"{y} {t} is already covered by another line with the same size")
                    seen.add(key)
                out.setdefault((row["make"].lower(), y), []).append(item)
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
    ap.add_argument("--complaints-file", help="use a local FLAT_CMPL.zip or its .txt instead of downloading")
    ap.add_argument("--skip-complaints", action="store_true", help="keep the complaint counts already in data/")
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
    failures = load_failures()
    oil = load_oil()
    redline = load_redline()
    tires = load_tires()
    complaints, complaints_ok = {}, False
    if not a.skip_complaints:
        try:
            complaints = load_complaints({m.lower() for m in makes}, y0, y1, a.complaints_file)
            complaints_ok = True
        except Exception as e:
            notes.append(f"NHTSA complaints failed, kept previous counts: {e}")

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
            oils = oil.get((make.lower(), year))
            if oils:
                entry["oil"] = oils
            redlines = redline.get((make.lower(), year))
            if redlines:
                entry["redline"] = redlines
            tire_sizes = tires.get((make.lower(), year))
            if tire_sizes:
                entry["tires"] = tire_sizes
            fails = failures.get((make.lower(), year))
            if fails:
                entry["failures"] = fails
            counts = complaints.get((make.lower(), year)) if complaints_ok else prev.get("complaints")
            if counts:
                entry["complaints"] = counts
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
                "mpg": "US EPA / DOE fueleconomy.gov vehicles.csv (comb08; fuel from fuelType1; class from VClass), public domain",
                "curb": "Transport Canada Canadian Vehicle Specifications via NHTSA vPIC (CW, kg to lb)",
                "specs": "Hand-entered in manual/specs.csv",
                "oil": "Hand-entered in manual/oil.csv, mostly from the makers' own charts (source listed per line)",
                "redline": "Hand-entered in manual/redline.csv, mostly from makers' spec sheets (source listed per line)",
                "tires": "Hand-entered in manual/tires.csv, mostly from makers' spec sheets and brochures (source listed per line)",
                "failures": "Hand-entered in manual/failures.csv from web searches (sources listed per line)",
                "complaints": "NHTSA Office of Defects Investigation owner complaints flat file, public domain",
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
