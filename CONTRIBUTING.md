# Paste catalog contributions

The shared catalog is `paste_profiles.json`. Each record describes a manufacturer’s exact part number, its solder alloy, a public source, and a board-temperature curve. A manufacturer graph can be represented by a small number of approximate waypoints. Describe approximations in `summary` and link to the relevant datasheet page.

Add only data you have permission to share. Cite public manufacturer documents, identify the temperature and time units, and use original descriptions. Identify curves constructed from a supplier’s process window as examples in `summary`. A board trace from a particular oven or assembly belongs in a lab record with its measurement conditions. The project’s MIT license covers original software and prose. Manufacturer references carry the applicable rights of their owners.

## JSON record

```json
{
  "maker": "Example manufacturer",
  "part": "EXAMPLE-001",
  "alloy": "Example alloy",
  "source": "https://example.com/datasheet.pdf#page=2",
  "summary": "Approximate waypoints from the manufacturer graph.",
  "curve": [[0, 25], [90, 150], [180, 175]],
  "aliases": ["Optional package SKU"]
}
```

Each pair is `[elapsed_seconds, board_temperature_celsius]`. When the source defines a reflow threshold, include `threshold_c`. Different alloys or flux formulations can have different curves, even under the same brand.

## CSV for personal imports

With a two-column CSV such as `elapsed_s,temperature_c`, ReflowDeck prompts for the paste identity. Curve files exported by ReflowDeck use `board_temperature_c`, which the importer also accepts. To import several pastes together, repeat the maker and part number on every row.

```csv
maker,part,alloy,source,elapsed_s,temperature_c,threshold_c,summary
Example manufacturer,EXAMPLE-001,Example alloy,,0,25,,Example curve
Example manufacturer,EXAMPLE-001,Example alloy,,90,150,,
Example manufacturer,EXAMPLE-001,Example alloy,,180,175,,
```

Tabs and semicolons are accepted alongside commas. Metadata can appear on one row for each paste. Each curve requires at least two unique elapsed times. A later import for the same maker and part number replaces that entry in your personal library. Personal imports use a local SQLite database. Set `REFLOWDECK_DATA_DIR` to supply a lab-specific location. Contribution changes go into the shared JSON separately.

Run the catalog, model and stop-sequence tests from the repository root.

```text
python -m unittest discover -s tests
```
