import asyncio
import sqlite3
import pytest

from ksp_assistant.client import BridgeClient, BridgeError
from ksp_assistant.history import History


async def test_recording_dedup_flush_and_offline_history(connection_config, tmp_path):
    client = BridgeClient(connection_config)
    recorder = History(tmp_path / 'history.sqlite3', client)
    try:
        initial = await recorder.start(5)
        await asyncio.sleep(0.45)
        await recorder.stop()
        # The C# fixture has a stable snapshot revision: repeated polls must not duplicate data.
        assert recorder.sample_count == 1
        rows = recorder.samples(initial['recording_id'])['items']
        assert len(rows) == 1 and rows[0]['data']['surface_speed_m_s'] == 2200
        assert recorder.list_recordings()[0]['state'] == 'stopped'
        assert not recorder.status()['active']
    finally:
        await recorder.close()
        await client.close()


async def test_missing_config_is_diagnostic_not_startup_failure(tmp_path):
    client = BridgeClient(tmp_path / 'missing.json')
    try:
        with pytest.raises(BridgeError) as error:
            await client.get('health')
        assert error.value.code == 'configuration_required'
    finally:
        await client.close()
