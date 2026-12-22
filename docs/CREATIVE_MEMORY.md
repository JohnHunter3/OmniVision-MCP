# Memória criativa

O OmniVision guarda preferências e opiniões e as aplica nos próximos projetos. Nenhum modelo é treinado: são registros num banco
local (`~/.local/share/omnivision/studio.db`), com origem, evidência, confiança e histórico.

## Como aprende

"Nunca mais use glitch, e as legendas estão poluídas" vira duas preferências: evitar a transição glitch e reduzir a densidade
das legendas. As regras reconhecem frases comuns. O modelo do cliente também pode enviar as preferências já estruturadas.

- Opinião sobre um trabalho vale só para aquele projeto.
- Palavras como "sempre", "nunca", "todos" ou "daqui para frente" ampliam para o domínio ou para tudo.
- Repetir a mesma opinião aumenta a confiança; opinião contrária reduz. Abaixo de 0,3, a preferência não é aplicada.

## Escopo

`projeto` vence `domínio`, que vence `global`. Domínios: profissional, pessoal, comercial, musical e experimental. Uma preferência
de um domínio não aparece em outro. Preferência do usuário vence o estilo copiado de uma referência.

## O que pode ser guardado

Transições, estilo, densidade, tamanho, fonte e cor das legendas, ritmo, zoom, volume da música e do grave, gênero, visual e paleta
de cor, duração, intensidade, instrumentos e idioma. A lista completa está em `KNOWN_KEYS` (`memory.py`).

## Uso

No cliente de IA, diga o que gostou ou não. No terminal:

```bash
omnivision run register_feedback '{"text": "nunca mais use glitch", "domain": "profissional"}'
omnivision run get_creative_profile '{"domain": "profissional"}'
omnivision run explain_preference '{"key": "transition.avoid", "domain": "profissional"}'
omnivision run forget '{"key": "transition.avoid", "domain": "profissional"}'
omnivision run export_profile '{}'
```

`explain_preference` mostra de onde veio a preferência. `forget` apaga o registro e o histórico. `reset_profile` exige
`confirm: true` e faz backup antes.

## Limites

- As regras de texto são simples. Uma frase incomum pode não virar preferência; a resposta diz o que foi aprendido.
- As sugestões de `adaptive.py` são mostradas ao usuário. O programa não altera o próprio código com base em opinião.
