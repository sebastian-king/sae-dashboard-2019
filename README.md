# sae-dashboard-2019

Telemetry for the UNT Formula SAE car. A Raspberry Pi sits on the car's CAN
bus, reads engine data off it and drives an LCD dashboard in the cockpit.

I wrote this for the 2019 competition car. The code here is the part that
talks to the bus and decodes what comes back.

## The hardware

- Raspberry Pi
- SK Pang PiCAN2 hat, which puts an MCP2515 controller and an MCP2551
  transceiver on the Pi's SPI pins
- The car's existing CAN bus, tapped at the ECU

- Set-up guide for the hat:
  <http://skpang.co.uk/catalog/images/raspberrypi/pi_2/PICAN2UG13.pdf>
- MCP2515 datasheet:
  <http://ww1.microchip.com/downloads/en/devicedoc/20001801h.pdf>

Bring the interface up before running anything:

```
sudo ip link set can0 up type can bitrate 500000
```

## What is on the bus

Two different things arrive on it, and they work differently.

### OBD-II, on 0x7DF and 0x7E8

The standard request and response pair. You send a request to 0x7DF naming a
mode and a PID, and the ECU answers on 0x7E8. This is a public standard, so
the byte layouts below come straight from the spec.

Engine speed is PID 0x0C. The two data bytes are a big-endian count of
quarter-revolutions:

```
request   0x7DF  [02 01 0C 00 00 00 00 00]
response  0x7E8  [04 41 0C  A  B 00 00 00]   rpm = (A*256 + B) / 4
```

Road speed is PID 0x0D, one unsigned byte, already in km/h:

```
request   0x7DF  [02 01 0D 00 00 00 00 00]
response  0x7E8  [03 41 0D  A 00 00 00 00]   km/h = A
```

### The ECU's own broadcast, on 0x500

The ECU also pushes a frame out on 0x500 without being asked. No standard
covers this one and nothing documents it, so I read the layout off the wire
during testing:

```
0x500  [ rpm_lo rpm_hi clt_lo clt_hi tps oilp .. .. ]
```

However, this one is little-endian, where the OBD-II frames are big-endian.
That caught me out at the time, so there is a test for it now.

Only the rpm scaling is confirmed. Dividing the pair by 4 lines up with what
PID 0x0C reports for the same engine, so that one is right. Coolant, throttle
and oil pressure are reported as the raw bytes, because I have no datasheet
confirming their scaling, and I would sooner show the number the ECU sent than
a unit I guessed at.

## Running it

On the car:

```
pip install -r requirements.txt
python -m sae_dashboard.monitor rpm --channel can0
python -m sae_dashboard.monitor speed --channel can0
python -m sae_dashboard.monitor ecu --channel can0
```

With no CAN hardware at all, against a simulated car:

```
python demo.py
```

That stands up a virtual bus, answers OBD-II requests from a fake ECU and
emits 0x500 broadcasts, so the whole path can be exercised on a laptop.

## Tests

```
pip install -r requirements-dev.txt
pytest
```

The decoders are pure functions of the payload bytes, so most of the suite
runs over known frames with no bus at all. The rest runs end to end over
python-can's virtual interface.

Two things the tests are really there for. The first is endianness: the same
1000 rpm appears as `0F A0` in the OBD-II frame and `A0 0F` in the 0x500
frame, and getting those the same way round is the easiest mistake to make in
this code. The second is frame matching, covered below.

## What changed since the competition

The original three scripts are in `legacy/`, exactly as they ran on the car.
They worked, but each one opened its own bus, left it open, and read fixed
byte offsets without checking what had come back.

That last one is a real bug. Every mode 01 response arrives on 0x7E8, so if
anything else on the car asks the ECU a question, the reply lands on the ID
the dashboard is reading, and the old code would decode it as rpm. On the
bench the Pi was the only thing talking, so it never showed up. The current
code checks the mode byte and the echoed PID and skips anything it did not ask
for, and `test_unrelated_pid_traffic_is_skipped` holds that behaviour down.
