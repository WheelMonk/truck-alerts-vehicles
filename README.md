# Truck Alerts vehicle data

Small JSON files the Truck Alerts Android app uses during setup: EPA fuel economy, curb weights,
and hand-entered fuel tank sizes and GVWR. One file per make, in `data/`:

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

If a source is down, the previous values are kept. Makes are listed in `makes.json`.

## Adding a tank size or GVWR

Add a line to `manual/specs.csv` (edit it right on GitHub). `variant` is optional text such as
`Double Cab 4WD` when versions differ; leave `tank_gal` or `gvwr_lb` blank if unknown. Saving the
file republishes the data within a couple of minutes.

    make,model,year_from,year_to,variant,tank_gal,gvwr_lb,source
    Toyota,Tacoma,2006,2006,,21.1,,2006 Tacoma owner's manual

## File format (`schema` 1)

```json
{"schema":1,"make":"Toyota","years":{"2006":{
  "mpg":{"Tacoma 4WD":[{"label":"Auto 5-spd, 6 cyl, 4.0 L","mpg":18.0}]},
  "curb":[{"label":"TACOMA DOUBLE P/U EXT CAB L/BOX 4WD (AUTO)","lb":4129}],
  "specs":[{"model":"Tacoma","tankGal":21.1,"source":"..."}]}}}
```

EPA and NHTSA data are US government works in the public domain. Transport Canada's specifications
are published under the Open Government Licence – Canada.
