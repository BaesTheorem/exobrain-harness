"""mist-image-edit: the composite keeps source pixels, removes what the plate removed, hides the tone step.

Needs scipy and Pillow, which the default pytest environment does not have:
  uv run --no-project --with pytest --with numpy --with scipy --with pillow pytest tests/test_mist_image_edit.py
"""

import importlib.machinery
import importlib.util
import pathlib

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("PIL")

_PATH = pathlib.Path(__file__).resolve().parent.parent / "mist-image" / "bin" / "mist-image-edit"
_loader = importlib.machinery.SourceFileLoader("mist_image_edit", str(_PATH))
_spec = importlib.util.spec_from_loader("mist_image_edit", _loader)
assert _spec is not None
mie = importlib.util.module_from_spec(_spec)
_loader.exec_module(mie)

SIZE = 256
FOG = 210.0
TONE_SHIFT = 8.0          # the plate is this much lighter than the source everywhere
SUBJECT = (128, 128)      # x, y of the dark disc that must survive
INTRUDER = (slice(10, 70), slice(10, 70))   # dark square that the plate removed


def _pictures():
    """A dark disc on fog plus a dark square in a corner; the plate has no square and a tone shift."""
    rng = np.random.default_rng(7)
    yy, xx = np.mgrid[:SIZE, :SIZE]
    disc = (xx - SUBJECT[0]) ** 2 + (yy - SUBJECT[1]) ** 2 < 40 ** 2
    src = np.full((SIZE, SIZE, 3), FOG, np.float32)
    src[disc] = 30.0
    plate = src + TONE_SHIFT
    src[INTRUDER] = 40.0
    src = np.clip(np.rint(src + rng.normal(0, 1.0, src.shape)), 0, 255).astype(np.float32)
    plate = np.clip(np.rint(plate + rng.normal(0, 1.0, plate.shape)), 0, 255).astype(np.float32)
    return src, plate, disc


def _run(src, plate, keep_point=None, harmonize=True, feather=16, halo=28, grow=4):
    changed = mie.changed_mask(src, plate, 22.0, keep_point, 400)
    if keep_point is not None:
        subject = mie.subject_outline(plate, changed, keep_point)
        assert subject is not None
        changed |= mie.ndi.distance_transform_edt(~subject) > halo
    changed = mie.ndi.distance_transform_edt(~changed) <= grow
    if harmonize:
        plate = mie.harmonize(src, plate, changed, feather)
    out, alpha = mie.composite(src, plate, changed, feather)
    return out.astype(np.float32), alpha, changed


def test_intruder_is_removed_and_the_rest_is_the_source():
    src, plate, disc = _pictures()
    out, alpha, changed = _run(src, plate)
    assert changed[INTRUDER].all()
    assert out[INTRUDER].mean() > FOG - 15            # fog now, not the dark square
    assert not changed[disc].any()
    kept = alpha == 0
    assert kept[disc].all()
    assert np.array_equal(out[kept], src[kept])        # byte-identical where nothing changed


def test_keep_point_keeps_only_the_subject_and_its_halo():
    src, plate, disc = _pictures()
    out, alpha, _ = _run(src, plate, keep_point=SUBJECT)
    assert np.array_equal(out[disc], src[disc])        # the subject is the source's own pixels
    assert alpha[200:250, 200:250].min() == 1          # background far from the subject is the plate
    assert alpha[INTRUDER].min() == 1


def test_keep_point_in_a_changed_region_is_refused():
    src, plate, _ = _pictures()
    with pytest.raises(SystemExit):
        mie.changed_mask(src, plate, 22.0, (40, 40), 400)


def test_harmonize_removes_the_tone_step_at_the_seam():
    src, plate, _ = _pictures()
    plain, _, _ = _run(src, plate, keep_point=SUBJECT, harmonize=False)
    matched, _, _ = _run(src, plate, keep_point=SUBJECT, harmonize=True)
    far = (slice(200, 250), slice(200, 250))           # replaced fog, far from the subject
    assert abs(plain[far].mean() - (FOG + TONE_SHIFT)) < 1.0
    assert abs(matched[far].mean() - FOG) < 2.0         # carries the source's tone, not the plate's


def test_aligned_plate_measures_zero_offset_and_a_shifted_one_does_not():
    src, plate, _ = _pictures()
    rng = np.random.default_rng(3)
    texture = rng.normal(0, 25, (SIZE, SIZE, 1)).astype(np.float32)
    src, plate = np.clip(src + texture, 0, 255), np.clip(plate + texture, 0, 255)
    keep = np.ones((SIZE, SIZE), bool)
    assert mie.offset(src, plate, keep) == (0, 0)
    assert mie.offset(src, np.roll(plate, (3, -2), (0, 1)), keep) == (-3, 2)


@pytest.mark.parametrize(("w", "h", "cap", "want"), [
    (1024, 1024, 1024, (1024, 1024)),
    (2000, 1000, 1024, (1024, 512)),
    (1000, 750, 1024, (992, 752)),
])
def test_work_size_fits_the_cap_in_multiples_of_16(w, h, cap, want):
    assert mie.work_size(w, h, cap) == want


def test_make_plate_sends_the_source_at_full_size_and_decodes_the_reply(monkeypatch):
    import io
    import types

    from PIL import Image

    sent = {}

    def fake_flux2(prompt, width, height, seed, model, refs, steps, ref_max=480):
        with Image.open(refs[0]) as ref:
            sent.update(size=ref.size, ref_max=ref_max, wh=(width, height), prompt=prompt)
        buf = io.BytesIO()
        Image.new("RGB", (width, height), (10, 200, 30)).save(buf, "PNG")
        return buf.getvalue(), "image/png"

    stub = types.SimpleNamespace(load_env=lambda: None, gen_cloudflare_flux2=fake_flux2)
    monkeypatch.setattr(mie, "load_cli", lambda: stub)
    plate = mie.make_plate(Image.new("RGB", (2000, 1000)), "p", "m", 1, 18, 1024)
    assert sent == {"size": (1024, 512), "ref_max": 0, "wh": (1024, 512), "prompt": "p"}
    assert plate.size == (2000, 1000)                  # back at the source's size for the composite
    assert plate.getpixel((5, 5)) == (10, 200, 30)


def test_cli_reference_size_zero_sends_the_picture_unscaled(tmp_path):
    import io
    import shutil

    from PIL import Image

    if not shutil.which("sips"):
        pytest.skip("prep_reference needs macOS sips")
    cli = mie.load_cli()
    ref = tmp_path / "ref.png"
    Image.new("RGB", (900, 600), (40, 40, 40)).save(ref)
    assert Image.open(io.BytesIO(cli.prep_reference(str(ref), 0))).size == (900, 600)
    assert Image.open(io.BytesIO(cli.prep_reference(str(ref)))).size == (480, 320)


WALL_X = 150              # the figure fills every column from here to the right edge
BLADE = [(90, 100), (WALL_X, 92), (WALL_X, 108)]          # dark triangle that sticks out of the figure
OUTLINE = [(84, 100), (WALL_X, 87), (WALL_X, 113)]        # loose on the fog sides, exact at the figure


def _blade_scene():
    """Fog that brightens toward a dark figure on the right, with a dark blade sticking out of it."""
    rng = np.random.default_rng(11)
    size = 200
    yy, xx = np.mgrid[:size, :size]
    fog = np.stack([190 + 0.22 * xx, 208 + 0.22 * xx, 192 + 0.18 * xx], axis=2).astype(np.float32)
    img = fog + rng.normal(0, 1.5, (size, size, 1)).astype(np.float32)
    img[:, WALL_X:] = (30.0, 42.0, 46.0)
    blade = mie.polygon_mask((size, size), BLADE)
    img[blade] = (45.0, 66.0, 70.0)
    return np.clip(img, 0, 255), fog, blade


def test_erase_fills_the_object_with_the_background_and_leaves_the_figure():
    img, fog, blade = _blade_scene()
    out, changed = mie.erase(img, OUTLINE, reach=30, tolerance=55.0, seed=0)
    assert np.abs(out[blade] - fog[blade]).mean() < 2.5            # the gradient continues under the object
    assert out[blade].min() > 170                                  # no dark bleed from the figure
    assert np.array_equal(out[:, WALL_X + 2:], img[:, WALL_X + 2:])  # the figure is untouched past the seam
    assert np.array_equal(out[~changed], img[~changed])
    far = mie.ndi.distance_transform_edt(~mie.polygon_mask((200, 200), OUTLINE)) > 32
    assert not changed[far].any()


def test_erase_gives_the_fill_the_grain_of_the_background():
    img, _, blade = _blade_scene()
    out, _ = mie.erase(img, OUTLINE, reach=30, tolerance=55.0, seed=0)

    def fine(a):
        lum = a.mean(2)
        return lum - mie.ndi.gaussian_filter(lum, 2)

    inside = mie.ndi.binary_erosion(blade, iterations=3)
    inside[:, WALL_X - 12:] = False                    # the blur in fine() reaches the dark figure from here on
    grain_fill, grain_fog = fine(out)[inside].std(), fine(img)[20:80, 20:80].std()
    assert 0.5 < grain_fill / grain_fog < 2.0


def test_polygon_mask_has_the_area_of_the_polygon():
    mask = mie.polygon_mask((100, 100), [(10.5, 10.5), (60.5, 10.5), (60.5, 40.5), (10.5, 40.5)])
    assert abs(int(mask.sum()) - 50 * 30) <= 80


def test_harmonic_fill_survives_a_region_with_no_background_beside_it():
    img = np.full((40, 40, 3), 30.0, np.float32)
    region = np.zeros((40, 40), bool)
    region[15:25, 15:25] = True
    out = mie.harmonic_fill(img, region, np.zeros((40, 40), bool))
    assert np.isfinite(out).all()
