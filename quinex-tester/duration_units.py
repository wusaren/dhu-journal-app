"""Approved scalar duration units; absolute comparison tolerance is in milliseconds."""
from decimal import Decimal


MS_PER_UNIT = {unit: Decimal(scale) for unit, scale in (
    ("ns", ".000001"), ("μs", ".001"), ("ms", "1"), ("s", "1000"), ("min", "60000"), ("h", "3600000"))}


def as_ms(value, unit):
    return Decimal(str(value)) * MS_PER_UNIT[unit]
