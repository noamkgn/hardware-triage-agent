# Power Rail Bring-up and Short Isolation Playbook

## When to use
- First power-up of a new or reworked board.
- A board draws too much current, a supply goes into current limit, or a rail is missing, low or sagging.
- A rail reads near 0 V and a short is suspected.

If smoke, burning smell, sparks or scorching are mentioned, follow the smoke/short safety SOP first.

## Before applying power (unpowered checks)
1. Inspect visually: orientation of polarized parts (electrolytic and tantalum capacitors, diodes, ICs), solder bridges, missing or wrong parts.
2. Measure resistance from each main rail to ground with a multimeter, with the board unpowered. Note the values. Near 0 Ω is a short; very high resistance on a rail with decoupling may be an open or a missing part.
3. Check the input connector for reversed polarity and the input protection devices.

## Controlled first power-up
1. Use a current-limited bench supply. Set the voltage to the nominal input and the current limit to a low value above the expected idle draw (use the design estimate or datasheet figures, if any).
2. Turn on and watch the current. Immediate limiting means a short or a gross fault: power off and go to the short isolation section.
3. If the current is stable, raise the limit in steps as needed.

## Rail-by-rail sequence check
1. Measure each rail at a test point or at a regulator output, in the intended power-up order.
2. Compare each measurement with the nominal value, and note the enable (EN) and power-good (PG) signals of each regulator.
3. If a rail is missing: check its input voltage, its enable pin level, its feedback network and the regulator's current limit or fault pin.
4. If a rail is low or noisy: check the load (see the short section), bulk and decoupling capacitors, and the regulator thermal state.
5. Check the reset and power-good timing against the MCU or SoC requirements. Use an oscilloscope for the power-up sequence when available.

## Short isolation (board unpowered)
1. Confirm the short with a low-resistance reading on the rail to ground.
2. Disconnect loads in sections: remove jumpers or zero-ohm resistors, lift ferrite beads, or cut the rail at a convenient point to split the network, and re-measure.
3. When the short is narrowed down to a section, check the parts there: decoupling capacitors (a failed ceramic is a common cause), TVS and protection diodes, ICs with internal shorts.
4. As a last resort, use a current-limited, low-voltage injection method and a thermal camera or an infrared thermometer to find the heating component. Keep the injected current low, and keep it within safe limits so as not to damage the board further.

## Useful checks
- Measure the input current at power-up and at idle, and compare with expectations.
- Check for a ground return problem if rails look correct but the board misbehaves.
- Check the supply with the load disconnected to separate a supply fault from a load fault.

## Record
Note each rail voltage, the current, the temperature and the observed behavior, so a missing-information list can be built from what was not measured.
