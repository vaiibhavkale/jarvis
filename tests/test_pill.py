"""The natively drawn pill: layout and drawing (runs anywhere; the Windows window itself is not exercised)."""
import time

import numpy as np

from jarvis.pillwin import PillModel


def settle(model, frames=45):
    img = None
    for k in range(frames):
        img = model.frame(k * 0.033)
    return img


def inside_alpha(img, model):
    """Alpha values of the pill body (excluding its anti-aliased rim and the shadow margin)."""
    a = np.asarray(img)[..., 3]
    m = int(14 * model.scale)
    pad = int(model.h / 2)                       # stay clear of the rounded ends
    return a[m + 4:m + int(model.h) - 4, m + pad:m + int(model.w) - pad]


def test_idle_is_a_small_dash_and_wakes_to_bars_only():
    m = PillModel(1.0)
    settle(m)
    assert (round(m.w), round(m.h)) == PillModel.IDLE
    m.set_state("listening")
    settle(m)
    assert (round(m.w), round(m.h)) == PillModel.BARS_ONLY


def test_pill_grows_to_fit_its_words_and_wraps_long_replies():
    m = PillModel(1.0)
    m.set_state("speaking")
    m.set_text("Opening Chrome, sir.")
    settle(m)
    short_w = m.w
    assert 150 < short_w < 330 and round(m.h) == PillModel.LINE_1
    m.set_text("Battery at 82 percent, charging, processor at 14 percent, memory at 61 percent. "
               "All systems nominal, and there is plenty of disk space left as well, sir.")
    settle(m)
    assert round(m.w) <= PillModel.MAX_W and round(m.h) == PillModel.LINE_2
    w, h, lines, *_ = m._layout()
    assert len(lines) == 2 and lines[1].endswith("…")
    assert all(m.font.getlength(line) <= w for line in lines)


def test_body_is_fully_opaque_and_corners_fully_transparent():
    m = PillModel(1.5)
    m.set_state("listening")
    m.set_text("“open WhatsApp and search Karthik”", dim=True)
    img = settle(m)
    assert inside_alpha(img, m).min() == 255     # no see-through pixels on the pill: no ghost background
    a = np.asarray(img)[..., 3]
    assert a[0, 0] == 0 and a[-1, -1] == 0 and a[0, -1] == 0


def test_settles_back_to_idle_after_speaking():
    m = PillModel(1.0)
    m.set_state("speaking")
    m.set_text("Done, sir.")
    settle(m)
    m.set_state("asleep")
    assert m.awake                                # stays readable for a moment
    m.settle_at = time.monotonic() - 0.01
    settle(m)
    assert not m.awake and m.text == "" and (round(m.w), round(m.h)) == PillModel.IDLE


def test_hidden_when_idle_pill_is_switched_off():
    m = PillModel(1.0)
    m.idle_visible = False
    settle(m)
    assert not m.visible() and m.alpha == 0.0
    m.flash("Microphone off.", 2)
    assert m.visible()
