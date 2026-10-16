import pytest
from fastapi.testclient import TestClient

import settings_manager
from web_server import ANY_HOST, create_app


@pytest.fixture
def client(isolated_settings):
    app = create_app(demo=True, settings_path=isolated_settings)
    with TestClient(app, base_url="http://localhost") as test_client:
        yield test_client


def test_boards_endpoint_lists_all_boards(client):
    data = client.get("/api/boards").json()
    models = [board["model"] for board in data["boards"]]
    assert models == ["ER21C", "ER41C", "ER81C", "ERK1C", "ER21T", "ER41T"]
    assert data["max_channels"] == 20 and data["demo"] is True


def test_index_and_vendored_assets_are_served_locally(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "http://" not in page.text and "https://" not in page.text   # no CDN dependency
    assert client.get("/static/vendor/uPlot.iife.min.js").status_code == 200
    assert "default-src 'self'" in page.headers["content-security-policy"]


def test_board_selection_and_per_board_prefs_persist(client, isolated_settings):
    patch = {"model": "ER41T", "board_prefs": {"ER41T": {"sample_rate_hz": 250, "channels": [0, 2]}}}
    assert client.post("/api/settings", json=patch).status_code == 200
    again = {"board_prefs": {"ER21C": {"channels": [1]}}}
    assert client.post("/api/settings", json=again).status_code == 200
    saved = settings_manager.load_settings(isolated_settings)
    assert saved["model"] == "ER41T"
    assert saved["board_prefs"]["ER41T"] == {"sample_rate_hz": 250.0, "channels": [0, 2]}
    assert saved["board_prefs"]["ER21C"] == {"channels": [1]}
    assert client.get("/api/settings").json()["model"] == "ER41T"


@pytest.mark.parametrize("patch", [
    {"model": "NOPE"},
    {"baudrate": 7},
    {"sample_rate_hz": -5},
    {"colors": {"TEXT": "red"}},
    {"colors": {"CHANNELS": "#000000"}},
    {"channel_colors": ["#12"]},
    {"board_prefs": {"NOPE": {"channels": [0]}}},
    {"board_prefs": {"ER41T": {"channels": [99]}}},
    {"unexpected": 1},
])
def test_invalid_settings_are_rejected(client, patch):
    assert client.post("/api/settings", json=patch).status_code == 422


def test_palette_update_and_reset(client):
    result = client.post("/api/settings", json={"colors": {"ACCENT": "#112233"}, "channel_colors": ["#445566"]}).json()
    assert result["palette"]["colors"]["ACCENT"] == "#112233"
    assert result["palette"]["channels"][0] == "#445566"
    assert len(result["palette"]["channels"]) == 20
    reset = client.post("/api/palette/reset").json()
    assert reset["colors"]["ACCENT"] == "#64F3BD"


def test_cross_origin_writes_are_rejected(client):
    hostile = {"Origin": "http://evil.example"}
    assert client.post("/api/settings", json={"model": "ER41T"}, headers=hostile).status_code == 403
    assert client.post("/api/start", json={"model": "ER21C", "sample_rate_hz": 10, "channels": [0]},
                       headers=hostile).status_code == 403
    assert client.post("/api/stop", headers=hostile).status_code == 403
    assert client.post("/api/connect", json={"port": "COM1"}, headers=hostile).status_code == 403
    assert client.get("/api/settings").json()["model"] == "ER21C"


def test_same_origin_write_is_allowed(client):
    response = client.post("/api/settings", json={"model": "ER41T"}, headers={"Origin": "http://localhost"})
    assert response.status_code == 200


def test_requests_without_origin_still_work(client):
    # curl and the test harness send no Origin; the Host guard alone covers them.
    body = {"model": "ER21C", "sample_rate_hz": 10, "channels": [0]}
    assert client.post("/api/start", json=body).status_code == 200
    assert client.post("/api/stop").status_code == 200


@pytest.mark.parametrize("host", ["evil.example:8000", "127.0.0.1.evil.example", "localhost.evil.example", ""])
def test_writes_from_a_foreign_host_are_rejected(client, host):
    # DNS rebinding: the hostile page is same-origin with itself (Host == Origin),
    # so only the Host check can stop it.
    headers = {"Host": host, "Origin": f"http://{host}"}
    assert client.post("/api/settings", json={"model": "ER41T"}, headers=headers).status_code == 403
    assert client.post("/api/start", json={"model": "ER21C", "sample_rate_hz": 10, "channels": [0]},
                       headers=headers).status_code == 403


@pytest.mark.parametrize("host", ["127.0.0.1:8000", "localhost", "[::1]:8000", "LOCALHOST:8000"])
def test_loopback_hosts_are_accepted(client, host):
    headers = {"Host": host, "Origin": f"http://{host}"}
    assert client.post("/api/settings", json={"model": "ER41T"}, headers=headers).status_code == 200


def test_allow_remote_waives_the_host_guard(isolated_settings):
    app = create_app(demo=True, settings_path=isolated_settings, allowed_hosts={ANY_HOST})
    with TestClient(app, base_url="http://lab-pc.lan:8000") as remote_client:
        response = remote_client.post("/api/settings", json={"model": "ER41T"},
                                      headers={"Origin": "http://lab-pc.lan:8000"})
        assert response.status_code == 200


def test_websocket_rejects_foreign_origin(client):
    with pytest.raises(Exception):
        with client.websocket_connect("/ws", headers={"host": "localhost", "origin": "http://evil.example"}):
            pass


def test_websocket_rejects_a_rebound_hostname(client):
    with pytest.raises(Exception):
        with client.websocket_connect(
            "/ws", headers={"host": "evil.example:8000", "origin": "http://evil.example:8000"}
        ):
            pass


def test_start_validation_and_stream(client):
    bad = client.post("/api/start", json={"model": "ER21C", "sample_rate_hz": 250, "channels": [0]})
    assert bad.status_code == 422
    # uvicorn always sends a Host header on the upgrade; TestClient does not.
    with client.websocket_connect("/ws", headers={"host": "localhost"}) as socket:
        assert socket.receive_json()["type"] == "status"
        started = client.post("/api/start", json={"model": "ER41T", "sample_rate_hz": 50, "channels": [0, 3]})
        assert started.status_code == 200
        seen_batch = False
        for _ in range(20):
            message = socket.receive_json()
            if message["type"] == "batch":
                assert set(message["ch"]) <= {"0", "3"}
                seen_batch = True
                break
        assert seen_batch
        assert client.post("/api/stop").status_code == 200


def test_start_twice_returns_conflict(client):
    body = {"model": "ER21C", "sample_rate_hz": 10, "channels": [0]}
    assert client.post("/api/start", json=body).status_code == 200
    assert client.post("/api/start", json=body).status_code == 409
    client.post("/api/stop")


def test_connect_unknown_port_is_refused(isolated_settings):
    app = create_app(demo=False, settings_path=isolated_settings)
    with TestClient(app, base_url="http://localhost") as real_client:
        response = real_client.post("/api/connect", json={"port": "socket://127.0.0.1:1"})
        assert response.status_code == 422
        started = real_client.post("/api/start", json={"model": "ER21C", "sample_rate_hz": 10, "channels": [0]})
        assert started.status_code == 409          # not connected
