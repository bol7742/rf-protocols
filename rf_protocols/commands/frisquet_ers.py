"""Encode and decode first-generation Frisquet Eco Radio System messages."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from enum import IntEnum
from itertools import batched
from typing import override

from . import ModulationType, RadioFrequencyCommand

_DEFAULT_FREQUENCY = 433_425_000
_HALF_BIT_US = 825
_MESSAGE_GAP_US = 33_000
_DEFAULT_TOLERANCE_US = 200
_BURST_SIZE = 3
_FRAME_BYTES = 16
_HEADER = b"\x00\x00\x7e"
_FIXED_FIELDS = b"\x00\x20\x00"
_TRAILER = b"\xff\x80"
_STUFFING_OCTETS = range(3, 14)
_ONES_BEFORE_STUFFING = 5
_MAX_FRAME_HALVES = 2 * (
    _FRAME_BYTES * 8 + len(_STUFFING_OCTETS) * 8 // _ONES_BEFORE_STUFFING
)


class FrisquetERSMode(IntEnum):
    """Operating modes carried by a Frisquet ERS message."""

    REDUCED = 0
    COMFORT = 3
    FROST_PROTECTION = 4


@dataclass(frozen=True, slots=True, kw_only=True)
class FrisquetERSFrame:
    """A decoded Frisquet ERS message and its 16 logical bytes."""

    device_id: int
    rank: int
    mode: FrisquetERSMode
    flow_temperature_c: int
    logical_bytes: bytes


def _checksum(message: bytes) -> int:
    return (-sum(message[3:12])) & 0xFFFF


def _rank_mode_flag(rank: int) -> int:
    return 0x80 if rank < _BURST_SIZE - 1 else 0


def _iter_wire_bits(message: bytes) -> Iterator[int]:
    """Serialize the message with bit stuffing in octets 4 through 14."""
    consecutive_ones = 0
    for octet_index, octet in enumerate(message):
        for offset in range(8):
            bit = (octet >> offset) & 1
            yield bit
            if octet_index not in _STUFFING_OCTETS:
                continue
            consecutive_ones = consecutive_ones + 1 if bit else 0
            if consecutive_ones == _ONES_BEFORE_STUFFING:
                yield 0
                consecutive_ones = 0


class FrisquetERSCommand(RadioFrequencyCommand):
    """Encode a complete three-message Frisquet ERS burst."""

    def __init__(
        self,
        *,
        device_id: int,
        mode: FrisquetERSMode,
        flow_temperature_c: int,
        frequency: int = _DEFAULT_FREQUENCY,
    ) -> None:
        """Initialize a command with a 16-bit device ID and whole-degree setpoint."""
        if isinstance(device_id, bool) or not isinstance(device_id, int):
            raise TypeError("device_id must be an integer")
        if not 0 <= device_id <= 0xFFFF:
            raise ValueError("device_id must be in range 0..0xFFFF (16-bit)")
        if isinstance(flow_temperature_c, bool) or not isinstance(
            flow_temperature_c, int
        ):
            raise TypeError("flow_temperature_c must be an integer")
        if not 0 <= flow_temperature_c <= 100:
            raise ValueError("flow_temperature_c must be in range 0..100")

        if isinstance(mode, bool):
            raise TypeError("mode must not be a boolean")

        self.device_id = device_id
        self.mode = FrisquetERSMode(mode)
        self.flow_temperature_c = flow_temperature_c
        super().__init__(
            frequency=frequency,
            modulation=ModulationType.OOK,
            repeat_count=0,
        )

    def _build_message(self, rank: int) -> bytes:
        """Build the logical message before bit stuffing."""
        mode_octet = self.mode | _rank_mode_flag(rank)
        payload = (
            _HEADER
            + self.device_id.to_bytes(2, "big")
            + _FIXED_FIELDS
            + bytes((rank, mode_octet, self.flow_temperature_c, 0x00))
        )
        return payload + _checksum(payload).to_bytes(2, "big") + _TRAILER

    def _get_message_timings(self, rank: int) -> list[int]:
        """Encode a message and its following low pause."""
        timings: list[int] = []

        def append_duration(duration: int) -> None:
            if timings and (timings[-1] > 0) == (duration > 0):
                timings[-1] += duration
            else:
                timings.append(duration)

        level = -1
        for bit in _iter_wire_bits(self._build_message(rank)):
            level = -level
            append_duration(level * _HALF_BIT_US)
            if bit:
                level = -level
            append_duration(level * _HALF_BIT_US)

        append_duration(-_MESSAGE_GAP_US)
        return timings

    @override
    def get_raw_timings(self) -> list[int]:
        """Return the three-message burst as signed timings in microseconds."""
        timings: list[int] = []
        for rank in range(_BURST_SIZE):
            timings.extend(self._get_message_timings(rank))
        return timings


def _validate_tolerance(tolerance_us: int) -> None:
    if (
        isinstance(tolerance_us, bool)
        or not isinstance(tolerance_us, int)
        or not 0 <= tolerance_us <= _HALF_BIT_US // 2
    ):
        raise ValueError("tolerance_us must be an integer in range 0..412")


def _validate_timings(timings: Sequence[int]) -> None:
    for index, duration in enumerate(timings):
        if (
            isinstance(duration, bool)
            or not isinstance(duration, int)
            or duration == 0
            or (duration > 0) != (index % 2 == 0)
        ):
            raise ValueError(
                "Timings must be alternating signed integers starting high"
            )


def _pause_low_halves(timing: int, tolerance_us: int) -> int | None:
    """Recognize a low pause and count any merged trailing data half-bit."""
    excess = -timing - _MESSAGE_GAP_US
    if abs(excess) <= tolerance_us:
        return 0
    if abs(excess - _HALF_BIT_US) <= tolerance_us:
        return 1
    return None


def _iter_received_bits(levels: list[bool]) -> Iterator[int]:
    previous_level = False
    for first, second in batched(levels, 2, strict=True):
        if first == previous_level:
            raise ValueError("Missing differential Manchester transition")
        yield int(first != second)
        previous_level = second


def _decode_logical_bytes(levels: list[bool]) -> bytes:
    if len(levels) % 2:
        raise ValueError("Truncated Frisquet ERS half-bit pair")

    bits = _iter_received_bits(levels)
    consecutive_ones = 0
    message = bytearray(_FRAME_BYTES)
    try:
        for octet in range(_FRAME_BYTES):
            for offset in range(8):
                bit = next(bits)
                message[octet] |= bit << offset
                if octet not in _STUFFING_OCTETS:
                    continue
                consecutive_ones = consecutive_ones + 1 if bit else 0
                if consecutive_ones == _ONES_BEFORE_STUFFING:
                    if next(bits):
                        raise ValueError("Invalid Frisquet ERS bit stuffing")
                    consecutive_ones = 0
    except StopIteration:
        raise ValueError("Truncated Frisquet ERS message") from None

    if next(bits, None) is not None:
        raise ValueError("Extra bits after Frisquet ERS message")
    return bytes(message)


def _parse_frame(message: bytes) -> FrisquetERSFrame:
    if (
        message[:3] != _HEADER
        or message[5:8] != _FIXED_FIELDS
        or message[11] != 0
        or message[14:] != _TRAILER
    ):
        raise ValueError("Invalid Frisquet ERS fixed fields")

    rank, mode_octet, flow_temperature_c = message[8:11]
    if rank >= _BURST_SIZE or mode_octet & 0x80 != _rank_mode_flag(rank):
        raise ValueError("Invalid Frisquet ERS rank or mode flag")
    mode = FrisquetERSMode(mode_octet & 0x7F)
    if flow_temperature_c > 100:
        raise ValueError("Frisquet ERS flow temperature is out of range")
    if int.from_bytes(message[12:14], "big") != _checksum(message):
        raise ValueError("Frisquet ERS checksum mismatch")

    return FrisquetERSFrame(
        device_id=int.from_bytes(message[3:5], "big"),
        rank=rank,
        mode=mode,
        flow_temperature_c=flow_temperature_c,
        logical_bytes=message,
    )


def _decode_timings(
    timings: Sequence[int],
    tolerance_us: int,
    *,
    trailing_low: bool = False,
    rmt_low_idle: bool = False,
) -> FrisquetERSFrame:
    levels: list[bool] = []
    for timing in timings:
        duration = abs(timing)
        halves = (duration + _HALF_BIT_US // 2) // _HALF_BIT_US
        if (
            halves not in (1, 2)
            or abs(duration - halves * _HALF_BIT_US) > tolerance_us
            or len(levels) + halves > _MAX_FRAME_HALVES
        ):
            raise ValueError("Invalid Frisquet ERS pulse duration or frame length")
        levels.extend([timing > 0] * halves)

    if trailing_low or (rmt_low_idle and len(levels) % 2 and levels[-1]):
        levels.append(False)

    return _parse_frame(_decode_logical_bytes(levels))


def _decode_with_optional_pause(
    timings: Sequence[int], tolerance_us: int
) -> FrisquetERSFrame:
    pause_halves = _pause_low_halves(timings[-1], tolerance_us) if timings else None
    if pause_halves is None:
        return _decode_timings(timings, tolerance_us)
    return _decode_timings(timings[:-1], tolerance_us, trailing_low=pause_halves == 1)


def decode_frame(
    timings: Sequence[int],
    *,
    tolerance_us: int = _DEFAULT_TOLERANCE_US,
    idle_us: int | None = None,
) -> FrisquetERSFrame:
    """Decode one aligned message from signed microseconds, starting high.

    A trailing 33 ms pause is optional. For RMT captures, supply the configured
    ``idle_us`` to consume the final signed idle marker instead. A low marker
    can account for a final low half-bit absorbed by the capture's idle period.
    Invalid captures raise ``ValueError``.
    """
    _validate_tolerance(tolerance_us)
    if idle_us is None:
        _validate_timings(timings)
        return _decode_with_optional_pause(timings, tolerance_us)

    if not isinstance(idle_us, int) or idle_us <= 2 * _HALF_BIT_US + tolerance_us:
        raise ValueError("idle_us must be an integer longer than a data pulse")
    if not timings or not isinstance(timings[-1], int) or abs(timings[-1]) != idle_us:
        raise ValueError("Missing or invalid RMT idle marker")
    data = timings[:-1]
    _validate_timings(data)
    return _decode_timings(data, tolerance_us, rmt_low_idle=timings[-1] < 0)


def decode_burst(
    timings: Sequence[int], *, tolerance_us: int = _DEFAULT_TOLERANCE_US
) -> tuple[FrisquetERSFrame, FrisquetERSFrame, FrisquetERSFrame]:
    """Decode three aligned messages from one signed timing sequence.

    The messages must be separated by 33 ms low pauses and agree on identity,
    mode and setpoint. The last pause is optional. Invalid captures raise
    ``ValueError``.
    """
    _validate_tolerance(tolerance_us)
    _validate_timings(timings)
    pauses = [
        index
        for index, timing in enumerate(timings)
        if _pause_low_halves(timing, tolerance_us) is not None
    ]
    if len(pauses) == _BURST_SIZE and pauses[-1] == len(timings) - 1:
        pauses.pop()
    if len(pauses) != _BURST_SIZE - 1:
        raise ValueError("Expected three Frisquet ERS messages separated by low pauses")

    first_end, second_end = pauses
    first = _decode_with_optional_pause(timings[: first_end + 1], tolerance_us)
    second = _decode_with_optional_pause(
        timings[first_end + 1 : second_end + 1], tolerance_us
    )
    third = _decode_with_optional_pause(timings[second_end + 1 :], tolerance_us)
    for rank, frame in enumerate((first, second, third)):
        if frame.rank != rank:
            raise ValueError(
                "Frisquet ERS messages must have ranks 0, 1 and 2 in order"
            )
        if (frame.device_id, frame.mode, frame.flow_temperature_c) != (
            first.device_id,
            first.mode,
            first.flow_temperature_c,
        ):
            raise ValueError(
                "Frisquet ERS messages disagree on identity, mode or setpoint"
            )
    return first, second, third
