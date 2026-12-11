from pathlib import Path


def sample_root() -> Path:
    return Path(__file__).resolve().parent
