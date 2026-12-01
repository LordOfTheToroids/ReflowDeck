"""A first-order joint-temperature estimate from a sampled oven trace."""

import math


def estimate_joint(points, lag_seconds, initial_c=None):
    """Integrate the thermal lag with linear interpolation between oven samples."""
    if not math.isfinite(lag_seconds) or lag_seconds <= 0:
        raise ValueError("Thermal lag must be a positive number of seconds.")
    if initial_c is not None and (not math.isfinite(initial_c) or initial_c < -273.15):
        raise ValueError("Enter a valid starting PCB temperature.")
    if not points:
        return []

    previous_time, previous_oven = points[0]
    joint = float(previous_oven) if initial_c is None else initial_c
    estimates = [(previous_time, joint)]
    for elapsed, oven in points[1:]:
        interval = elapsed - previous_time
        if interval < 0:
            raise ValueError("Temperature samples must be in time order.")
        if interval:
            fraction = interval / lag_seconds
            gain = -math.expm1(-fraction)
            ramp_weight = fraction / 2 if fraction < 1e-5 else 1 - gain / fraction
            joint += (previous_oven - joint) * gain + (oven - previous_oven) * ramp_weight
        estimates.append((elapsed, joint))
        previous_time, previous_oven = elapsed, oven
    return estimates


def seconds_above(points, threshold):
    total = 0.0
    for (start, before), (end, after) in zip(points, points[1:]):
        duration = end - start
        if before > threshold and after > threshold:
            total += duration
        elif max(before, after) > threshold:
            total += duration * (max(before, after) - threshold) / abs(after - before)
    return total


def sample_curve(points):
    """Interpolate a planned oven curve for an offline thermal preview."""
    if not points:
        return []
    step = max(1, (points[-1][0] - points[0][0]) / 1800)
    samples = [tuple(points[0])]
    for (start, before), (end, after) in zip(points, points[1:]):
        pieces = max(1, math.ceil((end - start) / step))
        for piece in range(1, pieces):
            fraction = piece / pieces
            samples.append((start + fraction * (end - start), before + fraction * (after - before)))
        samples.append((end, after))
    return samples
