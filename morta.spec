# PyInstaller spec for the standalone `morta` program (one file, no Python needed).
#
#   python -m pip install . pyinstaller
#   python -m PyInstaller --noconfirm morta.spec      # writes dist/morta (dist/morta.exe on Windows)
#
# Run it with the package installed (not editable), so its data files are the ones the wheel holds.
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

datas = collect_data_files("morta_cli")  # the command manifest, the build info and the skill
datas += copy_metadata("morta-cli")
datas += copy_metadata("keyring")  # keyring finds its backends through entry points

hiddenimports = []
hiddenimports += collect_submodules("keyring.backends")  # chosen at run time for the platform
hiddenimports += collect_submodules("rich._unicode_data")  # rich loads its tables by name

a = Analysis(
    ["src/morta_cli/__main__.py"],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="morta",
    console=True,
    upx=False,
)
