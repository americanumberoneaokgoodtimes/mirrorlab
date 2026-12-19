"""T1.2: _FrameEmitter.begin() must stay re-callable until the first frame is emitted."""

import numpy as np


class _Sink:
    def __init__(self):
        self.begins = []
        self.frames = 0

    def begin(self, n, out_fps=None, **_info):
        self.begins.append((n, out_fps))

    def __call__(self, frame):
        self.frames += 1


def test_fallback_decoder_can_rebegin_before_first_frame(M):
    sink = _Sink()
    emit = M._FrameEmitter(sink)
    emit.begin(10, fps=25.0)  # first decoder: wrong values, then decodes nothing
    emit.begin(40, fps=15.0)  # fallback decoder with the real values
    assert sink.begins == [(10, 25.0), (40, 15.0)]
    assert emit.out_fps == 15.0


def test_begin_locked_after_first_frame(M):
    sink = _Sink()
    emit = M._FrameEmitter(sink)
    emit.begin(5, fps=30.0)
    emit(np.zeros((4, 4, 3), np.uint8))
    emit.begin(99, fps=1.0)
    assert sink.begins == [(5, 30.0)]
    assert emit.out_fps == 30.0
