#!/usr/bin/env bash
# Собирает .venv из requirements.txt. Python 3.12 скачивает uv, если его нет.
# В requirements.txt есть pyarrow: через него pandas читает и пишет parquet.
set -euo pipefail

cd "$(dirname "$0")/.."

if ! command -v uv >/dev/null 2>&1; then
  if [[ -x "${HOME}/.local/bin/uv" ]]; then
    export PATH="${HOME}/.local/bin:${PATH}"
  else
    echo "Ставлю uv..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="${HOME}/.local/bin:${PATH}"
  fi
fi

uv python install 3.12
uv venv .venv --python 3.12
uv pip install -r requirements.txt --python .venv

echo
echo "Окружение готово. Активация:"
echo "  source .venv/bin/activate"
