# Regulator Thermal and Stability Playbook

## When to use
- A linear regulator or switching converter runs hot, shuts down on thermal protection, or throttles.
- Output ripple, noise or droop grows with load or temperature.
- The output oscillates, hiccups or restarts periodically.

If smoke, burning smell or scorching is reported, follow the smoke/short/thermal safety SOP first.

## Quick estimates (use only the measured values)
- **Linear regulator dissipation:** P ≈ (Vin − Vout) × Iout. A large drop at high current gives high heat.
- **Switching converter loss:** P_loss ≈ Pout × (1/η − 1), where η is the efficiency. A low efficiency, or one that falls at high temperature, means a design or part problem.
- Compare the case or junction temperature with the part's rating from its datasheet when one is available. Do not invent limits when the datasheet is not provided.

## Thermal checks
1. Record the ambient temperature, the load current and the time to reach the temperature.
2. Measure the case temperature with a thermocouple or an infrared thermometer (note the emissivity limits), or use a thermal camera. Use appropriate caution and avoid touching a hot or powered part.
3. Check heat paths: the thermal pad soldering and vias, copper area, heatsink contact and the airflow or fan.
4. Compare operation at a lower load and at a lower input voltage to see if heat scales as expected.

## Stability and ripple checks
1. Probe the output with a short ground spring (not a long ground lead) at the output capacitor, with the oscilloscope bandwidth limit set appropriately.
2. Look at the ripple at the switching frequency and the load-step response. Note whether the ripple grows as the part heats up.
3. Check the output capacitors: value, ESR type requirement from the datasheet, DC-bias loss for ceramics, and the temperature drift. Aging or a failed capacitor is a common cause of rising ripple.
4. Check the input capacitor and the input supply for droop under load.
5. Check inductor saturation signs (current spikes, a sharp efficiency drop) in switching converters, and the feedback network and compensation.

## Fault isolation steps
1. Power off and let the board cool, then inspect the regulator, inductor and capacitors visually.
2. Measure the unpowered resistance of the output rail to ground to rule out a downstream short or an overload that makes the regulator work too hard.
3. Disconnect the load (or part of it) and re-test: if the regulator is now cool and stable, the load is drawing more than expected.
4. Swap or compare with a known-good board or regulator to separate a part defect from a design problem.

## Typical causes (hypotheses, to be confirmed by measurement)
- Overload or an excessive input-to-output voltage drop on a linear regulator.
- Poor thermal path or no airflow.
- Output or input capacitors degraded, wrong type, or too small.
- Load transients or a downstream fault.
- Marginal design: switching frequency, inductor current limit or compensation.
