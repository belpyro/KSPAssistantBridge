#!/usr/bin/env python3
import os
import pathlib
import subprocess
import sys
from build import ROOT, build

build(pathlib.Path(os.environ.get('KSP_ROOT', str(pathlib.Path.home() / 'Library/Application Support/Steam/steamapps/common/Kerbal Space Program'))))
plugins = ROOT / 'dist/GameData/KSPAssistantBridge/Plugins'
subprocess.run(['mcs', '-sdk:4.8', '-r:' + str(plugins / 'KSPAssistantBridge.Core.dll'), '-out:' + str(ROOT / 'dist/CoreHarness.exe'), str(ROOT / 'tests/CoreHarness.cs')], check=True)
env = {**os.environ, 'MONO_PATH': str(plugins), 'PYTHONPATH': str(ROOT / 'mcp_server/src')}
subprocess.run(['mono', str(ROOT / 'dist/CoreHarness.exe')], env=env, check=True)
subprocess.run([sys.executable, '-m', 'pytest', '-q', str(ROOT / 'mcp_server/tests'), str(ROOT / 'tests')], env=env, check=True)
