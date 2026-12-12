"""Launch Fassaar from a source checkout or the frozen Windows application."""

if __name__ == "__main__":
    from multiprocessing import freeze_support

    freeze_support()

from fassaar.app import AdvancedWindow, MinimalWindow, main

__all__ = ["AdvancedWindow", "MinimalWindow", "main"]

if __name__ == "__main__":
    raise SystemExit(main())
