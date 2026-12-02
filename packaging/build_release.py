"""Build and smoke-test a native x86-64 ReflowDeck release archive."""

import argparse
import gzip
from importlib.metadata import distribution, version
import os
from pathlib import Path
import platform
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
from time import gmtime
import tkinter
from urllib.request import urlopen
import zipfile


ROOT = Path(__file__).resolve().parents[1]
VERSION = re.compile(r"(?:v\d+\.\d+\.\d+(?:-[a-zA-Z0-9][a-zA-Z0-9.-]*)?|dev-\d+)")
WINDOWS_PYTHON = "3.14.10"
# CPython's PCbuild/get_externals.bat and the matching Tcl binary's dependencies.
WINDOWS_COMPONENT_LICENSES = {
    "OpenSSL-3.5.9": "openssl/openssl/openssl-3.5.9/LICENSE.txt",
    "LibTomMath-for-Tcl-9.0.4": "python/cpython-source-deps/tcl-9.0.4.0/libtommath/LICENSE",
    "zlib-1.3.2": "madler/zlib/v1.3.2/LICENSE",
    "zlib-ng-2.2.4": "zlib-ng/zlib-ng/2.2.4/LICENSE.md",
    "mpdecimal-4.0.0": "python/cpython-source-deps/mpdecimal-4.0.0/COPYRIGHT.txt",
    "liblzma-5.2.5": "tukaani-project/xz/v5.2.5/COPYING",
    "Zstandard-1.5.7": "facebook/zstd/v1.5.7/LICENSE",
}


def download_notice(upstream):
    with urlopen(upstream, timeout=30) as response:
        contents = response.read(500_000)
    if not contents.strip() or len(contents) == 500_000:
        raise RuntimeError(f"Unexpected license response from {upstream}")
    return contents


def copy_notice(destination, candidates, upstream=None):
    for candidate in candidates:
        if candidate.is_file():
            shutil.copyfile(candidate, destination)
            return
    if upstream is None:
        raise FileNotFoundError(f"Missing license notice for {destination.name}")
    destination.write_bytes(download_notice(upstream))


def copy_source_notice(destination, upstream, expected):
    header, ending, _ = download_notice(upstream).partition(b"*/")
    if not ending or not header.startswith(b"/*") or expected not in header:
        raise RuntimeError(f"Could not identify license header for {destination.name}")
    destination.write_bytes(header + ending + b"\n")


def installer_notice(name):
    package = distribution("pyinstaller")
    return [package.locate_file(member) for member in package.files or () if member.name == name]


def tcl_tk_notices(bundle, notices, windows):
    tcl_version = tkinter.Tcl().eval("info patchlevel")
    if windows:
        # Official Windows CPython can embed Tk's scripts inside the DLL.
        window = tkinter.Tk()
        try:
            window.withdraw()
            tk_version = str(window.getvar("tk_patchLevel"))
        finally:
            window.destroy()
    else:
        tk_script = bundle / "_internal" / "_tk_data" / "tk.tcl"
        tk_match = re.search(r"^\s*package require -exact Tk\s+([0-9.]+)",
                             tk_script.read_text(encoding="utf-8"), re.M | re.I)
        if tk_match is None:
            raise RuntimeError("Could not identify bundled Tk version")
        tk_version = tk_match[1]

    for name, runtime_version in (("tcl", tcl_version), ("tk", tk_version)):
        if windows:
            target = notices / f"{name}-{runtime_version}.txt"
            version_tag = runtime_version.replace(".", "-")
            copy_notice(target, [],
                        f"https://raw.githubusercontent.com/tcltk/{name}/core-{version_tag}/license.terms")
        else:
            for package in (f"lib{name}8.6", f"{name}8.6"):
                shutil.copyfile(Path("/usr/share/doc") / package / "copyright", notices / f"Ubuntu-{package}.txt")
    return tcl_version, tk_version


def add_notices(bundle, windows):
    notices = bundle / "third-party-licenses"
    notices.mkdir()
    python_version = platform.python_version()
    pyinstaller_version = version("pyinstaller")
    serial_version = version("pyserial")
    python_prefix = Path(sys.base_prefix)
    python_source = f"https://raw.githubusercontent.com/python/cpython/v{python_version}"
    if windows:
        # python.org's Windows LICENSE.txt also contains runtime component notices.
        copy_notice(notices / "CPython.txt", [python_prefix / "LICENSE.txt"])
    else:
        copy_notice(notices / "CPython.txt", [python_prefix / "LICENSE.txt", python_prefix / "LICENSE"],
                    f"{python_source}/LICENSE")
    copy_notice(notices / "CPython-components.txt", [], f"{python_source}/Doc/license.rst")
    copy_source_notice(notices / "HACL-star.txt", f"{python_source}/Modules/_hacl/Hacl_Hash_SHA2.c",
                       b"HACL* Contributors")
    copy_notice(notices / "pySerial.txt", [],
                f"https://raw.githubusercontent.com/pyserial/pyserial/v{serial_version}/LICENSE.txt")
    copy_notice(notices / "PyInstaller.txt", installer_notice("COPYING.txt"),
                f"https://raw.githubusercontent.com/pyinstaller/pyinstaller/v{pyinstaller_version}/COPYING.txt")
    tcl_version, tk_version = tcl_tk_notices(bundle, notices, windows)
    readme = (
        f"CPython {python_version}\n"
        f"https://github.com/python/cpython/tree/v{python_version}\n\n"
        "CPython-components.txt contains CPython's notices for incorporated software,\n"
        "including the statically linked Linux libmpdec.\n"
        "HACL-star.txt contains the license from the bundled hash implementation.\n\n"
        f"Tcl {tcl_version} and Tk {tk_version}\n"
        "https://www.tcl-lang.org/software/tcltk/\n\n"
        f"pySerial {serial_version}\nhttps://github.com/pyserial/pyserial/tree/v{serial_version}\n\n"
        f"PyInstaller bootloader {pyinstaller_version}\n"
        f"https://github.com/pyinstaller/pyinstaller/tree/v{pyinstaller_version}\n\n"
        "SQLite, through Python's sqlite3 module\nhttps://www.sqlite.org/copyright.html\n"
    )
    if windows:
        readme += "\nThe Windows CPython notice includes bzip2 and libffi.\n"
        for component, source in WINDOWS_COMPONENT_LICENSES.items():
            url = f"https://raw.githubusercontent.com/{source}"
            copy_notice(notices / f"{component}.txt", [], url)
            readme += f"\n{component}\n{url}\n"
    else:
        version_tag = tcl_version.replace(".", "-")
        tommath_url = f"https://raw.githubusercontent.com/tcltk/tcl/core-{version_tag}/libtommath/LICENSE"
        copy_notice(notices / f"LibTomMath-for-Tcl-{tcl_version}.txt", [], tommath_url)
        readme += f"\nLibTomMath in Tcl {tcl_version}\n{tommath_url}\n"
    (notices / "README.txt").write_bytes(readme.encode("utf-8"))


def archive_bundle(bundle, archive_path, windows, epoch):
    paths = [bundle, *sorted(bundle.rglob("*"))]
    if windows:
        timestamp = gmtime(max(epoch, 315532800))[:6]
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in paths:
                name = path.relative_to(bundle.parent).as_posix()
                if path.is_dir():
                    info = zipfile.ZipInfo(name + "/", timestamp)
                    info.external_attr = (0o40755 << 16) | 0x10
                    archive.writestr(info, b"")
                elif path.is_file():
                    archive.writestr(zipfile.ZipInfo(name, timestamp), path.read_bytes(), zipfile.ZIP_DEFLATED)
    else:
        with archive_path.open("wb") as raw:
            with gzip.GzipFile(filename="", fileobj=raw, mtime=epoch) as compressed:
                with tarfile.open(fileobj=compressed, mode="w") as archive:
                    for path in paths:
                        name = path.relative_to(bundle.parent).as_posix()
                        info = archive.gettarinfo(str(path), name)
                        info.mtime = epoch
                        info.uid = info.gid = 0
                        info.uname = info.gname = ""
                        if info.isfile():
                            with path.open("rb") as source:
                                archive.addfile(info, source)
                        else:
                            archive.addfile(info)


def build(args):
    windows = sys.platform == "win32"
    if not windows and sys.platform != "linux":
        raise SystemExit("Build on Windows or Linux")
    if struct.calcsize("P") != 8 or platform.machine().lower() not in {"amd64", "x86_64"}:
        raise SystemExit("Use a native x86-64 operating system and Python interpreter")
    if windows and platform.python_version() != WINDOWS_PYTHON:
        raise SystemExit(f"Build the Windows archive with python.org CPython {WINDOWS_PYTHON}. "
                         "Review the bundled component licenses when changing this pin.")
    if not VERSION.fullmatch(args.version):
        raise SystemExit("Use a version such as v0.1.0, v0.1.0-rc.1 or dev-123")

    platform_name = "windows" if windows else "linux"
    suffix = ".zip" if windows else ".tar.gz"
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir / f"ReflowDeck-{args.version}-{platform_name}-x86_64{suffix}"
    epoch = int(os.environ.get("SOURCE_DATE_EPOCH", "315532800"))

    with tempfile.TemporaryDirectory(prefix="reflowdeck-build-", dir=output_dir) as temporary:
        scratch = Path(temporary)
        dist = scratch / "dist"
        env = os.environ | {
            "PYTHONHASHSEED": "0", "SOURCE_DATE_EPOCH": str(epoch),
            "PYINSTALLER_CONFIG_DIR": str(scratch / "pyinstaller"),
        }
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--distpath", str(dist),
            "--workpath", str(scratch / "build"), str(ROOT / "packaging" / "ReflowDeck.spec"),
        ], cwd=ROOT, env=env, check=True)
        bundle = dist / "ReflowDeck"
        shutil.copyfile(ROOT / "packaging" / "GETTING-STARTED.md", bundle / "GETTING-STARTED.md")
        for name in ("LICENSE", "README.md", "CONTRIBUTING.md", "docs/oven-backends.md"):
            target = bundle / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)
        for name in ("DATA-NOTICE.md", "THIRD-PARTY-NOTICES.md"):
            if (ROOT / name).is_file():
                shutil.copyfile(ROOT / name, bundle / name)
        add_notices(bundle, windows)

        launcher = bundle / ("ReflowDeck.exe" if windows else "ReflowDeck")
        smoke_env = os.environ | {"REFLOWDECK_DATA_DIR": str(scratch / "user-data")}
        for variable in ("PYTHONHOME", "PYTHONPATH", "TCL_LIBRARY", "TK_LIBRARY", "TCLLIBPATH"):
            smoke_env.pop(variable, None)
        if windows:
            system_root = Path(os.environ["SystemRoot"])
            smoke_env["PATH"] = os.pathsep.join(map(str, (system_root / "System32", system_root)))
        subprocess.run([str(launcher), "--self-test"], cwd=scratch, env=smoke_env, check=True, timeout=60)
        if args.verify_gui:
            subprocess.run([str(launcher), "--smoke-gui"], cwd=scratch, env=smoke_env, check=True, timeout=60)

        temporary_archive = scratch / output.name
        archive_bundle(bundle, temporary_archive, windows, epoch)
        temporary_archive.replace(output)
    print(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True, help="Release tag or CI build version")
    parser.add_argument("--output-dir", type=Path, default=Path("dist"))
    parser.add_argument("--verify-gui", action="store_true", help="Test the packaged desktop app in a graphical session")
    build(parser.parse_args())
