"""Download a frozen public model through preferred mirrors with resume and SHA."""

from __future__ import annotations

import argparse
import json
import time
import urllib.parse
import urllib.request
from hashlib import sha256
from pathlib import Path


def get_json(url):
    with urllib.request.urlopen(url, timeout=45) as response:
        return json.load(response)


def download_file(url, destination, expected_size, expected_sha):
    part = destination.with_name(destination.name + ".part")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_file():
        if (
            destination.stat().st_size == expected_size
            and file_sha(destination) == expected_sha
        ):
            return "already_verified"
        raise ValueError("Existing model file does not match the frozen manifest")
    offset = part.stat().st_size if part.exists() else 0
    request = urllib.request.Request(
        url, headers={"Range": f"bytes={offset}-"} if offset else {}
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        if offset and response.status != 206:
            part.rename(part.with_name(part.name + f".retained-{time.time_ns()}"))
            offset = 0
        if offset and not response.headers.get("Content-Range", "").startswith(
            f"bytes {offset}-"
        ):
            raise ValueError("Mirror returned an inconsistent resume range")
        transferred, start = 0, time.monotonic()
        with part.open("ab" if offset else "wb") as stream:
            while chunk := response.read(1024 * 1024):
                stream.write(chunk)
                transferred += len(chunk)
                if offset + transferred > expected_size:
                    raise ValueError("Download exceeded the frozen file size")
                pause = transferred / (8 * 1024 * 1024) - (time.monotonic() - start)
                if pause > 0:
                    time.sleep(min(pause, 0.25))
        if part.stat().st_size != expected_size:
            raise ValueError("Download ended before the frozen size was reached")
    if file_sha(part) != expected_sha:
        raise ValueError("Downloaded SHA-256 does not match the source manifest")
    part.rename(destination)
    return "downloaded_verified"


def file_sha(path):
    digest = sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(4 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--modelscope-id", required=True)
    parser.add_argument("--hf-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--root-files-only", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    listing_url = (
        "https://www.modelscope.cn/api/v1/models/"
        + args.modelscope_id
        + "/repo/files?Revision=master&Recursive=true"
    )
    listing = get_json(listing_url)
    if listing.get("Success") is not True:
        raise ValueError("ModelScope listing was not successful")
    files = [item for item in listing["Data"]["Files"] if item["Type"] == "blob"]
    if args.root_files_only:
        files = [
            item
            for item in files
            if "/" not in item["Path"]
            and Path(item["Path"]).suffix
            in {".json", ".safetensors", ".md", ".txt", ".jinja", ".model"}
        ]
    total = sum(item["Size"] for item in files)
    if not 0 < total <= 5 * 1024**3:
        raise ValueError("Model exceeds the frozen per-model 5 GiB download budget")
    revision = max(files, key=lambda item: item["CommittedDate"])["Revision"]
    manifest = {
        "modelscope_id": args.modelscope_id,
        "hf_mirror_id": args.hf_id,
        "listing_source": listing_url,
        "revision": revision,
        "expected_bytes": total,
        "started_at_s": time.time(),
        "files": files,
        "direct_huggingface_or_github_used": False,
        "root_files_only": args.root_files_only,
        "records": [],
        "complete": False,
    }
    path = args.output / "download_manifest.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    for item in files:
        relative = Path(item["Path"])
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Unsafe model repository path")
        destination = args.output / relative
        source = (
            "https://www.modelscope.cn/api/v1/models/"
            + args.modelscope_id
            + "/repo?Revision="
            + item["Revision"]
            + "&FilePath="
            + urllib.parse.quote(item["Path"], safe="")
        )
        sources = [source]
        mirror = (
            "https://hf-mirror.com/"
            + args.hf_id
            + "/resolve/main/"
            + urllib.parse.quote(item["Path"], safe="/")
        )
        attempts = []
        verified = False
        for current in [*sources, mirror]:
            for attempt in range(2):
                try:
                    status = download_file(
                        current, destination, item["Size"], item["Sha256"]
                    )
                    attempts.append(
                        {"source": current, "attempt": attempt + 1, "status": status}
                    )
                    verified = True
                    break
                except (OSError, ValueError) as error:
                    attempts.append(
                        {
                            "source": current,
                            "attempt": attempt + 1,
                            "error": f"{type(error).__name__}: {error}",
                        }
                    )
            if verified:
                break
        manifest["records"].append(
            {"file": item["Path"], "verified": verified, "attempts": attempts}
        )
        path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        print(
            json.dumps(
                {"file": item["Path"], "verified": verified, "bytes": item["Size"]}
            ),
            flush=True,
        )
        if not verified:
            raise ValueError(
                "Both preferred mirror routes failed; retained resumable files"
            )
    manifest.update(
        complete=True,
        finished_at_s=time.time(),
        verified_bytes=sum(
            (args.output / item["Path"]).stat().st_size for item in files
        ),
    )
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    print(
        json.dumps({"complete": True, "model": args.modelscope_id, "bytes": total}),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
