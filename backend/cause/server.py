"""FastAPI server: runs the simulation and streams it over WebSocket.

The sim lives in this process and is advanced by one asyncio task, so there is no
IPC and no shared-state locking to get wrong. Each connected client gets the
`init` frame once, then a `state` frame every `broadcast_every` ticks.

Run:
    PYTHONPATH=backend python -m uvicorn cause.server:app --reload
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from . import commands
from .bidding.fixed import FixedFormulaBidPolicy
from .config import SimConfig
from .metrics import MetricsLogger
from .sim import POLICIES, Simulation

logger = logging.getLogger("cause.server")


def make_simulation(seed: int = 42, policy_name: str = "fixed") -> Simulation:
    config = SimConfig(seed=seed)
    policy_cls = POLICIES[policy_name]
    policy = (
        policy_cls(config.weights) if policy_cls is FixedFormulaBidPolicy else policy_cls()
    )
    return Simulation(config, policy=policy, metrics=MetricsLogger())


class Hub:
    """Owns the simulation and the set of connected clients.

    Per-client `path_rev` caches live here: each client is told a drone's route
    only when it changes, which keeps full-frame broadcasting cheap.
    """

    def __init__(self) -> None:
        self.sim = make_simulation()
        self.clients: dict[WebSocket, dict[str, int]] = {}
        self._task: asyncio.Task | None = None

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
        frame = commands.build_state_frame(self.sim, known)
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
        config = self.sim.config
        interval = 1.0 / config.tick_rate_hz
        counter = 0

        while True:
            multiplier = getattr(self.sim, "speed_multiplier", 1.0)
            try:
                if not self.sim.state.paused:
                    self.sim.tick()
                    counter += 1
                    if counter % config.broadcast_every == 0:
                        await self.broadcast()
                else:
                    # Paused: keep pushing so a client connecting mid-pause, or
                    # one stepping manually, still sees current state.
                    await self.broadcast()
            except Exception:
                logger.exception("tick failed")

            await asyncio.sleep(interval / max(multiplier, 0.01))

    def reset(self, seed: int | None = None) -> None:
        """Rebuild the world. Clients keep their connection but drop their caches."""
        current = self.sim.config.seed
        self.sim = make_simulation(seed if seed is not None else current)
        for known in self.clients.values():
            known.clear()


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

# The Vite dev server runs on a different port, so the browser needs CORS.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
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
                await ws.send_json(commands.build_init_frame(hub.sim).model_dump())
                await hub.push(ws)
                continue

            ack = commands.handle(hub.sim, raw)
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
