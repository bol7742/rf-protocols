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

Pass the signed microsecond timings of one captured message to `decode_frame`,
starting at the first positive pulse. The trailing 33 ms pause is optional.

```python
from rf_protocols.commands.frisquet_ers import decode_frame

frame = decode_frame(message_timings)
print(frame.device_id, frame.rank, frame.mode, frame.flow_temperature_c)
```

Each decoded frame exposes the 16 original message bytes as `logical_bytes`.

The default absolute tolerance is 200 µs per duration.
Use `tolerance_us=0` for exact nominal timings. For a single ESPHome RMT message
whose final signed entry is an idle marker, pass the receiver's configured
threshold, for example `decode_frame(message_timings, idle_us=10_000)`.
Malformed captures raise `ValueError`.
