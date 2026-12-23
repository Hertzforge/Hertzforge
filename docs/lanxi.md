# LAN-XI

Hertzforge can read the inputs of one LAN-XI module over the network, for a Recorder run or for a
Modal Test by hammer. It cannot drive an output on one: every run that drives is refused.

**The station is experimental. It has been tried only on Hertzforge's own emulator of a module, and
never on a module.** What this page says of Hertzforge is tested against that emulator. What it says
of a module is from the vendor's published guide (LAN-XI Open API User Guide, BE 1872-15, March
2021) and has not been measured here. Before a recording on a module is relied on, put a known
voltage on each input and check it in the recording.

## What It Does and Does Not Do

| | |
|---|---|
| Recorder | Runs |
| Modal Test, impact mode | Runs |
| Modal Test with shakers, Random, Sine, Shock, SRS, TWR, Mixed Mode, Explorer, Playback and every MIMO test | Refused: the station has no outputs |
| Station calibration, accelerometer calibration | Refused: both drive an output |
| Several modules in one run | Not supported: a run uses one module |
| IEPE sensors (the module's constant-current supply) | Refused on a module until the supply has been measured on its type and firmware |
| TEDS, bridge, tacho and CAN channels | Not supported |
| A scan of the network for modules | None: a module is added by its address |

## The Network

The computer running the control service and the module must reach each other on a wired network.
The module serves its commands on port 80, and Hertzforge opens every connection, those that carry
the samples included, from the computer to the module, so nothing on the computer has to accept one.

Hertzforge connects only to the addresses the operator gives it. It looks up no host names and sends
nothing to any other address. The shell and the Python service never connect to a module.

Only one program can stream from a module at a time. The vendor's guide says to turn the module's
power off and on between a session with the vendor's own software and one through this interface.
The interface does not support HTTPS, and another program on the network can start or stop the
module's measurement. Use a network of your own for a test.

## Adding a Module

1. In Acquire & Control, open **Configure** at the upper right.
2. Choose **Add a Module by Address**, type the module's IP address (`192.168.1.20`) and choose
   **Add**. Give a port only where it is not 80 (`192.168.1.20:8080`). This needs control of the
   service, so choose **Take Control** first if it is offered.
3. The module is listed with the type, serial number, firmware, input count and sample rates it
   reports. An address where nothing answers is listed with the reason.
4. Choose the module, then **Use This Station**. A physical module asks you to confirm that the
   station is experimental, once in each window.

The list holds 16 addresses. It is kept while the control service runs and is not saved, so a module
is added again after the application is restarted. **Ask Again** asks every address once more. While
a run is on, no address is asked and the list shows the last answers.

A module that another program has is listed with the state it is in and cannot be chosen. If no other
program is using it, a run ended without letting it go: turn the module's power off and on.

From a script, `station.addresses` sets the list and `station.select` with `"kind": "lanxi"` chooses
a module (`schema/PROTOCOL.md`, "Stations").

## The Channel Table

Inputs are bound as the module numbers them: `ai1` is the first input. A drive row finds no output
to bind and the table is refused while it is on, so turn every drive row off.

- **Range.** Each row's full scale in volts is its range times its sensitivity. The input is set to
  the smallest of the module's ranges that covers it. A row that needs more than the largest range is
  refused by its number.
- **Single-ended.** The current supply is off and the input is coupled at DC.
- **IEPE.** The current supply is on with the 0.7 Hz high-pass filter. An IEPE row is refused on a module today. Use an external signal conditioner and a single-ended
  row.
- **An input wired to an output or a voltage source** must be single-ended, never IEPE: the supply
  puts current into whatever is connected.

## The Rate

A module runs at the rates it lists and at no others. Hertzforge asks for exactly the rate set and
does not move it to the nearest one. A rate the module does not list is refused, and the refusal
gives the rates it has. The Recorder's setup shows them under **Rate asked of the station**. The
Recorder opens at 12,800 Hz, which may not be one of them.

## What Can End or Mark a Run

- The module flags an input as clipped or overloaded: noted in the run's log, with the time and the
  input. The recording goes on.
- The module calls an input's data invalid, which the guide gives for a cable fault among others:
  noted in the same way.
- Samples missing from the stream, an input that stops sending, or a lost connection: the run ends on
  a fault that names the input or the module. A gap is never filled.

The run folder records the module's address, type, serial number and firmware, the station class
(`lanxi_real` or `lanxi_emulated`) and that the experimental station was acknowledged. The clock is
recorded as `unknown`, because nothing has been measured that would support more. A run on the
emulator is marked `SIM`.

## Modules

The vendor's guide lists Types 3050, 3052, 3053, 3057, 3058, 3160, 3161, 3676 and 3677 as supported
by the interface, and Type 3056 with its auxiliary channels left out. Hertzforge has been tried on
none of them. It does not check the type: it uses the inputs, rates, ranges and filters the module
says it has, and refuses what the module does not list.

## What Is Not Known Yet

These need a module on a bench. Until they are measured, Hertzforge refuses rather than assumes.

- Whether all of a module's inputs begin at the same time stamp. A run is refused if they do not.
- How many samples a module sends at a time. At a low rate that can be a long wait between messages,
  and a run that would take it for a lost stream is refused when it arms, with the figures. Use a
  higher rate.
- Whether the numbers on the front panel are the channel numbers in the guide.
- Whether the sensor current, the ranges and the filters are what the module says they are.
- The delay from an input's connector to the recorded sample. None is applied, and the Recorder says
  "Not stated" for it.

## The Emulator

With `HERTZFORGE_LANXI_EMULATOR=1` in its environment, the control service starts one emulated module
on the computer and lists it, for development. Its inputs carry tones of 0.1 V peak, 50 Hz on the
first and 50 Hz more on each one after it. No operator sees it unless the variable is set.
