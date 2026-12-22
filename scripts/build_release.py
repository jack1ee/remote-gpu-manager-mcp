"""Build a reproducible, source-only ZIP from an explicit list of public files."""

import argparse
import zipfile
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "remote-gpu-manager-mcp"
VERSION = "2.4.0"
FILES = """
.gitattributes .gitignore .github/workflows/ci.yml
LICENSE README.md README.en.md SECURITY.md CONTRIBUTING.md
docs/configuration.md docs/tools.md
requirements.txt requirements.lock
servers.example.json local_projects.example.json
init_config.py settings.py register.py register_review.py check.py
server.py worker.py process_control.py
codex_tasks.py codex_agent.py thread_bridge.py
antigravity_host.py antigravity_review.py review_prompt.py
tests/run.py tests/linux.py tests/case_guards.py tests/case_interactive.py
tests/case_interactive_isolated.py tests/case_isolated.py tests/case_review.py
tests/case_settings.py tests/case_threads.py scripts/build_release.py
""".split()


def read_public(name):
    path = ROOT / name
    if not path.is_file() or path.resolve() != path or path.is_symlink() or path.stat().st_nlink != 1:
        raise ValueError(f"Missing or linked public file: {name}")
    data = path.read_text(encoding="utf-8-sig").encode("utf-8")
    if b"PRIVATE " + b"KEY-----" in data or b"\x00" in data:
        raise ValueError(f"Check file content: {name}")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(exist_ok=True, parents=True)
    archive = output / f"{NAME}-{VERSION}.zip"
    hashes = output / (archive.name + ".sha256")
    if any(p.is_symlink() or (p.exists() and p.stat().st_nlink != 1) for p in (archive, hashes)):
        raise SystemExit("Refusing a linked output file")
    public = {NAME + "/" + name: read_public(name) for name in sorted(FILES)}
    with zipfile.ZipFile(archive, "w") as z:
        for name, data in public.items():
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    with zipfile.ZipFile(archive) as z:
        if (
            z.testzip()
            or z.namelist() != list(public)
            or any(z.read(n) != b for n, b in public.items())
        ):
            raise RuntimeError("Archive verification failed")
    digest = sha256(archive.read_bytes()).hexdigest()
    hashes.write_text(f"{digest}  {archive.name}\n", encoding="ascii", newline="\n")
    print(f"{len(public)} public files, SHA-256 {digest}")
    print(archive)


if __name__ == "__main__":
    main()
