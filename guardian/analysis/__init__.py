"""Analyse de tendance : détection de fuites mémoire et de dérives progressives."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field


def linear_slope(points: list[tuple[float, float]]) -> float:
    """Pente (unités/seconde) par moindres carrés. 0.0 si insuffisant."""
    if len(points) < 3:
        return 0.0
    n = float(len(points))
    sum_x = sum(x for x, _ in points)
    sum_y = sum(y for _, y in points)
    sum_xy = sum(x * y for x, y in points)
    sum_xx = sum(x * x for x, _ in points)
    denominator = n * sum_xx - sum_x * sum_x
    if abs(denominator) < 1e-9:
        return 0.0
    return (n * sum_xy - sum_x * sum_y) / denominator


@dataclass
class TrendResult:
    slope_mb_per_min: float
    first_mb: float
    last_mb: float
    window_minutes: float
    samples: int
    growing: bool
    projected_mb_30min: float

    def as_dict(self) -> dict[str, float | int | bool]:
        return {
            "slope_mb_per_min": round(self.slope_mb_per_min, 2),
            "first_mb": round(self.first_mb, 1),
            "last_mb": round(self.last_mb, 1),
            "window_minutes": round(self.window_minutes, 1),
            "samples": self.samples,
            "growing": self.growing,
            "projected_mb_30min": round(self.projected_mb_30min, 1),
        }


@dataclass
class TrendTracker:
    """Historique glissant de consommation par application."""

    window_minutes: float = 120.0
    max_samples: int = 400
    _history: dict[str, deque[tuple[float, float]]] = field(default_factory=dict)

    def add(self, app: str, ts: float, rss_mb: float) -> None:
        series = self._history.setdefault(app, deque(maxlen=self.max_samples))
        series.append((ts, rss_mb))
        cutoff = ts - self.window_minutes * 60.0
        while series and series[0][0] < cutoff:
            series.popleft()

    def forget_gone_apps(self, present: set[str]) -> None:
        for app in list(self._history):
            if app not in present:
                # On conserve 10 minutes pour éviter les faux positifs d'app relancée.
                series = self._history[app]
                if series and series[-1][0] < series[0][0] + 600:
                    self._history.pop(app, None)

    def analyse(self, app: str) -> TrendResult | None:
        series = self._history.get(app)
        if not series or len(series) < 4:
            return None
        points = list(series)
        window = (points[-1][0] - points[0][0]) / 60.0
        if window < 1.0:
            return None
        slope_per_second = linear_slope(points)
        slope_per_minute = slope_per_second * 60.0
        first_mb = min(value for _, value in points)
        last_mb = points[-1][1]
        return TrendResult(
            slope_mb_per_min=slope_per_minute,
            first_mb=first_mb,
            last_mb=last_mb,
            window_minutes=window,
            samples=len(points),
            growing=slope_per_minute > 0,
            projected_mb_30min=last_mb + slope_per_minute * 30.0,
        )

    def all_trends(self) -> dict[str, TrendResult]:
        result: dict[str, TrendResult] = {}
        for app in list(self._history):
            trend = self.analyse(app)
            if trend is not None:
                result[app] = trend
        return result


@dataclass
class SwapTrend:
    """Détecte l'activité de swap excessive et la saturation imminente."""

    history: deque[float] = field(default_factory=lambda: deque(maxlen=60))
    window: int = 30

    def add(self, used_mb: float) -> None:
        self.history.append(used_mb)

    def saturation_eta_minutes(self, swap_total_mb: float, sample_interval_seconds: float) -> float | None:
        if len(self.history) < 5 or swap_total_mb <= 0:
            return None
        points = [(index * sample_interval_seconds / 60.0, value) for index, value in enumerate(self.history)]
        slope = linear_slope(points)
        if slope <= 0.5:
            return None
        remaining = swap_total_mb - self.history[-1]
        if remaining <= 0:
            return 0.0
        return remaining / slope
