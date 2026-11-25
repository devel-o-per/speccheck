"""Units and numeric comparison: code decides, not the AI."""
from speccheck.units import compare, numbers_in, to_base, voltage_options


def test_conversions():
    assert to_base(100, "gallon")[0] == "volume_l"
    assert round(to_base(100, "degrees F")[1], 1) == 37.8
    assert to_base(130, "degrees C") == ("temp_c", 130)
    assert to_base(120, "ºC") == ("temp_c", 120)
    assert to_base(4, None) == ("count", 4)
    assert to_base(5, "furlongs") is None          # unknown unit is never guessed


def test_compare_basic():
    assert compare(">=", 92, None, "%", 93, None, "%") is True
    assert compare(">=", 60, None, "kW", 54, None, "kW") is False       # prime 54 kW < 60 kW
    assert compare("<=", 130, None, "degrees C", 120, None, "ºC") is True # temperature rise
    assert compare("==", 60, None, "Hz", 60, None, "Hz") is True
    assert compare("==", 60, None, "Hz", 50, None, "Hz") is False       # 50 Hz product, 60 Hz spec
    assert compare("<=", 2, None, "%", 1.0, None, "%") is True


def test_incompatible_units_are_not_compared():
    assert compare(">=", 60, None, "kW", 75, None, "kVA") is None        # kW vs kVA: different things
    assert compare("==", 4, None, None, 4, None, "kW") is None


def test_range_covers():
    # spec: ambient 0-100 °F ; product control rated -40..70 °C  -> covers
    assert compare("range", 0, 100, "degrees F", -40, 70, "°C") is True
    # product rated only 0..40 °C (32..104 F) does not cover down to 0 °F
    assert compare("range", 0, 100, "degrees F", 0, 40, "°C") is False


def test_voltage_options():
    opts = voltage_options("120/240 | 120/208 | 277/480")
    assert frozenset({208.0, 120.0}) in opts
    assert numbers_in("13,000 ft") == [13000.0]