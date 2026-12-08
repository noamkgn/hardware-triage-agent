# I2C Bus Hang and Pull-up Playbook

## When to use
- An I2C device does not respond (repeated NACKs), the bus reads garbage, or SDA or SCL is stuck low.
- Communication works at low speed but fails at 400 kHz or higher, or fails when the cable or bus length grows.
- A bus works until a reset or a power glitch and then hangs.

This playbook covers the physical layer. Pure driver or software bugs are out of scope.

## Quick physical checks (power off first)
1. Verify that the SDA and SCL lines have pull-up resistors to the correct rail. I2C is open-drain, so without pull-ups the lines cannot go high.
2. Check that the pull-up rail matches the voltage of the devices on the bus (or use a level shifter designed for I2C).
3. Check for solder bridges between SDA, SCL and neighbors, and for a short to ground or to a supply rail.
4. Confirm the device address from the datasheet or the part's address pins. A strap pin pulled the wrong way changes the address.

## Powered checks
1. Measure the idle level of both lines: both should sit at the pull-up rail voltage. A low idle level means a device or fault is holding the line low.
2. Use an oscilloscope or logic analyzer to look at the START condition, the address byte, and the ACK bit. A NACK on the address means no device acknowledged (wrong address, device unpowered or held in reset, or a bus fault).
3. Check the rising edges: slow, rounded edges point to pull-ups that are too weak for the bus capacitance. Very high currents when pulled low point to pull-ups that are too strong.
4. Check device power and reset pins: a slave that is unpowered, or powered partly through its I/O pins, can hold the bus down.

## Pull-up sizing guidance
- The rise time depends on pull-up resistance and bus capacitance (RC). Use the I2C rise-time limits of the chosen speed mode and the devices' datasheets for the exact figures.
- Lower resistance gives faster edges but more current, and the devices have a maximum sink current (see the datasheet).
- Count the total capacitance: devices, trace length, connectors and cable. Long cables usually need lower pull-ups, or a bus buffer.
- Do not add multiple full sets of pull-ups carelessly: parallel pull-ups on several boards lower the effective resistance.

## Stuck bus recovery
1. If SDA is held low by a slave that lost sync with the master mid-transfer, power-cycle the slave, or clock SCL up to nine times until SDA is released, and then send a STOP.
2. If SCL is stuck low, a slave may be clock-stretching or faulty. Disconnect devices one at a time to find which one holds the line.
3. If the lines are held low regardless of devices, check for a physical short or a damaged I/O pin on the MCU.

## Isolation steps
1. Remove all devices except one, and test it at a low speed, such as 100 kHz.
2. Add devices back one at a time to find the one that breaks the bus.
3. Shorten or remove cables, and test again.
4. Compare with a known-good board, or swap the suspected device.

## Record
Bus speed, pull-up values and rail, idle voltages, addresses tried, scope or analyzer captures and whether the issue is intermittent.
