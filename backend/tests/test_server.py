"""WebSocket contract and command handling.

Frames and acks interleave on the socket -- a state broadcast can arrive between a
command and its ack. These tests therefore collect messages and route them by
`type`, never by arrival order, which is exactly how the frontend must behave too.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest
from cause import commands
from cause.config import SimConfig, TrustConfig
from cause.schema import SCHEMA_VERSION, InitFrame, Recording, StateFrame
from cause.server import Hub, app, make_simulation
from cause.sim import Simulation, build_policy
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


def test_maintenance_badge_is_quiet_with_trust_off() -> None:
    sim = make_simulation(seed=4)
    sim.run(200)
    assert not commands.build_init_frame(sim).config.trust_enabled
    assert {d.maintenance for d in commands.build_state_frame(sim).drones} == {"ok"}


@pytest.mark.parametrize(("pull", "expected"), [(False, "alerted"), (True, "in_service")])
def test_maintenance_badge_reports_flagged_drones(pull: bool, expected: str) -> None:
    """Without the pull an alert stands while the drone keeps flying; with it the
    drone is withdrawn and shows as in service, then comes back clear."""
    trust_config = replace(
        TrustConfig(),
        defect_rate=0.02,
        faulty_drones=2,
        crosscheck_share=0.5,
        update_trust=True,
        maintenance_pull=pull,
        sensing="reading",
        fault_onset_min=200,
        fault_onset_max=400,
    )
    config = replace(SimConfig(seed=4), trust=trust_config)
    sim = Simulation(config, policy=build_policy("urgency", config))
    assert commands.build_init_frame(sim).config.trust_enabled

    flagged: str | None = None
    for _ in range(4000):
        sim.tick()
        if sim.state.maintenance_alerts:
            flagged = sim.state.maintenance_alerts[0].drone_id
            break
    assert flagged is not None, "no drone was flagged"
    frame = {d.id: d for d in commands.build_state_frame(sim).drones}
    assert frame[flagged].maintenance == expected

    if pull:
        sim.run(config.trust.service_ticks + 1)
        assert sim.state.drones[flagged].in_service_until is None
        frame = {d.id: d for d in commands.build_state_frame(sim).drones}
        assert frame[flagged].maintenance == "ok"


def test_comms_overlay_is_off_with_comms_off() -> None:
    sim = make_simulation(seed=4)
    sim.run(100)
    assert not commands.build_init_frame(sim).config.comms_enabled
    assert all(d.in_contact for d in commands.build_state_frame(sim).drones)


def test_comms_overlay_reports_who_ground_hears() -> None:
    """`in_contact` is the tick's topology, relay included: a drone may be outside
    every base's circle and still in contact through a peer."""
    sim = make_simulation(seed=4, preset="demo_comms")
    init = commands.build_init_frame(sim)
    assert init.config.comms_enabled
    cells = sim.config.comms.range_cells
    assert init.base_stations[0].comms_range_m == pytest.approx(cells * 0.00018 * 111_320)

    seen_out = False
    for _ in range(600):
        sim.tick()
        topology = sim.topology
        assert topology is not None
        frame = commands.build_state_frame(sim)
        assert {d.id: d.in_contact for d in frame.drones} == {
            d: topology.ground_knows(d) for d in sim.state.drones
        }
        seen_out = seen_out or not all(d.in_contact for d in frame.drones)
    assert seen_out, "no drone ever left contact; the overlay would never show anything"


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


def test_cached_path_trims_by_path_index() -> None:
    """A route cached at one tick, sliced by a later frame's `path_index`, is what
    the drone has left to fly. Before `path_index` the client drew the whole
    cached route and joined the drone to its old start with a straight line."""
    sim = make_simulation(seed=4)
    sim.run(300)
    cached = {d.id: d for d in commands.build_state_frame(sim).drones}
    known = {i: d.path_rev for i, d in cached.items()}

    sim.run(5)
    checked = 0
    for frame in commands.build_state_frame(sim, known).drones:
        if frame.path is not None:
            continue  # replanned: a fresh route came with this frame
        drone = sim.state.drones[frame.id]
        left = [sim.grid.cell_to_latlon(c) for c in drone.path[drone.path_index :]]
        assert cached[frame.id].path is not None
        assert cached[frame.id].path[frame.path_index :] == left
        checked += drone.path_index > 0
    assert checked, "no drone advanced along a cached route; the test proves nothing"


def test_cleared_route_is_sent_empty_not_omitted() -> None:
    """None means "unchanged". A cleared route has to arrive as [], or the client
    keeps drawing the route the drone abandoned."""
    sim = make_simulation(seed=4)
    sim.run(300)
    drone = next(d for d in sim.state.drones.values() if d.path)
    known = {d.id: d.path_rev for d in sim.state.drones.values()}
    # What stop_reposition does to a staging drone; done directly because no
    # drone stages under the default idle policy.
    drone.path, drone.path_index = [], 0
    drone.path_rev += 1
    frame = {d.id: d for d in commands.build_state_frame(sim, known).drones}
    assert frame[drone.id].path == []


@pytest.mark.parametrize(
    ("origin", "allowed"),
    [
        ("http://localhost:5173", True),
        ("http://localhost:5174", True),  # Vite's fallback when 5173 is taken
        ("http://127.0.0.1:5175", True),
        ("http://evil.example", False),
        ("http://localhost.evil.example", False),
    ],
)
def test_cors_allows_any_local_dev_port(client, origin: str, allowed: bool) -> None:
    """Save/replay are REST calls and need CORS; the socket does not. A fixed
    5173 list left the dashboard live but unable to save once Vite moved ports."""
    res = client.get("/api/recording", headers={"Origin": origin})
    assert (res.headers.get("access-control-allow-origin") == origin) is allowed


def test_state_frame_reports_the_live_speed() -> None:
    """A reloaded tab must show the server's pace, not assume 1x."""
    sim = make_simulation(seed=4)
    sim.speed_multiplier = 4.0
    assert commands.build_state_frame(sim).speed == 4.0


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


def queue(sim: Simulation, action: str, payload: dict | None = None) -> dict[str, Any]:
    """Issue a command straight to the handler, as the socket would."""
    ack = commands.handle(
        sim, {"type": "cmd", "cmd_id": "t", "action": action, "payload": payload or {}}
    )
    assert ack.ok, ack.error
    return ack.result or {}


def test_shock_raises_anomalies_and_reports_its_recovery() -> None:
    sim = make_simulation(seed=4)
    sim.run(300)
    hit = queue(sim, "inject_anomalies")["assets"]
    assert hit > 0
    sim.tick()
    threshold = sim.config.tasks.generation_threshold
    shocked = [sim.state.assets[r.asset_id] for r in sim.shocks[0].anomalies]
    assert all(a.criticality >= threshold for a in shocked), "an untaskable asset was hit"

    frame = commands.build_state_frame(sim)
    (shock,) = frame.shocks
    assert shock.assets == hit and shock.commitment == "none"
    assert frame.metrics.anomalies_open >= hit
    assert shock.clearance_ticks is None

    for _ in range(4000):
        sim.tick()
        if commands.build_state_frame(sim).shocks[0].clearance_ticks is not None:
            break
    shock = commands.build_state_frame(sim).shocks[0]
    assert shock.answered == shock.assets
    assert shock.clearance_ticks is not None
    assert 0 < shock.mean_response_ticks <= shock.clearance_ticks


def test_shock_replays_from_the_command_log() -> None:
    """The shock draws nothing, so (seed, command log) still fixes the run."""

    def run() -> dict[str, Any]:
        sim = make_simulation(seed=4)
        sim.run(300)
        queue(sim, "inject_anomalies")
        sim.run(500)
        summary = sim.metrics.summarise(sim.state, sim.config, "x")
        summary.pop("run_id")
        return summary

    assert run() == run()


def test_preempt_toggle_takes_effect_and_pulls_drones_for_a_shock() -> None:
    sim = make_simulation(seed=4)
    sim.run(300)
    queue(sim, "set_commitment", {"policy": "preempt"})
    sim.tick()
    assert commands.build_state_frame(sim).commitment == "preempt"
    assert sim.commitment.preempt  # at once, not at the next decision

    queue(sim, "inject_anomalies")
    sim.run(300)
    assert sim.state.preemptions > 0
    assert commands.build_state_frame(sim).shocks[0].commitment == "preempt"

    queue(sim, "set_commitment", {"policy": "none"})
    sim.tick()
    assert commands.build_state_frame(sim).commitment == "none"
    assert not sim.commitment.preempt


def test_unknown_commitment_is_rejected() -> None:
    sim = make_simulation(seed=4)
    ack = commands.handle(
        sim,
        {"type": "cmd", "cmd_id": "t", "action": "set_commitment",
         "payload": {"policy": "energy_switch"}},
    )
    assert not ack.ok and ack.error.code == "invalid_payload"


def test_bundle_overlay_sees_what_the_drone_has_queued() -> None:
    """`demo_bundles` must actually queue work, or the overlay never shows."""
    sim = make_simulation(seed=4, preset="demo_bundles")
    assert sim.bundling and not sim.config.comms.enabled
    queued = False
    for _ in range(600):
        sim.tick()
        frame = commands.build_state_frame(sim)
        assert {d.id: d.bundle for d in frame.drones} == {
            d.id: list(d.bundle) for d in sim.state.drones.values()
        }
        queued = queued or any(len(d.bundle) > 1 for d in frame.drones)
    assert queued, "no drone ever queued a second task; the overlay would never show"


def test_a_zone_with_a_ceiling_blocks_only_the_layers_below_it() -> None:
    """The dashboard's zone ceiling sends `blocked_layers`; cruise flies over it."""
    sim = make_simulation(seed=4, preset="demo_altitude")
    assert commands.build_init_frame(sim).config.grid.layers == 3
    polygon = [[21.196, 81.286], [21.196, 81.289], [21.199, 81.289], [21.199, 81.286]]
    ack = commands.handle(
        sim,
        {"type": "cmd", "cmd_id": "c", "action": "add_no_fly_zone",
         "payload": {"polygon": polygon, "blocked_layers": [0, 1]}},
    )
    assert ack.ok
    sim.tick()  # zones are queued and land at the next tick boundary
    (zone,) = sim.grid.no_fly_zones.values()
    # A cell with no building on it: a static obstacle blocks every layer anyway.
    x, y = next((x, y) for x, y in zone.polygon_cells if not sim.grid.blocked[:, y, x].any())
    assert sim.grid.is_blocked((x, y, 0)) and sim.grid.is_blocked((x, y, 1))
    assert sim.grid.is_free((x, y, 2))
    (frame_zone,) = commands.build_state_frame(sim).no_fly_zones
    assert frame_zone.blocked_layers == [0, 1]


def test_reserved_cells_are_what_the_table_holds() -> None:
    sim = make_simulation(seed=4, preset="demo_altitude")
    seen = False
    for _ in range(200):
        sim.tick()
        for d in commands.build_state_frame(sim).drones:
            held = {(c[0], c[1]) for c in sim.reservations.cells_of(d.id)}
            assert set(d.reserved_cells) == held
            seen = seen or bool(held)
    assert seen
    # Off, nothing is sent at all.
    flat = make_simulation(seed=4, preset="demo")
    flat.run(50)
    assert all(not d.reserved_cells for d in commands.build_state_frame(flat).drones)


def test_recent_separation_events_reach_the_frame() -> None:
    """Without reservations the nominal fleet loses separation regularly (Finding 32)."""
    sim = make_simulation(seed=4)
    sim.run(1500)
    assert sim.state.separation_events > 0
    frame = commands.build_state_frame(sim)
    recent = [t for t, _, _ in sim.separation.recent
              if sim.state.tick - t <= commands.SEPARATION_SHOWN_TICKS]
    assert [s.tick for s in frame.separations] == recent
    assert len(frame.separations) <= 30


def test_demo_preset_turns_trust_on_and_a_typo_fails() -> None:
    sim = make_simulation(seed=4, preset="demo")
    assert commands.build_init_frame(sim).config.trust_enabled
    assert sim.config.anomalies.rate > 0
    # Recordings replay by preset name: comms must stay off in `demo` itself.
    assert not sim.config.comms.enabled
    assert not commands.build_init_frame(make_simulation(seed=4)).config.trust_enabled
    with pytest.raises(ValueError, match="CAUSE_PRESET"):
        Hub(preset="dmeo")


def test_reset_keeps_the_preset_and_the_preempt_toggle() -> None:
    hub = Hub(preset="demo")
    queue(hub.sim, "set_commitment", {"policy": "preempt"})
    hub.sim.tick()
    hub.reset(seed=7)
    assert hub.sim.config.seed == 7
    assert hub.sim.config.trust.update_trust
    assert hub.sim.commitment_policy.name == "preempt"


# -- record / replay ------------------------------------------------------


def hub_cmd(hub: Hub, action: str, payload: dict | None = None) -> Any:
    return hub.handle({"type": "cmd", "cmd_id": "t", "action": action, "payload": payload or {}})


def run_hub(hub: Hub, ticks: int) -> None:
    for _ in range(ticks):
        hub.advance()


def fingerprint(hub: Hub) -> dict[str, Any]:
    """Everything a divergence would show up in: metrics, positions, the zones."""
    summary = hub.sim.metrics.summarise(hub.sim.state, hub.sim.config, "x")
    summary.pop("run_id")
    return {
        "tick": hub.sim.state.tick,
        "summary": summary,
        "drones": {d.id: (d.pos, d.battery, d.state) for d in hub.sim.state.drones.values()},
        "zones": sorted(hub.sim.grid.no_fly_zones),
    }


def live_run() -> Hub:
    """Every kind of world command, including two in one tick and one while paused."""
    hub = Hub(preset="demo")
    grid = hub.sim.grid
    bounds = {"sw": grid.cell_to_latlon((5, 5, 0)), "ne": grid.cell_to_latlon((20, 20, 0))}
    run_hub(hub, 150)
    assert hub_cmd(hub, "inject_anomalies").ok
    assert hub_cmd(hub, "select_region", {"bounds": bounds, "priority": 4}).ok
    run_hub(hub, 120)
    assert hub_cmd(hub, "set_commitment", {"policy": "preempt"}).ok
    (s, w), (n, e) = bounds["sw"], bounds["ne"]
    polygon = [[s, w], [s, e], [n, e], [n, w]]
    zone = hub_cmd(hub, "add_no_fly_zone", {"polygon": polygon}).result["id"]
    hub_cmd(hub, "set_pause", {"paused": True})
    assert hub_cmd(hub, "step", {"ticks": 40}).ok
    assert hub_cmd(hub, "inject_stress", {"priority": 3}).ok
    hub_cmd(hub, "set_pause", {"paused": False})
    run_hub(hub, 200)
    assert hub_cmd(hub, "remove_no_fly_zone", {"id": zone}).ok
    run_hub(hub, 150)
    return hub


def test_recording_holds_only_world_commands() -> None:
    hub = live_run()
    recording = hub.snapshot()
    assert [c.action for c in recording.commands] == [
        "inject_anomalies", "select_region", "set_commitment", "add_no_fly_zone",
        "inject_stress", "remove_no_fly_zone",
    ]
    assert recording.end_tick == hub.sim.state.tick
    assert recording.seed == 42 and recording.preset == "demo" and recording.commitment == "none"


def test_replay_reproduces_the_live_run_exactly() -> None:
    """The point of record/replay: (seed, preset, command log) is the whole run."""
    live = live_run()
    recording = Recording.model_validate(json.loads(live.snapshot().model_dump_json()))

    replayer = Hub(preset="nominal")  # the recording's preset must win
    replayer.start_replay(recording)
    assert replayer.replay_frame().commands_total == len(recording.commands)
    while replayer.sim.state.tick < recording.end_tick:
        replayer.advance()

    assert replayer.replay is None, "replay should hand over to live at end_tick"
    assert fingerprint(replayer) == fingerprint(live)
    # Re-recorded as it played, so saving the replay gives the same run back.
    assert replayer.snapshot().commands == recording.commands


def test_world_commands_are_refused_mid_replay_but_pause_is_not() -> None:
    hub = Hub(preset="nominal")
    run_hub(hub, 50)
    hub_cmd(hub, "inject_anomalies")
    run_hub(hub, 50)
    recording = hub.snapshot()

    hub.start_replay(recording)
    ack = hub_cmd(hub, "inject_anomalies")
    assert not ack.ok and ack.error.code == "replaying"
    assert hub_cmd(hub, "set_pause", {"paused": True}).ok
    # Stepping still plays the log: the recorded shock lands at its tick.
    assert hub_cmd(hub, "step", {"ticks": 60}).ok
    assert len(hub.sim.shocks) == 1 and hub.sim.shocks[0].tick == 51


def test_step_right_after_pause_advances_every_tick() -> None:
    """Pause used to be queued as well as applied; the queued copy landed on the
    step's first tick and re-paused the sim, so "step 10" advanced one tick."""
    hub = Hub(preset="nominal")
    run_hub(hub, 5)
    hub_cmd(hub, "set_pause", {"paused": True})
    assert hub_cmd(hub, "step", {"ticks": 10}).result == {"tick": 15}
    assert hub.sim.state.paused


def test_reset_ends_a_replay_and_starts_a_new_recording() -> None:
    hub = Hub(preset="nominal")
    hub_cmd(hub, "inject_anomalies")
    run_hub(hub, 10)
    hub.start_replay(hub.snapshot())
    hub.reset()
    assert hub.replay is None
    assert hub.snapshot().commands == []


def test_bad_recordings_are_rejected(client) -> None:
    good = Hub(preset="nominal").snapshot().model_dump()
    for bad in (
        {**good, "preset": "dmeo"},
        {**good, "policy": "nearest"},
        {**good, "commands": [{"tick": 0, "action": "set_speed", "payload": {}}]},
    ):
        assert client.post("/api/replay", json=bad).status_code == 400
    assert client.post("/api/replay", json={**good, "version": 2}).status_code == 422
    assert client.get("/api/recording").json()["format"] == "cause-recording"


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


# -- manager task edits -------------------------------------------------------


def held_task(sim: Simulation, hub: Hub | None = None) -> Any:
    """Some task a drone is flying to, after running until there is one.

    With a hub, ticks go through `Hub.advance()` like every server tick.
    """
    for _ in range(400):
        if hub is not None:
            hub.advance()
        else:
            sim.tick()
        for t in sim.state.tasks.values():
            if t.status.value == "assigned" and t.origin == "auto":
                return t
    raise AssertionError("no task was ever assigned")


def test_cancel_releases_the_holder_and_snoozes_the_asset() -> None:
    sim = make_simulation(seed=4)
    task = held_task(sim)
    holder = sim.state.drones[task.assigned_drone_id]
    assert commands.handle(sim, {"type": "cmd", "cmd_id": "c", "action": "cancel_task",
                                 "payload": {"task_id": task.id}}).ok
    sim.tick()
    assert task.status.value == "cancelled" and task.assigned_drone_id is None
    assert holder.current_task_id != task.id and task.id not in holder.bundle

    def live_on_asset() -> list:
        return [t for t in sim.state.tasks.values()
                if t.asset_id == task.asset_id and t.status.value in ("open", "assigned")]

    sim.run(sim.config.tasks.cancel_snooze_ticks - 5)
    assert not live_on_asset(), "a cancelled task must not come straight back"
    # A manager flag is newer intent than the cancel, so it overrides the snooze.
    cell = sim.state.assets[task.asset_id].cell
    bounds = {"sw": sim.grid.cell_to_latlon(cell), "ne": sim.grid.cell_to_latlon(cell)}
    assert commands.handle(sim, {"type": "cmd", "cmd_id": "r", "action": "select_region",
                                 "payload": {"bounds": bounds, "priority": 3}}).ok
    sim.run(2)
    assert live_on_asset()
    # Cancelled work is neither done nor missed.
    frame = commands.build_state_frame(sim)
    total = sum(1 for t in sim.state.tasks.values() if t.status.value != "cancelled")
    done = sum(1 for t in sim.state.tasks.values() if t.status.value == "done")
    assert frame.metrics.completion_rate == round(done / total, 4)


def test_set_task_priority_applies_to_the_live_task() -> None:
    sim = make_simulation(seed=4)
    task = held_task(sim)
    asset = sim.state.assets[task.asset_id]
    before = asset.uncertainty
    assert commands.handle(sim, {"type": "cmd", "cmd_id": "p", "action": "set_task_priority",
                                 "payload": {"task_id": task.id, "priority": 5}}).ok
    sim.tick()
    assert task.priority == 5
    assert asset.uncertainty > before


def test_task_edits_are_refused_when_they_cannot_apply() -> None:
    sim = make_simulation(seed=4)
    sim.run(300)
    ack = commands.handle(sim, {"type": "cmd", "cmd_id": "x", "action": "cancel_task",
                                "payload": {"task_id": "task-99999"}})
    assert not ack.ok and ack.error.code == "not_found"
    done = next(t for t in sim.state.tasks.values() if t.status.value == "done")
    ack = commands.handle(sim, {"type": "cmd", "cmd_id": "y", "action": "cancel_task",
                                "payload": {"task_id": done.id}})
    assert not ack.ok and ack.error.code == "not_live"
    assert "cannot cancel" in ack.error.message
    ack = commands.handle(sim, {"type": "cmd", "cmd_id": "z", "action": "set_task_priority",
                                "payload": {"task_id": done.id, "priority": 2}})
    assert not ack.ok and ack.error.code == "not_live"


def test_task_edits_replay_exactly() -> None:
    """Both are world commands: a replay that dropped them would drift silently."""
    live = Hub(preset="nominal")
    first = held_task(live.sim, live)
    assert hub_cmd(live, "cancel_task", {"task_id": first.id}).ok
    run_hub(live, 60)
    second = held_task(live.sim, live)
    assert hub_cmd(live, "set_task_priority", {"task_id": second.id, "priority": 4}).ok
    run_hub(live, 120)
    recording = Recording.model_validate(json.loads(live.snapshot().model_dump_json()))
    assert [c.action for c in recording.commands] == ["cancel_task", "set_task_priority"]

    replayer = Hub(preset="nominal")
    replayer.start_replay(recording)
    while replayer.sim.state.tick < recording.end_tick:
        replayer.advance()
    assert fingerprint(replayer) == fingerprint(live)
