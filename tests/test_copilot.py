"""Referência -> duas aberturas -> comando -> prévia -> aplicar -> desfazer.

Critérios fixados antes da implementação:
- prévia e cancelamento nunca gravam; nenhuma gravação no alvo errado;
- comando ambíguo ou incompleto devolve pergunta;
- repetir o aplicar não duplica o efeito; base_version antiga não grava;
- desfazer devolve timeline idêntica à anterior;
- prévia de comando textual em até 300 ms;
- abertura A com plano médio a até 25% da referência; B pelo menos 1,4 vez mais longa;
- perfil sem caminho, texto ou trecho da referência.
"""

import json
import os
import statistics
import time

import pytest
from synth import ff

from omnivision import copilot, ops, projects, styles
from omnivision.core import OmniError
from omnivision.timeline import duration

# Conjunto retido: escrito antes do interpretador e não usado para ajustá-lo.
HELD_OUT = [  # (comando, parâmetros extras, intenção esperada ou None para pergunta)
    ("Encurta a abertura em meio segundo", {}, "shorten"),
    ("por favor, troque a terceira cena com a primeira", {}, "swap"),
    ("apaga a cena dois", {}, "remove"),
    ("volta cinco segundos", {"position": 8.0}, "seek"),
    ("aumente a cena 2 em 1,5 segundos", {}, "extend"),
    ("abaixa a trilha em 4 db", {}, "music_gain"),
    ("desfazer", {}, "undo"),
    ("não troque a cena 2", {}, None),
    ("encurte um pouco", {}, None),
    ("troque a cena", {}, None),
    ("apague a cena 1 e a 2 depois aumente", {}, None),
    ("abaixe a trilha", {}, None),
]


@pytest.fixture(scope="module")
def clips(tmp_path_factory, isolated):
    d = tmp_path_factory.mktemp("copilot")

    def video(name, sources, seconds, audio=True):
        parts = []
        for i, src in enumerate(sources):
            part = d / f"{name}_{i}.mp4"
            ff("-f", "lavfi", "-i", f"{src}{':' if '=' in src else '='}s=360x640:r=30:d={seconds}", "-c:v", "libx264", "-preset", "ultrafast",
               "-pix_fmt", "yuv420p", part)
            parts.append(part)
        lst = d / f"{name}.txt"
        lst.write_text("".join(f"file '{p}'\n" for p in parts), encoding="utf-8")
        out = d / f"{name}.mp4"
        tone = ["-f", "lavfi", "-i", "sine=f=330:r=48000", "-shortest", "-c:a", "aac"] if audio else []
        ff("-f", "concat", "-safe", "0", "-i", lst, *tone, "-c:v", "copy", out)
        return str(out)

    music = d / "trilha.wav"
    ff("-f", "lavfi", "-i", "sine=f=220:r=48000:d=20", music)
    return {"ref": video("ref", ["color=c=red", "color=c=blue", "color=c=green", "color=c=white",
                                 "color=c=black", "color=c=yellow"], 1),
            "a": video("a", ["testsrc2"], 14), "b": video("b", ["smptebars"], 14, audio=False), "music": str(music)}


def make(name, clips, sources=("a", "b"), lengths=(3, 3, 3)):
    projects.create_project(name, sources=[clips[s] for s in sources])
    tl = {"video": [{"id": f"c{i + 1}", "src": clips["a"], "in": 4 * i, "out": 4 * i + n} for i, n in enumerate(lengths)],
          "audio": [{"src": clips["music"], "out": sum(lengths), "role": "music"}],
          "titles": [{"text": "Fim", "at": sum(lengths) - 1, "duration": 1}]}
    projects.save_timeline(name, tl)
    return name


def current(p):
    return projects.manifest(p)["timeline_version"]


@pytest.fixture(scope="module")
def profile(clips):
    return copilot.reference_profile(clips["ref"], authorized=True)


def test_reference_needs_authorization(clips):
    with pytest.raises(OmniError, match="authorized"):
        copilot.reference_profile(clips["ref"])


def test_profile_measures_without_copying(clips, profile):
    assert 0.8 <= profile["pacing"]["shot_median_s"] <= 1.3
    m = profile["measured"]
    for k in ("shot_median_s", "cuts_per_minute", "aspect_ratio", "palette", "lufs"):
        assert {"value", "unit", "origin", "confidence"} <= set(m[k])
    assert len(profile["evidence"]) >= 4 and all(b > a for a, b in profile["evidence"])
    blob = json.dumps(profile)
    assert clips["ref"] not in blob and "ref.mp4" not in blob and "source\"" not in blob


def test_profile_of_silent_reference_lists_missing(clips):
    p = copilot.reference_profile(clips["b"], authorized=True)
    assert "lufs" in p["missing"] and "audio" not in p


def test_saved_profile_can_be_revoked(clips):
    copilot.reference_profile(clips["ref"], authorized=True, name="revogavel")
    styles.delete_style("revogavel")
    with pytest.raises(OmniError):
        copilot.openings(make("revogado", clips), "revogavel")


def test_two_openings_apply_and_undo(clips, profile):
    p = make("aberturas", clips)
    before = projects.load_timeline(p)
    r = copilot.openings(p, profile, length=4)
    a, b = r["proposals"]
    assert current(p) == 1, "propor não grava"
    target = profile["pacing"]["shot_median_s"]
    assert abs(a["measured"]["shot_mean_s"] - target) <= target * 0.25
    assert b["measured"]["shot_mean_s"] >= a["measured"]["shot_mean_s"] * 1.4
    assert b["varied"] == "pacing" and a["explanation"] and b["explanation"]
    copilot.apply(p, b["id"])
    tl = projects.load_timeline(p)
    assert abs(duration(tl) - duration(before)) < 0.05 and tl["titles"] == before["titles"]
    assert {c["src"] for c in tl["video"]} <= {clips["a"], clips["b"]}
    assert tl["video"][-1]["out"] == before["video"][-1]["out"]
    copilot.apply(p, copilot.command(p, "desfaça a última alteração")["id"])
    assert projects.load_timeline(p) == before


def test_reference_is_never_material_and_titles_stay(clips, profile):
    p = make("sem-referencia", clips, sources=("a", "ref"))
    tl = projects.load_timeline(p)
    tl["titles"] = [{"text": "Marca", "at": 0.5, "duration": 2}]
    projects.save_timeline(p, tl)
    r = copilot.openings(p, profile, length=4)
    copilot.apply(p, r["proposals"][0]["id"])
    new = projects.load_timeline(p)
    assert clips["ref"] not in {c["src"] for c in new["video"]} and new["titles"][0]["at"] == 0.5


def test_shorten_opening_preview_apply_repeat_undo(clips):
    p = make("curta", clips)
    before = projects.load_timeline(p)
    r = copilot.command(p, "encurte a abertura em 1 s")
    assert r["status"] == "preview" and r["changes"] and r["base_version"] == 1
    assert r["duration_s"] == [9.0, 8.0] and current(p) == 1
    assert copilot.command(p, "encurte a abertura em 1 s")["id"] == r["id"]
    first = copilot.apply(p, r["id"])
    again = copilot.apply(p, r["id"])
    assert first["version"] == again["version"] == 2 == current(p) and again["repeated"]
    tl = projects.load_timeline(p)
    assert duration(tl) == 8 and tl["video"][0]["out"] == 2 and tl["titles"][0]["at"] == 7
    copilot.apply(p, copilot.command(p, "desfaça")["id"])
    assert projects.load_timeline(p) == before


def test_successive_undo_walks_back(clips):
    p = make("pilha", clips)
    v1 = projects.load_timeline(p)
    for text in ("remova a cena 3", "remova a cena 2"):
        copilot.apply(p, copilot.command(p, text)["id"])
    for _ in range(2):
        copilot.apply(p, copilot.command(p, "desfaça")["id"])
    assert projects.load_timeline(p) == v1
    assert copilot.command(p, "desfaça")["status"] == "question"


def test_concurrent_versions_and_cancel(clips):
    p = make("concorrente", clips)
    mine = copilot.command(p, "remova a cena 2")
    other = copilot.command(p, "remova a cena 3")
    copilot.apply(p, other["id"])
    with pytest.raises(OmniError, match="nada foi gravado"):
        copilot.apply(p, mine["id"])
    assert current(p) == 2
    cancelled = copilot.command(p, "remova a cena 1")
    copilot.cancel(p, cancelled["id"])
    with pytest.raises(OmniError, match="cancelad"):
        copilot.apply(p, cancelled["id"])
    assert current(p) == 2


def test_replace_scene_asks_when_two_materials_fit(clips):
    p = make("troca", clips)
    q = copilot.command(p, "troque a cena 2")
    assert q["status"] == "question" and len(q["options"]) == 2 and current(p) == 1
    r = copilot.command(p, q["options"][1])
    copilot.apply(p, r["id"])
    tl = projects.load_timeline(p)
    assert tl["video"][1]["src"] == clips["b"] and tl["video"][0]["out"] == 3 and duration(tl) == 9
    only = make("troca-unica", clips, sources=("b",))
    assert copilot.command(only, "troque a cena 2")["status"] == "preview"


def test_this_passage_uses_selection_then_position(clips):
    p = make("trecho", clips)
    assert copilot.command(p, "encurte esse trecho em 1 s")["status"] == "question"
    assert copilot.command(p, "encurte esse trecho em 1 s", position=3.0)["options"]  # na emenda: duas cenas
    assert copilot.command(p, "encurte esse trecho em 1 s", position=4.0)["target"] == ["c2"]
    assert copilot.command(p, "encurte esse trecho em 1 s", position=4.0, selection="c3")["target"] == ["c3"]
    r = copilot.command(p, "marque este trecho", position=4.0)
    copilot.apply(p, r["id"])
    assert projects.load_timeline(p)["markers"][0]["t"] == 3.0


def test_navigation_and_compare_never_write(clips):
    p = make("leitura", clips)
    assert copilot.command(p, "volte dez segundos", position=12.5)["position"] == 2.5
    assert copilot.command(p, "compare com a versão anterior")["status"] == "question"
    copilot.apply(p, copilot.command(p, "remova a cena 3")["id"])
    r = copilot.command(p, "compare com a versão anterior")
    assert r["status"] == "report" and r["duration_s"] == [9.0, 6.0] and current(p) == 2


def test_held_out_commands_and_preview_latency(clips):
    p = make("retido", clips, lengths=(3, 3, 3, 2))
    copilot.apply(p, copilot.command(p, "remova a cena 3")["id"])  # deixa algo para desfazer
    version, wrong, times = current(p), [], []
    for text, extra, intent in HELD_OUT:
        t = time.monotonic()
        r = copilot.command(p, text, **extra)
        times.append(time.monotonic() - t)
        got = None if r["status"] == "question" else r["intent"]
        if got != intent:
            wrong.append((text, got, r.get("question")))
    print(f"\nretido {len(HELD_OUT) - len(wrong)}/{len(HELD_OUT)}; prévia p50 {statistics.median(times) * 1000:.0f} ms, "
          f"máx {max(times) * 1000:.0f} ms")
    assert not wrong and current(p) == version and max(times) <= (1.0 if os.environ.get("CI") else 0.3)  # a meta é de um PC comum, não da máquina virtual do GitHub


def test_operations_are_registered():
    assert set(ops.REGISTRY["copilot"]) == {"reference_profile", "propose_openings", "preview_command", "apply_preview",
                                            "cancel_preview"}
