# Exportações do projeto

`export_project` grava arquivos em `editable/`. O render (`render_project`) é a única saída fiel: os formatos abaixo
levam a montagem para outro programa e cada um perde uma parte.

## Como cada formato é conferido

`tests/test_export_formats.py` exporta uma timeline curta com transição, sobreposições (imagem, vídeo e cor), legenda,
música, marcador, clipe mudo e velocidade 2x.

| Formato | Conferido por | Abertura na interface |
|---|---|---|
| otio | biblioteca OpenTimelineIO (duração, faixas, marcador, mídia) | não testada |
| edl | leitura própria dos eventos (não há adaptador CMX 3600 instalado) | não testada |
| mlt | render pelo `melt` com `LC_ALL=pt_BR.UTF-8` | não testada (Shotcut) |
| kdenlive, pacote (projeto nativo) | o próprio Kdenlive 26.12 carrega e renderiza (`--render`, sem tela), e também o 24.12 do Debian 13; `melt` 7.30 e 7.42 também | abertura na interface: conferir |
| blender | `.blend` reaberto em headless e um quadro renderizado | não testada |
| davinci | OTIO pela biblioteca; script contra um Resolve simulado (`tests/test_studio.py`) | não testada |

## O que vai editável e o que não vai

"Editável" é um objeto separado no programa de destino. "Incorporado" é um valor já aplicado ou referência fixa.
"Fora" não vai no arquivo.

| Recurso | otio | edl | mlt / kdenlive / pacote | blender | davinci |
|---|---|---|---|---|---|
| Cortes e duração | editável | editável, só vídeo principal | editável | editável | editável |
| Transição | editável, sempre como dissolução (nome do tipo mantido) | dissolução `D` | `mlt`: luma; kdenlive e pacote: opacidade animada na transformação do clipe (sempre dissolução) | `CROSS` | dissolução |
| Velocidade | `LinearTimeWarp` | linha `M2` | incorporada no produtor `timewarp` | **fora**: o clipe toca a 1x e o script avisa | `LinearTimeWarp` (importação não testada) |
| Sobreposição | faixa própria, sem posição, tamanho nem opacidade | fora | posição, tamanho e opacidade; mantém a proporção em vez de cortar | posição, tamanho, opacidade e corte | faixa própria, sem posição, tamanho nem opacidade |
| Música e efeitos | faixas, sem ganho, fades, pan, loop ou ducking | fora | faixas com ganho; sem fades, pan, loop ou ducking | faixas com ganho e pan | como no otio |
| Ganho e mudo do clipe | mudo vira lacuna; ganho fora | fora | incorporados como filtro de volume | mudo sem faixa de som; ganho no volume | como no otio |
| Marcadores | editáveis | fora | fora | marcadores de timeline | pelo script (e no otio) |
| Legendas | fora | fora | fora | fora | `legendas.srt` ao lado |
| Títulos | fora | fora | fora | faixa de texto, sem estilo | fora |
| Enquadramento (`fit`, `focus`) | só como metadado | fora | kdenlive e pacote: transformação editável, e o fundo desfocado em trilha própria; mlt: fora | só `fit` | fora |
| Look, LUT, zoom | fora (`zoom` só como metadado) | fora | fora | fora | fora |
| Volume final (LUFS, pico) | fora | fora | fora | fora | fora |
| Mídia | caminho absoluto | só o nome do arquivo | caminho absoluto; o `pacote` leva a mídia com caminho relativo | caminho absoluto | copiada para `media/` (vídeo em DNxHR, áudio em PCM, imagens como estão) |

Numa máquina sem tela, rode o `melt` com `DISPLAY=:0 QT_QPA_PLATFORM=offscreen`: sem isso o MLT desliga as transformações e grava uma
imagem errada sem acusar erro.

No Kdenlive, o tom do fundo desfocado e o meio da dissolução com `blur` ou `contain` são aproximados.

Forma circular e fade de sobreposição ficam só no render. Para legendas ao lado de qualquer formato, peça também
`srt`, `vtt` ou `ass`.

O Natron não entra nas exportações do projeto: é usado apenas pelas operações de composição (`compose_natron`).
