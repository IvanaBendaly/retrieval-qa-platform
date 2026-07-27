from pathlib import Path
import re
import hashlib


def get_file_extension(filename: str) ->str:
    return Path(filename).suffix.lower()

def ensure_directory_exists(dir: Path) -> None:
    # exist makes sure to leave the existing directory alone 
    # parents it will create the parents
    dir.mkdir(parents=True, exist_ok=True)


def sanitize_filename(filename: str) -> str:
    filename = filename.strip().replace(" ", "_")
    filename = re.sub(r"[^a-zA-Z0-9_.-]", "", filename)
    return filename or "uploaded_file"


def calculate_file_hash(file_path: Path) -> str:
    sha256 = hashlib.sha256() # this creates an empty hasing object SHA 256

    with file_path.open("rb") as file: # OBEN FILE TO READ IN BINARY MODE because hashing works on bytes not binary strings
        for chunk in iter(lambda: file.read(1024 * 1024), b""): # keep iterating until we reach b"" which means empty bytes
            # iter creates a function thaty provides value and we are choosing to read 1 mb at a time
            sha256.update(chunk)

    return sha256.hexdigest() # the object is underlying 256 bits i choosed to represent it in hexadecimal character