"""Seeded scripted weather. Deliberately not a live API.

A live per-tick feed would make experiment runs irreproducible and add a network
failure mode to live demos. The safety floor consumes this exactly as it would
real data. See docs/decisions/0006-seeded-weather-not-live-api.md.

Because onset is controllable, the safety-floor experiment can place a storm at a
chosen tick instead of waiting for one to happen.
"""

from __future__ import annotations

import math

import numpy as np

from .config import WeatherConfig
from .types import WeatherState


class WeatherModel:
    """Sinusoidal baseline plus seeded noise, with optional scripted storms."""

    def __init__(
        self,
        config: WeatherConfig,
        rng: np.random.Generator,
        severe_threshold: float,
        storms: list[tuple[int, int, float]] | None = None,
    ) -> None:
        self.config = config
        self.rng = rng
        self.severe_threshold = severe_threshold
        # (start_tick, duration, peak_wind) -- scripted events for experiments.
        self.storms = storms or []
        self.state = WeatherState(wind_speed=config.base_wind, is_severe=False)

    def step(self, tick: int) -> WeatherState:
        c = self.config

        # Slow diurnal-ish cycle so wind is not constant.
        phase = 2.0 * math.pi * (tick % c.gust_period_ticks) / c.gust_period_ticks
        wind = c.base_wind + 0.5 * c.gust_amplitude * (1.0 + math.sin(phase))

        # Small seeded jitter. Drawn from state.rng, so it stays reproducible.
        wind += float(self.rng.normal(0.0, 0.35))

        # Scripted storms ramp up and back down rather than switching on, so the
        # fleet has a chance to react before the floor trips.
        for start, duration, peak in self.storms:
            if start <= tick < start + duration:
                progress = (tick - start) / max(1, duration)
                envelope = math.sin(math.pi * progress)
                wind = max(wind, c.base_wind + (peak - c.base_wind) * envelope)

        wind = max(0.0, wind)
        self.state = WeatherState(
            wind_speed=wind,
            is_severe=wind > self.severe_threshold,
        )
        return self.state
