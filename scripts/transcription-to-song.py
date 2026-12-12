#!/usr/bin/env python
"""Turn a drum transcription MIDI (absolute audio seconds) into a WOODSHED song folder + zip.

Chart tick 0 is placed at `--offset` seconds of audio (the song's first downbeat), and a constant
tempo map at `--bpm` is written so bar lines in the editor land on the music. Notes before the
offset are dropped. GM drum notes only; anything else is ignored. Pedal hi-hat (44) is written as closed
hi-hat (42) unless --keep-pedal-hats: in WOODSHED 44 is the drummer's left foot, and transcribers use it for
quiet hand hats (drum2midi put 190 in Labon Ko, most filling gaps in the 16th hat run). Two notes that land on
the same drum at the same instant after folding and snapping are merged (the louder one stays), and so are two
cymbals (hats, crash, ride) within 20 ms of each other unless --keep-cymbal-chords: one stroke read twice. --sections takes a JSON file of
[{ "bar": 1, "name": "Intro" }, …] (bar 1 = chart tick 0) and writes it into song.json.

Toms that land on a kick are dropped unless --keep-kick-toms: transcribers read a kick's resonance as a tom
(drum2midi put 170 of Labon Ko's 189 toms on the kick's own 16ths; the drum stem there is a kick, sub-bass
60 % against 13 % under the real fills). With --drums-stem the stem decides each one: a tom whose share of
90–250 Hz against 40–90 Hz, read from 30 to 130 ms after the hit (past the beater's click, which is broadband),
is at least TOM_SHARE stays (no lone kick in Labon Ko reached 0.48; real fill toms sit around 0.92). Without it, a tom on a kick stays only inside a run of toms (another tom within two 16ths).

With --drums-stem, a crash also has to show an attack of its own (the stem's 7–14 kHz band jumping CRASH_ATTACK
times over the 100 ms before it) unless --keep-ringing-crashes: transcribers hear a ringing crash again on later
8ths and 16ths (drum2midi put 431 crashes in Aaoge Tum Kabhi, most of them that).

--lead adds a constant to every note before anything else: transcribers stamp a hit a few ms before its audible
attack (drum2midi/ADTOF on Labon Ko: hats and snare 4–5 ms). scripts/song-from-audio.py measures it from the stem.

  .venv/bin/python scripts/transcription-to-song.py \
      --midi audio/labon-ko-adtof.mid --bpm 108 --offset 0.511 \
      --audio audio/labon-ko-no-drums.m4a --audio-with-drums "audio/02 Labon Ko.m4a" \
      --id labon-ko --title "Labon Ko" --artist "Pritam & KK" --album "Bhool Bhulaiyaa" --year 2007 \
      --out audio/songs/labon-ko
"""
import argparse, json, os, shutil, zipfile
import pretty_midi

GM_KEEP = {35, 36, 37, 38, 40, 41, 43, 45, 47, 48, 50, 42, 44, 46, 51, 53, 59, 49, 52, 55, 57}

ap = argparse.ArgumentParser()
ap.add_argument('--midi', required=True)
ap.add_argument('--bpm', type=float, required=True)
ap.add_argument('--offset', type=float, required=True, help='audio seconds at chart tick 0 (first downbeat)')
ap.add_argument('--lead', type=float, default=0.0, help='seconds added to every transcribed note: how far the transcriber stamps hits before their attack')
ap.add_argument('--audio', required=True, help='drum-less mix')
ap.add_argument('--audio-with-drums')
ap.add_argument('--id', required=True)
ap.add_argument('--title', required=True)
ap.add_argument('--artist', default='Unknown Artist')
ap.add_argument('--album')
ap.add_argument('--year', type=int)
ap.add_argument('--charter', default='woodshed pipeline')
ap.add_argument('--genre')
ap.add_argument('--preview-start', type=float)
ap.add_argument('--accent')
ap.add_argument('--quantize', type=int, default=0, metavar='N', help='snap note starts to the nearest 1/N note of the constant grid (16 = sixteenths). Transcribed onsets jitter 20-40 ms; the difficulty deriver only keeps notes within ~1/32 beat of the grid, so unquantized charts collapse on easy/medium')
ap.add_argument('--max-snap', type=float, default=0.06, help='seconds; notes further than this from a grid line are left where they are')
ap.add_argument('--fold-open-hats', action='store_true', help='write open hi-hat (46) as closed (42); transcribers often call every accented 16th "open"')
ap.add_argument('--keep-pedal-hats', action='store_true', help='keep pedal hi-hat (44) as a foot part instead of writing it as closed hat (42); only for a transcription you trust to tell the foot from quiet hand hats')
ap.add_argument('--sections', metavar='JSON', help='file with [{"bar": N, "name": "..."}]: named sections for song.json (bar 1 = chart tick 0)')
ap.add_argument('--keep-kick-toms', action='store_true', help='keep toms that land on a kick (by default they are dropped as the kick read twice)')
ap.add_argument('--keep-cymbal-chords', action='store_true', help='keep two cymbals struck at the same instant (by default only the louder stays: one stroke read twice)')
ap.add_argument('--keep-ringing-crashes', action='store_true', help='keep crashes with no attack of their own in --drums-stem (by default they are dropped as a ringing crash heard again)')
ap.add_argument('--keep-cymbal-switches', action='store_true', help='keep every cymbal as transcribed (by default one cymbal keeps time in a bar and stray hits follow it)')
ap.add_argument('--drums-stem', metavar='WAV', help='drum stem aligned with --audio; lets the audio decide which toms on a kick are real')
ap.add_argument('--out', required=True)
a = ap.parse_args()

src = pretty_midi.PrettyMIDI(a.midi)
notes = sorted((n for inst in src.instruments for n in inst.notes if n.pitch in GM_KEEP), key=lambda n: n.start)
for n in notes:
    n.start += a.lead
dropped = sum(1 for n in notes if n.start < a.offset)

out = pretty_midi.PrettyMIDI(initial_tempo=a.bpm, resolution=480)
drums = pretty_midi.Instrument(program=0, is_drum=True, name='WOODSHED')
beat = 60 / a.bpm
snapped = 0
snap_err = []
folded = {46: 0, 44: 0}
written = {}  # (pitch, start rounded to 0.1 ms) -> Note, to merge notes that land on the same drum at the same instant
for n in notes:
    t = n.start - a.offset
    if t < 0:
        continue
    if a.quantize:
        step = beat * 4 / a.quantize
        g = round(t / step) * step
        if abs(g - t) <= a.max_snap:
            snap_err.append(g - t)
            t = g
            snapped += 1
    pitch = n.pitch
    if (pitch == 46 and a.fold_open_hats) or (pitch == 44 and not a.keep_pedal_hats):
        folded[pitch] += 1
        pitch = 42
    vel = max(1, min(127, int(n.velocity)))
    key = (pitch, round(t, 4))
    if key in written:
        written[key].velocity = max(written[key].velocity, vel)
        continue
    written[key] = pretty_midi.Note(velocity=vel, pitch=pitch, start=t, end=t + beat / 8)
    written[key].heard = n.start  # audio seconds before snapping, where the stem has the hit
    drums.notes.append(written[key])
TOMS, KICKS = {41, 43, 45, 47, 48, 50}, {35, 36}
TOM_SHARE = 0.6


def tom_share(y, sr, t):
    """Share of 90–250 Hz (tom body) against 40–90 Hz (kick) in the drum stem, 30 to 130 ms after t."""
    import numpy as np
    a, z = max(0, int((t + 0.03) * sr)), int((t + 0.13) * sr)
    seg = y[a:z]
    if len(seg) < 64:
        return 0.0
    spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg)))) ** 2
    f = np.fft.rfftfreq(len(seg), 1 / sr)
    tom, sub = spec[(f >= 90) & (f < 250)].sum(), spec[(f >= 40) & (f < 90)].sum()
    return float(tom / (tom + sub + 1e-12))


stem = None
if a.drums_stem and not (a.keep_kick_toms and a.keep_ringing_crashes):
    import librosa
    stem = librosa.load(a.drums_stem, sr=44100, mono=True)

CRASHES = {49, 52, 55, 57}
CRASH_ATTACK = 2.5


def cymbal_attack(y, sr, t):
    """How much the 7–14 kHz band of the drum stem jumps at t: its envelope's peak from 15 ms before to 40 ms after,
    against its median from 120 to 30 ms before (the attack can start a little ahead of the transcriber's stamp)."""
    import numpy as np, scipy.signal as ss
    a, z = int((t - 0.12) * sr), int((t + 0.04) * sr)
    if a < 0 or z > len(y):
        return float('inf')
    band = ss.sosfiltfilt(ss.butter(4, [7000, 14000], btype='band', fs=sr, output='sos'), y[a:z])
    env = np.sqrt(ss.sosfiltfilt(ss.butter(2, 100, fs=sr, output='sos'), band ** 2).clip(0))
    k = lambda dt: int((dt + 0.12) * sr)
    return float(env[k(-0.015):].max() / (np.median(env[: k(-0.03)]) + 1e-9))


def ringing_crashes(notes):
    """Crashes with no attack of their own: the transcriber hearing a crash that is still ringing. In Aaoge Tum Kabhi
    90 % of crashes on the beat jumped at least 2.6x in the stem's 7–14 kHz band, crashes on 16ths a median 1.4x;
    many sat on a hat stroke, so keeping them also turned real hats into crashes when stacked cymbals merged."""
    return {id(n) for n in notes if n.pitch in CRASHES and cymbal_attack(stem[0], stem[1], n.heard) < CRASH_ATTACK}


crashes_ringing = 0
if stem and not a.keep_ringing_crashes:
    gone = ringing_crashes(drums.notes)
    drums.notes = [n for n in drums.notes if id(n) not in gone]
    crashes_ringing = len(gone)

CYMBALS = {42, 46, 49, 51, 52, 53, 55, 57, 59}
CYMBAL_TOGETHER = 0.02  # s: cymbals this close count as one stroke (unquantized transcriptions jitter)
CYMBAL_CONTEXT = 2  # beats each side that decide a tie between two cymbals struck together


def cymbal_merge(notes):
    """One cymbal per instant: transcribers read one stroke as two cymbals (Aaoge Tum Kabhi: 393 hat+crash or
    hat+ride pairs on the same 16th), which leaves a note no single stroke can play. The louder stays; on a tie,
    the cymbal the surrounding beats use more."""
    cym = sorted((n for n in notes if n.pitch in CYMBALS), key=lambda n: n.start)
    groups = []
    for n in cym:
        if groups and n.start - groups[-1][0].start <= CYMBAL_TOGETHER:
            groups[-1].append(n)
        else:
            groups.append([n])
    drop = set()
    for group in groups:
        if len(group) < 2:
            continue
        t = group[0].start
        near = [o.pitch for o in cym if o not in group and abs(o.start - t) <= CYMBAL_CONTEXT * beat]
        keep = max(group, key=lambda n: (n.velocity, near.count(n.pitch)))
        drop.update(id(n) for n in group if n is not keep)
    return [n for n in notes if id(n) not in drop], len(drop)


cymbals_merged = 0
if not a.keep_cymbal_chords:
    drums.notes, cymbals_merged = cymbal_merge(drums.notes)

TIME_FAMILY = {42: 'hat', 46: 'hat', 51: 'ride', 59: 'ride', 53: 'ride', 49: 'crash', 52: 'crash', 55: 'crash', 57: 'crash'}
TIME_PITCH = {'hat': 42, 'ride': 51, 'crash': 49}
CRASH_ACCENT = 4.0  # cymbal_attack of a crash that stays a crash whatever keeps time around it


def one_timekeeper(notes):
    """One cymbal keeps time in a bar: transcribers name the same stroke hat, ride or crash from one hit to the next
    (Aaoge Tum Kabhi: 60 of 108 drum bars swapped between two cymbals), which no drummer plays and makes a part hard
    to read and play. The family most of the bar's cymbal hits belong to takes the rest; a tie goes to the bar
    before's, then ride, hat, crash. Crashes that land with a real accent (cymbal_attack ≥ CRASH_ACCENT with
    --drums-stem, else on a beat) stay crashes."""
    bar_len = 4 * beat
    bars = {}
    for n in notes:
        if n.pitch in TIME_FAMILY:
            bars.setdefault(int(n.start // bar_len + 1e-6), []).append(n)
    def accent(n):
        if TIME_FAMILY[n.pitch] != 'crash':
            return False
        if getattr(n, 'swell', False):
            return True
        if stem:
            return cymbal_attack(stem[0], stem[1], n.heard) >= CRASH_ACCENT
        return abs(n.start / beat - round(n.start / beat)) < 0.05
    changed, prev = 0, None
    for b in sorted(bars):
        keep = [n for n in bars[b] if not accent(n)]
        if not keep:
            continue
        count = {}
        for n in keep:
            count[TIME_FAMILY[n.pitch]] = count.get(TIME_FAMILY[n.pitch], 0) + 1
        top = max(count.values())
        tied = [f for f in count if count[f] == top]
        fam = prev if prev in tied else next(f for f in ('ride', 'hat', 'crash') if f in tied)
        for n in keep:
            if TIME_FAMILY[n.pitch] != fam:
                n.pitch = TIME_PITCH[fam]
                changed += 1
        prev = fam
    return changed


CRASH_SWELL = 5.0  # cymbal wash after a hit against before it, past which the hit was a crash whatever it was named


def cymbal_swell(y, sr, t):
    """How much the stem's 3.5–8 kHz wash rises after t: median level 150–700 ms after against 700–50 ms before."""
    import numpy as np, scipy.signal as ss
    a, z = int((t - 0.7) * sr), int((t + 0.7) * sr)
    if a < 0 or z > len(y):
        return 0.0
    band = ss.sosfiltfilt(ss.butter(4, [3500, 8000], btype='band', fs=sr, output='sos'), y[a:z])
    env = np.sqrt(ss.sosfiltfilt(ss.butter(2, 20, fs=sr, output='sos'), band ** 2).clip(0))
    k = lambda dt: int((dt + 0.7) * sr)
    return float(np.median(env[k(0.15):]) / (np.median(env[: k(-0.05)]) + 1e-9))


def swelling_crashes(notes):
    """Hats and rides that set off a crash's wash: in Aaoge Tum Kabhi both transcribers called the crash accents
    around beat 4 of bars 12, 16, 18, 34 and 38 hi-hat, though the wash rose 7–11x after them and its tone matched
    the song's crashes (centre 5.7–6.8 kHz) rather than its closed hat (9 kHz). The first hit of a swell becomes a
    crash; hits on the same swell after it keep their name."""
    changed, last = 0, -1.0
    for n in sorted(notes, key=lambda n: n.start):
        if TIME_FAMILY.get(n.pitch) not in ('hat', 'ride') or n.start - last < 0.35:
            continue
        if cymbal_swell(stem[0], stem[1], n.heard) >= CRASH_SWELL:
            n.pitch, n.swell = 49, True
            changed += 1
            last = n.start
    return changed


crashes_swelling = 0
if stem and not a.keep_cymbal_switches:
    crashes_swelling = swelling_crashes(drums.notes)

cymbals_relabelled = 0
if not a.keep_cymbal_switches:
    cymbals_relabelled = one_timekeeper(drums.notes)

kick_toms = kept_toms = 0
if not a.keep_kick_toms:
    kicks = [n.start for n in drums.notes if n.pitch in KICKS]
    toms = [n for n in drums.notes if n.pitch in TOMS]
    on_kick = lambda n: any(abs(k - n.start) <= 0.03 for k in kicks)
    in_run = lambda n: any(o is not n and abs(o.start - n.start) <= beat / 2 + 0.01 for o in toms)
    drop = set()
    for n in toms:
        if not on_kick(n):
            continue
        kick_toms += 1
        real = tom_share(stem[0], stem[1], n.start + a.offset) >= TOM_SHARE if stem else in_run(n)
        if real:
            kept_toms += 1
        else:
            drop.add(id(n))
    drums.notes = [n for n in drums.notes if id(n) not in drop]
out.instruments.append(drums)
out.time_signature_changes.append(pretty_midi.TimeSignature(4, 4, 0))

os.makedirs(a.out, exist_ok=True)
for f in os.listdir(a.out):
    p = os.path.join(a.out, f)
    os.remove(p) if os.path.isfile(p) else shutil.rmtree(p)
out.write(os.path.join(a.out, 'expert.mid'))
audio_name = 'audio' + os.path.splitext(a.audio)[1].lower()
shutil.copy(a.audio, os.path.join(a.out, audio_name))
meta = {
    'format': 1, 'id': a.id, 'title': a.title, 'artist': a.artist,
    'bpm': a.bpm, 'offset': round(a.offset, 4), 'audio': audio_name,
    'charts': {'expert': 'expert.mid'}, 'charter': a.charter,
}
for k in ('album', 'year', 'genre', 'accent'):
    v = getattr(a, k)
    if v is not None:
        meta[k] = v
if a.audio_with_drums:
    wd = 'audio-drums' + os.path.splitext(a.audio_with_drums)[1].lower()
    shutil.copy(a.audio_with_drums, os.path.join(a.out, wd))
    meta['audioWithDrums'] = wd
try:
    import soundfile  # noqa: F401
    import librosa
    meta['length'] = round(float(librosa.get_duration(path=a.audio)), 2)
except Exception:
    try:  # libsndfile cannot open m4a/aac; ffprobe can
        import subprocess
        probe = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', a.audio], capture_output=True, text=True, check=True)
        meta['length'] = round(float(probe.stdout.strip()), 2)
    except Exception:
        pass
if a.preview_start is not None:
    meta['preview'] = {'start': a.preview_start, 'length': 20}
if a.sections:
    by_bar = {}
    for i, s in enumerate(json.load(open(a.sections))):
        bar, name = s.get('bar'), str(s.get('name', '')).strip()
        if not isinstance(bar, int) or bar < 1 or not name:
            raise SystemExit(f'{a.sections}[{i}]: need a whole "bar" >= 1 and a "name"')
        by_bar.setdefault(bar, name)
    meta['sections'] = [{'bar': b, 'name': by_bar[b]} for b in sorted(by_bar)]
with open(os.path.join(a.out, 'song.json'), 'w') as f:
    json.dump(meta, f, indent=2, ensure_ascii=False)

zip_path = a.out.rstrip('/') + '.zip'
with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as z:
    for f in sorted(os.listdir(a.out)):
        z.write(os.path.join(a.out, f), f)
print(f"{len(drums.notes)} notes written ({dropped} before offset dropped); folder {a.out}; zip {zip_path}")
print(f"folded into closed hat (42): {folded[46]} open (46), {folded[44]} pedal (44); same-drum duplicates merged: {len(notes) - dropped - len(written)}")
if stem and not a.keep_ringing_crashes:
    print(f"crashes with no attack in the drum stem (a crash still ringing): {crashes_ringing} dropped")
if not a.keep_cymbal_chords:
    print(f"cymbals struck together: {cymbals_merged} dropped (the louder of each pair stays)")
if not a.keep_cymbal_switches:
    print(f"cymbals moved onto the bar's timekeeping cymbal: {cymbals_relabelled}; hats and rides that set off a crash's wash, now crashes: {crashes_swelling}")
if not a.keep_kick_toms:
    print(f"toms on a kick: {kick_toms}, dropped {kick_toms - kept_toms}, kept {kept_toms} ({'tom-like in the drum stem' if a.drums_stem else 'inside a tom run'})")
if a.quantize:
    import statistics
    print(f"quantized to 1/{a.quantize}: {snapped} snapped, mean shift {statistics.mean(snap_err)*1000:+.1f} ms, max |shift| {max(abs(x) for x in snap_err)*1000:.1f} ms, {len(notes)-dropped-snapped} left unsnapped (> {a.max_snap*1000:.0f} ms off grid)")
print(json.dumps(meta, indent=2, ensure_ascii=False))
