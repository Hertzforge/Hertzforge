# LAN-XI

Hertzforge can read the inputs of a LAN-XI module over the network, or of several kept in step, for a
Recorder run or for a Modal Test by hammer. It drives no output on a module: every such run is refused, in
every build. Runs that drive work on the emulator. A separate program tests an output that is wired to an input (see Testing Outputs).

**The station is experimental. It has been tried only on Hertzforge's own emulator of a module, and
never on a module.** What this page says of Hertzforge is tested against that emulator. What it says
of a module is from the vendor's published guide (LAN-XI Open API User Guide, BE 1872-15, March
2021) and has not been measured here. Before a recording on a module is relied on, put a known
voltage on each input and check it in the recording.

A release runs on the emulator alone. It lists a module and what the module says of itself, and refuses
to use it. To run on a module, build Hertzforge for it.

## Building for a Module

From a copy of the source, set up as `CONTRIBUTING.md` says, this starts the application with a
control service that runs on a module:

```bash
HERTZFORGE_DEV_LANXI=1 scripts/dev_app.sh
```

The control service alone is built so:

```bash
cargo build --release --locked -p sds-control --features lanxi-hardware
```

The rest of this page is about such a build, except where it speaks of the emulator.

## What It Does and Does Not Do

| | |
|---|---|
| Recorder | Runs |
| Modal Test, impact mode | Runs |
| Modal Test with shakers, Random, Sine, Shock, SRS, TWR, Mixed Mode, Explorer, Playback and every MIMO test | Refused on a module: no output has been measured. On the emulator, all of them have been run but Explorer and Modal Test with shakers |
| Station calibration, accelerometer calibration | Refused, on the emulator too: neither has been tried |
| Several modules in one run | Runs, kept in step by PTP. How closely they keep time has not been measured |
| Two LAN-XI Light modules (Types 3676 and 3677) in one run | Refused: the type works alone |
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
4. Check the module, or several of them, then **Use This Station**. A physical module asks you to confirm that the
   station is experimental, once in each window.

The list holds 16 addresses. It is kept while the control service runs and is not saved, so a module
is added again after the application is restarted. **Ask Again** asks every address once more. While
a run is on, no address is asked and the list shows the last answers.

A module that another program has is listed with the state it is in and cannot be chosen. If no other
program is using it, a run ended without letting it go: turn the module's power off and on.

From a script, `station.addresses` sets the list and `station.select` with `"kind": "lanxi"` chooses
a module or several (`schema/PROTOCOL.md`, "Stations").

## Several Modules

Modules in one run, in one frame or in several, keep time over the network by PTP, the precision
time protocol. One module sets the clock and the others follow it. With two or more modules checked,
Configure asks three things:

- Sets the Clock. The module the others take the time from.
- PTP domain. A number from 0 to 127, 45 unless changed. Nothing else on the network may use it:
  the guide warns that another system on the same domain can spoil or break the timing.
- Network switch. Whether the switch between the modules is set up for PTP. The guide says a wrong
  setting can give a phase error of about 60 degrees at 51.2 kHz where 100 Mb and 1 Gb links are
  mixed, as when a single module is used with a frame. Set it to what the switch is.

The guide's advice on wiring: frames must reach each other through the left connector on the rear.
With only two frames, or a frame and a single module, the computer can go on a frame's right
connector. A larger setup needs a switch that supports PTP, and some switches that do still keep
poor time.

The channel table then takes inputs from any of the modules, and the run uses a rate that every one
of them has. Every module checked must have at least one enabled row; clear the check on one that
is not used.

When a run arms, Hertzforge waits up to 20 seconds for every module to say that its clock is locked
to the first. If one does not, the arm is refused and the modules go on locking, so try again in a
minute. It then checks that every input says it is synchronized, and that the time stamps of the
first samples from all of the modules agree within 1 % of a sample. During the run it asks every
module once a second whether it is still in step. A module that says it is not, or that has not said
for 10 seconds, ends the run by name.

These checks rest on what the modules say of themselves. How closely two real modules sample
together, and so the phase between channels on different modules, has not been measured. Before a
modal test across modules is relied on, put one signal into an input on each and check the phase
between them up to the highest frequency of interest.

Modules set up for PTP keep the setting after the run. A module used alone later is set back to its
own clock when it is opened.

## The Channel Table

Inputs are bound as the module numbers them: `ai1` is the first input. On a module a drive row finds no
output to bind and the table is refused while it is on, so turn every drive row off.

- Range. Each row's full scale in volts is its range times its sensitivity. The input is set to
  the smallest of the module's ranges that covers it. A row that needs more than the largest range is
  refused by its number.
- Single-ended. The current supply is off and the input is coupled at DC.
- IEPE. The current supply is on with the 0.7 Hz high-pass filter. An IEPE row is refused on a
  module today. Use an external signal conditioner and a single-ended row.
- An input wired to an output or a voltage source must be single-ended, never IEPE: the supply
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
- A module of several falls out of step, or stops saying whether it is in step: the run ends on a
  fault that names it.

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

- How closely several modules keep time, in one frame or across frames, and with which switches.
- Whether all of a module's inputs begin at the same time stamp. A run is refused if they do not.
- How many samples a module sends at a time. At a low rate that can be a long wait between messages,
  and a run that would take it for a lost stream is refused when it arms, with the figures. Use a
  higher rate.
- Whether the numbers on the front panel are the channel numbers in the guide.
- Whether the sensor current, the ranges and the filters are what the module says they are.
- The delay from an input's connector to the recorded sample. None is applied, and the Recorder says
  "Not stated" for it.

## Testing Outputs

No run drives a module's output yet. Before one can, some things have to be measured on a module, because
the vendor's guide does not give them: the volts at full scale, how long a sample takes to come out, and
what the output does when it is stopped or its samples end. With several outputs there is also whether they
start on the same sample and stay together. `lanxi-loopback` measures them. It is a program of its own: it
plays fixed signals, a short pattern and a tone, and reads each back on the input its output is wired to.

There are three tests, and each needs the one before it to have gone well.

| Test | Cables | Option |
|---|---|---|
| One output | Output 1 to input 1 of one module | none |
| Two outputs of one module | Output 1 to input 1, output 2 to input 2 | `--two-outputs` |
| Two modules in different chassis | Outputs 1 and 2 of each to inputs 1 and 2 of the other. Nothing on inputs 3 and 4 | `--crossed` |

They need modules with outputs and inputs, such as Type 3160, a cable for each output, and a meter that
reads AC volts at 1 kHz. Before each:

1. Take everything off the outputs. No amplifier, shaker or other equipment may be on any of them.
2. Connect the cables the table gives, with the meter across one output on a tee.
3. Close every other program that uses the modules, and turn their power off and on.

### One Output

From a copy of the source, with the module's address:

```bash
cargo run --release --locked -p hertzforge-hal-lanxi --features lanxi-hardware --bin lanxi-loopback -- 192.168.1.20 --only-the-cable
```

The inputs' sensor current is off. The first signals are far below the level of the test, because the
volts at full scale are not known yet, and they go up only until each is read back. The rest are at
0.5 V peak, and `--level` takes no more than 1 V. If an input ever reads more than 1.3 V every output is
stopped.

A test takes a minute or two and ends with a block of text between two marked lines. It says PASSED or
FAILED, then the same for each thing that was checked, and then the figures a module's line in the table of
measured outputs needs. Copy the block and send it back, whether or not the test passed or finished. It
holds the modules' types and firmware, and neither their serial numbers nor their addresses.

Nothing is written to the disk. `--folder PATH` also keeps every figure and every recording in a folder, for a
closer look at a test that failed. For two chassis that is about 80 MB.

### Two Outputs of One Module

```bash
cargo run --release --locked -p hertzforge-hal-lanxi --features lanxi-hardware --bin lanxi-loopback -- 192.168.1.20 --two-outputs --only-the-cable
```

Both outputs play at once, each a pattern and a tone of its own. A cable on the wrong input is named, and
nothing louder is sent. Besides what the first test gives, for each output, the report says how many
samples apart the two came back at every start, how far they moved against each other in 20 seconds, and
how much of each output the other's input hears.

### Two Chassis

Connect the chassis to each other and to the computer as Several Modules says. The first address is the
module that gives the other the time:

```bash
cargo run --release --locked -p hertzforge-hal-lanxi --features lanxi-hardware --bin lanxi-loopback -- 192.168.1.20 192.168.1.21 --crossed --only-the-cable
```

If the network switch between them is not set up for PTP, add `--switch nonptp`. If other equipment on the
network uses PTP domain 45, choose another with `--domain`. The report calls the modules 1 and 2, in the order
of their addresses. If it ends because a clock is not locked, run it again in a minute.

One command starts all four outputs. The report gives the same figures as for two outputs, each output
against output 1 of module 1. All four inputs of each module are read, and a signal on one that should have
none ends the test.

An output is heard only by the other module, so a difference between outputs of different modules is that of
the outputs and that of the two modules' input clocks together. The test does not tell them apart. The two
outputs of one module are both heard by the other, so the difference between those is the outputs' alone.

### What Is Read on the Meter

What the recording cannot show has to be read on the meter, because the recording ends with the link. Each
of these plays the tone for 60 seconds:

```bash
cargo run --release --locked -p hertzforge-hal-lanxi --features lanxi-hardware --bin lanxi-loopback -- 192.168.1.20 --only-the-cable --hold 60
```

- While it plays, pull the network cable out of the module. Write down what the meter reads, whether it
  goes to zero, and after how long.
- Run it again, and this time end the program itself from another terminal with
  `pkill -9 lanxi-loopback` (on Windows, `taskkill /F /IM lanxi-loopback.exe`). Write down the same.
- With nothing running, turn the module's power off and on and watch the meter for a step.

With two chassis, add `--hold 60` to the crossed command and pull the network cable of one chassis, with the
meter on an output of that one. Do it once for each chassis, because the first gives the time and the second
follows it.

If an output goes on after the link or the program is gone, turn the module's power off. That is the
answer that matters most: it means a shaker on this output would need an interlock of its own.

### Without a Module

With `--emulate` in place of the addresses and `--only-the-cable`, each test runs on emulated modules on this
computer. That shows how the program works, and nothing about a module.

### What the Tests Do Not Measure

How many samples a module holds, how few it can be kept ahead by, more than two outputs on a module or two
modules in a set, and an output's level away from its tone's frequency.

## How an Output Is Driven

All of this is written and tested on the emulator alone. A module's output is opened by adding its type and
firmware, with what was measured on it, to a table in the source. No setting, variable or build does it, and
the table has no module in it.

- A run can drive several outputs, of one module and of several. They play in step, each at its own row's
  level and limit. The outputs of one module start on one command. Across modules each is told to start,
  and then the first one selected, which gives the others the time, is told to begin them all.
- A module's line in the table says how many outputs were measured playing at once, and whether outputs on
  several modules were measured starting together. One that was measured only by itself is refused in a set.
- A module that drives needs an input that is on as well, because its inputs are how a run knows that it is
  still there.
- The rate is the same as the inputs', and is 131,072, 65,536, 32,768 or 16,384 samples a second.
- The output's gain is set once and never during a run. A drive past the row's limit is held to the limit,
  with a warning in the log.
- The module has to have 18,000 samples before it starts, and Hertzforge keeps it that far ahead. A drive is
  therefore heard late, and more so because some waits on the computer as well: by 0.32 s in all at the
  highest rate and 1.2 s at the lowest. Use the highest rate the test allows.
- A response past a limit is heard that much later as well, so an abort answers a drive that was sent a third
  of a second before it, or more.
- Every test measures the delay when it identifies the system, and looks for it as far back as the station
  can hold the drive. The control laws of Random and MIMO Random act on a drive once it has been heard.
- Sine's law is told what the drive in force will read once it is heard, from what it reads now and what the
  drive has changed by since. The aborts, the limits and the plots have what was read. A sweep that
  moves too far before its response arrives is refused, as on any station: 8 octaves a minute is
  refused at 32,768 samples a second and below.
- Between two plays of one run (the shots of a shock test, the plays of a waveform, the identification and
  the test) the output is faded to zero and left on, playing silence, so that each play is heard as late
  as the one before. An output that is stopped and started again is not. If the output is lost in between,
  the next play is refused.
- A record that ends at zero may be followed by silence. If more drive comes after the silence has begun, or
  the drive runs out anywhere but at zero, the run is ended.
- The tests run these on the emulator: Random and MIMO Random at all four rates, Sine and MIMO Sine at the highest
  and the lowest, Shock, SRS, MIMO Shock, TWR, MIMO TWR and Playback at 65,536, Mixed Mode at 16,384 and MIMO
  Mixed Mode at 131,072. The other rates are accepted and are not covered by a test. The structure is a wire for
  each drive, some of them crossed, or a single resonance. Explorer and Modal Test with shakers have not been run.
- At 32,768 and 16,384, give Shock an identification block of 0.25 s or longer: 8192 points at 32,768 and 4096 at
  16,384. Each start is heard a few milliseconds late by an amount of its own. In a block of 0.125 s that lowers the
  coherence of the low lines, and the run is held before its first pulse or its pulses fall short of their velocity
  change.
- On a Mac the thread that drives asks for the scheduling class macOS keeps for work a person is waiting on.
  Without it, a Sine run at the highest rate on the emulator was late, and was ended for it, in 7 runs of 8
  on one Mac, and with it in none of 8. Nothing like it is asked for on Windows or Linux.
- A run that drives reads the inputs three blocks behind the module. A message may hold two blocks, and one
  that is held up on the network by less than the third changes nothing. One held up for longer ends the run
  as a scheduling fault. A limit that is passed is seen those three blocks later.
- A stop fades the drive to zero over a quarter of a second, waits until that has been played, and then
  stops the output.
- An abort tells the module to stop at once, again and again until it answers. At the same time the samples
  end in a fade of 25 ms and silence, so the output goes to zero even if the module does not listen, once it
  has played what it already had. The longest that takes is what the run states as its abort time.
- With fewer than 9,000 samples left the run is ended the same way, before the module has none.
- What ends one output ends them all. Each module is told to stop without waiting for another to answer.
- If a module, the network or an input's stream is lost, the run is ended the same way. What reaches a
  module that is out of reach is nothing, so its output has to go to zero by itself. That is the condition a
  module has to meet to be added.

## The Emulator

With `HERTZFORGE_LANXI_EMULATOR=1` in its environment, the control service starts one emulated module
on the computer and lists it, for development. A number up to 4 starts that many, which can be
chosen together. Each input carries a tone of 0.1 V peak, 50 Hz on the first and 50 Hz more on each
one after it. It has two outputs. Its first two inputs hear them as well, each its own and a fifth of
the other. No operator sees it unless the variable is set.
