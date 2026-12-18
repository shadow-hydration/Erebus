# -*- mode: python ; coding: utf-8 -*-

import os
import re
import subprocess
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

# Native helpers (wizpatch) are NOT built here: build them separately
# (`cargo build --release --manifest-path libs/wizpatch/Cargo.toml`); the
# bundle just embeds target/release/wizpatch.exe when present.

# Erebus runs on its native engine (src/erebus_core): wizwalker / wizsprinter / pymem are NOT bundled.
# Lazy imports inside the engine (sprinter backends, memory objects) are collected explicitly.
hiddenimports = (
    collect_submodules('src.erebus_core')
    + collect_submodules('lark')
    + ['wizlaunch']
    # Precise entity collision (src/entity_collision.py). katsuba is a Rust extension (katsuba/katsuba.pyd) that
    # registers `katsuba.op` / `katsuba.wad` itself at import: there are no .py files for PyInstaller's import graph
    # to follow, so v1.1.0 shipped without the package ("missing module named 'katsuba.op'") and the resolver fell
    # back to bounding boxes. wiztype pulls memobj (+ iced_x86 / regex). NIF geometry: pure-Python reader when the
    # native kinif wheel is absent (it is never built here), so kinif is not required.
    + ['katsuba', 'katsuba.katsuba']
    + collect_submodules('wiztype')
    + collect_submodules('memobj')
    + ['iced_x86', 'regex']
)
PRECISE_COLLISION_PKGS = ('katsuba', 'wiztype', 'memobj', 'iced_x86')
LEGACY_RUNTIME = ['wizwalker', 'wizsprinter', 'pymem', 'janus', 'appdirs', 'aiofiles', 'pefile']

datas = [
    ('assets', 'assets'),
    ('library', 'library'),
    ('data', 'data'),                  # default waypoints (data/waypoints.json)
    ('locale', 'locale'),
    ('locales', 'locales'),            # i18n JSON tables (src/i18n.py: en default + it)
    # The katsuba TypeList is no longer shipped: it's generated on demand by wiztype
    # from the running client and cached per-revision under %APPDATA%/erebus/types/.
]
for _lc in ('en', 'it'):
    if not os.path.isfile(os.path.join('locales', f'{_lc}.json')):
        raise SystemExit(f'locales/{_lc}.json missing: the i18n tables must ship with the build')

# navigator traversal tables, outside the package tree so they never shadow the PYZ-archived modules
datas += [('src/erebus_core/sprinter/traversalData', 'erebus_data/traversalData')]

# Embed the wizpatch game-file patcher (built from libs/wizpatch). If it's
# missing, the bundle still works — the "verify/patch before launch" option
# simply no-ops with a warning.
_wizpatch_exe = os.path.join('libs', 'wizpatch', 'target', 'release', 'wizpatch.exe')
if os.path.exists(_wizpatch_exe):
    datas += [(_wizpatch_exe, '.')]
else:
    print(f"WARNING: {_wizpatch_exe} not found; game-file patching will be unavailable in this build.")


# The Windows version resource is derived from tool_version rather than read
# straight from version_info.txt. The release workflows rewrite tool_version in
# erebus.py but never touch that file, so it had drifted: 3.14.0 builds shipped
# reporting 3.10.0.0 under Properties -> Details. version_info.txt stays the
# template for everything else (company, description, copyright); only the
# version fields are substituted, into a generated copy, so a build never
# modifies a tracked file.
def _render_version_info():
    template = 'version_info.txt'
    try:
        source = open(os.path.join('src', 'version.py'), encoding='utf-8').read()
        match = re.search(
            r"^APP_VERSION\s*=\s*['\"]([^'\"]+)['\"]", source, re.MULTILINE
        )
        if not match:
            print("WARNING: could not read APP_VERSION from src/version.py; "
                  f"using {template} unchanged.")
            return template

        version = match.group(1)
        # PE version fields are numeric only, so a pre-release suffix
        # (1.0.0-beta.1) contributes its release core alone.
        core = version.split('-', 1)[0]
        numbers = [int(p) if p.isdigit() else 0 for p in core.split('.')]
        numbers = (numbers + [0, 0, 0, 0])[:4]
        dotted = '.'.join(str(n) for n in numbers)
        tup = '({})'.format(', '.join(str(n) for n in numbers))

        text = open(template, encoding='utf-8').read()
        # Lambda replacements: the substituted text is data, not a regex
        # template, so backslashes and group refs in it stay literal.
        text = re.sub(r'filevers=\([^)]*\)', lambda m: f'filevers={tup}', text)
        text = re.sub(r'prodvers=\([^)]*\)', lambda m: f'prodvers={tup}', text)
        for field in ('FileVersion', 'ProductVersion'):
            text = re.sub(
                r"(StringStruct\(u'" + field + r"',\s*u')[^']*(')",
                lambda m: m.group(1) + dotted + m.group(2),
                text,
            )

        out_dir = os.path.join('build', 'erebus')
        os.makedirs(out_dir, exist_ok=True)
        rendered = os.path.join(out_dir, 'version_info.generated.txt')
        with open(rendered, 'w', encoding='utf-8') as f:
            f.write(text)
        print(f"Version resource: APP_VERSION {version} -> {dotted}")
        return rendered
    except OSError as e:
        print(f"WARNING: could not render version resource ({e}); "
              f"using {template} unchanged.")
        return template


_version_file = _render_version_info()

import importlib.util as _ilu
for _pkg in PRECISE_COLLISION_PKGS:          # the .pyd extensions travel through hiddenimports (not dynamic libs)
    if _ilu.find_spec(_pkg) is None:
        print(f"WARNING: {_pkg} not installed: precise entity collision will fall back to bounding boxes.")

a = Analysis(
    ['erebus.py'],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=LEGACY_RUNTIME,
    noarchive=False,
    optimize=2,
)
pyz = PYZ(a.pure)

# onedir: no per-launch extraction to %TEMP% -> faster, more stable startup for PyQt6.
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='erebus',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join('assets', 'icon.ico'),
    version=_version_file,
    manifest='app.manifest',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='erebus',
)
