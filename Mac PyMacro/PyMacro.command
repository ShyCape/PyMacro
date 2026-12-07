#!/bin/bash
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR" || exit 1

VENV_DIR="$SCRIPT_DIR/.venv"
VENV_PY="$VENV_DIR/bin/python3"

if [ ! -x "$VENV_PY" ]; then
    echo "Creating virtual environment..."
    if [ -x "/Library/Frameworks/Python.framework/Versions/3.9/bin/python3" ]; then
        "/Library/Frameworks/Python.framework/Versions/3.9/bin/python3" -m venv "$VENV_DIR"
    else
        python3 -m venv "$VENV_DIR"
    fi
fi

echo "Checking and updating dependencies..."
"$VENV_PY" -m pip install --upgrade pip --quiet || echo "Warning: could not update pip (offline?)."
CFLAGS="-Wno-error=default-const-init-var-unsafe" "$VENV_PY" -m pip install --upgrade -r "$SCRIPT_DIR/requirements.txt" || echo "Warning: could not update dependencies (offline?)."

if ! "$VENV_PY" -c "import tkinter, pynput, PIL" 2>/dev/null; then
    echo "Error: Required dependencies (tkinter, pynput, Pillow) are missing."
    read -n 1 -s -r -p "Press any key to close..."
    exit 1
fi

echo "Checking for PyMacro & addon updates..."
"$VENV_PY" "$SCRIPT_DIR/updater.py" || true

exec "$VENV_PY" "$SCRIPT_DIR/app.py"
