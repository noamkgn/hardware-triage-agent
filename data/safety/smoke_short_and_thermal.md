# Smoke, Short Circuit and Thermal Hazard SOP

## Purpose
Define the required order of actions when a board shows signs of burning, a short circuit or a dangerous temperature.

## Trigger conditions
Apply this SOP when the report mentions any of:
- **Burning or smoke:** smoke, a burning or acrid smell, sparks, a visible arc, a pop or bang, scorched or discolored components or PCB, melted insulation.
- **Short circuit:** a suspected or measured short on a rail, a supply that goes into current limit immediately, a collapsing rail with excessive current draw, a blown fuse.
- **Thermal hazard:** a component too hot to touch, a rapidly rising temperature, a swollen or hot battery or capacitor, thermal runaway signs.

## Hazards
- Fire and toxic fumes.
- Burns from hot components.
- Stored energy in batteries and capacitors.
- Further board damage if power is re-applied to a short.
- Venting or fire from damaged lithium cells.

## Mandatory first steps (in this order)
1. **Power off.** Switch off the bench supply or disconnect the source. If the fault is on a battery pack, disconnect it only if it is safe to do so.
2. **Isolate.** Remove the board from power and from connected loads, cables and other equipment. Keep it on a non-flammable surface.
3. **Let it cool and ventilate.** Do not touch hot parts. Do not breathe fumes.
4. **Inspect visually** before any live testing: look for scorching, cracked or bulging parts, melted plastic, solder bridges and debris.
5. **Do not re-apply power** until the cause of the short is found or the supply is current-limited, as in the checks below.

Live, under-load or powered measurements MUST NOT happen before steps 1–4 are complete.

## Isolation checks (power off)
1. **Continuity / resistance to ground** on each suspect rail with a multimeter. A reading near 0 Ω indicates a short. Compare with a known-good board if one exists.
2. **Find the shorted part:** with the rail isolated at test points, jumpers or ferrites, split the board into sections and re-measure resistance on each branch.
3. **Inspect likely suspects:** ceramic and tantalum capacitors across the rail, protection diodes (TVS), reverse-polarity devices, regulator and load-switch output, and inductors.
4. **Battery involvement:** if a lithium cell is swollen, hot, smoking or damaged, do not charge, short or puncture it. Place it in a safe container away from combustibles and follow the lab's battery incident procedure.

## Controlled re-energizing (only after the above)
- Use a current-limited bench supply, starting with the limit set low and the voltage at the minimum rail voltage.
- Raise the limit gradually and watch the current, and stop at any rise, smell or warmth.
- Use a thermal camera or a finger-free method (infrared thermometer) to look for a hot part. Keep hands off a powered board.

## Escalation
If there was a fire, an injury, or a damaged battery, report it to the safety officer. Preserve the failed unit for analysis rather than reworking it.

## What not to do
- Do not run the unit "just to see" if smoke or burning was seen.
- Do not defeat fuses or protection devices.
- Do not touch the board while it is powered when a short or hot spot is suspected.
