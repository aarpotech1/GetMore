"""Entry point: ``python -m getmore`` starts the GUI, ``--shadowzip`` runs Sub-Zero."""
from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "--modem":
        import json

        from .modem import modem_status

        print(json.dumps(modem_status(), indent=2))
        return 0
    if argv and argv[0] == "--shadowzip":
        from .shadow_zip.cli import main as shadow_main

        return shadow_main(argv[1:])
    if argv and argv[0] == "--cli-help":
        print("Get More by AArpotech1\n  getmore            start the app\n  getmore --shadowzip ...  run Sub-Zero (shadow zip)\n  getmore --modem           show attached modems and signal")
        return 0
    from .gui import main as gui_main

    return gui_main()


if __name__ == "__main__":
    raise SystemExit(main())
