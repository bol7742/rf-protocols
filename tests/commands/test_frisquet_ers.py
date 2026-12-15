"""Tests for the first-generation Frisquet ERS encoder."""

import json
from itertools import groupby
from pathlib import Path
from typing import TypedDict

import pytest

from rf_protocols import ModulationType
from rf_protocols.commands.frisquet_ers import (
    FrisquetERSCommand,
    FrisquetERSMode,
    _iter_wire_bits,
)


class _MessageVector(TypedDict):
    logical_hex: str
    stuffed_zero_after: list[int]
    gpio_half_bits: str


class _BurstVector(TypedDict):
    name: str
    identity_hex: str
    mode: int
    flow_temperature_c: int
    messages: list[_MessageVector]


class _RejectedCommand(TypedDict):
    mode: int
    flow_temperature_c: int


class _ReferenceVectors(TypedDict):
    timing_us: dict[str, int]
    bursts: list[_BurstVector]
    rejected_commands: list[_RejectedCommand]


_FIXTURE_PATH = Path(__file__).parents[1] / "fixtures" / "frisquet_ers_vectors.json"
_REFERENCE: _ReferenceVectors = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))
_HALF_BIT_US = _REFERENCE["timing_us"]["half_bit"]
_GAP_LEVELS = "0" * (_REFERENCE["timing_us"]["low_after_message"] // _HALF_BIT_US)


def _reference_command(burst: _BurstVector) -> FrisquetERSCommand:
    return FrisquetERSCommand(
        device_id=int.from_bytes(bytes.fromhex(burst["identity_hex"])[1:], "big"),
        mode=FrisquetERSMode(burst["mode"]),
        flow_temperature_c=burst["flow_temperature_c"],
    )


def _reference_timings(levels: str) -> list[int]:
    return [
        (_HALF_BIT_US if level == "1" else -_HALF_BIT_US) * len(list(run))
        for level, run in groupby(levels)
    ]


@pytest.mark.parametrize(
    ("burst", "rank", "message"),
    [
        pytest.param(burst, rank, message, id=f"{burst['name']}-{rank}")
        for burst in _REFERENCE["bursts"]
        for rank, message in enumerate(burst["messages"])
    ],
)
def test_frisquet_ers_message_matches_reference(
    burst: _BurstVector,
    rank: int,
    message: _MessageVector,
) -> None:
    """Check logical bytes, stuffing and waveform for this message rank."""
    command = _reference_command(burst)
    logical = command._build_message(rank)
    expected_logical = bytes.fromhex(message["logical_hex"])
    assert expected_logical[:3] == b"\x00\x00\x7e"
    assert logical == expected_logical

    expected_bits = [
        int(bit) for octet in expected_logical for bit in f"{octet:08b}"[::-1]
    ]
    for position in reversed(message["stuffed_zero_after"]):
        expected_bits.insert(position, 0)
    assert list(_iter_wire_bits(logical)) == expected_bits

    assert command._get_message_timings(rank) == _reference_timings(
        message["gpio_half_bits"] + _GAP_LEVELS,
    )


@pytest.mark.parametrize("burst", _REFERENCE["bursts"], ids=lambda burst: burst["name"])
def test_frisquet_ers_burst_matches_reference(burst: _BurstVector) -> None:
    """Check the complete GPIO waveform, including all three low pauses."""
    levels = "".join(
        message["gpio_half_bits"] + _GAP_LEVELS for message in burst["messages"]
    )
    assert _reference_command(burst).get_raw_timings() == _reference_timings(levels)


@pytest.mark.parametrize(
    ("device_id", "expected"),
    [(0, b"\x00\x00"), (0x0034, b"\x00\x34"), (0xFFFF, b"\xff\xff")],
)
def test_frisquet_ers_header_precedes_two_byte_identity(
    device_id: int,
    expected: bytes,
) -> None:
    """Write the fixed header and preserve both device ID bytes."""
    command = FrisquetERSCommand(
        device_id=device_id,
        mode=FrisquetERSMode.REDUCED,
        flow_temperature_c=0,
    )
    assert command._build_message(0)[:5] == b"\x00\x00\x7e" + expected


def test_frisquet_ers_rf_parameters() -> None:
    """The command holds a complete burst and supports a frequency override."""
    command = _reference_command(_REFERENCE["bursts"][0])
    assert command.frequency == 433_425_000
    assert command.modulation is ModulationType.OOK
    assert command.repeat_count == 0
    assert command.symbol_rate is None
    assert command.output_power is None

    tuned = FrisquetERSCommand(
        device_id=command.device_id,
        mode=command.mode,
        flow_temperature_c=command.flow_temperature_c,
        frequency=433_420_000,
    )
    assert tuned.frequency == 433_420_000
    assert tuned.get_raw_timings() == command.get_raw_timings()


@pytest.mark.parametrize("parameters", _REFERENCE["rejected_commands"])
def test_frisquet_ers_command_rejects_invalid_reference_commands(
    parameters: _RejectedCommand,
) -> None:
    """Reject the invalid modes and setpoints from the reference vectors."""
    with pytest.raises(ValueError):
        FrisquetERSCommand(device_id=0x1234, **parameters)


@pytest.mark.parametrize("device_id", (-1, 0x10000, 0x7E1234))
def test_frisquet_ers_command_rejects_out_of_range_identity(device_id: int) -> None:
    """Reject values outside the 16-bit device ID field."""
    with pytest.raises(ValueError, match="device_id"):
        FrisquetERSCommand(
            device_id=device_id,
            mode=FrisquetERSMode.COMFORT,
            flow_temperature_c=30,
        )


@pytest.mark.parametrize("parameter", ("device_id", "mode", "flow_temperature_c"))
@pytest.mark.parametrize("value", (False, True))
def test_frisquet_ers_command_rejects_booleans(parameter: str, value: bool) -> None:
    """Reject booleans before they can be interpreted as protocol values."""
    parameters = {
        "device_id": 0x000102,
        "mode": FrisquetERSMode.COMFORT,
        "flow_temperature_c": 30,
    }
    parameters[parameter] = value

    with pytest.raises(TypeError, match=parameter):
        FrisquetERSCommand(**parameters)
