# Python RF Protocols for Home Assistant

Python package to decode and encode radio frequency signals for use in Home Assistant.

## Frisquet Eco Radio System

```python
from rf_protocols.commands.frisquet_ers import FrisquetERSCommand, FrisquetERSMode

command = FrisquetERSCommand(
    device_id=0x1234,
    mode=FrisquetERSMode.COMFORT,
    flow_temperature_c=30,
)
timings = command.get_raw_timings()
```

The first-generation ERS encoder uses a 16-bit device ID and a requested
water flow temperature in whole degrees Celsius from 0 to 100. A value of 0
means no heat demand. The timings contain the complete three-message burst,
including the final pause. The caller controls the cadence of successive bursts.
[Protocol reference](https://github.com/ChristopheHD/frisquet-arduino/blob/9c6b0af39abff3bba81c67a56cc2f0950f2221fb/frisquet-ERS-command-transceiver/frisquet-ERS-command-transceiver.ino)

The encoder writes the fixed `00 00 7E` header, followed by the two bytes of
`device_id`. The `rtl_433` Vaillant VRT340f decoder reports those two bytes as
its ID, so a reported ID of `0x1234` can be passed directly as `device_id=0x1234`.
[Decoder source](https://github.com/merbanan/rtl_433/blob/master/src/devices/vaillant_vrt340f.c#L87-L105)

### Decoding

```python
from rf_protocols.commands.frisquet_ers import decode_burst

first, second, third = decode_burst(timings)
print(first.device_id, first.rank, first.mode, first.flow_temperature_c)
```

Pass the signed microsecond timings of one aligned message to
`decode_frame(message_timings)`, or a complete three-message burst to
`decode_burst(timings)`. Start at the first positive
pulse. A message may include its trailing 33 ms pause. A burst needs both
inter-message pauses and may include the final one. Each decoded frame exposes
the 16 original message bytes as `logical_bytes`.

Both functions accept an absolute tolerance per duration of 200 µs by default.
Use `tolerance_us=0` for exact nominal timings. For a single ESPHome RMT message
whose final signed entry is an idle marker, pass the receiver's configured
threshold, for example `decode_frame(message_timings, idle_us=10_000)`.
Malformed captures raise `ValueError`.
