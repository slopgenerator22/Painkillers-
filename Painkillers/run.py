"""Точка входа для PyInstaller (и для `python run.py`)."""
import sys

from painkillers.app import main

if __name__ == "__main__":
    sys.exit(main())
