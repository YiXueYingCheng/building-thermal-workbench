"""Suggest local EnergyPlus installations. Registration performs the version check."""
import os
from pathlib import Path
import shutil

from workspace_setup import policy


def candidates(root):
    engine = policy(root)
    root = Path(root).resolve()
    version = engine.BUILD.split('-', 1)[0]
    default_dir = 'EnergyPlusV' + version.replace('.', '-')
    locations = []
    if home := os.environ.get('ENERGYPLUS_HOME'):
        locations.append(Path(home) / 'energyplus.exe')
    if on_path := shutil.which('energyplus.exe'):
        locations.append(Path(on_path))
    locations.append(Path(engine.ENGINE))
    for parent in (root.parent, root.parent.parent):
        locations.append(parent / 'runtime' / f'EnergyPlus-{engine.BUILD}-Windows-x86_64' / 'energyplus.exe')
    for parent in (Path(root.anchor), os.environ.get('ProgramFiles')):
        if parent:
            locations.append(Path(parent) / default_dir / 'energyplus.exe')

    found = []
    for exe in locations:
        try:
            exe = exe.resolve(strict=True)
            if exe not in found and all(p.is_file() for p in (exe, exe.parent / 'Energy+.idd', exe.parent / 'Energy+.schema.epJSON')):
                found.append(exe)
        except (OSError, RuntimeError):
            continue
    return {'paths': [str(exe) for exe in found]}
