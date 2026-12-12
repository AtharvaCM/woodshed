#!/usr/bin/env python
"""Combine two drum transcriptions: ADTOF decides when each hit is and which family it belongs to, drum2midi names
the drum inside the family.

ADTOF reads the groove far more cleanly than drum2midi (Aaoge Tum Kabhi: steady 8th hats and a crash every four
bars, where drum2midi scattered 431 crashes and open hats over the same bars), but it has only five classes: kick,
snare, toms (47), hi-hat (42) and cymbal (49, crash and ride together). drum2midi tells crash from ride, open from
closed hat and one tom from another, so where it has a note of the same family within TOGETHER seconds, its pitch
and velocity win; otherwise the ADTOF note stays as it is.

  .venv/bin/python scripts/combine-transcriptions.py --adtof work/adtof.mid --drum2midi work/drum2midi.mid -o work/combined.mid
"""
import argparse
import pretty_midi

TOGETHER = 0.03  # s
FAMILY = {35: 'kick', 36: 'kick', 37: 'snare', 38: 'snare', 40: 'snare',
          41: 'tom', 43: 'tom', 45: 'tom', 47: 'tom', 48: 'tom', 50: 'tom',
          42: 'hat', 44: 'hat', 46: 'hat',
          49: 'cym', 51: 'cym', 52: 'cym', 53: 'cym', 55: 'cym', 57: 'cym', 59: 'cym'}

ap = argparse.ArgumentParser()
ap.add_argument('--adtof', required=True)
ap.add_argument('--drum2midi', required=True)
ap.add_argument('-o', '--out', required=True)
a = ap.parse_args()


def notes(path):
    return sorted((n for i in pretty_midi.PrettyMIDI(path).instruments for n in i.notes if n.pitch in FAMILY), key=lambda n: n.start)


ad, d2 = notes(a.adtof), notes(a.drum2midi)
# drum2midi stamps hits a few ms off ADTOF: measure it on the kick, the family both hear alike, and align before matching
kicks2 = [n.start for n in d2 if FAMILY[n.pitch] == 'kick']
shifts = sorted(k2 - n.start for n in ad if FAMILY[n.pitch] == 'kick' for k2 in kicks2 if abs(k2 - n.start) < TOGETHER)
shift = shifts[len(shifts) // 2] if shifts else 0.0

out = pretty_midi.PrettyMIDI(resolution=480)
drums = pretty_midi.Instrument(program=0, is_drum=True, name='combined')
renamed = {}
j = 0
for n in ad:
    fam = FAMILY[n.pitch]
    while j < len(d2) and d2[j].start - shift < n.start - TOGETHER:
        j += 1
    k, best = j, None
    while k < len(d2) and d2[k].start - shift <= n.start + TOGETHER:
        m = d2[k]
        if FAMILY[m.pitch] == fam and (best is None or abs(m.start - shift - n.start) < abs(best.start - shift - n.start)):
            best = m
        k += 1
    pitch, vel = n.pitch, n.velocity
    if best is not None:
        pitch, vel = best.pitch, best.velocity
        if pitch != n.pitch:
            renamed[(n.pitch, pitch)] = renamed.get((n.pitch, pitch), 0) + 1
    drums.notes.append(pretty_midi.Note(velocity=vel, pitch=pitch, start=n.start, end=n.start + 0.05))
out.instruments.append(drums)
out.write(a.out)
print(f"{len(drums.notes)} notes from ADTOF ({len(d2)} in drum2midi, {shift * 1000:+.1f} ms apart on the kick); "
      f"named by drum2midi: {', '.join(f'{p}→{q} {c}' for (p, q), c in sorted(renamed.items()))}")
