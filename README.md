# Python RF Protocols for Home Assistant

Python package to decode and encode radio frequency signals for use in Home Assistant.

## Frisquet Eco Radio System

```python
from rf_protocols.commands.frisquet_ers import FrisquetERSCommand, FrisquetERSMode

command = FrisquetERSCommand(
    device_id=0x001234,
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
