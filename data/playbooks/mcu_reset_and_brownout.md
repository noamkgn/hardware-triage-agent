# MCU Reset and Brown-out Playbook

## When to use
- A board resets unexpectedly, reboots in a loop, or fails to boot reliably.
- A log shows brown-out, watchdog or power-on reset reasons.
- Resets correlate with a load event, such as a radio transmission, a motor start, a relay or a temperature change.

If smoke, burning smell or a suspected short is reported, follow the smoke/short/thermal safety SOP first.

## Identify the reset source first
1. Read the reset-cause register or the log message (power-on, brown-out, watchdog, external reset pin, software reset). Do not guess a code that was not provided.
2. A brown-out reset points at supply voltage dips. A watchdog reset points at software hanging, or at hardware that stops the software from running. An external reset line points at a supervisor, a button or a noisy reset pin.

## Brown-out and supply checks
1. Measure the MCU supply at the MCU pins (not at the regulator output), with the oscilloscope in single-shot mode, triggered on a dip or on the reset pin.
2. Capture the supply during the event that triggers the reset (for example a radio burst or motor start) and measure the dip depth and duration.
3. Compare the minimum voltage with the brown-out detector threshold and the minimum operating voltage of the MCU. Do not assume thresholds, so use the datasheet when it is available.
4. Check the source: battery internal resistance (a weak or cold battery sags more), cable and connector resistance, regulator current limit and transient response.
5. Check decoupling and bulk capacitance close to the MCU and the load that causes the dip.

## Reset line and clock checks
1. Probe the reset pin: it should be stable and high (or per the datasheet polarity) when running. Look for glitches, a weak pull-up, or noise coupling.
2. Check the supervisor or reset IC threshold and the reset timing at power-up and power-down.
3. Check the oscillator or crystal: a missing or unstable clock can lead to a watchdog reset or to a failed boot.

## Watchdog and software-triggered cases
1. Note whether resets occur at a regular interval (such as a watchdog timeout, a counter overflow after a fixed uptime) or are random.
2. When the supply and reset lines are clean, treat it as a firmware problem and report that the hardware measurements are consistent. Pure software bugs are outside this agent's scope.

## Isolation experiments
1. Power the board from a stiff bench supply instead of the battery or adapter, and see if resets disappear.
2. Disable or disconnect the suspected load (radio, motor, display) and see if resets stop.
3. Add temporary extra bulk capacitance near the MCU to see if the dip is the cause. This is a diagnostic aid, not a final fix.
4. Repeat at different temperatures if the issue is related to heat or cold.

## Record
Reset cause, supply minimum and timing, load activity at the time, battery state, and the firmware version, so that missing information can be listed accurately.
