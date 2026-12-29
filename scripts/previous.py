"""Fetch verified historical desktop assets only. Local runs use pinned copies in dist."""

from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
PINNED = {
    "0.9.20": "ec6626bc1aa1d3ef0e8bd417d1c25b58c58bd452f141a9f6641e2e076abce17a",
    "0.9.21": "8590d5c9bc017fae8db5c75cef900ef0103906033773d80dec69aaec60b3d0f9",
}
REPO = "zitotw/Run-with-Mew"


def fetch(url):
    with urlopen(Request(url, headers={"User-Agent": "Coach-Mew-Release-Tests"}), timeout=40) as res:
        data = res.read(16 * 1024 * 1024 + 1)
    if len(data) > 16 * 1024 * 1024:
        raise ValueError("Asset exceeds allowed size")
    return data


def number(version):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Expected numeric release version")
    return tuple(map(int, version.split(".")))


def main():
    target = json.loads((ROOT / "manifest.json").read_bytes())["version"]
    options = {}
    data = json.loads(fetch("https://api.github.com/repos/" + REPO + "/releases?per_page=100"))
    for release in data:
        tag = release["tag_name"]
        if release["draft"] or release["prerelease"] or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
            continue
        if number(tag[1:]) < number(target):
            options[tag[1:]] = release
    previous = max(options, key=number)
    for v in sorted({previous, *PINNED}, key=number):
        filename = f"coach-mew-desktop-v{v}.zip"
        url = f"https://github.com/{REPO}/releases/download/v{v}/{filename}"
        (asset,) = [
            row for row in options[v]["assets"] if row["state"] == "uploaded" and row["name"] == filename
        ]
        if asset["browser_download_url"] != url:
            raise ValueError("Release source mismatch")
        payload = fetch(url)
        digest = sha256(payload).hexdigest()
        if (
            asset["digest"] != "sha256:" + digest
            or digest != PINNED.get(v, digest)
            or len(payload) != asset["size"]
        ):
            raise ValueError("Unverified historical asset")
        destination = ROOT / "dist" / filename
        destination.write_bytes(payload)
        print(f"v{v} {digest}", file=sys.stderr)
    print(ROOT / "dist" / f"coach-mew-desktop-v{previous}.zip")


if __name__ == "__main__":
    main()
