"""
Units: turn values like "130 degrees C", "100 gallon", "208/120 V", "13,000 ft" into
numbers in one common unit, so code (not the AI) can compare spec and product.

Kept deliberately small and explicit: every unit we accept is listed below. An unknown
unit is never guessed: compare() returns None and the finding goes to human review.

Person A owns this file.
"""
from __future__ import annotations

import re

# unit -> (dimension, factor to base unit); temperature handled separately
_UNITS: dict[str, tuple[str, float]] = {}


def _add(dim: str, factor: float, *names: str) -> None:
    for n in names:
        _UNITS[n] = (dim, factor)


_add("power_kw", 1.0, "kw", "kwe", "kilowatt", "kilowatts")
_add("power_kw", 1000.0, "mw", "megawatt", "megawatts")
_add("power_kw", 0.001, "w", "watt", "watts")
_add("apparent_kva", 1.0, "kva", "kilovolt-ampere", "kilovolt-amperes")
_add("apparent_kva", 1000.0, "mva")
_add("voltage_v", 1.0, "v", "volt", "volts", "vac", "vdc", "v ac", "v dc", "volts ac", "volts dc")
_add("voltage_v", 1000.0, "kv", "kilovolt", "kilovolts")
_add("current_a", 1.0, "a", "amp", "amps", "ampere", "amperes", "amps per battery")
_add("current_a", 1000.0, "ka", "kiloampere", "kiloamperes")
_add("frequency_hz", 1.0, "hz", "hertz")
_add("percent", 1.0, "%", "percent", "pct")
_add("volume_l", 1.0, "l", "liter", "liters", "litre", "litres")
_add("volume_l", 3.78541, "gal", "gallon", "gallons", "us gallon", "us gallons")
_add("length_m", 1.0, "m", "meter", "meters", "metre", "metres")
_add("length_m", 0.001, "mm", "millimeter", "millimeters")
_add("length_m", 0.0254, "in", "inch", "inches")
_add("length_m", 0.3048, "ft", "feet", "foot")
_add("mass_kg", 1.0, "kg", "kilogram", "kilograms")
_add("mass_kg", 0.453592, "lb", "lbs", "pound", "pounds")
_add("speed_rpm", 1.0, "rpm", "r/min")
_add("time_s", 1.0, "s", "sec", "second", "seconds")
_add("time_s", 60.0, "min", "minute", "minutes")
_add("time_s", 3600.0, "h", "hr", "hour", "hours")
_add("time_s", 31_557_600.0, "year", "years", "yr")
_add("sound_dba", 1.0, "dba", "db(a)", "db")
_add("speed_mph", 1.0, "mph")

_TEMP_C = {"c", "°c", "ºc", "degc", "deg c", "degree c", "degrees c", "celsius"}
_TEMP_F = {"f", "°f", "ºf", "degf", "deg f", "degree f", "degrees f", "fahrenheit"}


def clean_unit(unit: str | None) -> str:
    u = (unit or "").strip().lower().replace("°", "°").replace(".", "")
    u = re.sub(r"\s+", " ", u)
    return u


def to_base(value: float, unit: str | None) -> tuple[str, float] | None:
    """(dimension, value in base unit) or None if the unit is unknown.
    Temperatures go to °C. A missing unit stays 'count' (e.g. 4 poles, 3 phases)."""
    u = clean_unit(unit)
    if u in _TEMP_C:
        return ("temp_c", value)
    if u in _TEMP_F:
        return ("temp_c", (value - 32) * 5 / 9)
    if u == "":
        return ("count", value)
    if u in _UNITS:
        dim, f = _UNITS[u]
        return (dim, value * f)
    return None


def numbers_in(text: str | None) -> list[float]:
    """All numbers in a text, e.g. '120/208 | 277/480' -> [120, 208, 277, 480]; '13,000' -> 13000."""
    t = (text or "").replace(",", "")
    return [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", t)]


def voltage_options(text: str | None) -> list[frozenset[float]]:
    """'120/208 | 277/480' -> [{120,208}, {277,480}]: each option is a set (order does not matter)."""
    opts = [o for o in re.split(r"[|;,]|\bor\b", text or "") if o.strip()]
    return [frozenset(numbers_in(o)) for o in opts if numbers_in(o)]


def compare(op: str, req_value: float | None, req_max: float | None, req_unit: str | None,
            prod_value: float | None, prod_max: float | None, prod_unit: str | None,
            rel_tol: float = 0.01) -> bool | None:
    """Compare a requirement with a product value. True = meets, False = does not meet,
    None = cannot compare (missing value, unknown or incompatible units)."""
    if req_value is None or prod_value is None:
        return None
    r = to_base(req_value, req_unit)
    p = to_base(prod_value, prod_unit)
    if r is None or p is None:
        return None
    # a unitless number may be compared with anything only if the other side is also unitless
    if r[0] != p[0]:
        return None
    rv, pv = r[1], p[1]
    pmax = to_base(prod_max, prod_unit)[1] if prod_max is not None and to_base(prod_max, prod_unit) else pv
    rmax = to_base(req_max, req_unit)[1] if req_max is not None and to_base(req_max, req_unit) else rv
    tol = abs(rv) * rel_tol + 1e-9

    if op == ">=":
        return pmax >= rv - tol
    if op == "<=":
        return pv <= rv + tol
    if op == "==":
        return abs(pv - rv) <= tol and abs(pmax - rv) <= tol
    if op == "range":
        lo, hi = min(rv, rmax), max(rv, rmax)
        plo, phi = min(pv, pmax), max(pv, pmax)
        if prod_max is None:  # a single product value must lie inside the required range
            return lo - tol <= pv <= hi + tol
        return plo <= lo + tol and phi >= hi - tol  # product's rated range must cover the required range
    return None


def upper_limit_covers(req_max: float | None, req_unit: str | None,
                       prod_limit: float | None, prod_unit: str | None, rel_tol: float = 0.01) -> bool | None:
    """Site conditions (ambient temperature, altitude): the product's rated LIMIT must reach the
    site maximum. E.g. site 0-100 °F, product 'runs up to 50 °C (122 °F)' -> True.
    None = cannot compare (missing value, unknown or incompatible units)."""
    if req_max is None or prod_limit is None:
        return None
    r, p = to_base(req_max, req_unit), to_base(prod_limit, prod_unit)
    if r is None or p is None or r[0] != p[0]:
        return None
    return p[1] >= r[1] - (abs(r[1]) * rel_tol + 1e-9)