import json

import httpx
import pytest

from ksp_assistant.client import BridgeClient, BridgeError
from conftest import TOKEN


async def test_real_csharp_http_auth_etag_and_snapshot(bridge_url):
    async with httpx.AsyncClient(trust_env=False) as http:
        assert (await http.get(bridge_url + "/api/v1/status")).status_code == 401
        auth = {"Authorization": "Bearer " + TOKEN}
        response = await http.get(bridge_url + "/api/v1/status", headers=auth)
        assert response.status_code == 200
        assert response.json()["data"]["scene"] == "EDITOR"
        assert response.json()["epoch"] == "fixture"
        cached = await http.get(bridge_url + "/api/v1/status", headers={**auth, "If-None-Match": response.headers["etag"]})
        assert cached.status_code == 304
        bundle = (await http.get(bridge_url + "/api/v1/snapshot?include=status,editor", headers=auth)).json()
        assert {doc["epoch"] for doc in bundle["documents"].values()} == {"fixture"}
        assert (await http.post(bridge_url + "/api/v1/status", headers=auth)).status_code == 405


async def test_pagination_search_and_research_vs_purchase(bridge_url):
    async with httpx.AsyncClient(trust_env=False, headers={"Authorization": "Bearer " + TOKEN}) as http:
        page = (await http.get(bridge_url + "/api/v1/catalog/parts", params={"available": "true", "limit": 1})).json()["data"]
        assert page["total"] == 1
        assert page["items"][0]["title"] == "РД-100"
        assert page["items"][0]["purchased"] is False
        second = (await http.get(bridge_url + "/api/v1/catalog/parts", params={"offset": 1, "limit": 1})).json()["data"]
        assert second["items"][0]["id"] == "rd103"
        unmatched_page = (await http.get(bridge_url + "/api/v1/catalog/parts", params={"search": "nonexistent"})).json()["data"]
        assert unmatched_page["total"] == 0


async def test_client_reloads_token_and_honors_304(connection_config):
    client = BridgeClient(connection_config)
    try:
        first = await client.document("editor")
        assert await client.document("editor") is first
        config = json.loads(connection_config.read_text())
        config["token"] = "incorrect-token-0123456789abcdef0123456789"
        connection_config.write_text(json.dumps(config))
        with pytest.raises(BridgeError) as error:
            await client.document("editor")
        assert error.value.code == "unauthorized"
    finally:
        await client.close()


async def test_event_cursor(bridge_url):
    async with httpx.AsyncClient(trust_env=False, headers={"Authorization": "Bearer " + TOKEN}) as http:
        data = (await http.get(bridge_url + "/api/v1/events?after=0")).json()
        assert data["items"][0]["type"] == "stage_activated"
        after = data["latest_sequence"]
        assert (await http.get(bridge_url + "/api/v1/events", params={"after": after})).json()["items"] == []


async def test_lan_listener_accepts_hostname_without_specific_address(lan_bridge_url, tmp_path):
    hostname_url = lan_bridge_url.replace("127.0.0.1", "localhost")
    config = tmp_path / "connection.json"
    config.write_text(json.dumps({"url": hostname_url, "token": TOKEN}))
    client = BridgeClient(config)
    try:
        assert (await client.get("health"))["epoch"] == "fixture"
        async with httpx.AsyncClient(trust_env=False) as http:
            assert (await http.get(lan_bridge_url + "/api/v1/health")).status_code == 401
            assert (await http.get(hostname_url + "/", headers={"Authorization": "Bearer " + TOKEN})).status_code in {400, 404}
    finally:
        await client.close()
