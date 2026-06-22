#!/usr/bin/env bash
# Run this ONCE before your interview to set up a venv and install dependencies.
set -euo pipefail

PY="${PYTHON:-python3}"
echo "python: $($PY --version)"

if [ ! -d .venv ]; then
  $PY -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
python -c "import main"  # smoke import
echo
echo "✓ Setup complete. On interview day:"
echo "    source .venv/bin/activate"
echo "    python main.py"
echo "API will listen on http://localhost:8000"
