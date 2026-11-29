# Estimate bpm and key from any audio sample: a shop preview, a clip, or a recording

# Import standard libraries
import io
from dataclasses import dataclass

# Import third party libraries
import av
import librosa
import numpy

from matching import camelot_from_pitch

SAMPLE_RATE = 22050

# Beat trackers often land on half or double time, so fold estimates into this range (covers house to drum & bass)
BPM_RANGE = (90, 180)

# Krumhansl-Schmuckler key profiles, starting from the tonic
MAJOR_PROFILE = numpy.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR_PROFILE = numpy.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])

@dataclass
class Analysis:
    bpm: float | None
    key: str            # Camelot notation
    confidence: float   # how clearly the sample fits its key, 0-1
    seconds: float      # length of the sample; short clips can mislead

# Decode a sample (file path, bytes or file object, any format PyAV reads) to mono audio at SAMPLE_RATE
def load(sample):
    if isinstance(sample, bytes):
        sample = io.BytesIO(sample)
    resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
    with av.open(sample) as container:
        chunks = [frame.to_ndarray().ravel()
                  for decoded in container.decode(audio=0)
                  for frame in resampler.resample(decoded)]
    return numpy.concatenate(chunks)

# Estimate the tempo, folded into BPM_RANGE
def estimate_bpm(audio):
    bpm = float(librosa.feature.tempo(y=audio, sr=SAMPLE_RATE)[0])
    if bpm <= 0:
        return None
    while bpm < BPM_RANGE[0]:
        bpm *= 2
    while bpm >= BPM_RANGE[1]:
        bpm /= 2
    return round(bpm, 1)

# Estimate the key by matching the average chroma against each key profile, returning (camelot key, correlation)
def estimate_key(audio):
    chroma = librosa.feature.chroma_cqt(y=audio, sr=SAMPLE_RATE).mean(axis=1)
    scores = [
        (numpy.corrcoef(numpy.roll(profile, tonic), chroma)[0, 1], tonic, minor)
        for tonic in range(12)
        for profile, minor in ((MAJOR_PROFILE, False), (MINOR_PROFILE, True))
    ]
    correlation, tonic, minor = max(scores)
    return camelot_from_pitch(tonic, minor), float(max(0.0, correlation))

# The entry point: analyse one sample
def analyse(sample):
    audio = load(sample)
    key, confidence = estimate_key(audio)
    return Analysis(estimate_bpm(audio), key, round(confidence, 2), round(len(audio) / SAMPLE_RATE, 1))
