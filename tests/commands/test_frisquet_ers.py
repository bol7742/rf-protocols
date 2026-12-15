"""Tests for the first-generation Frisquet ERS codec."""

import json
import re
from itertools import batched, groupby
from pathlib import Path
from typing import TypedDict

import pytest

from rf_protocols import ModulationType
from rf_protocols.commands.frisquet_ers import (
    FrisquetERSCommand,
    FrisquetERSFrame,
    FrisquetERSMode,
    _iter_wire_bits,
    decode_burst,
    decode_frame,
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
_MESSAGE_CASES = [
    pytest.param(burst, rank, message, id=f"{burst['name']}-{rank}")
    for burst in _REFERENCE["bursts"]
    for rank, message in enumerate(burst["messages"])
]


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


@pytest.mark.parametrize(("burst", "rank", "message"), _MESSAGE_CASES)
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


def _expected_frame(burst: _BurstVector, rank: int) -> FrisquetERSFrame:
    """Use fields from the reference vector without invoking the codec."""
    return FrisquetERSFrame(
        device_id=int.from_bytes(bytes.fromhex(burst["identity_hex"])[1:], "big"),
        rank=rank,
        mode=FrisquetERSMode(burst["mode"]),
        flow_temperature_c=burst["flow_temperature_c"],
        logical_bytes=bytes.fromhex(burst["messages"][rank]["logical_hex"]),
    )


def _levels_from_wire_bits(bits: str) -> str:
    """Build independent GPIO input for intentional wire-level errors."""
    levels: list[str] = []
    previous_level = "0"
    for bit in bits:
        first = "1" if previous_level == "0" else "0"
        previous_level = first if bit == "0" else previous_level
        levels.extend((first, previous_level))
    return "".join(levels)


@pytest.mark.parametrize(("burst", "rank", "message"), _MESSAGE_CASES)
def test_frisquet_ers_decode_frame_matches_reference(
    burst: _BurstVector,
    rank: int,
    message: _MessageVector,
) -> None:
    """Decode an independent message with or without its trailing pause."""
    levels = message["gpio_half_bits"]
    expected = _expected_frame(burst, rank)
    assert decode_frame(_reference_timings(levels), tolerance_us=0) == expected
    assert decode_frame(_reference_timings(levels + _GAP_LEVELS)) == expected


@pytest.mark.parametrize(("burst", "rank", "message"), _MESSAGE_CASES)
def test_frisquet_ers_decode_frame_with_rmt_idle(
    burst: _BurstVector,
    rank: int,
    message: _MessageVector,
) -> None:
    """An RMT low idle marker can replace the last low half-bit."""
    idle_us = 10_000
    levels = message["gpio_half_bits"]
    expected = _expected_frame(burst, rank)
    low_idle = [*_reference_timings(levels.removesuffix("0")), -idle_us]
    high_idle = [*_reference_timings(levels), idle_us]
    assert decode_frame(low_idle, idle_us=idle_us) == expected
    assert decode_frame(high_idle, idle_us=idle_us) == expected


@pytest.mark.parametrize("burst", _REFERENCE["bursts"], ids=lambda burst: burst["name"])
def test_frisquet_ers_decode_burst_matches_reference(burst: _BurstVector) -> None:
    """Use independent GPIO runs and verify the encoder's complete output."""
    levels = _GAP_LEVELS.join(
        message["gpio_half_bits"] for message in burst["messages"]
    )
    expected = tuple(_expected_frame(burst, rank) for rank in range(3))
    assert decode_burst(_reference_timings(levels + _GAP_LEVELS)) == expected
    assert decode_burst(tuple(_reference_timings(levels)), tolerance_us=0) == expected
    assert decode_burst(_reference_command(burst).get_raw_timings()) == expected


@pytest.mark.parametrize(
    ("change", "tolerance_us"), [(-200, 200), (200, 200), (-412, 412), (412, 412)]
)
def test_frisquet_ers_decode_burst_accepts_tolerance_bounds(
    change: int,
    tolerance_us: int,
) -> None:
    """Apply absolute tolerance to both data pulses and low pauses."""
    burst = _REFERENCE["bursts"][0]
    levels = "".join(
        message["gpio_half_bits"] + _GAP_LEVELS for message in burst["messages"]
    )
    durations = [
        timing + (change if timing > 0 else -change)
        for timing in _reference_timings(levels)
    ]
    assert decode_burst(durations, tolerance_us=tolerance_us) == tuple(
        _expected_frame(burst, rank) for rank in range(3)
    )


@pytest.mark.parametrize("tolerance_us", (-1, 413, True))
def test_frisquet_ers_decoder_rejects_invalid_tolerance(tolerance_us: int) -> None:
    """The tolerance must preserve the distinction between half and full bits."""
    with pytest.raises(ValueError, match="tolerance_us"):
        decode_frame([], tolerance_us=tolerance_us)
    with pytest.raises(ValueError, match="tolerance_us"):
        decode_burst([], tolerance_us=tolerance_us)


@pytest.mark.parametrize(("change", "tolerance_us"), [(1, 0), (201, 200), (-201, 200)])
def test_frisquet_ers_decode_frame_rejects_out_of_tolerance_pulse(
    change: int,
    tolerance_us: int,
) -> None:
    """Reject timing errors just beyond the specified absolute tolerance."""
    message = _REFERENCE["bursts"][0]["messages"][0]
    durations = _reference_timings(message["gpio_half_bits"])
    durations[0] += change
    with pytest.raises(ValueError, match="pulse duration"):
        decode_frame(durations, tolerance_us=tolerance_us)


@pytest.mark.parametrize("first", (0, -1650, True, 1650.5))
def test_frisquet_ers_decode_frame_rejects_invalid_pulse_values(
    first: int | float,
) -> None:
    """The signal must start with a positive nonzero integer duration."""
    message = _REFERENCE["bursts"][0]["messages"][0]
    durations = _reference_timings(message["gpio_half_bits"])
    with pytest.raises(ValueError, match="alternating signed integers"):
        decode_frame([first, *durations[1:]])


def test_frisquet_ers_decode_frame_rejects_wrong_rmt_marker() -> None:
    """Check the signed marker against the receiver's configured idle threshold."""
    message = _REFERENCE["bursts"][0]["messages"][0]
    durations = _reference_timings(message["gpio_half_bits"])
    with pytest.raises(ValueError, match="RMT idle marker"):
        decode_frame([*durations, -9999], idle_us=10_000)
    with pytest.raises(ValueError, match="idle_us"):
        decode_frame(durations, idle_us=_HALF_BIT_US)


@pytest.mark.parametrize(
    ("octet", "value", "error"),
    [
        (2, 0xA5, "fixed fields"),
        (6, 0x21, "fixed fields"),
        (8, 3, "rank"),
        (9, 3, "mode flag"),
        (9, 0x82, "FrisquetERSMode"),
        (10, 101, "flow temperature"),
        (13, 0xF8, "checksum"),
        (15, 0x00, "fixed fields"),
    ],
)
def test_frisquet_ers_decode_frame_rejects_invalid_fields(
    octet: int,
    value: int,
    error: str,
) -> None:
    """Send valid Manchester and stuffing around deliberately invalid bytes."""
    message = _REFERENCE["bursts"][0]["messages"][0]
    logical = bytearray.fromhex(message["logical_hex"])
    logical[octet] = value
    bits = "".join(f"{byte:08b}"[::-1] for byte in logical)
    stuffed = bits[:24] + re.sub(r"11111", "111110", bits[24:112]) + bits[112:]
    with pytest.raises(ValueError, match=error):
        decode_frame(_reference_timings(_levels_from_wire_bits(stuffed)))


def test_frisquet_ers_decode_frame_rejects_bad_manchester_stuffing_and_length() -> None:
    """Distinguish a missing bit edge, bad stuffing and incomplete data."""
    message = _REFERENCE["bursts"][0]["messages"][0]
    levels = message["gpio_half_bits"]
    position = message["stuffed_zero_after"][0]
    wire = "".join(
        str(int(first != second)) for first, second in batched(levels, 2, strict=True)
    )
    bad_stuffing = _levels_from_wire_bits(wire[:position] + "1" + wire[position + 1 :])

    with pytest.raises(ValueError, match="Manchester"):
        decode_frame(_reference_timings("10010100" + levels[8:]))
    with pytest.raises(ValueError, match="stuffing"):
        decode_frame(_reference_timings(bad_stuffing))
    with pytest.raises(ValueError, match="Truncated"):
        decode_frame(_reference_timings(levels[:-2]))
    with pytest.raises(ValueError, match="Extra bits"):
        decode_frame(_reference_timings(_levels_from_wire_bits(wire + "0")))


@pytest.mark.parametrize(
    ("ranks", "error"),
    [((0, 1), "Truncated"), ((0, 2, 1), "ranks"), ((0, 0, 2), "ranks")],
)
def test_frisquet_ers_decode_burst_requires_three_ordered_ranks(
    ranks: tuple[int, ...],
    error: str,
) -> None:
    """Reject missing, reordered or duplicate ranks."""
    burst = _REFERENCE["bursts"][0]
    levels = "".join(
        burst["messages"][rank]["gpio_half_bits"] + _GAP_LEVELS for rank in ranks
    )
    with pytest.raises(ValueError, match=error):
        decode_burst(_reference_timings(levels))


def test_frisquet_ers_decode_burst_rejects_missing_pause() -> None:
    """Treat only the two measured inter-message low pauses as separators."""
    first, second, third = _REFERENCE["bursts"][0]["messages"]
    levels = first["gpio_half_bits"] + second["gpio_half_bits"]
    levels += _GAP_LEVELS + third["gpio_half_bits"]
    with pytest.raises(ValueError, match="low pauses"):
        decode_burst(_reference_timings(levels))


@pytest.mark.parametrize(
    ("device_id", "mode", "temperature"),
    [
        (0x1235, FrisquetERSMode.COMFORT, 30),
        (0x1234, FrisquetERSMode.REDUCED, 30),
        (0x1234, FrisquetERSMode.COMFORT, 31),
    ],
)
def test_frisquet_ers_decode_burst_rejects_inconsistent_fields(
    device_id: int,
    mode: FrisquetERSMode,
    temperature: int,
) -> None:
    """Fields must agree even when every individual message is valid."""
    first, _, third = _REFERENCE["bursts"][0]["messages"]
    middle = FrisquetERSCommand(
        device_id=device_id, mode=mode, flow_temperature_c=temperature
    )
    timings = [
        *_reference_timings(first["gpio_half_bits"] + _GAP_LEVELS),
        *middle._get_message_timings(1),
        *_reference_timings(third["gpio_half_bits"] + _GAP_LEVELS),
    ]
    with pytest.raises(ValueError, match="disagree"):
        decode_burst(timings)
