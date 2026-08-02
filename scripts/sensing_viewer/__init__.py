"""Public entry point for the OpenISAC sensing viewer package."""


def main() -> int:
    """Load the GUI lazily so importing the package does not require Qt."""

    from .app import main as app_main

    return app_main()


__all__ = ["main"]
