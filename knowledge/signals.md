# Replay reference

## Heart rate
Solar8000/HR reports heart rate in beats per minute (bpm). Each sample is a numeric monitor reading. It is distinct from the pulse rate derived from the plethysmograph.

## Oxygen saturation
Solar8000/PLETH_SPO2 reports peripheral oxygen saturation (SpO₂) as a percentage. The trace shows numeric samples, not the plethysmography waveform.

## Mean pressure
Solar8000/ART_MBP is mean invasive arterial pressure (MAP) in mmHg. Systolic pressure, diastolic pressure and cuff measurements have separate track identifiers.

## End-tidal carbon dioxide
Solar8000/ETCO2 records end-tidal CO₂ in mmHg. Compare the numeric samples with the ETCO2 rule. The CO₂ waveform and inspired CO₂ have separate identifiers.

## Elapsed time
Timestamps are seconds from the case start. Tracks can have different sampling times. A gap longer than 30 seconds splits an episode. A missing sample does not imply a zero value or a return to range.

## Alert policy
The replay compares numeric readings with the lower and upper bounds in thresholds.csv. Readings exactly on either bound are within range. These are simulation settings from the hackathon project. An alert identifies a rule crossing and does not establish a cause.
