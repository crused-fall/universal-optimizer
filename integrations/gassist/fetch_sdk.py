"""Fetch only the pinned NVIDIA Python plugin SDK into the project, never ProgramData."""
from hashlib import sha1
from pathlib import Path
from urllib.request import urlopen

COMMIT = "2f8b3b623b7cafe8e6e65ba76d0a544f1cb32add"
FILES = {
    "LICENSE": "7a4a3ea2424c09fbe48d455aed1eaa94d9124835",
    "__init__.py": "139edf4dc896cfd69915b89751a5a2b84b76ba1f",
    "mcp.py": "66c6a637eec2c901c57b3530cdf87e93c304f5e6",
    "plugin.py": "0f25f3e44cdc72bd84e0fd452f552d54a9d308c7",
    "protocol.py": "ff4bd249c11d93e919134da8e5506d8338b9eae6",
    "types.py": "797156da0668d3b3f6f59d08e80c6983cb788cc1",
}
ROOT = Path(__file__).resolve().parents[2] / ".local" / "tools" / ("gassist-sdk-" + COMMIT[:7])


def prepare(download=False):
    directory = ROOT / "gassist_sdk"
    if directory.resolve() != directory:
        raise ValueError("redirected SDK")
    if download:
        directory.mkdir(exist_ok=True, parents=True)
    for name, oid in FILES.items():
        url = f"https://raw.githubusercontent.com/NVIDIA/G-Assist/{COMMIT}/plugins/sdk/"
        url += name if name == "LICENSE" else "python/gassist_sdk/" + name
        path = directory / name
        if path.resolve() != path:
            raise ValueError("redirected SDK file")
        if not path.exists() and download:
            with urlopen(url, timeout=25) as response:
                data = response.read(100000)
        else:
            data = path.read_bytes()
        if sha1(f"blob {len(data)}\0".encode() + data).hexdigest() != oid:
            raise ValueError(f"SDK git blob mismatch: {name}")
        if not path.exists():
            with path.open("xb") as file:
                file.write(data)
    return str(ROOT)


if __name__ == "__main__":
    print(prepare(True))
