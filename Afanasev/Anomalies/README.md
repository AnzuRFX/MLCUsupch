Установка пакетов:
```sh
uv add pandas numpy pyarrow astropy "pyvo>=1.7" requests tqdm matplotlib
```

Запуск проверки:
```sh
uv run python analyze_catalogs.py --catalog both --gaia-url https://gaia.ari.uni-heidelberg.de/tap --batch-size 1000 --reference supercosmos --output validation_results/mirror_ari
```
Может понадобиться использовать другое зеркало.