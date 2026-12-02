import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules


root = Path(SPECPATH).parent
analysis = Analysis(
    [str(root / "reflowdeck.py")],
    pathex=[str(root)],
    binaries=[],
    datas=[(str(root / "paste_profiles.json"), ".")],
    hiddenimports=collect_submodules("serial.tools"),
)

if sys.platform == "linux":
    # Keep Tcl/Tk portable. Let Ubuntu supply X11 and the other system libraries.
    analysis.exclude_system_libraries(["libtcl8.6.so*", "libtk8.6.so*"])
    destinations = {entry[0] for entry in analysis.binaries}
    analysis.binaries = [
        entry for entry in analysis.binaries
        if entry[2] != "SYMLINK" or entry[1] in destinations
    ]
elif sys.platform == "win32":
    # The official Microsoft redistributable supplies the VC runtime.
    microsoft_runtime = ("vcruntime", "msvcp", "concrt", "vcomp", "ucrtbase", "api-ms-win-")
    analysis.binaries = [
        entry for entry in analysis.binaries
        if not Path(entry[0]).name.lower().startswith(microsoft_runtime)
    ]

program = EXE(
    PYZ(analysis.pure),
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="ReflowDeck",
    upx=False,
    console=sys.platform != "win32",
)
collection = COLLECT(program, analysis.binaries, analysis.datas, name="ReflowDeck", upx=False)
