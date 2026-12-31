"""Laboratório de qualidade: roda casos isolados e aponta onde a segunda execução piorou."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "benchmarks"))
import lab  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="ferramenta de desenvolvimento: mede com os.wait4")

# benchmark de mentira: imprime o relatório que o teste mandar
SCRIPT = """import json, os, sys
from pathlib import Path
d = json.loads(Path(sys.argv[1]).read_text())
print("linha solta { que não é JSON")
print(json.dumps(d["metrics"] | {"isolated": os.environ["OMNIVISION_STUDIO_DIR"].startswith(os.environ["TMPDIR"].rsplit("/", 1)[0])}, indent=1))
sys.exit(d.get("exit", 0))
"""
GOOD = {"price": {"ok": True}, "events": {"recall": 0.9, "false_cuts": 0}, "render_seconds": 10.0, "items": 4}


@pytest.fixture
def bench(tmp_path):
    script, data = tmp_path / "fake.py", tmp_path / "data.json"
    script.write_text(SCRIPT, encoding="utf-8")

    def go(metrics, exit_code=0):
        data.write_text(json.dumps({"metrics": metrics, "exit": exit_code}), encoding="utf-8")
        return lab.run(cases={"fake": ("quick", str(script), [str(data)])})
    return go


def found(result):
    return {(r["case"], r["metric"]) for r in result["regressions"]}


def test_injected_regression_is_located(bench):
    base = bench(GOOD)
    case = base["cases"]["fake"]
    assert case["exit"] == 0 and case["peak_ram_mb"] > 0 and case["metrics"]["isolated"] is True
    assert base["sha"] and base["source_sha256"] and base["hardware"]["threads"]
    assert lab.compare(base, bench(GOOD))["regressions"] == []
    worse = bench({"price": {"ok": False}, "events": {"recall": 0.7, "false_cuts": 2}, "render_seconds": 12.0, "items": 5})
    result = lab.compare(base, worse)
    assert found(result) == {("fake", m) for m in ("price.ok", "events.recall", "events.false_cuts", "render_seconds")}
    assert [r["metric"] for r in result["changes"]] == ["items"]  # sem direção conhecida: mostra, não julga
    assert found(lab.compare(worse, base)) == set()


def test_failure_and_disappearance_are_regressions(bench):
    base = bench(GOOD)
    assert ("fake", "exit") in found(lab.compare(base, bench(GOOD, exit_code=3)))
    assert ("fake", "events.recall") in found(lab.compare(base, bench({k: v for k, v in GOOD.items() if k != "events"})))
    assert ("fake", "caso") in found(lab.compare(base, base | {"cases": {}}))


def test_small_timing_noise_and_other_hardware(bench):
    base = bench(GOOD)
    assert lab.compare(base, bench(GOOD | {"render_seconds": 11.0}))["regressions"] == []  # 10%: abaixo do limite
    other = base | {"hardware": {"cpu": "outra"}}
    assert "hardware difere entre as execuções" in lab.compare(base, other)["warnings"]
    assert lab.judge("questions.x.error_s", 0.0, 0.2) == "regressao"  # erro temporal não tem folga de tempo


def test_product_case_lines_and_command_line(tmp_path, capsys):
    text = "caso 2 - preço: FALHOU (3 s)\n  [ok] abre: true\n  [FALHA] preço na tela: \"9\"\n"
    assert lab.parse_output(text, tmp_path / "no.json") == {"caso2.passed": False, "caso2.abre.ok": True, "caso2.preço na tela.ok": False}
    a = {"cases": {"c": {"args": [], "exit": 0, "seconds": 1, "peak_ram_mb": 50, "metrics": {"ok": True}}}}
    b = json.loads(json.dumps(a))
    b["cases"]["c"]["metrics"]["ok"] = False
    for name, report in (("a", a), ("b", b)):
        (tmp_path / f"{name}.json").write_text(json.dumps(report), encoding="utf-8")
    assert lab.main(["compare", str(tmp_path / "a.json"), str(tmp_path / "a.json")]) == 0
    assert lab.main(["compare", str(tmp_path / "a.json"), str(tmp_path / "b.json")]) == 1
    assert '"metric": "ok"' in capsys.readouterr().out
    with pytest.raises(SystemExit):
        lab.run(only=["inexistente"])
