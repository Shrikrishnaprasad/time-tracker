"""Entry point: python -m tracker  or  pythonw -m tracker [--cli args]"""
import sys
from tracker.cli import main as cli_main

if __name__ == "__main__":
    cli_main()
