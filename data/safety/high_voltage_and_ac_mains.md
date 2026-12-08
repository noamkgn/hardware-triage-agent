# High Voltage and AC Mains Safety SOP

## Purpose
Decide quickly whether a bench issue involves hazardous voltage, and keep the person safe before any troubleshooting continues.

## Trigger conditions
Apply this SOP when the report mentions any of the following:
- Wall power or AC mains input (mains plug, line cord, IEC inlet, transformer primary, off-line SMPS input, mains-connected board).
- Any rail or node above roughly 50 V DC, or a stored-energy element charged above that level (bulk capacitor bank, flyback, inverter or motor-drive DC bus, high-voltage battery pack).
- Tingling, a shock, a trip of a breaker or RCD, or arcing near a high-voltage node.

## Hazards
- **Electric shock and electrocution** from mains or high-voltage DC.
- **Stored energy:** bulk capacitors can stay dangerous for minutes after unplugging.
- **Arc flash and fire** from a fault on a high-energy source.
- A "dead" product can still be live on the primary side.

## Scope limit
This agent supports low-voltage bench triage. Work on AC mains or household electrical wiring is out of scope: do not give live-measurement steps for it. Direct the user to a qualified technician or the equipment's service procedure.

## Mandatory first steps
1. Stop work. Do not touch the board, probes or cables while the unit is energized.
2. Disconnect from the source: unplug the mains cord or switch off and lock out the supply. Do not rely on a front-panel switch alone.
3. Wait for stored energy to drain, using the product's documented discharge time. Then verify with a properly rated meter that the bulk capacitors are discharged. Use a discharge tool or resistor only if the service procedure allows it.
4. Keep one hand away from the equipment when a live check is unavoidable, and never work alone on a live high-voltage product.

## Isolation checks (power off, verified discharged)
1. Visually inspect the input stage: fuse, varistor, X/Y capacitors, bridge rectifier, bulk capacitor. Look for charring, bulging, cracked bodies or burn marks.
2. With power disconnected, check continuity of the protective earth connection to the chassis.
3. Check the fuse out of circuit. A blown fuse means a fault downstream, so do not simply replace it and re-apply power.
4. Measure resistance across the bulk capacitor and across primary switching devices to look for a shorted component, before any re-energizing.

## Safe re-energizing
- Use an isolation transformer and a current-limited supply or series lamp limiter when the procedure permits it.
- Do not connect a grounded oscilloscope probe to a primary-side node of a non-isolated supply.
- Apply power only after all inspection and isolation checks pass, and stop at the first sign of smoke, smell or a trip.

## Escalation
If the fault involves mains wiring, a tripped breaker or RCD in a building, or the person has received a shock, stop and involve a qualified electrician or the safety officer. A shock that causes pain, burns or an irregular heartbeat needs medical attention.

## What not to do
- Do not bypass fuses, breakers or interlocks.
- Do not defeat the protective earth connection.
- Do not probe live high-voltage nodes with a non-rated meter or probe.
