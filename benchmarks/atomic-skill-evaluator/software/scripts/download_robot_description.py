"""Fetch only official SO101 CAD/description assets at a frozen public commit."""

from __future__ import annotations

import argparse
import base64
import json
import time
import urllib.parse
import urllib.request
from hashlib import sha1, sha256
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    existing = args.output / "download_manifest.json"
    previous = json.loads(existing.read_text()) if existing.exists() else None
    listing_url = "https://api.github.com/repos/TheRobotStudio/SO-ARM100/git/trees/main?recursive=1"
    if previous:
        listing_url = listing_url.replace("/main?", "/" + previous["revision"] + "?")
    with urllib.request.urlopen(listing_url, timeout=30) as response:
        tree = json.load(response)
    files = [
        f
        for f in tree["tree"]
        if f["type"] == "blob"
        and (f["path"].startswith("Simulation/SO101/") or f["path"] == "LICENSE")
    ]
    if not files or sum(f["size"] for f in files) > 100 * 1024**2:
        raise ValueError("Official robot description exceeds the 100 MiB asset budget")
    manifest = {
        "kind": "robot CAD descriptions and meshes, not neural model weights",
        "source": listing_url,
        "revision": tree["sha"],
        "started_at_s": time.time(),
        "files": [],
        "complete": False,
    }
    existing.write_text(json.dumps(manifest, indent=2) + "\n")
    for item in files:
        relative = Path(item["path"])
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Unsafe asset path")
        url = (
            "https://raw.githubusercontent.com/TheRobotStudio/SO-ARM100/"
            + tree["sha"]
            + "/"
            + urllib.parse.quote(item["path"], safe="/")
        )
        destination = args.output / relative
        if destination.exists():
            raw = destination.read_bytes()
        else:
            try:
                with urllib.request.urlopen(url, timeout=30) as response:
                    raw = response.read(item["size"] + 1)
            except OSError:
                url = (
                    "https://api.github.com/repos/TheRobotStudio/SO-ARM100/git/blobs/"
                    + item["sha"]
                )
                with urllib.request.urlopen(url, timeout=30) as response:
                    blob = json.load(response)
                if blob.get("encoding") != "base64":
                    raise ValueError("Unsupported official blob encoding") from None
                raw = base64.b64decode(blob["content"])
        if (
            len(raw) != item["size"]
            or sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest() != item["sha"]
        ):
            raise ValueError("Asset size or independent Git blob identity mismatch")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(raw)
        manifest["files"].append(
            {
                "path": item["path"],
                "bytes": len(raw),
                "git_blob_sha1": item["sha"],
                "sha256": sha256(raw).hexdigest(),
                "source": url,
            }
        )
        (args.output / "download_manifest.json").write_text(
            json.dumps(manifest, indent=2) + "\n"
        )
    manifest.update(
        complete=True,
        finished_at_s=time.time(),
        verified_bytes=sum(f["bytes"] for f in manifest["files"]),
    )
    (args.output / "download_manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n"
    )
    print(
        json.dumps(
            {
                "complete": True,
                "files": len(files),
                "bytes": manifest["verified_bytes"],
                "revision": tree["sha"],
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
