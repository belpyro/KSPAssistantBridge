#!/usr/bin/env python3
"""Build against private local KSP assemblies; never copy them into the release."""
import argparse
import pathlib
import os
import shutil
import subprocess
import sys
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]

def build(ksp_root: pathlib.Path) -> pathlib.Path:
    candidates = [ksp_root / 'KSP_x64_Data/Managed', ksp_root / 'KSP_Data/Managed', ksp_root / 'KSP.app/Contents/Resources/Data/Managed']
    managed = next((p for p in candidates if (p / 'Assembly-CSharp.dll').exists()), None)
    if managed is None:
        raise SystemExit('Assembly-CSharp.dll not found. Pass --ksp-root with a KSP 1.12.x installation.')
    compiler = shutil.which('mcs')
    if not compiler:
        raise SystemExit('Mono mcs is required for this build script; SDK projects are also supplied.')
    out = ROOT / 'dist/GameData/KSPAssistantBridge/Plugins'
    out.mkdir(parents=True, exist_ok=True)
    core = sorted((ROOT / 'src/KSPAssistantBridge.Core').glob('*.cs'))
    subprocess.run([compiler, '-sdk:4.8', '-langversion:7.2', '-optimize+', '-target:library', '-r:System.Runtime.Serialization', '-out:' + str(out / 'KSPAssistantBridge.Core.dll'), *map(str, core)], check=True)
    refs = ['Assembly-CSharp.dll', 'UnityEngine.dll', 'UnityEngine.CoreModule.dll', 'UnityEngine.IMGUIModule.dll', 'UnityEngine.TextRenderingModule.dll', 'UnityEngine.UI.dll', 'UnityEngine.AnimationModule.dll']
    plugin = sorted((ROOT / 'src/KspPlugin').glob('*.cs'))
    subprocess.run([compiler, '-sdk:4.8', '-langversion:7.2', '-optimize+', '-target:library', '-out:' + str(out / 'KSPAssistantBridge.dll'), '-r:' + str(out / 'KSPAssistantBridge.Core.dll'), *['-r:' + str(managed / name) for name in refs], *map(str, plugin)], check=True)
    print(out)
    subprocess.run([sys.executable, ROOT / "scripts/package.py"], check=True)
    return out

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--ksp-root', type=pathlib.Path, default=pathlib.Path(os.environ.get('KSP_ROOT', str(pathlib.Path.home() / 'Library/Application Support/Steam/steamapps/common/Kerbal Space Program'))))
    build(parser.parse_args().ksp_root)
