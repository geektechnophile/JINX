"""The words the wire can carry, in one place, because two languages have to agree on them.

The desktop app used to mirror these lists by hand in `protocol.ts`, so a new gesture or a new voice
id was a second edit that nobody was reminded of. They now live here, and
`scripts/gen_protocol.py` writes the TypeScript from this file;
`tests/test_protocol_schema.py` fails when the generated file is not what this file produces.

Nothing here imports a service: this is the contract, and the contract is what everything else reads.
"""
from typing import Literal

EMOTIONS = ("neutral", "happy", "sad", "excited", "angry", "confused", "laughing")
POSTURES = ("standing", "sitting", "sleeping", "walking", "leaning", "bending", "turning")
GESTURES = ("wave", "openPalms", "handOnHip", "offerRight", "offerLeft", "handOnHeart", "shrug",
            "countThree", "beatBoth", "beatRight", "pointViewer", "raiseFinger", "coverMouth",
            "celebrate", "fists", "chop", "explain", "pointUp", "pointRight", "disagree", "agree",
            "bigSize", "weigh", "stopPalm", "pinch", "chinTouch", "bow", "stretch", "cupEar",
            "crossArms")
VISEMES = ("sil", "MBP", "FV", "TH", "DD", "SS", "SH", "KK", "RR", "EE", "EH", "AA", "OH", "UU")
PERSONAS = ("jinx", "architect", "skeptic", "lateral", "deadpool")
CONVERSATIONS = ("idle", "listening", "thinking", "speaking")
# The voice catalog's ids. services/voice/voices.py owns the catalog itself; a test keeps the two equal.
VOICES = ("en_male_michael", "en_in_warm", "en_in_bright", "en_in_calm", "hi_warm", "hi_bright",
          "hi_calm", "te_warm", "te_bright", "te_calm")

Emotion = Literal[EMOTIONS]                              # type: ignore[valid-type]
Posture = Literal[POSTURES]                              # type: ignore[valid-type]
Gesture = Literal[GESTURES]                              # type: ignore[valid-type]
Viseme = Literal[VISEMES]                                # type: ignore[valid-type]
Voice = Literal[VOICES]                                  # type: ignore[valid-type]
Conversation = Literal[CONVERSATIONS]                    # type: ignore[valid-type]

VOCABULARY = {"EMOTIONS": EMOTIONS, "POSTURES": POSTURES, "GESTURES": GESTURES,
              "VISEMES": VISEMES, "PERSONAS": PERSONAS, "CONVERSATIONS": CONVERSATIONS,
              "VOICES": VOICES}
