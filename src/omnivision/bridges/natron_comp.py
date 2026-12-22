"""Roda DENTRO do NatronRenderer (-t): lê o JSON de OV_SPEC, monta o grafo, renderiza e salva o .ntp.

Nunca interpola dados em código; tudo vem do JSON. Termina com os._exit porque o NatronRenderer 2.5 sofre
segfault ao encerrar o interpretador: quem chama confere o JSON de resultado e os arquivos gerados.
"""

import json
import os
import sys
import traceback

import NatronEngine

PLUGINS = {"chroma_key": "net.sf.openfx.ChromaKeyerPlugin", "despill": "net.sf.openfx.Despill",
           "grade": "net.sf.openfx.GradePlugin", "blur": "net.sf.cimg.CImgBlur",
           "transform": "net.sf.openfx.TransformPlugin", "reformat": "net.sf.openfx.Reformat",
           "merge": "net.sf.openfx.MergePlugin", "premult": "net.sf.openfx.Premult"}


def create(app, kind, source=None):
    node = app.createNode(PLUGINS[kind])
    if node is None:
        raise RuntimeError("plugin ausente: " + PLUGINS[kind])
    if source is not None and not node.connectInput(0, source):
        raise RuntimeError("não foi possível conectar " + kind)
    return node


def put(node, name, *values):
    param = node.getParam(name)
    if param is None:
        raise RuntimeError("parâmetro ausente: %s.%s" % (node.getScriptName(), name))
    if len(values) == 1:
        param.set(values[0])
    else:
        for dim, value in enumerate(values):
            param.setValue(value, dim)


def reader(app, path):
    node = app.createReader(path)
    if node is None:
        raise RuntimeError("o Natron não conseguiu ler " + os.path.basename(path))
    # sequências já numeradas como a linha do tempo; imagem única é mantida em todos os quadros
    put(node, "before", "hold")
    put(node, "after", "hold")
    return node


def apply(app, node, op, spec):
    kind = op["type"]
    if kind == "chroma_key":
        key = create(app, "chroma_key", node)
        put(key, "keyColor", *op["color"])
        put(key, "acceptanceAngle", op["acceptance"])
        put(key, "suppressionAngle", op["suppression"])
        put(key, "keyLift", op["lift"])
        put(key, "keyGain", op["gain"])
        # o modo "premultiplied" do ChromaKeyer deixa resíduo cinza onde o verde não é exato:
        # pega a cor original + matte e multiplica num nó próprio
        put(key, "show", "intermediate")
        # limpeza do matte: alpha abaixo de clip_black vira 0, acima de clip_white vira 1
        clean = create(app, "grade", key)
        for channel, on in zip("RGBA", (False, False, False, True)):
            put(clean, "NatronOfxParamProcess" + channel, on)
        put(clean, "blackPoint", *[op["clip_black"]] * 4)
        put(clean, "whitePoint", *[op["clip_white"]] * 4)
        put(clean, "clampBlack", True)
        put(clean, "clampWhite", True)
        matte = create(app, "premult", clean)
        if not op["despill"]:
            return matte
        spill = create(app, "despill", matte)
        put(spill, "screenType", op["screen"])
        return spill
    new = create(app, kind, node)
    if kind == "grade":
        put(new, "multiply", *(op["gain"] + [1.0]))
        put(new, "gamma", *(op["gamma"] + [1.0]))
        put(new, "offset", *(op["offset"] + [0.0]))
    elif kind == "blur":
        put(new, "size", float(op["size"]), float(op["size"]))
    else:
        put(new, "center", spec["width"] / 2.0, spec["height"] / 2.0)
        put(new, "translate", float(op["x"]), -float(op["y"]))
        put(new, "scale", float(op["scale"]), float(op["scale"]))
        put(new, "rotate", float(op["rotate"]))
    return new


def fit(app, node):
    frame = create(app, "reformat", node)
    put(frame, "reformatType", "project")
    put(frame, "resize", "fit")
    return frame


def compose(app, spec):
    app.addFormat("omni %dx%d 1.0" % (spec["width"], spec["height"]))
    app.getProjectParam("outputFormat").set("omni")
    app.getProjectParam("frameRate").set(spec["fps"])
    heads = {"background": fit(app, reader(app, spec["background"]))}
    if spec["foreground"]:
        heads["foreground"] = fit(app, reader(app, spec["foreground"]))
    for op in spec["operations"]:
        heads[op["target"]] = apply(app, heads[op["target"]], op, spec)
    last = heads["background"]
    if spec["foreground"]:
        last = create(app, "merge")
        if not (last.connectInput(0, heads["background"]) and last.connectInput(1, heads["foreground"])):
            raise RuntimeError("não foi possível conectar o Merge")
        put(last, "bbox", "b")
    write = app.createWriter(spec["output"])
    if write is None or not write.connectInput(0, last):
        raise RuntimeError("não foi possível criar o Write")
    put(write, "formatType", "project")
    put(write, "frameRange", "manual")
    put(write, "firstFrame", spec["first"])
    put(write, "lastFrame", spec["last"])
    app.getProjectParam("frameRange").set(spec["first"], spec["last"])
    app.render(write, spec["first"], spec["last"])
    put(write, "filename", spec["saved_output"])
    if not app.saveProjectAs(spec["project_file"]):
        raise RuntimeError("não foi possível salvar o projeto")
    return app


def main():
    with open(os.environ["OV_SPEC"], encoding="utf-8") as fh:
        spec = json.load(fh)
    try:
        current = globals().get("app") or NatronEngine.natron.getInstance(0)
        if spec["mode"] == "reopen":
            current = current.loadProject(spec["project_file"])
            if current is None:
                raise RuntimeError("o projeto não reabriu")
        else:
            current = compose(current, spec)
        data = {"ok": True, "nodes": [{"name": n.getScriptName(), "plugin": n.getPluginID()} for n in current.getChildren()]}
    except Exception as exc:
        traceback.print_exc()
        data = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
    with open(spec["result"], "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


main()
