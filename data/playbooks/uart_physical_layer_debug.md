# UART Physical Layer Debug Playbook

## When to use
- A serial console shows nothing, garbage characters, or framing errors.
- Data is received but corrupted at some baud rates, or only in one direction.
- A UART link works on the bench but fails with a long cable or in a noisy setup.

This playbook covers the physical layer and settings. Application protocol and software bugs are out of scope.

## Quick checks (power off first)
1. **Wiring:** TX of one side connects to RX of the other (crossed), and the grounds are connected. A missing common ground is a frequent cause of garbage.
2. **Voltage levels:** confirm both sides use compatible levels (for example 3.3 V logic versus 5 V logic, or true RS-232 levels). Do not connect RS-232 level signals (which swing positive and negative) directly to a logic-level MCU pin, as that can damage it.
3. **Adapter:** check the USB-to-serial adapter's voltage setting and that its driver is working.
4. Check for shorts, cold solder joints and loose connectors on TX, RX and ground.

## Powered checks
1. Measure the idle level of TX: UART idles high (at the logic level) when no data is sent. A line idling low suggests an inverted polarity, a held-low pin or a damaged driver.
2. With an oscilloscope or a logic analyzer, capture a known character and read the start bit, the data bits and the stop bit.
3. **Measure the bit time** of a single bit (the shortest pulse) and compute the real baud rate as 1 / bit time. Compare it with the expected setting.
4. If the measured rate differs by a few percent or more from the expected rate, suspect the clock source (the crystal or the internal oscillator accuracy, or a wrong clock divider).
5. Check that the data format matches on both sides: data bits, parity, stop bits.

## Interpreting symptoms
- **Constant garbage at a steady pattern:** wrong baud rate, wrong data format, or a clock error.
- **Framing errors:** baud mismatch, a noisy line, or the stop bit not seen where expected.
- **Nothing at all:** swapped or missing TX/RX, a missing ground, an unpowered or held-in-reset device, or wrong voltage levels.
- **Works at low baud only:** signal edges too slow (capacitance, long cable, weak driver), or a clock inaccuracy that matters more at high rates.
- **Intermittent errors:** noise, a marginal ground, a supply dip that disturbs the device, or flow-control problems.

## Isolation steps
1. Shorten the cable and reduce the baud rate (for example to 9600) to see if the link works.
2. Loop back: connect TX to RX on the adapter and confirm it echoes the characters. Then test the target alone, and then the whole link.
3. Test with a known-good adapter and cable.
4. Check whether the target's supply is stable while transmitting, since a sagging supply can corrupt data.

## Record
Baud rate and format settings, measured bit time, voltage levels, cable length, wiring and what the scope shows, so that missing information can be listed accurately.
