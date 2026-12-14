"""Wrapper CLI que delega en services.monetization.bootstrap_archivos_raiz_y_meta()."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from services.monetization import bootstrap_archivos_raiz_y_meta as main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
