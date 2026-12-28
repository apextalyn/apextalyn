# apextalyn GitHub profile

GitHub displays [README.md](README.md) as the account profile. See
[MAINTAINING.md](MAINTAINING.md) for editing, previews, metric definitions, and asset credits.

- Edit [profile.json](profile.json) for project order, copy, and image descriptions.
  Keep logo exports in [assets/source/](assets/source/).
- [scripts/collect.py](scripts/collect.py) fetches public GitHub data and defines the
  validators that [scripts/render.py](scripts/render.py) reuses to build the README and SVGs.
- Use `python -B scripts/refresh.py --render` to rebuild from [data/public.json](data/public.json).
  Reserve `--refresh` for intentional data updates. Never hand-edit the snapshot,
  README, or [generated cards](assets/generated/). Keep compact and reduced-motion variants.
- Inspect any leftover `.refresh-*/` directory before cleanup. It may hold recovery files.
- If generated paths or ownership checks change, update [scripts/refresh.py](scripts/refresh.py)
  and the independent publish checks in [refresh.yml](.github/workflows/refresh.yml) together.

Run the [offline CI checks](.github/workflows/check.yml) from the root with Python 3.11 or later.

```sh
python -B -m unittest discover -s tests
python -B scripts/refresh.py --check
```
