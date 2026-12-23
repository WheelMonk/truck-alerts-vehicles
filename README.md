# Truck Alerts vehicle data

Small JSON files the Truck Alerts Android app uses: EPA fuel economy and fuel type (Gas, Diesel or Electric), curb weights, hand-entered
fuel tank sizes and GVWR, and known part failures (the Service tab's "Known potential failures" banner). One file per make, in `data/`:

    https://raw.githubusercontent.com/WheelMonk/truck-alerts-vehicles/main/data/toyota.json

Plain-text fact sheets for the app's chatbot are in `facts/` (see below).

The app downloads only from here, so setup still works when the government sites are down.

## How it's built

The **Vehicle data** workflow runs on the 3rd of each month (or Actions → Vehicle data → Run workflow)
and commits any changes to `data/`:

| Field | Source |
|---|---|
| `mpg` | US EPA / DOE [fueleconomy.gov](https://www.fueleconomy.gov/feg/download.shtml) `vehicles.csv`, combined mpg (`comb08`) |
| `fuel` (in each `mpg` version) | Same EPA file, primary fuel (`fuelType1`): `Gas`, `Diesel` or `Electric`. Flex-fuel and plug-in hybrids are `Gas`; natural gas and hydrogen versions have no `fuel` |
| `class` (in each `mpg` version) | Same EPA file, size class (`VClass`) as EPA writes it, such as `Small Pickup Trucks 4WD`. The app uses it to tell cars, trucks, SUVs and vans apart |
| `curb` | Transport Canada's Canadian Vehicle Specifications, via [NHTSA vPIC](https://vpic.nhtsa.dot.gov/api/), curb weight (kg → lb) |
| `specs` | Typed by hand in [`manual/specs.csv`](manual/specs.csv): fuel tank (gal), GVWR (lb) and fuel (`Gas`/`Diesel`/`Electric`) |
| `oil` | Typed by hand in [`manual/oil.csv`](manual/oil.csv), mostly from the makers' own charts: engine oil grade and capacity per engine |
| `redline` | Typed by hand in [`manual/redline.csv`](manual/redline.csv), mostly from the makers' spec sheets: redline (or maximum engine speed) per engine |
| `tires` | Typed by hand in [`manual/tires.csv`](manual/tires.csv), mostly from the makers' spec sheets and brochures: factory tire sizes per trim |
| `failures` | Typed by hand in [`manual/failures.csv`](manual/failures.csv) from web searches: known common part failures, most common first |
| `complaints` | NHTSA owner complaints ([`FLAT_CMPL.zip`](https://static.nhtsa.gov/odi/ffdd/cmpl/CMPL.txt)): the 5 parts with the most complaints per model and year (3 or more each) |

If a source is down, the previous values are kept. Makes are listed in `makes.json`.

## Adding a tank size, GVWR or fuel type

Add a line to `manual/specs.csv` (edit it right on GitHub). `variant` is optional text such as
`Double Cab 4WD` when versions differ; leave `tank_gal`, `gvwr_lb` or `fuel` blank if unknown.
`fuel` is `Gas`, `Diesel` or `Electric`; use it for trucks EPA doesn't rate, such as heavy-duty pickups over
8,500 lb GVWR (F-250, Ram 2500 and up), since everything else gets its fuel from EPA. Saving the
file republishes the data within a couple of minutes.

    make,model,year_from,year_to,variant,tank_gal,gvwr_lb,fuel,source
    Toyota,Tacoma,2006,2006,,21.1,,,2006 Tacoma owner's manual
    Ford,F-250,2017,2022,6.7 L Power Stroke,,,Diesel,<where you checked it>

## Adding engine oil

`manual/oil.csv` has the oil grade and capacity (US quarts, with a new filter), one line per engine:

    make,model,year_from,year_to,engine,liters,fuel,turbo,drive,variant,grade,quarts,spec,source

- `year_from` to `year_to` covers only years the source lists. Don't stretch it.
- `turbo` (`yes`/`no`), `drive` (`2WD`/`4WD`) and `variant` tell apart versions that take a different oil or amount.
- `grade` is what the maker lists, like `5W-30` or `5W-20 or 0W-20`. `spec` is the approval to look for, like `dexos1`.
- Leave a line out if the source isn't clear. The app then asks the driver instead of guessing.

Sources so far: GM TechLink's yearly oil capacity charts (2019-2026), Ford's Motorcraft oil chart version 18
(2014-2023), Toyota and Lexus oil bulletins filed with NHTSA (2010-2015), and a few single-year lookups.
The build stops on a line that looks wrong.

## Adding a redline

`manual/redline.csv` has the redline in rpm, one line per engine. The app's RPM bubble flashes red at it:

    make,model,year_from,year_to,engine,liters,fuel,turbo,drive,variant,rpm,source

- Use the maker's redline or maximum engine speed, never the rpm of peak power.
- A year range may span years between two spec sheets that give the same figure for the same engine. Don't stretch it past them.
- `turbo` is `yes` for a supercharged engine too. `variant` tells apart versions of one engine with a different redline.
- Leave a line out if the source isn't clear. The app then asks the driver to read it off the tachometer.

Sources so far: Stellantis (Chrysler, Dodge, Jeep, Ram), Honda, Acura and Mazda spec sheets, a 2014 Silverado spec sheet
and GM Powered Solutions for GM trucks, and Wikipedia's engine pages for other GM, BMW, Nissan, Infiniti, Ford and Subaru
engines. The source of each line is in the file. The build stops on a line that looks wrong.

## Adding a factory tire size

`manual/tires.csv` has the tire sizes a vehicle left the factory with, one line per size. The app fills in "Original (OEM) size" from it:

    make,model,year_from,year_to,trims,drive,variant,size,optional,source
    Toyota,Tacoma,2021,2023,TRD Sport,,,265/65R17,,Toyota Tacoma brochures (2021 and 2023)

- `trims` is a list with semicolons, spelled as the maker does (`EX; EX-L`). Leave it blank if the source doesn't say which trims get the size.
- `drive` is `2WD` or `4WD` when only that version gets it. `optional` is `yes` for a size that cost extra.
- `variant` is for anything else that decides it, like `Crew Cab` or `Sedan`. **The app never fills in a standard size that has a variant by itself**; it lets the driver pick. So also use it when the source covers only one body style.
- Enter every size the source lists for the model. When only one is there, the app takes it as the size every trim has.
- `size` has no `P` in front and no load or speed rating: `265/70R16`, not `P265/70R16 111T`. Keep `LT`.
- Leave out cars with different sizes front and rear.
- A year range may span years between two sheets that agree. Don't stretch it past them.

Sources so far: spec sheets, brochures and press kits from Toyota, Honda, Ford, Subaru, Mazda, Nissan, Kia and Ram, and Audi and
Volkswagen charts filed with NHTSA. Tire sellers' lookup sites aren't used in bulk, because their terms don't allow copying (iSeeCars, for one).
The build stops on a line that looks wrong.

## Adding known failures

Add lines to `manual/failures.csv`, most common first (the app shows the first 5 for a vehicle and
fills any gap with the NHTSA complaint counts). Keep `part` short; it goes in a one-line banner.

    make,model,year_from,year_to,part,note,source
    Toyota,Tacoma,2005,2010,Frame rust,"Frame rusts through, worst in salt states",web search: carcomplaints.com

## Chatbot fact sheets (`facts/`)

One small plain-text sheet per make and model for the app's chatbot, plus general guidance:

    https://raw.githubusercontent.com/WheelMonk/truck-alerts-vehicles/main/facts/index.json
    https://raw.githubusercontent.com/WheelMonk/truck-alerts-vehicles/main/facts/toyota/tacoma.txt
    https://raw.githubusercontent.com/WheelMonk/truck-alerts-vehicles/main/facts/general.txt

Sheets are named by NHTSA vPIC model names, the same names as the app's model dropdown, and
`facts/index.json` lists each one with its file, size and model years. Each sheet has:

* **Specifications** from [`manual/facts.csv`](manual/facts.csv): short Q&A entries (fluids and
  capacities, torque, tire pressures, service intervals), each with its source and the model years
  it was checked for.
* **By model year**: fuel (Gas/Diesel/Electric), EPA mpg, curb weight, fuel tank, GVWR, known problems and the most-reported
  NHTSA complaints, from `data/`.

`facts/general.txt` is [`manual/general.md`](manual/general.md): warning lights, checking fluids,
changing a tire, jump-starting and similar, written for this app (not taken from any manual).

Only facts go in the sheets. Manual text and pictures are copyrighted, so nothing is copied or
reworded from them; facts such as capacities, specs and intervals are fine. Owner's manuals and
free public lookups are the sources, never paid service manuals.

### Adding a fact

Add a line to `manual/facts.csv` (edit it right on GitHub). Use the model years you actually checked;
`variant` is optional text such as `4.0 L V6`. Saving the file republishes the sheets in a couple of
minutes.

    make,model,year_from,year_to,variant,topic,question,answer,source
    Toyota,Tacoma,2006,2006,,lug_nuts,What is the lug nut torque?,85 ft-lb (113 N-m).,2006 Tacoma owner's manual

### When a model's data lands on the wrong sheet (or none)

EPA, Transport Canada and NHTSA name models their own way. Most names are matched to the vPIC
model they start with ("F150 Pickup 4WD" is F-150), but badge-style names need a rule in
[`manual/aliases.csv`](manual/aliases.csv): a Python regular expression, matched from the start of
the name and ignoring case, and the vPIC model it belongs to (`\1` brings in a captured group).
Rules are tried in file order, before the prefix match. Put a pattern in quotes if it has a comma.

    make,pattern,model,note
    Mercedes-Benz,(?:AMG\s*)?(GLE|GLC|C|E|S)\s?-?\d,\1-Class,C300 4matic is the C-Class
    Mazda,B ?\d{4},B-Series,"B2300, B4000 pickups"

## File format (`schema` 1)

```json
{"schema":1,"make":"Toyota","years":{"2006":{
  "mpg":{"Tacoma 4WD":[{"label":"Auto 5-spd, 6 cyl, 4.0 L","mpg":18.0,"fuel":"Gas"}]},
  "curb":[{"label":"TACOMA DOUBLE P/U EXT CAB L/BOX 4WD (AUTO)","lb":4129}],
  "specs":[{"model":"Tacoma","tankGal":21.1,"source":"..."}],
  "failures":[{"model":"Tacoma","part":"Frame rust","note":"...","source":"..."}],
  "complaints":{"TACOMA":[{"part":"Frame and members (structure)","count":212}]}}}}
```

Older app versions ignore `fuel`, `failures` and `complaints`, so the schema stays 1.

EPA and NHTSA data are US government works in the public domain. Transport Canada's specifications
are published under the Open Government Licence – Canada.
