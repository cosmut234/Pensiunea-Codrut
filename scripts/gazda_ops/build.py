"""Reproducible, allowlisted private release. Does not read credentials or guest state."""
import argparse
import gzip
import hashlib
import io
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OPS = Path(__file__).resolve().parent
SKILL = ROOT / ".agents/skills/pensiune-trends-seo/SKILL.md"
MODULES = ("__init__ __main__ admin assistant broker calendar_ro changes conversation effects "
           "guard intake migrate photos publishing remote reports seeds seo service store telegram ui worker").split()
OPERATIONS = ("bootstrap.sh activate.sh rollback.sh preflight.py requirements-linux.lock codrut-gazda.service "
              "codrut-gazda-ai.socket codrut-gazda-ai@.service "
              "codrut-gazda-site.socket codrut-gazda-site@.service").split()
PICTURES = ("camsim", "terasa", "biliard", "joaca")


def files():
    for name in MODULES:
        yield ROOT / "scripts/gazda" / (name + ".py")
    for name in OPERATIONS:
        yield OPS / name
    for name in ("sync_site_facts.py", "verify-site.mjs", "verify-analytics.cjs", "verify-attribution.cjs",
                 "seo-mobile.cjs", "vps/editorial.py", "vps/verify.sh", "vps/weekly.sh",
                 "collect_data.py", "check_weekly.py", "serp_trends.py",
                 "vps/codrut-trends.service", "vps/codrut-trends.timer"):
        yield ROOT / "scripts" / name
    yield SKILL
    for name in PICTURES:
        yield ROOT / "img" / (name + "-720.webp")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def release(destination):
    destination = Path(destination).resolve()
    if destination.is_relative_to(ROOT):
        raise ValueError("Keep the private release outside the web root")
    destination.mkdir(parents=True, exist_ok=True)
    stream = io.BytesIO()
    manifest = []
    with gzip.GzipFile(fileobj=stream, mode="wb", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w") as archive:
            def add(name, raw):
                header = tarfile.TarInfo(name)
                header.mode = 0o755 if name.endswith(".sh") else 0o644
                header.size = len(raw)
                archive.addfile(header, io.BytesIO(raw))
            for path in sorted(files()):
                if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
                    raise ValueError("Release contains an external link")
                name = "scripts/vps/SKILL.md" if path == SKILL else path.relative_to(ROOT).as_posix()
                raw = path.read_bytes()
                if path.suffix != ".webp":
                    raw = raw.replace(b"\r\n", b"\n")
                manifest.append(sha(raw) + "  " + name)
                add(name, raw)
            add("SHA256SUMS", ("\n".join(manifest) + "\n").encode())
    raw = stream.getvalue()
    output = destination / ("gazda-" + sha(raw)[:16] + ".tar.gz")
    if not output.exists():
        output.write_bytes(raw)
    if sha(output.read_bytes()) != sha(raw):
        raise ValueError("Release checksum mismatch")
    return output, sha(raw)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path)
    path, digest = release(parser.parse_args().destination)
    print(path)
    print(digest)
