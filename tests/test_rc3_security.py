"""Casos hostis achados na revisão de segurança da rc3."""
import base64
import json
import zipfile

import pytest

from omnivision import design, models, review
from omnivision.core import OmniError, config

SVG = '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="10" height="10">{}</svg>'


@pytest.mark.parametrize("body", [
    '<image href="data:image/svg+xml;base64,{}"/>', '<image xlink:href="data:image/svg+xml,&lt;svg/&gt;"/>',
    '<image href=" DATA:image/svg+xml;base64,{}"/>', '<rect style="fill:url(data:image/svg+xml;base64,{})"/>',
    '<style>rect{{fill:url("data:image/svg+xml;base64,{}")}}</style>',
])
def test_embedded_svg_is_refused(isolated, body):
    """Um SVG dentro do SVG podia desenhar na entrega um arquivo fora das pastas permitidas."""
    inner = base64.b64encode(SVG.format('<image href="file:///etc/hostname"/>').encode()).decode()
    p = config().exports_dir / "hostil.svg"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(SVG.format(body.format(inner)), encoding="utf-8")
    with pytest.raises(OmniError):
        design._load_svg(p)


def test_embedded_raster_is_still_accepted(isolated):
    p = config().exports_dir / "bom.svg"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(SVG.format('<image href="data:image/png;base64,iVBORw0KGgo="/>'), encoding="utf-8")
    assert design._load_svg(p)


def test_package_total_json_is_limited(isolated):
    p = config().exports_dir / "bomba.zip"
    p.parent.mkdir(parents=True, exist_ok=True)
    filler = json.dumps({"timeline": {"video": []}, "note": "x" * (review.MAX_JSON - 100)})
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        for n in range(1, 11):
            z.writestr(f"versions/v{n:03d}.json", filler)
    with pytest.raises(OmniError, match="versões demais"):
        review._open(str(p))


def test_look_as_pairs_cannot_carry_a_local_path():
    with pytest.raises(OmniError, match="look"):
        review._check_portable({"video": [], "look": [["lut", "/home/alguem/x.cube"]]})


def test_every_downloaded_model_has_a_fixed_hash():
    assert set(models.CATALOG) <= set(models.SHA256)
