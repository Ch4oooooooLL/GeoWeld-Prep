from __future__ import annotations

import os
import sys
from pathlib import Path


SOURCE = Path(os.environ.get("GEOWELD_SOURCE", Path(__file__).resolve().parent / "src"))
if str(SOURCE) not in sys.path:
    sys.path.insert(0, str(SOURCE))


if __name__ == "__main__":
    from geoweld_prep.app import main

    raise SystemExit(main())
