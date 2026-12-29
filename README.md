# Delhi traffic jams

Made by Lok Shastra India. Shows where Delhi is jammed right now, on any past date since checks began, and at any hour of any day of the week, for the whole city or for your own route. It is worked out from the live positions of the city's buses.

**Website: https://lokshastraindia.github.io/delhi-traffic-jams/**

## How it works

About every 30 minutes, a [job on GitHub](.github/workflows/hourly.yml) watches about 6,000 buses for 10 minutes. A stretch of road counts as jammed when at least 3 buses crawl along 150 m or more of it at 8 km/h or slower. The job then saves the jams and updates the website.

It can only see roads that buses use. Buses waiting near a bus station can look like a jam, so those are marked. These are estimates, not official traffic data, and they haven't been checked against conditions on the ground.

Place names are searched inside the page. When someone checks a route, its two ends are sent to the free OSRM routing servers run by FOSSGIS, or to the OSRM project's own server if that one doesn't answer. Nothing else is sent.

## Files

| File | What it holds |
|---|---|
| `output/history/` | Every jam found, one file a day, with its road, speed, length and GPS coordinates |
| `output/checks.csv` | One line for each check |
| [Releases](../../releases) | The speed measured on every piece of road, one file for each check, grouped by week |
| `bus_jams.py` | Runs a check |
| `bus_map.py` | Turns the saved jams into the website's data |
| `web/` | The website. `places.json` lists places to search for, and `cover.json` the roads that buses regularly cover |
| `config.json` | Settings, such as the speed that counts as a jam |
| `hourly.py` | Runs the check hourly on a Mac instead |

Times are Indian Standard Time.

To run the tests: `python3 -m unittest` and `node --test`.

## Run your own

Get a free key from Delhi Transport Stack (delhi.transportstack.in) and save it as a repository secret named `DELHI_KEY`. In Settings → Pages, set the source to GitHub Actions. In Settings → Environments, add an environment named `pause` with a wait timer of 18 minutes. Then run "Traffic check" from the Actions tab. Each check starts the next one after the pause.

To stop the checks, open "Traffic check" in the Actions tab and choose Disable workflow. To start them again, enable it and run it once.

## Credits

- Bus positions: Delhi Transport Stack (delhi.transportstack.in), Transport Department, GNCTD. The jams are calculated from the bus positions; they are not an official product.
- Roads and place names, including `roads.json` and `web/places.json`: © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), available under the Open Database License.
- Routes: [OSRM](https://project-osrm.org) by [FOSSGIS](https://routing.openstreetmap.de/about.html).
- Map background: [OpenFreeMap](https://openfreemap.org), © [OpenMapTiles](https://openmaptiles.org).
