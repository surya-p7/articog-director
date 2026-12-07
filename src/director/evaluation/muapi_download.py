"""Operator-approved artifact retrieval for private MuAPI evaluation workspaces."""
from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import re
import tempfile
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

import httpx

from director.core.errors import DomainError, PlanInvalid
from director.evaluation.muapi_batch import assemble, collect
from director.evaluation.muapi_pilot import _digest, _read, _write
from director.media.assembly import (
    MAX_CLIP_BYTES,
    MAX_INPUT_DIMENSION,
    MAX_TOTAL_BYTES,
    TOLERANCE_SECONDS,
    AssemblyError,
    _duration,
    _probe,
)
from director.media.provenance import _hash_clip

_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_TIMEOUT = 600.0


def _hosts(values: list[str]) -> frozenset[str]:
    hosts = frozenset(v.strip().lower() for v in values)
    if not hosts or len(hosts) > 20:
        raise PlanInvalid("Configure one to twenty trusted exact artifact hosts.")
    for host in hosts:
        if (len(host) > 253 or "." not in host or not all(_HOST.fullmatch(p) for p in host.split("."))
                or host.endswith((".local", ".localhost", ".internal", ".test", ".invalid", ".onion"))
                or host in ("localhost",)):
            raise PlanInvalid("Artifact hosts must be exact public DNS names.")
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise PlanInvalid("IP-literal artifact hosts are not supported.")
        if not any(c.isalpha() for c in host.rsplit(".", 1)[-1]):
            raise PlanInvalid("Artifact hosts must be exact public DNS names.")
    return hosts


def _check_url(url: str, hosts: frozenset[str]) -> None:
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or parsed.hostname not in hosts or parsed.username is not None
                or parsed.password is not None or parsed.port not in (None, 443) or parsed.fragment
                or any(c.isspace() or ord(c) < 32 for c in url) or "\\" in url
                or len(url) > 4096 or not parsed.path.startswith("/")):
            raise ValueError
        # Require HTTPX's interpretation of the origin to agree with urllib.
        http_url = httpx.URL(url)
        if http_url.scheme != "https" or http_url.host != parsed.hostname or http_url.port not in (None, 443):
            raise ValueError
    except (ValueError, httpx.InvalidURL):
        raise PlanInvalid("Artifact URL is outside the approved HTTPS host policy.") from None


def _manifest(root: Path) -> dict:
    manifest = collect(root)
    if _read(root / "downloads.json") != manifest:
        raise PlanInvalid("Download manifest differs from completed video results.")
    for name in ("clips",):
        path = root / name
        if path.is_symlink() or not path.is_dir():
            raise PlanInvalid("Use a private regular clip directory.")
    return manifest


def _receipt_path(root: Path, index: int) -> Path:
    return root / "download-receipts" / f"shot_{index:03d}.json"


def _receipt_dir(root: Path, *, create: bool) -> Path:
    directory = root / "download-receipts"
    if create:
        directory.mkdir(mode=0o700, exist_ok=True)
    if directory.is_symlink() or not directory.is_dir():
        raise PlanInvalid("Use a private regular receipt directory.")
    return directory


def _present(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _identity(manifest: dict, clip: dict) -> dict:
    return {
        "manifest_sha256": _digest(manifest),
        "shot_index": clip["shot_index"],
        "job_sha256": clip["job_sha256"],
        "request_id": clip["request_id"],
        "url_sha256": hashlib.sha256(clip["url"].encode()).hexdigest(),
    }


def _verify_existing(root: Path, manifest: dict, clip: dict, deadline: float, limit: int) -> dict | None:
    path = root / "clips" / clip["filename"]
    receipt_path = _receipt_path(root, clip["shot_index"])
    if not _present(path) and not _present(receipt_path):
        return None
    if not _present(path) or not _present(receipt_path):
        raise PlanInvalid("Incomplete artifact publication; inspect the workspace manually.")
    value = _read(receipt_path)
    digest, size = _hash_clip(path, deadline=deadline, limit=min(limit, MAX_CLIP_BYTES))
    expected = _identity(manifest, clip) | {"clip_sha256": digest, "byte_count": size}
    if value != expected:
        raise PlanInvalid("Downloaded clip no longer matches its receipt.")
    return value


def _download(client: httpx.Client, url: str, target: Path, *, limit: int,
              duration: int, deadline: float) -> tuple[str, int]:
    if limit <= 0:
        raise PlanInvalid("Download byte allowance exhausted.")
    fd, name = tempfile.mkstemp(prefix=".download-", suffix=".mp4", dir=target.parent)
    temporary = Path(name)
    digest = hashlib.sha256()
    size = 0
    try:
        with os.fdopen(fd, "wb") as out:
            with client.stream("GET", url, headers={"Accept": "video/mp4, application/octet-stream",
                                                    "Accept-Encoding": "identity"}) as response:
                if response.status_code != 200:
                    raise PlanInvalid("Artifact download returned an unexpected HTTP status.")
                if response.headers.get("content-encoding", "identity").strip().lower() != "identity":
                    raise PlanInvalid("Compressed artifact responses are not supported.")
                media = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                if media not in ("video/mp4", "application/octet-stream"):
                    raise PlanInvalid("Artifact response is not an MP4 download.")
                declared = response.headers.get("content-length")
                if declared is not None and (not re.fullmatch(r"[0-9]{1,12}", declared)
                                             or not 0 < int(declared) <= limit):
                    raise PlanInvalid("Artifact content length exceeds the allowance.")
                for chunk in response.iter_bytes(chunk_size=64 * 1024):
                    if monotonic() >= deadline:
                        raise PlanInvalid("Artifact download deadline exceeded.")
                    size += len(chunk)
                    if size > limit:
                        raise PlanInvalid("Artifact exceeds the download byte allowance.")
                    out.write(chunk)
                    digest.update(chunk)
                if size == 0 or (declared is not None and size != int(declared)):
                    raise PlanInvalid("Artifact download is empty or truncated.")
            out.flush()
            os.fsync(out.fileno())
        if monotonic() >= deadline:
            raise PlanInvalid("Artifact download deadline exceeded.")
        stream = _probe(temporary, deadline)
        if (abs(_duration(stream) - duration) > TOLERANCE_SECONDS
                or not 1 <= stream.get("width", 0) <= MAX_INPUT_DIMENSION
                or not 1 <= stream.get("height", 0) <= MAX_INPUT_DIMENSION):
            raise PlanInvalid("Downloaded clip differs from the planned video constraints.")
        # Exclusive same-filesystem publication; never overwrite an existing clip.
        os.link(temporary, target)
        return digest.hexdigest(), size
    except (httpx.HTTPError, httpx.InvalidURL):
        raise PlanInvalid("Artifact download failed; inspect the provider result privately.") from None
    finally:
        temporary.unlink(missing_ok=True)


def download_batch(root: Path, *, allowed_hosts: list[str], transport: httpx.BaseTransport | None = None) -> dict:
    """Read completed video URLs only; explicit trusted hosts, no provider key or redirects."""
    hosts = _hosts(allowed_hosts)
    manifest = _manifest(root)
    for clip in manifest["clips"]:
        _check_url(clip["url"], hosts)
    _receipt_dir(root, create=True)
    deadline = monotonic() + _TIMEOUT
    remaining = MAX_TOTAL_BYTES
    count = 0
    rows = []
    # First verify all existing receipts, counting their bytes before any GET.
    for clip in manifest["clips"]:
        receipt = _verify_existing(root, manifest, clip, deadline, remaining)
        if receipt is not None:
            remaining -= receipt["byte_count"]
        rows.append((clip, receipt))
    with httpx.Client(timeout=httpx.Timeout(15.0), follow_redirects=False, trust_env=False,
                      transport=transport) as client:
        for clip, receipt in rows:
            if receipt is not None:
                continue
            if monotonic() >= deadline:
                raise PlanInvalid("Artifact download deadline exceeded.")
            # New client per batch; reject cookies before each independent artifact GET.
            client.cookies.clear()
            digest, size = _download(
                client, clip["url"], root / "clips" / clip["filename"],
                limit=min(remaining, MAX_CLIP_BYTES), duration=clip["duration_seconds"], deadline=deadline,
            )
            _write(_receipt_path(root, clip["shot_index"]),
                   _identity(manifest, clip) | {"clip_sha256": digest, "byte_count": size})
            remaining -= size
            count += 1
    return {"clips": len(rows), "new_downloads": count, "bytes": MAX_TOTAL_BYTES - remaining,
            "paid_submissions": 0, "provider_origin_authenticated": False}


def verify_downloads(root: Path) -> dict:
    manifest = _manifest(root)
    _receipt_dir(root, create=False)
    remaining = MAX_TOTAL_BYTES
    deadline = monotonic() + 120
    for clip in manifest["clips"]:
        value = _verify_existing(root, manifest, clip, deadline, remaining)
        if value is None:
            raise PlanInvalid("Not all clips have verified local download receipts.")
        remaining -= value["byte_count"]
    return {"clips": len(manifest["clips"]), "bytes": MAX_TOTAL_BYTES - remaining,
            "download_manifest_sha256": _digest(manifest)}


def export_batch(root: Path, *, reviewed: bool, preserve_audio: bool = True) -> dict:
    if not reviewed:
        raise PlanInvalid("Review downloaded clips and explicitly attest before export.")
    verification = verify_downloads(root)
    return assemble(root, attest_downloaded_clips=True, preserve_audio=preserve_audio) | {
        "download_receipts_verified": verification["clips"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("download", "verify", "export"):
        command = sub.add_parser(name)
        command.add_argument("--batch-dir", type=Path, required=True)
        if name == "export":
            command.add_argument("--attest-reviewed-clips", action="store_true")
            command.add_argument("--silent", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "download":
            hosts = os.environ.get("DIRECTOR_ARTIFACT_ALLOWED_HOSTS", "").split(",")
            result = download_batch(args.batch_dir, allowed_hosts=hosts)
        elif args.command == "verify":
            result = verify_downloads(args.batch_dir)
        else:
            result = export_batch(args.batch_dir, reviewed=args.attest_reviewed_clips,
                                  preserve_audio=not args.silent)
        print(json.dumps(result, indent=2))
    except (DomainError, AssemblyError, OSError, ValueError, KeyError):
        parser.exit(1, "Artifact operation failed. Inspect the private manifest, host policy and local receipts.\n")


if __name__ == "__main__":
    main()
