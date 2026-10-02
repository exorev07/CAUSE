"""WebSocket contract and command handling.

Frames and acks interleave on the socket -- a state broadcast can arrive between a
command and its ack. These tests therefore collect messages and route them by
`type`, never by arrival order, which is exactly how the frontend must behave too.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from cause import commands
from cause.schema import SCHEMA_VERSION, InitFrame, StateFrame
from cause.server import app, make_simulation
from fastapi.testclient import TestClient


def drain(ws, count: int = 12) -> list[dict[str, Any]]:
    """Read up to `count` messages without blocking forever."""
    out: list[dict[str, Any]] = []
    for _ in range(count):
        try:
            out.append(ws.receive_json())
        except Exception:
            break
    return out


def acks(messages: list[dict[str, Any]], cmd_id: str) -> dict[str, Any] | None:
    for msg in messages:
        if msg.get("type") == "ack" and msg.get("cmd_id") == cmd_id:
            return msg
    return None


def send(ws, cmd_id: str, action: str, payload: dict | None = None) -> dict[str, Any]:
    ws.send_json(
        {"type": "cmd", "cmd_id": cmd_id, "action": action, "payload": payload or {}}
    )
    ack = acks(drain(ws, 6), cmd_id)
    assert ack is not None, f"no ack for {action}"
    return ack


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


# -- frame shape ----------------------------------------------------------


def test_init_frame_validates_against_schema(client) -> None:
    with client.websocket_connect("/ws") as ws:
        init = ws.receive_json()
        assert init["type"] == "init"
        assert init["schema_version"] == SCHEMA_VERSION
        InitFrame.model_validate(init)  # must not raise


def test_init_carries_the_static_payload(client) -> None:
    """Obstacles, asset metadata and bases ride in `init` once, not per tick."""
    with client.websocket_connect("/ws") as ws:
        init = ws.receive_json()
        assert len(init["obstacles"]) > 0
        assert len(init["assets"]) == init["config"]["n_drones"] * 6  # 60 assets, 10 drones
        assert len(init["base_stations"]) >= 1
        assert init["config"]["grid"]["origin"] == [21.1938, 81.2849]


def test_state_frame_validates_against_schema(client) -> None:
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()  # init
        state = ws.receive_json()
        assert state["type"] == "state"
        StateFrame.model_validate(state)


def test_positions_are_latlon_not_grid_cells(client) -> None:
    """Invariant: the backend owns the transform; the client never converts."""
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        state = ws.receive_json()
        for drone in state["drones"]:
            lat, lon = drone["pos"]
            assert 21.0 < lat < 21.5
            assert 81.0 < lon < 81.6


def test_state_frame_omits_static_asset_metadata(client) -> None:
    """Mutable fields only -- criticality and type came in `init`."""
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        state = ws.receive_json()
        asset = state["assets"][0]
        assert set(asset) == {"id", "uncertainty", "info_value", "last_inspected_tick"}


def test_frame_stays_small(client) -> None:
    """Full frames are only viable while they stay cheap. ~9 KB observed."""
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        state = ws.receive_json()
        assert len(json.dumps(state)) < 60_000


def test_path_is_cached_by_revision() -> None:
    """A drone's route is resent only when path_rev changes.

    Tested against the frame builder rather than the socket, so it does not
    depend on broadcast timing.
    """
    sim = make_simulation(seed=4)
    sim.run(300)

    known: dict[str, int] = {}
    first = commands.build_state_frame(sim, known)
    moving = [d for d in first.drones if d.path]
    assert moving, "expected at least one drone with a route"

    for drone in first.drones:
        if drone.path is not None:
            known[drone.id] = drone.path_rev

    second = commands.build_state_frame(sim, known)
    for drone in second.drones:
        if known.get(drone.id) == drone.path_rev:
            assert drone.path is None, f"{drone.id} resent an unchanged path"


# -- commands -------------------------------------------------------------


def test_pause_and_resume(client) -> None:
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        assert send(ws, "p1", "set_pause", {"paused": True})["result"]["paused"] is True
        assert send(ws, "p2", "set_pause", {"paused": False})["result"]["paused"] is False


def test_step_advances_exactly_n_ticks(client) -> None:
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        send(ws, "s0", "set_pause", {"paused": True})
        before = send(ws, "s1", "step", {"ticks": 1})["result"]["tick"]
        after = send(ws, "s2", "step", {"ticks": 10})["result"]["tick"]
        assert after - before == 10


def test_add_and_remove_no_fly_zone(client) -> None:
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ack = send(
            ws,
            "z1",
            "add_no_fly_zone",
            {
                "polygon": [
                    [21.196, 81.286],
                    [21.196, 81.289],
                    [21.199, 81.289],
                    [21.199, 81.286],
                ],
                "label": "crane op",
            },
        )
        assert ack["ok"]
        zone_id = ack["result"]["id"]
        assert ack["result"]["cells"] > 0

        assert send(ws, "z2", "remove_no_fly_zone", {"id": zone_id})["ok"]
        assert not send(ws, "z3", "remove_no_fly_zone", {"id": zone_id})["ok"]


def test_region_select_reports_affected_assets(client) -> None:
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ack = send(
            ws,
            "r1",
            "select_region",
            {"bounds": {"sw": [21.19, 81.28], "ne": [21.21, 81.30]}, "priority": 5},
        )
        assert ack["ok"]
        assert ack["result"]["cells"] > 0


def test_inject_stress_without_bounds_covers_the_map(client) -> None:
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ack = send(ws, "x1", "inject_stress", {"priority": 5})
        assert ack["ok"]
        assert ack["result"]["assets_in_region"] > 0


# -- error handling -------------------------------------------------------


def test_malformed_polygon_is_rejected_with_a_useful_message(client) -> None:
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ack = send(ws, "e1", "add_no_fly_zone", {"polygon": [[21.19, 81.28]]})
        assert not ack["ok"]
        assert ack["error"]["code"] == "invalid_payload"
        assert "polygon" in ack["error"]["message"]


def test_out_of_range_priority_is_rejected(client) -> None:
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ack = send(
            ws,
            "e2",
            "select_region",
            {"bounds": {"sw": [21.19, 81.28], "ne": [21.21, 81.30]}, "priority": 99},
        )
        assert not ack["ok"]


def test_unknown_action_is_rejected(client) -> None:
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ack = send(ws, "e3", "not_a_real_action", {})
        assert not ack["ok"]
        assert ack["error"]["code"] in ("invalid_command", "unknown_action")


def test_bad_command_does_not_break_the_socket(client) -> None:
    """A rejected command must not end the session."""
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        assert not send(ws, "e4", "add_no_fly_zone", {"polygon": []})["ok"]
        assert send(ws, "ok1", "set_pause", {"paused": True})["ok"]


# -- http endpoints -------------------------------------------------------


def test_health_endpoint(client) -> None:
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["drones"] == 10


def test_summary_endpoint_is_serialisable(client) -> None:
    body = client.get("/api/summary").json()
    assert "completion_rate" in body
    assert body["policy"] == "fixed"
