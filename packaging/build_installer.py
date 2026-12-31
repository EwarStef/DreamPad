"""Build and smoke-test the Windows installer with the current Python."""

import argparse
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser()
    parser.add_argument("--iscc", default="ISCC.exe", help="Path to the Inno Setup compiler")
    parser.add_argument("--output-dir", type=Path, default=root / "dist" / "installer")
    parser.add_argument("--work-dir", type=Path, default=root / "build" / "installer")
    args = parser.parse_args()
    output = args.output_dir.resolve()
    work = args.work_dir.resolve()
    version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    output.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    installer_name = f"DreamApp-Setup-{version}-x64.exe"
    installer = output / installer_name
    if installer.exists():
        raise FileExistsError(f"Installer already exists: {installer}")
    dist = work / "dist"
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm",
        "--distpath", str(dist), "--workpath", str(work / "work"),
        str(root / "packaging" / "dreampad.spec"),
    ], check=True)
    app = dist / "DreamPad"
    subprocess.run([str(app / "DreamPad.exe"), "--verify-installation"], check=True, timeout=60)
    with tempfile.TemporaryDirectory(prefix=".dreampad-installer-", dir=output) as temporary:
        staging = Path(temporary)
        subprocess.run([
            args.iscc, "/Qp", f"/DAppVersion={version}", f"/DSourceDir={app}",
            f"/DOutputDir={staging}", str(root / "packaging" / "dreampad.iss"),
        ], check=True)
        built = staging / installer_name
        if not built.is_file() or built.stat().st_size == 0:
            raise RuntimeError(f"Installer was not produced: {built}")
        built.rename(installer)
    print(f"Installer: {installer}", flush=True)


if __name__ == "__main__":
    main()
