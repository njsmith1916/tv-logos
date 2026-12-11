# TV Channel Logos

A collection of TV channel logos sourced from [Wikimedia Commons](https://commons.wikimedia.org/).

## Disclaimer

All logos are trademarks and/or copyrighted works of their respective owners. They are
included here for identification purposes only, with no claim of ownership and no
endorsement implied. Per-file license and source info is in [`logos.json`](logos.json)
and [`channels.csv`](channels.csv).

**Takedown requests:** open an issue or email njustinsmith1916@gmail.com and the file will be removed promptly.

## Layout

- `logos/` - the logo files, named by slug (e.g. `cnn.svg`)
- `channels.csv` - manifest: channel, Commons file, license, attribution, source link
- `logos.json` - generated index
- `fetch_logos.py` - search/download tool

## Rebuilding

    pip install requests
    # edit USER_AGENT at the top of fetch_logos.py first
    python fetch_logos.py search
    # review channels.csv + candidates.json, set status=approved on good rows
    python fetch_logos.py download
    python fetch_logos.py index
