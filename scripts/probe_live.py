#!/usr/bin/env python3
"""Probe actual game snapshots; only print aggregate diagnostics, never credentials."""
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'mcp_server/src'))
from ksp_assistant.client import BridgeClient, BridgeError

async def main(wait):
    client = BridgeClient(root / 'settings.local.json')
    deadline = time.monotonic() + wait
    last_state = None
    try:
        while True:
            try:
                health = await client.get('health')
                status = await client.document('status')
                state = ('connected', status['data'].get('scene'), status['data'].get('game_loaded'))
                if state != last_state:
                    print(json.dumps({'connection': state, 'documents': health.get('documents')}, ensure_ascii=False), flush=True)
                    last_state = state
                if status['data'].get('game_loaded'):
                    for route in ['capabilities', 'career', 'technologies', 'contracts', 'launch-complexes', 'programs', 'catalog/engines', 'performance']:
                        try:
                            doc = await client.document(route, limit=1) if route in {'technologies','catalog/engines'} else await client.document(route)
                            data = doc['data']
                            if route == 'performance': summary = data
                            elif route == 'capabilities': summary = {'adapters':data.get('adapters'), 'mods_count':len(data.get('mods',[]))}
                            elif route == 'career': summary = {'known_fields':[k for k,v in data.items() if v is not None]}
                            else: summary = {'items':data.get('total', len(data.get('items',[])))}
                            print(json.dumps({'document':route,'summary':summary,'warnings':doc.get('warnings')},ensure_ascii=False),flush=True)
                        except BridgeError as exc:
                            print(json.dumps({'document':route,'error':exc.code}),flush=True)
                        await asyncio.sleep(0.1)
                    return
            except BridgeError as exc:
                state = ('waiting',exc.code)
                if state != last_state:
                    print(json.dumps({'connection':state}),flush=True)
                    last_state = state
            if time.monotonic() >= deadline:
                return
            await asyncio.sleep(5)
    finally:
        await client.close()

if __name__ == '__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--wait',type=int,default=0)
    asyncio.run(main(parser.parse_args().wait))
