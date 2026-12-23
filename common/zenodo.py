"""Download files of a Zenodo record, checking each file's md5 against the record."""
import fnmatch
import hashlib
import json

from . import http


def fetch_record(record_id, dest_dir, patterns=("*",), sample=False, log=print):
    """Save record.json and the record's files whose names match `patterns` into dest_dir (skipping complete ones).
    sample: only the record and the first 1 MB of the smallest matching file (checks the address and access)."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    rec = http.get(f"https://zenodo.org/api/records/{record_id}").json()
    (dest_dir / "record.json").write_text(json.dumps(rec, indent=1))
    files = [f for f in rec.get("files", []) if any(fnmatch.fnmatch(f["key"], p) for p in patterns)]
    log(f"Zenodo {record_id}: {rec.get('metadata', {}).get('title', '')[:90]!r}, "
        f"licence {rec.get('metadata', {}).get('license', {}).get('id')}; {len(files)} file(s) to get")
    if sample:
        files = sorted(files, key=lambda f: f.get("size", 0))[:1]
    for f in files:
        name, url, size = f["key"], f["links"]["self"], f.get("size")
        target = dest_dir / name
        if not sample and target.exists() and target.stat().st_size == size:
            log(f"  have {name}")
            continue
        n = http.download(url, target, max_bytes=(1 << 20) if sample else None)
        msg = f"  {name}: {n / 1e6:.1f} of {(size or 0) / 1e6:.1f} MB"
        if not sample:
            h = hashlib.md5()
            with open(target, "rb") as fh:
                for b in iter(lambda: fh.read(1 << 22), b""):
                    h.update(b)
            ok = f.get("checksum", "md5:").split(":", 1)[1] == h.hexdigest()
            msg += f", md5 {'ok' if ok else 'MISMATCH'}"
        log(msg)
    return rec
