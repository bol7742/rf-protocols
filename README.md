# Python RF Protocols for Home Assistant

Python package to decode and encode radio frequency signals for use in Home Assistant.

## Frisquet Eco Radio System

```python
from rf_protocols.commands.frisquet_ers import FrisquetERSCommand, FrisquetERSMode

command = FrisquetERSCommand(
    device_id=0x7E1234,
    mode=FrisquetERSMode.COMFORT,
    flow_temperature_c=30,
)
timings = command.get_raw_timings()
```

The first-generation ERS encoder uses a 24-bit radio identity and a requested
water flow temperature in whole degrees Celsius from 0 to 100. A value of 0
means no heat demand. The timings contain the complete three-message burst,
including the final pause. The caller controls the cadence of successive bursts.
[Protocol reference](https://github.com/ChristopheHD/frisquet-arduino/blob/9c6b0af39abff3bba81c67a56cc2f0950f2221fb/frisquet-ERS-command-transceiver/frisquet-ERS-command-transceiver.ino)

`device_id` includes all three bytes after the initial `00 00`. The `rtl_433`
Vaillant VRT340f decoder requires the first of these bytes to be `7E` and reports
the following two bytes as its ID. For example, a reported ID of `0x1234`
corresponds to `device_id=0x7E1234`. The synthetic test vectors use this header
with fictitious IDs and include the GPIO waveforms produced by the Arduino sketch.
[Decoder source](https://github.com/merbanan/rtl_433/blob/master/src/devices/vaillant_vrt340f.c#L87-L105)
