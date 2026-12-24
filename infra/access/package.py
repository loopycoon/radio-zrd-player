"""Build the single pinned installer. The current bindings stay on the host."""
import hashlib
import io
from pathlib import Path
from runpy import run_path
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SOURCES = ("__main__.py", "install.py", "manage.py", "bundle.py", "migrate.py", "init_ddl.py",
           "overlay.yaml", "migrator.psql", "approve.psql", "probe.py")


def package():
    files = {name: HERE / name for name in SOURCES}
    files.update({"membership.py": ROOT / "services/bot/membership.py",
                  "core-migrate.py": ROOT / "services/api/migrate.py",
                  "0008_testers.py": ROOT / "migrations/versions/0008_testers.py"})
    builder = run_path(str(ROOT / "scripts/app-bundle.py"))
    app = builder["bundle"]()
    run_path(str(HERE / "bundle.py"))["_contents"](app)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, path in sorted(files.items()):
            if path.resolve() != path or not path.is_file():
                raise ValueError("Invalid source")
            data = path.read_bytes().replace(b"\r\n", b"\n")
            if any(sign.search(data) for sign in builder["SIGNS"]):
                raise ValueError("Check source " + name)
            if name.endswith(".py"):
                compile(data, name, "exec")
            archive.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr(zipfile.ZipInfo("application.zip"), app,
                         compress_type=zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(out) as z:
        if z.testzip() or z.read("application.zip") != app or len(out.getvalue()) > 2**21:
            raise ValueError("Package verification failed")
    digest = hashlib.sha256(out.getvalue()).hexdigest()
    dist = ROOT / ".tmp"
    dist.mkdir(exist_ok=True)
    path = dist / ("ops-" + digest + ".zip")
    if not path.exists():
        with path.open("xb") as target:
            target.write(out.getvalue())
    if path.resolve() != path or path.read_bytes() != out.getvalue():
        raise ValueError("Local package mismatch")
    print(digest)


if __name__ == "__main__":
    package()
