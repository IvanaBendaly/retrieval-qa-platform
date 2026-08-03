from pathlib import Path


def get_file_extension(filename: str) -> str:
    return Path(filename).suffix.lower()


def ensure_directory_exists(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)