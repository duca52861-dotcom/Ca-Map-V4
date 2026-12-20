"""Original stereo instrumentals for the sales editor, synthesized on the Mac."""
import math
import wave

import numpy as np

RATE = 24000
TAU = math.tau
# Bass notes and close voicings, in MIDI note numbers. Each sequence resolves
# to its first chord at the end of the spot.
_SCORES = {
    'pop': (120, [(35, (54, 57, 62, 66)), (31, (55, 59, 62, 69)),
                  (38, (54, 57, 61, 64)), (33, (55, 59, 64, 69))]),
    'clean': (120, [(41, (57, 60, 64, 67)), (36, (55, 60, 62, 64)),
                    (38, (57, 60, 65, 69)), (43, (55, 59, 62, 69))]),
    'premium': (90, [(38, (53, 57, 60, 64)), (34, (53, 57, 62, 65)),
                     (41, (53, 57, 60, 67)), (36, (55, 60, 62, 64))]),
}


def _sound(part, note, seconds, rng):
    t = np.arange(round(seconds * RATE)) / RATE
    phase = TAU * 440 * 2 ** ((note-69)/12) * t
    if part == 'kick':
        y = np.sin(TAU*(55*t + 3.2*(1-np.exp(-42*t)))) * np.exp(-14*t)
    elif part == 'bass':
        # Short, slightly detuned electric bass with a thumb attack.
        x = phase + .26*np.sin(phase*2)*np.exp(-32*t)
        y = np.tanh(1.4*np.sin(x)+.37*np.sin(x*2)+.19*np.sin(x*3.002))*np.exp(-3*t)
    elif part == 'pad':
        y = (.52*np.sin(phase*.997) + .48*np.sin(phase*1.003)
             + .15*np.sin(phase*2.002))*np.sin(math.pi*t/seconds)**1.4
    elif part in ('pluck', 'piano', 'keys'):
        if part == 'pluck':
            y = np.sin(phase + 1.2*np.sin(phase*3)*np.exp(-29*t)) + .32*np.sin(2.01*phase)
            y *= np.exp(-8*t)
        elif part == 'keys':
            y = np.sin(phase + .68*np.sin(phase*2)*np.exp(-13*t))*np.exp(-5*t)
        else:
            y = (.65*np.sin(phase)+.35*np.sin(phase*1.0028)+
                 .36*np.sin(phase*2.0007)*np.exp(-2*t)+
                 .18*np.sin(phase*3.002)*np.exp(-5*t)+
                 .095*np.sin(phase*4.004)*np.exp(-12*t))*np.exp(-1.95*t)
    elif part == 'hat':
        y = np.diff(rng.standard_normal(len(t)+1)) * np.exp(-55*t)
    elif part == 'clap':
        # Spread three transients over 23 milliseconds.
        noise = rng.standard_normal(len(t))
        grain = noise - np.roll(noise, 3)
        envelope = sum(np.where(t>=d,np.exp(-128*(t-d)),0) for d in (0,.011,.023))
        y = grain*(.48*envelope+.27*np.exp(-19*t))+.56*np.sin(phase)*np.exp(-41*t)
    elif part == 'rim':
        y = (np.sin(phase)+.46*np.sin(phase*1.86)+.24*rng.standard_normal(len(t))) * np.exp(-48*t)
    elif part == 'air':
        noise = rng.standard_normal(len(t))
        y = np.convolve(noise, np.hanning(14)/3, 'same') - np.convolve(noise,np.hanning(44)/10,'same')
        y *= np.sin(math.pi*t/seconds)**3
    else:
        raise ValueError(part)
    attack = .0015 if part in ('kick','clap','hat','rim') else .007
    return y*np.minimum(1,t/attack)*np.minimum(1,(seconds-t)/.043)


def _duck(frames, cues):
    """Start just before each phrase and release smoothly into its actual gap."""
    gain = np.ones(frames, dtype=np.float32)
    for row in cues:
        start, end = float(row['start']), float(row['end'])
        a, b = max(0, round((start-.092)*RATE)), min(frames, round((end+.29)*RATE))
        if b<=a or start>=end:
            continue
        t = np.arange(a,b)/RATE
        ramp = np.clip(np.maximum((start-t)/.092,(t-end)/.29),0,1)
        gain[a:b] = np.minimum(gain[a:b], .60+.40*ramp*ramp*(3-2*ramp))
    return gain


def make_bed(path, total, style, cuts, cues, voiced):
    """Render an exact-length original bed, including restrained edit accents."""
    bpm, score = _SCORES[style]
    beat = 60/bpm
    frames = round(total*RATE)
    stereo = np.zeros((frames,2), dtype=np.float32)
    rng = np.random.default_rng(1409)
    cache = {}

    def play(at, part, pitch, duration, volume, pan=0.):
        off = round(at*RATE)
        if off>=frames or off<0:
            return
        key = part,pitch,duration
        if key not in cache:
            cache[key] = _sound(*key,rng).astype(np.float32)
        sig = cache[key][:frames-off]*volume
        dest = stereo[off:off+len(sig)]
        dest[:,0] += sig*(1-pan)
        dest[:,1] += sig*(1+pan)

    # Hold the last cadence long enough to decay instead of truncating a loop.
    close = total-(1.45 if style=='premium' else 1.)
    for bar in range(math.ceil(close/(beat*4))):
        when = bar*4*beat
        bass,chord = score[bar%4]
        def note(step, part, pitch, duration, level, pan=0.):
            at = when+beat*step
            if at < close-.055:
                play(at,part,pitch,duration,level,pan)
        if style=='premium':
            for j,n in enumerate(chord):
                note(0,'pad',n,beat*5,.135,(-1)**j*.34)
            note(0,'piano',bass+12,2.4,.53)
            for j,idx in enumerate((0,1,2,3,1,2,3,2)):
                if j in (4,6) and bar%2:
                    continue
                note(.5*j+.018*(j%2),'piano',chord[idx]+(12 if j==6 else 0),
                     1.95,(.36 if j%2==0 else .235),.11*(idx-1.5))
            if bar:
                note(0,'kick',0,.45,.26)
                note(2.5,'kick',0,.45,.15)
            continue
        if style=='pop':
            for step in ((0,1.75,2.5,3.75) if bar%2 else (0,1.5,2,3.5)):
                note(step,'kick',0,.38,.89 if step==0 else .64)
            for step in (1.012,3.012):
                note(step,'clap',53,.24,.265)
            for step,shift in ((.04,0),(.77,12),(1.5,0),(2.25,7),(2.8,0),(3.53,12)):
                note(step,'bass',bass+shift,.30 if shift==0 else .17,.49)
            for step in (.52,1.79,2.52,3.27):
                for j,n in enumerate(chord):
                    note(step+.009*j,'keys',n,.4,.19,.17*(j-1.5))
            if bar%2:
                for step,j in ((1.5,2),(2.25,3),(2.75,1)):
                    note(step,'pluck',chord[j]+12,.36,.205,.22)
        else:
            for step in ((0,1.75,2.5) if bar%2 else (0,2.5)):
                note(step,'kick',0,.38,.56)
            for step in (1.022,3.022):
                note(step,'rim',77,.16,.32,-.18)
            for step in (0,1.53,2.54):
                note(step,'bass',bass,.57,.33)
            for j,n in enumerate(chord):
                note(.035*j,'keys',n,1.2,.15,.18*(j-1.5))
            motif = (2,0,1,3,2,1) if bar%2 else (0,2,3,1,3,2)
            for j,idx in enumerate(motif):
                note((0,.55,1.30,1.55,2.55,3.30)[j],'pluck',chord[idx]+(12 if j==4 else 0),
                     .57,.39 if j%2==0 else .275,(-1)**j*.16)
        for j in range(8):
            if j%2 or bar:
                note(j*.5+.026*(j%2),'hat',0,.095,.065 if j%2 else .026,(-1)**bar*.23)
    bass,chord = score[0]
    for i,n in enumerate(chord):
        play(close+.018*i,'piano' if style=='premium' else 'keys',n,1.5,.235,.16*(i-1.5))
    play(close,'bass',bass,.8,.38)

    # Sparse stereo reflections. Use copies, not feedback, for bounded tails.
    for ms,level in ((31,.075),(53,.061),(beat*750,.093)):
        n = round(ms*RATE/1000)
        stereo[n:] += level*stereo[:-n,::-1]

    # A brief breath into a new idea and a soft landing at the call to action.
    # Avoid adding effects to every cutaway in a fast montage.
    last = 0.
    accent = 0
    for i,cut in enumerate(cuts):
        at = float(cut['start'])
        if not i or at-last<.45 or cut.get('ordinal',i)==cuts[i-1].get('ordinal',i-1):
            continue
        accent += 1
        cta = cut.get('ordinal',i)==cuts[-1].get('ordinal',len(cuts)-1)
        span = .55 if cta or style=='premium' else .32
        play(at-span*.58,'air',0,span,.097 if cta else .057,(-1)**accent*.18)
        if cta or accent==1:
            play(at,'kick',0,.46,.41 if cta else .285)
        last = at
    if voiced:
        stereo *= _duck(frames,cues)[:,None]
    t = np.arange(frames)/RATE
    stereo *= np.minimum(1,np.minimum(t/.008,(total-t)/.36))[:,None]
    stereo *= (.035 if voiced else .055)/max(1e-6,float(np.mean(stereo**2)**.5))
    # Soft limiter protects headroom when a transition and a drum coincide.
    pcm = np.rint(.65*32767*np.tanh(stereo/.65)).astype('<i2')
    with wave.open(str(path),'wb') as out:
        out.setparams((2,2,RATE,0,'NONE','NONE'))
        out.writeframes(pcm.tobytes())
