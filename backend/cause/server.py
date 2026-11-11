"""FastAPI server: runs the simulation and streams it over WebSocket.

The sim lives in this process and is advanced by one asyncio task, so there is no
IPC and no shared-state locking to get wrong. Each connected client gets the
`init` frame once, then a `state` frame every `broadcast_every` ticks.

Run:
    PYTHONPATH=backend python -m uvicorn cause.server:app --reload

`CAUSE_PRESET=demo` starts the world the demo needs (trust and anomalies on);
`CAUSE_PRESET=demo_comms` adds range-limited comms, for the comms overlay;
`CAUSE_PRESET=demo_bundles` uses CBBA task bundles, for the bundle overlay;
`CAUSE_PRESET=demo_altitude` flies three layers, for altitude and zone ceilings;
unset, the server runs the nominal config every experiment starts from.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import ValidationError

from . import commands
from .bidding.fixed import FixedFormulaBidPolicy
from .config import (
    AnomalyConfig,
    AuctionConfig,
    CommsConfig,
    ReservationConfig,
    SimConfig,
    TrustConfig,
)
from .metrics import MetricsLogger
from .schema import (
    Ack,
    AckError,
    RecordedCommand,
    Recording,
    ReplayFrame,
    StateFrame,
    StepPayload,
)
from .sim import COMMITMENT_POLICIES, POLICIES, Simulation, build_commitment_policy

logger = logging.getLogger("cause.server")


def _demo(config: SimConfig) -> SimConfig:
    """Everything claim #2 needs to be visible, plus some background anomalies.

    Trust as in the `trust_readings` campaign's full arm, but with faults early
    so a drone gets flagged within a couple of minutes of a live run. Not a
    measured condition: no result is quoted from this world.
    """
    trust = replace(
        TrustConfig(),
        sensing="reading",
        defect_rate=0.01,
        faulty_drones=2,
        fault_onset_min=200,
        fault_onset_max=600,
        crosscheck_share=0.3,
        update_trust=True,
        maintenance_pull=True,
    )
    return replace(config, trust=trust, anomalies=replace(AnomalyConfig(), rate=0.003))


def _demo_comms(config: SimConfig) -> SimConfig:
    """The demo world with range-limited comms (ADR 0013), for the comms overlay.

    A separate preset rather than a change to `demo`: recordings replay by preset
    name, so changing `demo` would make every saved demo recording drift. The
    default range (60 cells, relay on) leaves ~17% of drone-ticks out of contact
    in the `anomaly` world (Finding 30), visible without greying out the fleet.
    """
    return replace(_demo(config), comms=replace(CommsConfig(), enabled=True))


def _demo_bundles(config: SimConfig) -> SimConfig:
    """The demo world with replanned CBBA bundles (ADR 0017), for the bundle overlay.

    Separate from `demo` for the same replay reason as `demo_comms`, and never
    combined with it: the bundle resolvers refuse comms. The demo world has spare
    capacity, which is where bundles form at all (Finding 40).
    """
    return replace(_demo(config), auction=replace(AuctionConfig(), resolver="cbba"))


def _demo_altitude(config: SimConfig) -> SimConfig:
    """The demo world in 2.5D (ADR 0016), as the campaign's `anomaly_alt` arm flies it.

    Three layers with reservations on, so climbs, cruise layers and the
    dashboard's zone-ceiling picker all have something to show. Not a measured
    condition: altitude stays off by default (Finding 38).
    """
    demo = _demo(config)
    return replace(
        demo,
        grid=replace(demo.grid, layers=3),
        reservations=replace(ReservationConfig(), enabled=True),
    )


PRESETS: dict[str, Callable[[SimConfig], SimConfig]] = {
    "nominal": lambda config: config,
    "demo": _demo,
    "demo_comms": _demo_comms,
    "demo_bundles": _demo_bundles,
    "demo_altitude": _demo_altitude,
}


def make_simulation(
    seed: int = 42,
    policy_name: str = "fixed",
    preset: str = "nominal",
    commitment: str = "none",
) -> Simulation:
    config = PRESETS[preset](SimConfig(seed=seed))
    policy_cls = POLICIES[policy_name]
    policy = (
        policy_cls(config.weights) if policy_cls is FixedFormulaBidPolicy else policy_cls()
    )
    return Simulation(
        config,
        policy=policy,
        metrics=MetricsLogger(),
        commitment_policy=build_commitment_policy(commitment, config),
    )


# Commands that change the world, and so belong in a recording. Pause, speed and
# step change only when ticks happen, never what happens in them.
WORLD_ACTIONS = frozenset(
    {
        "select_region",
        "add_no_fly_zone",
        "remove_no_fly_zone",
        "inject_stress",
        "inject_anomalies",
        "set_commitment",
        "cancel_task",
        "set_task_priority",
    }
)


class Hub:
    """Owns the simulation and the set of connected clients.

    Per-client `path_rev` caches live here: each client is told a drone's route
    only when it changes, which keeps full-frame broadcasting cheap.

    It also records the run: every world command with the tick it was issued at.
    The sim is deterministic given (seed, preset, starting policy, command log),
    so that log *is* the run, and replay re-simulates it by re-issuing each
    command at its tick. Every tick goes through `advance()`, so a replay keeps
    up whether the loop or a manual step drives it.
    """

    def __init__(self, preset: str | None = None) -> None:
        self.preset = preset or os.environ.get("CAUSE_PRESET", "nominal")
        if self.preset not in PRESETS:
            # Fail loudly: a typo must not quietly run the nominal world.
            raise ValueError(f"unknown CAUSE_PRESET {self.preset!r}; known: {sorted(PRESETS)}")
        self.clients: dict[WebSocket, dict[str, int]] = {}
        self._task: asyncio.Task | None = None
        self.replay: Recording | None = None
        self._replay_next = 0
        self.sim: Simulation | None = None
        self._build(seed=42, commitment="none")

    def _build(self, seed: int, commitment: str) -> None:
        """A fresh world and an empty recording. Clients must be re-sent `init`."""
        speed = self.sim.speed_multiplier if self.sim is not None else 1.0
        self.sim = make_simulation(seed, preset=self.preset, commitment=commitment)
        self.sim.speed_multiplier = speed  # pace is the viewer's, not the world's
        self.recording = Recording(
            seed=seed,
            preset=self.preset,
            policy=self.sim.policy.name,
            commitment=commitment,
            end_tick=0,
        )
        for known in self.clients.values():
            known.clear()

    # -- ticking and commands -------------------------------------------------

    def advance(self) -> None:
        """One tick, issuing first any recorded command that falls due."""
        if self.replay is not None:
            log, tick = self.replay.commands, self.sim.state.tick
            while self._replay_next < len(log) and log[self._replay_next].tick <= tick:
                cmd = log[self._replay_next]
                self._replay_next += 1
                ack = self._issue(cmd.action, cmd.payload)
                if not ack.ok:
                    # Not possible for a recording this code wrote; a hand-edited
                    # one is treated as a live client's bad command would be.
                    logger.warning("replayed %s rejected: %s", cmd.action, ack.error)
        self.sim.tick()
        if (
            self.replay is not None
            and self._replay_next >= len(self.replay.commands)
            and self.sim.state.tick >= self.replay.end_tick
        ):
            self.replay = None  # played out: the run carries on live from here

    def handle(self, raw: dict[str, Any]) -> Ack:
        """A client command. World commands are recorded, and refused mid-replay."""
        action = raw.get("action")
        cmd_id = str(raw.get("cmd_id", "unknown"))
        if action in WORLD_ACTIONS and self.replay is not None:
            return Ack(
                cmd_id=cmd_id,
                ok=False,
                error=AckError(code="replaying", message="replay in progress"),
            )
        if action == "step":
            # Through advance(), not commands' own sim.tick(), so a replay keeps up.
            try:
                ticks = StepPayload.model_validate(raw.get("payload", {})).ticks
            except ValidationError as exc:
                return Ack(
                    cmd_id=cmd_id,
                    ok=False,
                    error=AckError(code="invalid_payload", message=exc.errors()[0]["msg"]),
                )
            was_paused = self.sim.state.paused
            self.sim.state.paused = False
            for _ in range(ticks):
                self.advance()
            self.sim.state.paused = was_paused
            return Ack(cmd_id=cmd_id, ok=True, result={"tick": self.sim.state.tick})
        return self._issue(action, raw.get("payload", {}), cmd_id)

    def _issue(self, action: Any, payload: Any, cmd_id: str = "replay") -> Ack:
        tick = self.sim.state.tick
        ack = commands.handle(
            self.sim, {"type": "cmd", "cmd_id": cmd_id, "action": action, "payload": payload}
        )
        if ack.ok and action in WORLD_ACTIONS:
            self.recording.commands.append(
                RecordedCommand(tick=tick, action=action, payload=payload)
            )
        return ack

    # -- recording and replay -------------------------------------------------

    def snapshot(self) -> Recording:
        """The run so far, ready to save. Replaying it ends at this tick."""
        return self.recording.model_copy(
            update={"end_tick": self.sim.state.tick, "commands": list(self.recording.commands)}
        )

    def start_replay(self, recording: Recording) -> None:
        """Rebuild the recording's world and play its commands back from tick 0.

        Commands replayed are recorded again as they land, so saving mid-replay
        or after it gives a recording of the same run.
        """
        if recording.preset not in PRESETS:
            raise ValueError(f"unknown preset {recording.preset!r}")
        if recording.policy != "fixed":
            # The server only ever runs `fixed`, so nothing else could have recorded.
            raise ValueError(f"recording uses policy {recording.policy!r}; server runs 'fixed'")
        if recording.commitment not in COMMITMENT_POLICIES:
            raise ValueError(f"unknown commitment {recording.commitment!r}")
        if any(c.action not in WORLD_ACTIONS for c in recording.commands):
            raise ValueError("recording holds a command that is not a world command")
        self.preset = recording.preset
        self.replay = recording
        self._replay_next = 0
        self._build(recording.seed, recording.commitment)

    def replay_frame(self) -> ReplayFrame | None:
        if self.replay is None:
            return None
        return ReplayFrame(
            end_tick=self.replay.end_tick,
            commands_total=len(self.replay.commands),
            commands_applied=self._replay_next,
        )

    def reset(self, seed: int | None = None) -> None:
        """Rebuild the world. Clients keep their connection but drop their caches.

        Ends any replay and starts a new recording. The preset and the preempt
        toggle survive, so the new recording starts from them.
        """
        self.replay = None
        self._build(
            seed if seed is not None else self.sim.config.seed,
            self.sim.commitment_policy.name,
        )

    # -- clients ----------------------------------------------------------------

    def frame(self, known: dict[str, int] | None = None) -> StateFrame:
        frame = commands.build_state_frame(self.sim, known)
        frame.recorded_commands = len(self.recording.commands)
        frame.replay = self.replay_frame()
        return frame

    async def reinit_all(self) -> None:
        """After a rebuild every client needs the new world's `init`, not only the
        one that asked: assets and obstacles change with the seed."""
        init = commands.build_init_frame(self.sim).model_dump()
        dead: list[WebSocket] = []
        for ws in list(self.clients):
            try:
                await ws.send_json(init)
                await self.push(ws)
            except (WebSocketDisconnect, RuntimeError):
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients[ws] = {}
        await ws.send_json(commands.build_init_frame(self.sim).model_dump())
        await self.push(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self.clients.pop(ws, None)

    async def push(self, ws: WebSocket) -> None:
        """Send one state frame to one client, respecting its path cache."""
        known = self.clients.get(ws)
        if known is None:
            return
        frame = self.frame(known)
        for drone in frame.drones:
            if drone.path is not None:
                known[drone.id] = drone.path_rev
        await ws.send_json(frame.model_dump())

    async def broadcast(self) -> None:
        dead: list[WebSocket] = []
        for ws in list(self.clients):
            try:
                await self.push(ws)
            except (WebSocketDisconnect, RuntimeError):
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)

    async def run(self) -> None:
        """The tick loop. One task drives the sim for every client."""
        counter = 0

        while True:
            # Read each pass: a reset or a replay swaps in a new sim.
            config = self.sim.config
            multiplier = self.sim.speed_multiplier
            try:
                if not self.sim.state.paused:
                    self.advance()
                    counter += 1
                    if counter % config.broadcast_every == 0:
                        await self.broadcast()
                else:
                    # Paused: keep pushing so a client connecting mid-pause, or
                    # one stepping manually, still sees current state.
                    await self.broadcast()
            except Exception:
                logger.exception("tick failed")

            await asyncio.sleep(1.0 / config.tick_rate_hz / max(multiplier, 0.01))


hub = Hub()


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    hub._task = asyncio.create_task(hub.run())
    logger.info("simulation started")
    yield
    hub._task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await hub._task


app = FastAPI(title="CAUSE", version="0.1.0", lifespan=lifespan)

# The Vite dev server runs on a different port, so the browser needs CORS. Any
# local port, not just 5173: Vite moves to 5174 when 5173 is taken, and with a
# fixed list the WebSocket still worked (no CORS) while save/replay failed.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {"status": "ok", **commands.state_summary(hub.sim.state)}


@app.get("/api/summary")
async def summary() -> dict[str, Any]:
    return hub.sim.metrics.summarise(hub.sim.state, hub.sim.config, hub.sim.policy.name)


@app.get("/api/recording")
async def recording() -> dict[str, Any]:
    """The run so far as (world, command log): save it, replay it later."""
    return hub.snapshot().model_dump()


@app.post("/api/replay")
async def replay(recording: Recording) -> dict[str, Any]:
    """Re-simulate a saved run from tick 0, on every connected dashboard."""
    try:
        hub.start_replay(recording)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await hub.reinit_all()
    return {"seed": recording.seed, "commands": len(recording.commands)}


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    await hub.connect(ws)
    try:
        while True:
            raw = await ws.receive_json()

            # `reset` rebuilds the simulation, so the hub handles it rather than
            # the command module, which only mutates an existing sim.
            if raw.get("action") == "reset":
                hub.reset(raw.get("payload", {}).get("seed"))
                await ws.send_json(
                    {
                        "type": "ack",
                        "cmd_id": raw.get("cmd_id", ""),
                        "ok": True,
                        "result": {"seed": hub.sim.config.seed},
                    }
                )
                await hub.reinit_all()
                continue

            ack = hub.handle(raw)
            await ws.send_json(ack.model_dump())
            # Push immediately so the manager sees the effect without waiting for
            # the next scheduled broadcast.
            if ack.ok:
                await hub.push(ws)

    except WebSocketDisconnect:
        hub.disconnect(ws)
    except Exception:
        logger.exception("websocket error")
        hub.disconnect(ws)
