"""Asegura que el paquete `app` sea importable sin importar desde que carpeta se lance pytest."""

import sys
from pathlib import Path

BACKEND_ROOT = str(Path(__file__).resolve().parents[1])
if BACKEND_ROOT not in sys.path:
    sys.path.insert(0, BACKEND_ROOT)
