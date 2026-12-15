"""First-generation Frisquet Eco Radio System RF command encoder."""

from __future__ import annotations

from collections.abc import Iterator
from enum import IntEnum
from typing import override

from . import ModulationType, RadioFrequencyCommand

_DEFAULT_FREQUENCY = 433_425_000


class FrisquetERSMode(IntEnum):
    """Operating modes carried by a Frisquet ERS message."""

    REDUCED = 0
    COMFORT = 3
    FROST_PROTECTION = 4


def _iter_wire_bits(message: bytes) -> Iterator[int]:
    """Serialize the message with bit stuffing in octets 4 through 14."""
    consecutive_ones = 0
    for octet_number, octet in enumerate(message, start=1):
        for offset in range(8):
            bit = (octet >> offset) & 1
            yield bit
            if not 4 <= octet_number <= 14:
                continue
            consecutive_ones = consecutive_ones + 1 if bit else 0
            if consecutive_ones == 5:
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
        mode_octet = self.mode | 0x80 if rank < 2 else self.mode
        payload = bytes(
            (
                0x00,
                0x00,
                0x7E,
                *self.device_id.to_bytes(2, "big"),
                0x00,
                0x20,
                0x00,
                rank,
                mode_octet,
                self.flow_temperature_c,
                0x00,
            )
        )
        checksum = (-sum(payload[3:12])) & 0xFFFF
        return payload + checksum.to_bytes(2, "big") + b"\xff\x80"

    def _get_message_timings(self, rank: int) -> list[int]:
        """Encode a message and its following low pause."""
        half_bit_us = 825
        low_after_message_us = 33_000
        timings: list[int] = []

        def append_duration(duration: int) -> None:
            if timings and (timings[-1] > 0) == (duration > 0):
                timings[-1] += duration
            else:
                timings.append(duration)

        level = -1
        for bit in _iter_wire_bits(self._build_message(rank)):
            level = -level
            append_duration(level * half_bit_us)
            if bit:
                level = -level
            append_duration(level * half_bit_us)

        append_duration(-low_after_message_us)
        return timings

    @override
    def get_raw_timings(self) -> list[int]:
        """Return the three-message burst as signed timings in microseconds."""
        timings: list[int] = []
        for rank in range(3):
            timings.extend(self._get_message_timings(rank))
        return timings
