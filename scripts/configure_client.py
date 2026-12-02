#!/usr/bin/env python3
"""Import the connection JSON without printing its secret token."""
import argparse
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument('connection_json', type=Path)
args = parser.parse_args()
data = json.loads(args.connection_json.read_text(encoding='utf-8-sig'))
url, token = data['url'].rstrip('/'), data['token']
parsed = urlsplit(url)
if parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
    raise SystemExit('Invalid connection URL')
if not isinstance(token, str) or not 32 <= len(token) <= 128 or any(c.isspace() for c in token):
    raise SystemExit('Invalid connection token')
target = root / 'settings.local.json'
fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
try:
    os.fchmod(fd, 0o600)
    os.write(fd, (json.dumps({'url': url, 'token': token}, indent=2) + '\n').encode())
finally:
    os.close(fd)
print('Connection saved to', target)
