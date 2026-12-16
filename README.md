# Truck Alerts vehicle data

Small JSON files the Truck Alerts Android app uses: EPA fuel economy, curb weights, hand-entered
fuel tank sizes and GVWR, and known part failures (the Service tab's "Known potential failures" banner). One file per make, in `data/`:

    https://raw.githubusercontent.com/WheelMonk/truck-alerts-vehicles/main/data/toyota.json

The app downloads only from here, so setup still works when the government sites are down.

## How it's built

The **Vehicle data** workflow runs on the 3rd of each month (or Actions → Vehicle data → Run workflow)
and commits any changes to `data/`:

| Field | Source |
|---|---|
| `mpg` | US EPA / DOE [fueleconomy.gov](https://www.fueleconomy.gov/feg/download.shtml) `vehicles.csv`, combined mpg (`comb08`) |
| `curb` | Transport Canada's Canadian Vehicle Specifications, via [NHTSA vPIC](https://vpic.nhtsa.dot.gov/api/), curb weight (kg → lb) |
| `specs` | Typed by hand in [`manual/specs.csv`](manual/specs.csv): fuel tank (gal) and GVWR (lb) |
| `failures` | Typed by hand in [`manual/failures.csv`](manual/failures.csv) from web searches: known common part failures, most common first |
| `complaints` | NHTSA owner complaints ([`FLAT_CMPL.zip`](https://static.nhtsa.gov/odi/ffdd/cmpl/CMPL.txt)): the 5 parts with the most complaints per model and year (3 or more each) |

If a source is down, the previous values are kept. Makes are listed in `makes.json`.

## Adding a tank size or GVWR

Add a line to `manual/specs.csv` (edit it right on GitHub). `variant` is optional text such as
`Double Cab 4WD` when versions differ; leave `tank_gal` or `gvwr_lb` blank if unknown. Saving the
file republishes the data within a couple of minutes.

    make,model,year_from,year_to,variant,tank_gal,gvwr_lb,source
    Toyota,Tacoma,2006,2006,,21.1,,2006 Tacoma owner's manual

## Adding known failures

Add lines to `manual/failures.csv`, most common first (the app shows the first 5 for a vehicle and
fills any gap with the NHTSA complaint counts). Keep `part` short; it goes in a one-line banner.

    make,model,year_from,year_to,part,note,source
    Toyota,Tacoma,2005,2010,Frame rust,"Frame rusts through, worst in salt states",web search: carcomplaints.com

## File format (`schema` 1)

```json
{"schema":1,"make":"Toyota","years":{"2006":{
  "mpg":{"Tacoma 4WD":[{"label":"Auto 5-spd, 6 cyl, 4.0 L","mpg":18.0}]},
  "curb":[{"label":"TACOMA DOUBLE P/U EXT CAB L/BOX 4WD (AUTO)","lb":4129}],
  "specs":[{"model":"Tacoma","tankGal":21.1,"source":"..."}],
  "failures":[{"model":"Tacoma","part":"Frame rust","note":"...","source":"..."}],
  "complaints":{"TACOMA":[{"part":"Frame and members (structure)","count":212}]}}}}
```

Older app versions ignore `failures` and `complaints`, so the schema stays 1.

EPA and NHTSA data are US government works in the public domain. Transport Canada's specifications
are published under the Open Government Licence – Canada.
