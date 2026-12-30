"""Regressões de pronúncia e tipografia. Sem pesos de TTS ou internet."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from omnivision import captions
from omnivision.brl import speak_prices


class MoneyTests(unittest.TestCase):
    def test_singular(self):
        self.assertEqual(speak_prices("R$ 1,01."), "um real e um centavo.")

    def test_cents(self):
        self.assertEqual(speak_prices("R$0,05"), "cinco centavos")
        self.assertEqual(speak_prices("R$ 0,00"), "zero reais")

    def test_exact_millions(self):
        self.assertEqual(speak_prices("R$ 1.000.000"), "um milhão de reais")
        self.assertEqual(speak_prices("R$ 2.000.000,01"), "dois milhões de reais e um centavo")

    def test_brief(self):
        self.assertEqual(speak_prices("Não é R$ 1.492,06. É R$ 879,58."),
                         "Não é mil quatrocentos e noventa e dois reais e seis centavos. É oitocentos e setenta e nove reais e cinquenta e oito centavos.")

    def test_nearby_prices(self):
        self.assertEqual(speak_prices("R$100.000,00 ou R$ 100.100,00?"), "cem mil reais ou cem mil e cem reais?")

    def test_no_partial_conversions(self):
        for value in ("R$ 1.5", "R$ 1,234", "R$ 1,5 milhão", "R$ 10 mil", "US$ 10.00", "R$ 1.23.456", "R$ 10h", "R$ 1234567890123"):
            self.assertEqual(speak_prices(value), value)

    def test_large(self):
        self.assertEqual(speak_prices("R$ 235.967,50"), "duzentos e trinta e cinco mil novecentos e sessenta e sete reais e cinquenta centavos")

    def test_whitespace(self):
        self.assertEqual(speak_prices("R$\u00a0337,30"), "trezentos e trinta e sete reais e trinta centavos")


def title(text, width=540, animation="none"):
    return captions.to_ass([], width, width * 16 // 9, {"font": "DejaVu Sans"},
                           [dict(text=text, at=0, duration=2, style={"animation": animation})])


class LayoutTests(unittest.TestCase):
    def test_title_price(self):
        self.assertIn("Pague só" + r"\N" + "R$\u00a01.499,90", title("Pague só R$ 1.499,90"))

    def test_no_orphan_currency(self):
        for text in ("Hoje só R$ 1.499,90", "Agora mesmo você pode pagar só R$ 1.499,90"):
            words = [dict(w=w, start=i * .32, end=(i + 1) * .32) for i, w in enumerate(text.split())]
            for b in captions.group(words):
                self.assertFalse(b["text"].endswith("R$"))
                for edge in b["lines"]:
                    self.assertNotEqual(b["words"][edge - 1]["w"], "R$")

    def test_fallback(self):
        with patch("omnivision.ass_fit._face", return_value=None):
            self.assertIn("MUNDO", title("UM NOVO MUNDO"))

    @unittest.skipUnless(shutil.which("ffmpeg"), "precisa do FFmpeg")
    def test_actual_render(self):
        for width in (540, 1080):
            height = width * 16 // 9
            for anim, time in (("none", "0.4"), ("pop", "0.18"), ("rise", "0.26")):
                with self.subTest(width=width, anim=anim), tempfile.TemporaryDirectory() as folder:
                    Path(folder, "test.ass").write_text(title("WWW.MEUMUNDO.COM", width, anim), encoding="utf-8")
                    data = subprocess.check_output(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", f"color=black:s={width}x{height}:r=50:d=0.6",
                                                    "-vf", "ass=test.ass", "-ss", time, "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "-"], cwd=folder)
                    y, x = np.where(np.frombuffer(data, dtype="u1").reshape(height, width) > 80)
                    self.assertGreater(len(y), 200)
                    self.assertGreaterEqual(x.min(), width * .08)
                    self.assertLessEqual(x.max(), width * .92)


if __name__ == "__main__":
    unittest.main()
