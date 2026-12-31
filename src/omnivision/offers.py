"""Valores falados ou escritos em português e o papel de cada um na oferta.

`mentions` acha cada quantia (algarismos ou por extenso) e diz se ela é o preço, a parcela, a entrada, o preço anterior,
o desconto... O papel sai das palavras coladas ao valor, nunca do valor em si. É heurística de texto: o que ela não
reconhece vira pedido de revisão em `assess`, não aprovação.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from .memory import fold

ONES = {w: i for i, w in enumerate("zero um dois tres quatro cinco seis sete oito nove dez onze doze treze quatorze "
                                   "quinze dezesseis dezessete dezoito dezenove".split())} | {
    "uma": 1, "duas": 2, "catorze": 14}
TENS = {w: 10 * i for i, w in enumerate("vinte trinta quarenta cinquenta sessenta setenta oitenta noventa".split(), 2)}
HUNDREDS = {w: 100 * i for i, w in enumerate("cento duzentos trezentos quatrocentos quinhentos seiscentos setecentos "
                                             "oitocentos novecentos".split(), 1)} | {"cem": 100}
NUMBER = r"\d+(?:[.,]\d+)*"
SLANG = {"conto", "contos", "pila", "pilas", "mangos", "pratas"}
CURRENCY = {"real", "reais", "reau", "reis", "centavo", "centavos"} | SLANG
SCALE = {"milhao", "milhoes"}
COUNTED = {"vezes", "parcelas", "prestacoes", "mensalidades", "pagamentos", "x"}
# depois destas palavras o número é hora, tamanho, endereço ou contagem, não quantia
NOT_BEFORE = set("as das ate sala numero tamanho lote quadra apartamento casa pagina capitulo dia dias idade turma turmas nivel linha onibus "
                 "canal entre ha com mais menos duracao quase uns umas todos todas os tem temos tenho".split())

ROLES = {"price": "preço", "previous": "valor anterior", "denied": "valor negado", "installment": "valor de parcela",
         "entry": "valor de entrada", "remainder": "saldo restante", "monthly": "valor mensal", "recurring": "valor recorrente", "fee": "taxa ou serviço à parte", "partial": "valor de uma parte",
         "estimate": "estimativa", "option": "valor de outra opção", "amount": "quantia que não é preço",
         "doubt": "valor que a fala parece negar", "qualified": "valor com uma ressalva que não sei interpretar", "annual": "valor anual",
         "minimum": "valor mínimo", "maximum": "valor máximo", "discount": "desconto ou acréscimo", "unit": "valor por unidade",
         "conditional": "valor condicional", "elsewhere": "preço de outro lugar", "credit": "valor de crédito", "percent": "porcentagem", "other": "número sem papel de preço"}


# ------------------------------------------------------------------------------------- números
def _group(t: list[str], i: int) -> tuple[int, int]:
    """Número por extenso até 999 a partir de t[i]: (valor, fim). fim == i quando não há número."""
    value, end, below = 0, i, 1000
    while True:
        j = end + 1 if end > i and t[end:end + 1] == ["e"] else end
        if end > i and j == end:
            break
        w = t[j] if j < len(t) else ""
        n, step = (HUNDREDS[w], 100) if w in HUNDREDS else (TENS[w], 10) if w in TENS else (ONES.get(w), 1)
        if n is None or n >= below or (w == "cem" and end > i):
            break
        value, end = value + n, j + 1
        below = 1 if 0 < n < 20 else step
    return value, end


# dezena no aumentativo ou no diminutivo é jeito de dizer o preço
_NICKNAME = re.compile(r"\b(" + "|".join(w[:-1] for w in TENS) + r"|dez|quinze?|cem)(?:inh[oa]s?|zinh[oa]s?|ao|oes|zao|ona)\b(?: (?:reais|real|contos?|pilas?))?( e (?=\w))?")


def _plain_number(m: re.Match) -> str:
    word = next((w for w in (*TENS, "dez", "quinze", "cem") if w.startswith(m[1])), m[1])
    return f"{word} e " if m[2] else f"{word} reais"


def _digits(t: list[str]) -> list[str]:
    """Troca por algarismos o número por extenso que vem antes de reais, centavos, mil ou milhão, ou depois de "custa"."""
    out: list[str] = []
    i = 0
    while i < len(t):
        value, j = _group(t, i)
        if t[j:j + 1] == ["mil"]:
            value = (value if j > i else 1) * 1000
            j += 1
            k = j + 1 if t[j:j + 1] == ["e"] else j
            rest, end = _group(t, k)
            if end > k:
                value, j = value + rest, end
        # "vinte e trinta reais" não é um número: o que vem depois de "<número> e" fica como foi ouvido
        loose = out[-1:] == ["e"] and len(out) > 1 and (out[-2][0].isdigit() or _group([out[-2]], 0)[1])
        loose = loose or bool(out) and _group(out[-1:], 0)[1] == 1
        # "2 mil e quinhentos": o milhar em algarismo fica para normal
        loose = loose or any(w[0].isdigit() and tail[:1] == ["mil"] for w, *tail in (x for x in (out[-2:], out[-3:]) if x))
        loose = loose or t[i] == "mil" and bool(out) and out[-1][0].isdigit()
        spoken = out[-2:] in (["reais", "e"], ["real", "e"]) and j > i and 10 <= value < 100 and (t[j] if j < len(t) else ".") in {".", ",", ";", "!", "?"}
        cents = spoken or out[-2:] in (["reais", "e"], ["real", "e"])
        after = t[j] if j < len(t) else ""
        big = out[-1:] == ["e"] and out[-2:-1] and out[-2] in SCALE  # "um milhão e duzentos mil"
        prev = out[-1] if out else ""
        plain = j > i and not loose and prev not in NOT_BEFORE
        if plain and t[j:j + 1] == ["e"]:  # "vinte e nove e noventa" é 29,90
            small, end = _group(t, j + 1)
            then = t[end] if end < len(t) else "."
            if 10 <= small < 100 and then != "mil" and then not in CURRENCY | SCALE | COUNTED and (value % 10 or value < 20 or small in (50, 90)):
                out.append(f"{value},{small:02d}")
                i = end
                continue
        bare = plain and value > 2
        decimal = after == "virgula" or out[-1:] == ["virgula"]
        if j > i and t[j:j + 2] == ["por", "cento"]:
            out += [str(value), "por", "cento"]
            i = j + 2
            continue
        if j > i and (big or not loose and (cents or bare or decimal or after in CURRENCY | SCALE | COUNTED)):
            out.append(str(value))
            i = j
        else:
            out.append(t[i])
            i += 1
    return out


def canon(number: str) -> str:
    """Uma só grafia por valor: sem separador de milhar, vírgula decimal, sem ",00"."""
    if re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d+)?", number):
        number = number.replace(".", "")
    elif re.fullmatch(r"\d{1,3}(,\d{3})+\.\d{2}|\d{1,3}(,\d{3}){2,}", number):
        number = number.replace(",", "").replace(".", ",")
    elif re.fullmatch(r"\d+\.\d{1,2}", number):
        number = number.replace(".", ",")
    return number.removesuffix(",00")  # "30,37,30" e afins ficam como estão: não casam com preço nenhum


def normal(text: str) -> str:
    """Texto dobrado em que cada quantia em dinheiro vira ¤valor e cada porcentagem, %valor. Leitura duvidosa vira "ambiguo"."""
    text = re.sub(r"\bé\b", "eh", unicodedata.normalize("NFC", text), flags=re.I)  # "é" (verbo) não é "e": "e o frete" não diz o que o valor é
    text = _NICKNAME.sub(_plain_number, fold(text))  # "trintão", "oitentinha", "cinquentinha e sete"
    text = re.sub(r"(?<=\d) (?=[.,]\d{2,3}(?!\d))", "", re.sub(r"\bveses\b", "vezes", text))  # "49 ,90" partido entre palavras da transcrição
    s = " ".join(_digits(re.findall(rf"{NUMBER}|\w+|[^\w\s]", text)))
    s = re.sub(rf"({NUMBER}) mil\b( e\b| {NUMBER})?",
               lambda m: str(int(m[1]) * 1000) if m[1].isdigit() and not m[2] else "ambiguo", s)
    s = re.sub(r"(\d+) virgula (\d+)\b", r"\1,\2", s)

    def millions(m: re.Match) -> str:
        whole, _, part = canon(m[1]).partition(",")
        rest = m[2] or ""
        if not whole.isdigit() or part and (not part.isdigit() or len(part) > 6 or rest):
            return "ambiguo"
        if rest and not (rest.isdigit() and 100 <= int(rest) < 10**6):
            return "ambiguo"
        return str(int(whole) * 10**6 + int(part.ljust(6, "0") if part else 0) + int(rest or 0))
    s = re.sub(rf"({NUMBER}) milh(?:ao|oes)\b(?:(?: e)? (\d+(?= rea)|\d{{4,6}}\b))?(?: de(?= rea))?", millions, s)

    def join(whole: str, cents: str) -> str:
        whole = canon(whole)
        return f"¤{whole},{int(cents):02d}" if whole.isdigit() else "ambiguo"

    def bare(m: re.Match) -> str:
        """"49 reais e 90" no fim da frase são centavos; seguido de outra coisa, não dá para saber."""
        after = m.string[m.end():].strip()
        if after and after[0] not in ".!?;":
            return "ambiguo"
        return join(m[1] or m[2], "50" if m[3] == "meio" else m[3])

    cents = r"(\d{1,2})(?![.,]?\d)"
    s = re.sub(rf"(?:({NUMBER}) (?:reais|real)(?: ,)?(?: e| com)?|r \$ ({NUMBER}) (?:e|com)) {cents} centavos?\b",
               lambda m: join(m[1] or m[2], m[3]), s)
    s = re.sub(rf"(?:({NUMBER}) (?:reais|real)|r \$ ({NUMBER})) e (\d{{1,2}}(?![.,]?\d)|meio)\b(?! (?:reais|real)\b)", bare, s)
    s = re.sub(r"(?<![\d,.¤])(\d{1,2}) centavos?\b", lambda m: f"¤0,{int(m[1]):02d}", s)
    s = re.sub(rf"({NUMBER}) (?:%|por cento\b)", r"%\1", s)  # "10%" não é "R$ 10"
    s = re.sub(rf"\b(?:us|u s) \$ {NUMBER}|(?<![¤%\d.,]){NUMBER} (?:dolar(?:es)?|euros?)\b", "estrangeiro", s)
    s = re.sub(rf"(?:\br )?\$ ({NUMBER})(?: (?:reais|real)\b)?", r"¤\1", s)
    s = re.sub(rf"(?<![¤%\d.,])({NUMBER}) (?:reais|real|reau|reis|contos?|pilas?|mangos|pratas)\b", r"¤\1", s)
    return re.sub(rf"([¤%])({NUMBER})", lambda m: m[1] + canon(m[2]), s)


def numbers(text: str) -> set[str]:
    """Todos os números de um texto, com reais e centavos juntos num valor só; porcentagem leva % no fim."""
    return {canon(n) + ("%" if kind == "%" else "") for kind, n in re.findall(rf"([¤%]?)({NUMBER})", normal(text))}


# -------------------------------------------------------------------------------------- papéis
_ONLY = r"(?:so|apenas|somente|incriveis|exatos|exatamente|simplesmente|uns|cerca de|aproximadamente)"
_LINK = rf"(?:de|por|a|e|eh|em|r|{_ONLY}|:|,)"
_CLOSE = rf"(?:de|por|a|e|eh|em|r|{_ONLY})"  # sem vírgula: "não é não, é trinta" afirma o trinta
_PER = r"(?:por|ao|a cada|cada|todo|/|no|a)"
_DAYS = r"(?:segunda|terca|quarta|quinta|sexta|sabado|domingo)(?:-feira|s)?"
_PERIOD = r"(?:dia|semana|quinzena|mes|bimestre|trimestre|semestre|ano)(?:s|es)?"
_PER_ITEM = r"(?:por|a cada|cada|/)"
_UNITS = (r"(?:dia|semana|quinzena|hora|pessoa|unidade|metro|kg|quilo|litro|item|peca|par|cabeca|noite|diaria|aluno|aluna|usuario|"
          r"sessao|aula|convidado|km|quilometro|caixa|pacote|garrafa|foto|visita|veiculo|casal|crianca|funcionario|licenca|dose|"
          r"porcao|fatia|ingresso|lugar|assento|participante)")
_LATER = (r"(?:depois|amanha|em seguida|apos|a partir d[aeo] (?:amanha|segunda|terca|quarta|quinta|sexta|sabado|domingo|proxim\w+|"
          r"dia|mes|ano)|(?:n[ao]|d[ao]) (?:proxim\w+|segund\w+|terceir\w+) (?:mes|ano|compra|unidade))")
_WHO = (r"(?:cupom|codigo|voucher|primeir\w+ (?:compra|mes|mensalidade|parcela|pedido|ano|semana|\d+)|assinantes?|associados?|socios?|"
        r"membros?|estudantes?|professor\w*|aposentados?|idosos?|novos clientes|clientes? (?:nov\w+|vip|ouro|prata|antig\w+|"
        r"cadastrad\w+)|quem(?! (?:quiser|quer|gosta|ama|procura|precisa|busca|\w+a todo|morar onde))|clube|fidelidade|cartao da loja|funcionarios?|indicacao|plano anual|fidelizacao|mais de um|"
        r"dois ou mais|\d+ ou mais)")

# palavras coladas antes do valor (terminam nele)
_LEFT = [(role, re.compile(pattern + r" *$")) for role, pattern in (
    ("maximum", rf"\bnao (?:pass\w+ d[eo]s?|(?:paga\w*|custa\w*|sai|gasta\w*) mais (?:de|do que|que))(?: {_ONLY})*"),
    ("denied", rf"\b(?:nao|nem|nunca)(?: (?:mais|eh|sao|custa\w*|sai|saem|fica\w*|vai|paga\w*|cobr\w+|esta|vale|ta|foi|sera|pague|vou|"
               rf"pagar|precisa|{_CLOSE}))*"),
    ("denied", r"\b(?:em vez d[eo]s?|ao inves d[eo]s?|no lugar d[eo]s?|esque[cç]\w*(?: \w+){0,3}(?: d[eo]s?| os)?|nada de)(?: pagar)?"),
    ("elsewhere", r"\b(?:concorren\w+|outr[oa]s? (?:loja|farmacia|lugar|oficina|clinica|academia|posto|escola|empresa|agencia|site|padaria|"
                  r"mercado|otica|pet ?shop|vendedor|corretor)\w*|(?:la fora|por ai)(?= )|vizinh[oa])\b(?:(?!\b(?:aqui|comigo|conosco|nos|a gente)\b)[^¤%])*"),
    ("credit", rf"\bcartas?(?: (?:de credito|contemplada|no valor|{_LINK}))*"),
    ("installment", rf"(?:\bx|\b(?:vezes|vezinhas|parcel\w+|prestac\w+|pagamentos|mensalidades|cotas|boletos|cheques|cada uma|cada parcela))\b"
                    rf"(?: (?:iguais|fixas?|mensais|sem|com|juros|no|cartao|credito|boleto|cada|uma|do|valor|sai\w*|saem|fica\w*|sao|"
                    rf"ate|acrescimo|suaves?|pequenas|leves|custa\w*|{_LINK}))*"),
    ("entry", rf"\b(?:entrada|sinal|adiantamento)(?: (?:no|valor|minima|pequena|facilitada|{_LINK}))*"),
    ("remainder", rf"\b(?:restantes?|saldo|resto|falta(?:m|ndo|ria)?)(?: (?:que|falta|pagar|devedor|final|ainda|fica|sao|{_LINK}))*"),
    ("discount", rf"\b(?<!sem )(?:taxa|frete|multa|matricula|adesao|(?<!porto )seguro|entrega)(?: d[aeo]s? \w+)?(?: (?:custa\w*|sai|fica|{_LINK}))+"),
    ("discount", r"\b(?:caiu|subiu|desceu|(?:baix|abaix|aument|cort|derrub|tir)(?:ou|amos|ei|aram)|reduzi\w+)"),
    ("discount", rf"\b(?<!sem )(?:descontos?|cupom|vale compras|abatimento|cashback|economi(?:a|as|z\w+)|poup\w+|bonus|creditos?|abat\w+|frete|entrega|multa|taxas?|juros|"
                 rf"ganh\w+|premios?|acrescimo|adicional|matricula|menos|negativo|reembolso)"
                 rf"(?: (?:ate|no|valor|voce|mais|imediat\w+|direto|especial|extra|total|{_LINK}))*"),
    ("minimum", r"\b(?:valor|pedido|compra|consumo|investimento|lance|gasto) minim[oa](?: d[aeo]s? \w+)?(?: (?:e|de|:|sao|fica|em))*"),
    ("minimum", rf"\b(?:a partir d[eo]s?(?! hoje| agora)|desde|(?:no )?minim[oa](?: de| e)?|acima de|mais de|partindo de|"
                rf"(?:comec|inici|part)\w+(?: em| por| com| de| a| custando)?)(?: {_ONLY})*"),
    ("maximum", rf"\b(?:ate|(?:no )?maxim[oa](?: de| e)?|abaixo de|menos de|teto(?: de)?|limite(?: de)?)(?: {_ONLY})*"),
    ("previous", rf"\b(?:era|eram|custav\w+|cobrav\w+|saia\w*|vali[ao]\w*|estav\w+|tava|ficav\w+|vendi\w+|pagav\w+|marcav\w+|ja (?:foi|foram|custou)|custou|antes|"
                 rf"antigamente|(?:preco|valor|tabela) antig[oa]|(?:preco|valor) (?:normal|cheio|original|de tabela|anterior|antigo)|normalmente|"
                 rf"(?:passou|caiu|baixou|foi|reduzi\w+|desceu|subiu|saiu|despencou) d[eo]s?)"
                 rf"(?: (?:custav\w+|custa|era|eram|o|preco|valor|cobrav\w+|sai|saia|estava|ele|ela|voce|pagava|{_LINK}))*"),
    ("monthly", rf"\b(?<!nada de )(?<!sem )(?:mensalidade(?: d[aeo]s? \w+){{0,2}}|por mes|ao mes|todo mes|mensalmente)(?: (?:sai|fica|voce|paga|custa|vai|ser|{_LINK}))*"),
    ("annual", rf"\b(?:anuidade(?: d[aeo]s? \w+){{0,2}}|por ano|ao ano|todo ano|anualmente)(?: (?:sai|fica|voce|paga|custa|{_LINK}))*"),
    ("unit", rf"\b(?:cada(?: \w+)?|(?:a|por) (?:unidade|hora|diaria|sessao)|o (?:quilo|metro|litro)|diaria)"
             rf"(?: (?:sai|fica|custa|{_LINK}))*"),
    ("conditional", r"\b(?<!sem )(?:cupom|codigo promocional|voucher|primeir[oa] (?:compra|pedido|mes|mensalidade|aula|consulta))\b[^¤%]*"),
    ("conditional", rf"\b(?:(?:para|pra|com|usando|n[ao]|se|caso|so) (?:o |a |os |as |seu |sua |voce (?:for|usar|levar|e) )?{_WHO}|"
                    rf"quem (?!nao\b)(?![^¤%]*,)[^.!?;¤%]{{2,40}}|se [^,.!?;¤%]{{2,60}}|caso [^.!?;¤%]{{2,60}}|{_LATER}|(?<!nao eh )(?<!nao ser )(?:assinantes?|socios?|membros?))"
                    rf"(?: (?!por\b|sai|fica|custa|paga)\w+){{0,2}}(?: ?,)?(?: (?:o|preco|valor|voce|paga\w*|leva|custa\w*|sai\w*|fica\w*|cai|vai|ser|tem|{_LINK}))*"),
)]
# palavras coladas depois do valor
_IS = r"(?:eh|foi|era|sera) (?:so |apenas )?(?:o |a |de )?(?:valor |preco )?(?:d[aeo]s? )?"  # "R$ 50 é o valor da entrada"
_RIGHT = [(role, re.compile(r"^ *" + pattern)) for role, pattern in (
    ("denied", r"\? (?:que |claro que )?nao\b"),
    ("denied", r"(?: ?,)? ?(?:mas |so que )?(?:isso )?(?:ta|tava|esta|estava|eh|era|foi)? ?(?:errad\w+|mentira|engan\w+)\b|(?: ?,)? ?nao (?:vale|eh|custa) mais\b"),
    ("previous", r"(?: ?,)? ?(?:ja )?(?:acabou|terminou|encerrou|expirou|venceu)\b"),
    ("entry", rf"{_IS}(?:entrada|sinal)\b|"
              r"(?:agora |hoje |na hora |ja )?e (?:o |a )?(?:resto|restante|saldo|outra metade) (?:de|na|no|em|depois|quando|voce|fica|daqui)\b"),
    ("installment", rf"{_IS}(?:parcela|prestacao|primeira|cada (?:uma|parcela))\b|d[ao] primeira\b"),
    ("monthly", rf"{_IS}mensalidade\b"),
    ("discount", rf"{_IS}(?:quanto (?:voce |se )?(?:economiza|poupa|ganha)|desconto|economia|frete|taxa|multa|juros|adesao|matricula|cupom|cashback)\b"),
    ("minimum", rf"{_IS}(?:lance|minimo|pedido minimo|compra minima)\b"),
    ("remainder", rf"{_IS}(?:saldo|resto|restante)\b(?! (?:de|na|no|em|depois|quando|voce|fica|daqui)\b)"),
    ("previous", r"(?:foi|era|eram) (?:o |a )?(?:preco|valor|tabela|quanto)\b"),
    ("entry", r"(?:de|na|como|d[ea]|para a|pra|no ato|no) ?(?:entrada|sinal|ato)\b|(?:para|pra) (?:reservar|garantir|segurar|dar entrada)\b"),
    ("remainder", r"(?:restantes?|de saldo|que faltam?|faltando)\b"),
    ("discount", r"(?:(?:de|em|a|no) )?(?:descontos?|off|cashback|volta|menos|mais barat\w+|economia|abatimento|bonus|creditos?|juros|"
                 r"taxas?|frete|multa|premio|mais car\w+|mais\b(?! nada)|acrescimo|adesao|matricula)\b(?! por)"),
    ("installment", r"(?:(?:em )?cada (?:uma|parcela|prestacao|vez)|por parcela|a parcela|(?:de |a )?prestacao|d[ae] parcela)\b"),
    ("previous", r"(?:antes(?! (?:era|custa|de|do|da|que|eu|a |o |valia|saia|cobr))|antigamente|ate (?:ontem|semana passada|mes passado|ano passado|pouco tempo)|(?:n[ao] )?(?:mes|ano|semana) "
                 r"passad[ao])\b"),
    ("conditional", _LATER + r"\b"),
    ("monthly", rf"(?:{_PER} ?mes\b|(?:\w+ )?mensa(?:l|is|lmente)\b|(?:de |a )?mensalidade\b)"),
    ("annual", rf"(?:{_PER} ?(?:ano|semestre)\b|(?:\w+ )?anua(?:l|is|lmente)\b|(?:de |a )?anuidade\b)"),
    ("recurring", rf"(?:a )?cada (?:\d+ |\w+ )?{_PERIOD}\b|de \d+ em \d+ {_PERIOD}\b|(?:por|ao|/) ?(?:dia|semana|quinzena)\b"),
    ("unit", rf"(?:{_PER_ITEM} ?{_UNITS}\b|(?:ao|a|no) (?:dia|semana|quinzena|hora(?! que)|noite|diaria|metro|sessao|aula|unidade|litro)\b|o (?:quilometro|km|quilo|kg|metro|litro)\b|cada(?: um)?\b|diari[ao]s?\b|semana(?:l|is)\b)"),
    ("minimum", r"(?:(?:para|pra) cima|ou mais|no minimo)\b"),
    ("maximum", r"(?:no maximo|ou menos)\b"),
    ("conditional", rf"(?:,? ?(?:mas )?(?:so |somente |apenas |exclusiv\w+ )?(?:para|pra|com|usando|n[ao]|se|caso)\b (?:o |a |os |as |seu |"
                    rf"sua |voce (?:for|usar|levar|e) )?{_WHO}\b|,? ?(?:se|caso|desde que) (?!preferir|quiser)\w+)"),
)]
# a frase anterior já disse que é parcelado: "Em dez vezes. São R$ 50"
_AFTER_SPLIT = re.compile(rf"\b(?:x|vezes|parcelas|prestacoes|pagamentos|parcelad\w+|dividid\w+)(?: (?:sem|com|juros|no|cartao|iguais|fixas))* ?[.!;:]"
                          rf"(?: (?:sao|sai\w*|fica\w*|cada|uma|parcela|{_LINK}))* *$")
_FOR_A_WHILE = re.compile(r"^ (?:(?:so )?por|n[oa]s|durante(?: os)?|pelos)(?: primeir[oa]s)? \w+ (?:primeir[oa]s )?(?:mes(?:es)?|dias?|semanas?|anos?)\b")
# da primeira quantia para a segunda: "de A por B"; "A, agora B"; "A, quer dizer, B"
_FROM = re.compile(rf"\bde(?: {_ONLY})* *$")
_TO = re.compile(rf"^(?: por mes| cada| a vista)?(?: ,)?(?: (?:agora|hoje|e|cai|caiu|baixou|passou|foi|vai|saiu|sai|fica|leve|leva|"
                 rf"desce|desceu))*(?: ,)? (?:por|para|pra|a)(?: {_ONLY})*$")
_NOW = re.compile(rf"\b(?:agora(?: (?:custa\w*|sai\w*|esta\w*|ta|fica\w*|paga|voce paga|leva|vale|cai\w*|o preco e|{_LINK}|para))*|"
                  rf"hoje (?:e|custa|sai|esta|ta|voce paga|paga|leva)(?: (?:{_ONLY}|por|a|em))*|"
                  rf"(?:passou|caiu|baixou|foi|virou|desceu|despencou|subiu)(?: (?:a ser|a custar|para|pra|por|{_ONLY}))+|"
                  rf"(?:novo (?:preco|valor)|preco novo|valor novo|[oa] nov[oa])(?: (?:custa|sai|fica|{_LINK}))*) *$")
_FIX = re.compile(r"\b(?:quer dizer|ou melhor|na verdade|corrigindo|digo|perdao|desculp\w+|alias|errei|retificando|ops|opa|"
                  r"pera|melhor dizendo|minto|me enganei)\b[^.!?;]{0,45}$")
# ---- palavras de risco: o valor só é preço quando nenhuma delas vale para ele na frase
_RISK = [(role, re.compile(rf"\b(?:{pattern})\b")) for role, pattern in (
    ("monthly", r"mensa(?:l|u|is|lmente|lidade|lidades)|(?:por|ao|todo|cada|no|a cada) (?:santo )?mes"),
    ("recurring", rf"(?:por|a cada|cada|ao) (?:\w+ )?{_PERIOD}|(?:todo|toda|todos os|todas as) (?:semana|quinzena|mes|ano|bimestre|semestre)(?:s|es)?|semana(?:l|is|lmente)|quinzena(?:l|is|lmente)|"
                  rf"anua(?:l|is|lmente|lizado)|anuidade|diaria(?:s|mente)?|trimestral|semestral|renova\w*|recorr\w+|assinatura|"
                  rf"(?:a|de) \w+ em \w+ {_PERIOD}|por visita|por sessao|por aula|por uso"),
    ("conditional", r"cupom|cupons|codigo|voucher|cadastr\w+|cpf|clube|fidelidade|programa|assinantes?|socios?|associad\w+|membros?|inscrit\w+|seguidor\w*|"
                    r"indica\w*|indicar|convid(?:a|ar|e|ou|ando)|traz\w+|troux\w+|(?:pelo|no|via|baixar?|so) (?:nosso |meu |o )?(?:app|aplicativo)|(?:so|pelo|somente) (?:no |pelo )?(?:nosso |meu )?(?:site|whatsapp|instagram)|"
                    r"segund[oa]s? (?!mao|feira|sem|linha)(?:unidade|par|peca|item|pessoa|via|dose|troca|compra|mensalidade|ingresso|pizza|\w+a|\w+o)|"
                    r"(?:lev\w+|compr\w+|peg\w+|a partir de) (?:o segundo|a segunda|mais|dois|duas|2|tres|3|quatro|4|cinco|5|seis|6|o acompanhante|\w+ ou mais)|"
                    r"na compra d[aeo]s?|tem que|tera que|precisa (?:ser|ter|levar|comprar|fazer|estar)|desde que|se voce|se (?:o|a) \w+|caso|"
                    r"(?:so |somente |apenas |exclusiv\w+ )?(?:para|pra) (?:quem(?! (?:quiser|quer|gosta|ama|procura|precisa|busca|\w+a todo|morar onde))|clientes?|alunos?|novos|novas|alunas|moradores|funcionarios|estudantes?|idosos)|"
                    r"quem (?:tem|for|eh|vier|fizer|fechar|trouxer|levar|assina|assinar|comprar|paga|pagar|ja|tiver|mora|indicar|contratar|entrar|chegar|usar|der)|"
                    r"entregando|na troca|trocando|dando (?:o|a|seu|sua)|(?:seu|sua|teu|tua) (?:\w+ )?(?:usad[oa]|velh[oa])|financi(?:ando|ad[oa])|primeir[oa] (?:compra|pedido|mes|mensalidade|aula|consulta|\d+)|"
                    r"primeir[oa]s (?:\w+ )?(?:clientes|compradores|pessoas|alunos|inscritos|meses|dias)|aniversariantes?|estudantes?|convenio|plano de saude|"
                    r"mediante|condicionad[oa]s? a|promocional por|enquanto durar|fazendo|contratando|fechando|assinando|pagando (?:no|na|em)|combinad\w+ com"),
    ("discount", r"desconto|cashback|economi(?:a|as|z\w+)|bonus|brinde|vale[- ]\w+|vale presente|abatimento|acrescimo|de volta"),
    ("fee", r"(?:frete|entrega|taxas?|inscricao|matricula|adesao|(?<!de )visita(?: tecnica)?|condominio(?! fechado)|iptu|garantia estendida|(?<!porto )seguro|multa|juros|deslocamento|"
            r"rolha|couvert|consumacao|caucao|comissao|emplacamento|transferencia|embalagem|estacionamento|opcional|por fora|a parte)"),
    ("credit", r"carta|cartas|credito|contemplad\w+|lances?|parcela de|renda"),
    ("installment", r"parcel\w+|prestac\w+|vezes|carne|boletos"),
    ("entry", r"entrada(?! (?:inteira|do show|do parque))|sinal|reservar?|adiantamento|pra garantir|para garantir"),
    ("remainder", r"restante|saldo|resto|falta\w*|quitar"),
    ("previous", r"antes(?! de)|antigamente|(?:preco|valor) antigo|ontem|semana passada|mes passado|ano passado|(?:era|custava|valia|cobrava\w*|estava) \w*"),
    ("elsewhere", r"concorr\w+|outr[oa]s? (?:loja|lugar|mercado|site|farmacia|oficina|posto|academia|escola|clinica|empresa|agencia)\w*|(?<!loja no )(?<!loja do )shopping|por ai|"
                  r"la fora|vizinh\w+|na internet|na fabrica"),
    ("minimum", r"a partir(?! de hoje| de agora)|desde|minim[oa]|comeca\w*|inicial"),
    ("maximum", r"maxim[oa]|limite|teto"),
    ("unit", rf"(?:por|cada) (?:{_UNITS[3:-1]}|cento|duzia|fatia|bola|lata|cabeca)|[oa] (?:quilo|kg|litro|metro|cento|hora(?! que)|unidade)|cada um|cada uma|cada"),
)]
_SAFE_BEFORE = re.compile(r"\b(?:sem(?: precisar)?|nem(?: dar)?|nada de|nao (?:precis\w+|tem|cobr\w+|pag\w+|exig\w+|pede|pedimos|ha|existe|eh|depende)(?: \w+){0,2}|nao|ninguem|nenhum\w*|zero|livre de|isent\w+ de|"
                          r"dispensa\w*|independente d\w+|inclu\w+|ja com|com)(?: (?:de|da|do|a|o|as|os|nenhum\w*|qualquer|mais|se|ter|ser|toda|todas))* ?$")
_SAFE_AFTER = re.compile(r"^ (?:eh )?(?:gratis|gratuit\w+|inclus\w+|inclui\w*|por nossa conta|liberad\w+|zero|fica por nossa conta|a gente paga)\b|^ (?:nao|nunca) ?,|"
                         r"^ (?:ja )?(?:esta|ta|estao|tao|vai|vao) (?:tudo )?inclus\w+")
_PERIODIC = re.compile(rf"\b(?:cada (?:\d+ |\w+ )?{_PERIOD}|de (\w+) em \1 {_PERIOD}|\d+ vez(?:es)? (?:por|ao|no|na) {_PERIOD}|por (?:fim de )?{_PERIOD}|"
                       rf"todo dia \d+|mes a mes|dia sim)\b|^ (?:todo (?:santo )?dia|o mes|a semana)\b|\bpaga\w* (?:\w+ )?tod[oa]")
# o que vem colado ao valor e não está nesta lista é ressalva desconhecida: "R$ 40 na carteirinha", "R$ 90 pra moto"
_PLACE = (r"(?:loja|balcao|recepcao|porta|bilheteria|caixa|link|bio|promocao|oferta|oficina|feira|banca|barraca|quiosque|secretaria|hora|ato|mao|minha|nossa|"
          r"pix|dinheiro|debito|cartao|boleto|total|geral|precinho|final|maximo capricho)")
_QUALIFIED = re.compile(rf"^(?: (?!e\b|mas\b|ou\b|ja\b|so\b)[a-z]+)? (?:n[ao]s? (?!{_PLACE}\b)|(?:pra|para) (?!qualquer|quem|tod[oa]s?|voces?|ti|levar|sair|fechar|comecar|acabar|"
                        rf"usar|ficar|a familia|o servico|sua|seu|casa)|(?:se|quando|ate) (?!voce (?:preferir|quiser)|quiser|preferir))\w+")
_CONDITION_AHEAD = re.compile(rf"^(?: [a-z]+){{0,2}} (?:de )?{_DAYS} a {_DAYS}\b|^(?: [a-z]+)? (?:por|n[oa]s|pel[oa]s|durante)(?: os| as)?(?: primeir[oa]s)?(?: \d+)?(?: primeir[oa]s)? {_PERIOD}\b|"
                              r"\bobrigatori\w+|^(?: [a-z]+)? [oa] (?:de|modulo|retorno|etapa|fase|segund[oa]|menor|basic[oa]|simples)\b")
_MORE = re.compile(r"^ ?(?:todo|toda|cobrad\w+|renov\w+|por mes|ao mes|mas tem|tem que|so (?:no|pelo|pra|para|pro|com|quem)|somente (?:no|para|com)|"
                   r"valid\w+|isso por|valor por|preco por|cada|com o cupom|para quem|pra quem|eh (?:a|o) (?:parcela|entrada|mensalidade|sinal|primeira))\b")


_ONCE = re.compile(r"\b(?:pag\w+ (?:so |apenas )?uma (?:unica )?vez|pagamento unico|uma vez so|sem renovacao|avuls[oa]s?|valor unico)\b")


_ANSWER = re.compile(r"\b(?:sai\w*|saindo|fic\w+|custa\w*|por|preco|paga\w*|leva\w*|total)\b")
_TODAY = re.compile(r"\b(?:hoje|agora|o certo|o valor)\b")
# "Inscrição na corrida por R$ 80": a própria taxa é o produto. "A inscrição custa R$ 90" continua sendo taxa do curso
_SOLD = re.compile(r"^ ?(?:inscricao|matricula|frete|emplacamento|transferencia|seguro|visita|embalagem) (?:d[aeo]s?|n[ao]s?|e|para|pra|\w+ d[aeo]) ")
# garantia, duração e validade não são cobrança
_LASTS = re.compile(r"\b(?:dura\w*|garantia|proteg\w+|protecao|acesso|valid\w+|validade|bateria|rende)\b[^,.;¤%]*")


# Famílias de frase em que a quantia não é o preço da oferta. Cada linha diz onde procurar:
# < antes do valor na frase, > depois dele, + frase seguinte, - frase anterior.
_AROUND = [(role, where, re.compile(rf"\b(?:{pattern})\b")) for role, where, pattern in (
    ("partial", "<", r"cobrad\w+ separad\w+"),
    ("partial", "<>", r"(?<!e )(?<!com )(?<!com a )mao de obra(?! e)|sem contar|sem incluir|fora (?!d[aeo]s? |isso|aqui)\w+|so (?:o|a) (?:terreno|banho|hotel|voo|passagem|material|projeto|armacao|lente|estrutura|"
                      r"instalacao|aplicacao|corpo|motor|quadro|chassi|casco|mao)|de ida(?! e)|pelad[oa]|metade|"
                      r"sem (?:(?:os|as|o|a) )?(?:peca|pecas|lentes?|cartuch\w+|instalacao|montagem|material|controle|carregador|bateria|cabo|fonte)"),
    ("partial", ">+", r"(?:cobrad[oa]s?|vendid[oa]s?|pag[oa]s?|escolhid[oa]s?|comprad[oa]s?|fica\w*|vai|vao|sao|eh) (?:separad[oa]s?|separadamente|a parte|por fora)|"
                      r"(?:cobrad|vendid)[oa]s? separad\w+|separadamente|outro orcamento|(?:nao|nem) (?:ta|esta|estao|tao|entra\w*|vem|inclu\w+)(?: \w+)?(?: inclus\w+)?|"
                      r"(?:eh|sao|fica|por conta) (?:contigo|com voce|do cliente)|outro valor|a gente cota|voce (?:levanta|compra|paga) depois|nao inclus\w+|por fora"),
    ("estimate", "<>+", r"deve (?:dar|ficar|sair|custar|girar)|coisa de|chut\w+|em torno|por volta de|mais ou menos|aproximad\w+|pode variar|costum\w+|rond\w+|"
                        r"sup(?:or|onha\w*|onhamos)|digamos|imagin\w+|acho que|talvez|estim\w+|a combinar|nao tenho certeza|so vendo|depende d\w+|"
                        r"gira\w* em|na faixa|media de|em media|previsao|orcamento (?:inicial|previo|aproximado)"),
    ("amount", "<>", r"premios?|sorte\w+|fatur\w+|salario|em vendas|avali(?:ou|ado|ada|aram)|fipe|valor de mercado|preco de mercado|arrecad\w+|conta de (?:agua|luz)|investiu|"
                     r"lucr\w+|prejuizo|a vaga paga|ganhei|ganhou|ganha\w*|perd(?:i|eu|er|endo)|gastei|gastou|gastava|gastam|devendo|divida|divid\w+ de|patrimonio|orcou|doac\w+|doar|vendi|"
                     r"visualizac\w+|seguidores|inscritos"),
    # pista de negação fora do valor é dúvida, não conflito: "Nem pensar em ficar de fora" não nega preço nenhum
    ("doubt", ">", r"mentira|(?:foi|eh|era) erro|erro d\w+|desconsider\w+|(?:so que|mas) desisti|nao (?:custa|eh esse|eh isso|eh verdade)|(?:eu )?errei|"
                   r"(?:o certo|o correto|(?:o )?valor (?:certo|correto)|o preco certo) (?:eh|sao)|corrigindo|nao vai pagar"),
    ("doubt", "+", r"(?<![a-z] )(?:mentira|jamais|nem perto|nem pensar|nada disso|que nada|errei|desconsider\w+|corrigindo)(?= *$| ?,| nem| aqui)|(?:foi|eh|era) erro|ninguem vende|"
                   r"nao (?:custa|eh esse|eh isso|eh verdade)|(?:o certo|o correto|(?:o )?valor (?:certo|correto)|o preco certo) (?:eh|sao)"),
    ("doubt", "<", r"ach(?:a|am|ava|avam|ou) que|pens(?:a|am|ou) que|dizem que|falaram que|ia (?:fazer|cobrar|custar|ser)|"
                   r"(?:anuncio|descricao|etiqueta|site|legenda) (?:\w+ )?(?:dizia|estava|tava|apareceu)|eu disse|nao vai (?:me |te )?pagar"),
    ("previous", "<>", r"lanc(?:ei|ou|amos|ado)|la atras|(?:foi em|ate|desde) (?:janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)|ja mudou|"
                       r"ano retrasado|tempos atras|no comeco|no inicio|comecou|acabou baixando|baixando|seria|de presente|entrou pagando|entraram pagando|passad[oa]"),
    ("option", ">+", r"(?:[ao]|os|as) (?:da|do|que ta na|que esta na) (?:promocao|oferta|anuncio|video|campanha)|(?:a|minha|nossa) oferta (?:d\w+|eh)|ofertando|nao eh ess[ea]|"
                     r"a de hoje eh"),
    ("option", "<", r"passa(?:ra)? a (?:custar|ser|valer)|vai (?:subir|passar|voltar|custar|ficar|para|pra)|volta (?:a|para|pra)|sobe (?:para|pra)|na virada|topo de linha|versao premium"),
    ("option", "+", r"n[oa]s? (?:cartao|outr[oa]s? \w+) (?:muda\w*|eh|sao|fica|custa|sobe|tem) ?(?:outr\w+|mais|\w*)|(?:agora|hoje|ainda) (?:ainda )?eh"),
    ("elsewhere", "<", r"te (?:pede|pedem|cobra\w*|arranca\w*)|(?<!gente )(?<!eu )(?<!nao )(?<!nunca )(?<!ninguem )(?:cobram?|arranc\w+|pedem)|vendem?(?: isso| esse| essa| o mesmo| a mesma)? por|"
                       r"concessionaria|marca famosa|pessoal d[aeo]|outr[oa]s \w+ (?:pedem|cobram|fazem|vendem)"),
    ("conditional", "<>", rf"(?:seu|teu|no) aniversario|carteirinha|carteira de estudante|sindicat\w+|apoiador\w*|aposentad\w+|pensionista|noivas? que|professor(?:a|es|as)? d\w+|cnpj|mei|"
                          rf"cartao d[aeo]s? (?:nossa |minha )?(?:loja|casa|clube)|baix\w+ (?:o |nosso |meu )+(?:app|aplicativo)|segu(?:iu|ir|e|indo) (?:a|o|meu|nossa?|esse)|coment\w+|do(?:ou|ar|ando) \w+|"
                          rf"exclusiv\w+ (?:para|pra|de|d[ao])|em especie|dinheiro vivo|(?:so|somente|apenas) (?:de|na|nas|no|nos|as) (?:{_DAYS}|manha|tarde|noite|compra|primeir\w+|retirada|plano|troca|site|app|aplicativo|caixa)|primeir[oa]s que|(?<![a-z] )n[ao]s? {_DAYS}|"
                          r"no dia d[aeo]|(?:os|as|pr[oa]s|para [oa]s) (?:\w+ )?primeir[oa]s(?: \w+)? que|(?:os|as|pr[oa]s) (?:\d+|\w+) primeir[oa]s|primeir[oa]s \d+|\d+ primeir[oa]s|"
                          r"(?<![a-z] )mulher(?:es)?|criancas? (?:ate|de)|para (?:pagamento|empresas?|grupos?)|pra (?:pagamento|empresas?|grupos?)|indique|marque|compartilh\w+|renovando|transferindo|"
                          r"junto com|na compra|comprando|levando (?:o|a|os|as|mais)"),
    ("conditional", "<", r"fechou|assinou"),
    ("conditional", "-", r"(?<![a-z] )(?:veio|seguiu|comentou|baixou|indicou|trouxe|comprou|levou|fechou|assinou|cadastrou|tem|eh|ja eh|faz)(?=[^?]*\?)"),
    ("recurring", "<>+", rf"debit\w+|fatura|caindo|mesma data|sozinho|enquanto o plano|tod[ao] {_DAYS}|toda virada|(?:meses|semanas) seguid[ao]s|aluguel|locacao|alug\w+|"
                         r"todo dia \d+|automatic\w+ (?:no|na|todo)|(?:renova|cobra) (?:sozinho|automatic\w+)"),
    ("recurring", "-", r"(?:cobranca|pagamento|plano|valor) (?:eh |sera )?(?:quinzenal|semanal|mensal|anual|diari[oa]|trimestral|semestral)|cobra\w* (?:por|todo|toda|cada)"),
    ("option", ">+", r"outro (?:preco|valor)|precos? diferentes?|(?:sai|saem|fica|ficam|custa|custam|eh|sao) mais car[oa]s?|depois (?:sobe|volta|aumenta|muda)|"
                     r"n[oa]s? \w+ (?:muda|eh outro|sobe|aumenta)|n[oa]s outr[oa]s \w+"),
    ("conditional", "<>", r"(?:na|pra|para) retirada|delivery|obrigatori\w+|n[ao]s primeir[ao]s|revended\w+|atacad\w+|lojistas?|meia[- ]entrada|ingresso de meia|"
                          r"no (?:pacote|combo|plano) (?:de|com)|(?:horario|dia)s? (?:de|do) \w+ feliz|happy hour"),
    ("recurring", "<>", r"descontad[oa]s?|debitad[oa]s?|dia sim|mes a mes|(?:de|o) plano d[eo]|vez(?:es)? por"),
    ("recurring", "+", r"quinzenal\w*|semanal\w*|mensal\w*|mensalidade|anual\w*|recorrente|renova\w*|(?:todo|cada|por) (?:mes|ano|semana|quinzena)"),
    ("recurring", "<", r"de \d+ em (?=$)"),
    ("minimum", "<>", r"em diante|precisa (?:bater|chegar|somar)|sa(?:indo|em) de(?= *$)|carrinho"),
    ("maximum", "<", r"nada passa|nao (?:vai )?(?:estour\w+|pass\w+|ultrapass\w+)"),
    ("discount", "<>", r"(?:continu\w+|sobr\w+|fic\w+|volt\w+) (?:\w+ )?(?:na|no|pra|para|pro) (?:sua|seu|tua|teu)|no (?:seu |teu )?bolso|carteira depois|(?<!e )volta(?=$| pra| para)|sobra|acrescenta\w*"),
    ("fee", "<>", r"itbi|papelada|taxinha\w*|cancel\w+|pel[ao] (?:embalagem|entrega|instalacao)|de adesao|cobramos|cartorio|laudemio|corretagem"),
    ("credit", "<>", r"emprestimo|fgts|liber(?:amos|ado|ada|a)|limite|consignado|consorcio de|lance|cobertura de(?= *$)|indenizacao"),
    ("entry", "<", r"entradinh\w+|ping(?:ou|ar|a|ando)|adiant\w+|(?:so|voce) (?:da|de)"),
    ("entry", "+", r"o que falta|o resto|o restante|a outra metade|o saldo"),
    ("remainder", "<", r"balao|os outros|as outras|que ficaram|outra metade|depois d\w+ \w+ voce"),
    ("installment", "<>", r"parselas?|parcelinh\w*|boletinh\w*|carnezinho|no carne|mordida no cartao|boletos|por boleto"),
)]
_OURS = re.compile(r"\b(?:sem (?:sorteio|cadastro|boleto)|em vez de aluguel|sai do aluguel|chega de aluguel)\b")


_DENIAL = re.compile(r"\b(?:nao|nem|sem|nada|nunca|zero)(?: \w+){0,2} *$")


def _around(before: str, after: str, previous: str, following: str) -> str:
    """Papel pelo assunto da frase, quando nenhuma palavra colada ao valor o entregou."""
    places = {"<": before, ">": after, "-": previous, "+": following}
    for role, where, rx in _AROUND:
        for w in where:
            text = _OURS.sub(" ", places[w])
            for m in rx.finditer(text):
                if not _DENIAL.search(text[:m.start()]) or m[0].startswith(("nao", "nem")):
                    return role
    return ""


def _risk(left: str, right: str, whole: str, following: str) -> str:
    """Papel sugerido por uma palavra de risco que vale para o valor. Vazio quando a frase está limpa.

    left e right: o trecho do valor dentro da frase; whole: a frase antes dele; following: a frase seguinte.
    """
    def hit(text: str, roles: set[str] | None = None) -> str:
        text = _LASTS.sub(lambda m: "" if "estendida" in m[0] else " ", text)
        for role, rx in _RISK:
            if roles is None or role in roles:
                for m in rx.finditer(text):
                    # "com" só livra taxas e frete: "com frete incluso", mas não "com cupom"
                    before = _SAFE_BEFORE.search(text[:m.start()])
                    fine = before and (not re.search(r"\bcom(?: \w+)? ?$", before[0]) or role == "fee")
                    rest = text[m.end():]
                    # "40% de desconto, sai por R$ 60"; "em dez vezes, o preço total é"; "era ontem, hoje é": o valor já é outro assunto
                    fine = fine or role == "fee" and _SOLD.match(whole) or role == "discount" and re.search(r"\bja com(?: o)? ?$", text[:m.start()])
                    fine = fine or role in ("discount", "installment") and _ANSWER.search(rest) or role == "previous" and _TODAY.search(rest)
                    if not fine and not _SAFE_AFTER.match(text[m.end():]):
                        return role
        return ""
    if _ONCE.search(f"{whole} {left} {right}") or _ONCE.match(following):
        return ""  # "pagou uma vez, é seu"
    lead = {"conditional", "monthly", "recurring", "elsewhere"}
    after = {"conditional", "monthly", "recurring", "unit", "discount", "minimum", "remainder", "credit"}
    cleared = re.search(r"\b(?:sem|aqui|comigo|quem nao|avuls[oa])\b", left)
    return (hit(left) or hit(right, after) or ("" if cleared else hit(whole, lead))
            or (hit(following) if _MORE.match(following) else ""))


# número sem "reais" seguido de substantivo é contagem: "por dois meses"
_NOUN = re.compile(r"^ (?!(?:a|no|na|por|ou|e|com|ao|em|mensa\w+|anua\w+|agora|so|apenas|hoje|cada|para|pra|mas|nao|ate|sem|aqui|"
                   r"antes|de|quer|digo|nesse|nessa|neste|nesta|contos?|pilas?|mangos|tudo|total|voce|se|o|os|as|que|parcelad\w+|"
                   r"depois|off|amanha|cai\w*|passou|caiu)\b)[a-z]")


@dataclass(frozen=True)
class Mention:
    value: str      # grafia única: "1299,90"
    role: str       # chave de ROLES
    context: str    # trecho em volta, para a pessoa conferir
    money: bool     # veio com R$, reais ou centavos


REACH = 400  # caracteres lidos de cada lado: basta para duas frases, e uma fala de meia hora sem pontuação não trava


def mentions(text: str) -> list[Mention]:
    """Cada quantia do texto, na ordem, com o papel que as palavras em volta dão a ela."""
    s = normal(text)
    found = list(re.finditer(rf"([¤%]?)({NUMBER})", s))
    rows: list[dict] = []
    # telefone falado ou escrito: três ou mais números seguidos, ou dois colados sem vírgula
    bare = [not m[1] and "," not in m[2] for m in found]
    gaps = [s[a.end():b.start()] for a, b in zip(found, found[1:])]
    serial = set()
    for i, gap in enumerate(gaps):
        if bare[i] and bare[i + 1] and gap == " ":
            serial |= {i, i + 1}
        if i + 1 < len(gaps) and all(bare[i:i + 3]) and re.fullmatch(r"[ ,]+", gap) and re.fullmatch(r"[ ,]+", gaps[i + 1]):
            serial |= {i, i + 1, i + 2}
    for i, m in enumerate(found):
        left = s[max(found[i - 1].end() if i else 0, m.start() - REACH):m.start()]
        right = s[m.end():min(found[i + 1].start() if i + 1 < len(found) else len(s), m.end() + REACH)]
        before = s[max(0, m.start() - REACH):m.start()]
        near, after = re.split(r"[.!?;]", left)[-1], re.split(r"[.!?;]", right)[0]
        money = m[1] == "¤" or bool(re.fullmatch(r"\d+,\d\d", canon(m[2])))
        role = "percent" if m[1] == "%" else ""
        if not role and m[1] != "¤" and (i and re.fullmatch(r" *[-/:] *", left) or left.endswith("$ - ") or re.match(r" *(?:[-/:] *\d|h\b|horas?\b)", s[m.end():])
                                         or not money and _NOUN.match(right)):
            role = "other"  # telefone, data, hora, "por dois meses", "12 parcelas"
        if i in serial or s[max(0, m.start() - 1):m.start()] == "h" or re.match(r" (?:vezes|parcelas|prestacoes|mensalidades|pagamentos|x)\b", s[m.end():]):
            role = "other"
        if not role and re.search(r"\b(?:divid\w+|divide|parcel\w+|faz\w*)(?: \w+){0,2} em (?:ate )?\d+ (?:x |vezes )?(?:iguais )?de *$", before):
            role = "installment"  # "divide em seis de cem"
        if not role and money and (few := re.search(r"\b(\d+) (?:\w+ )?de *$", before)) and 2 <= int(few[1]) <= 420:
            role = "installment"  # "sai a doze de cem reais"
        if not role and not money and re.search(r"\b(?:modelo|versao|safra|edicao) *$", near):
            role = "other"
        if not role and not money and re.search(r"\b(?:final|ramal|telefone|whats\w*|zap|numero|sala|lote|quadra|apartamento|apto|pagina|tamanho|canal|"
                                                r"linha|dia|das|as|aos|desde|ano|idade|senha|artigo|km|protocolo) *$", near):
            role = "other"
        role = role or next((r for r, p in _LEFT if p.search(near)), "") or "installment" * bool(_AFTER_SPLIT.search(left))
        sentence_after = re.split(r"[.!?;]", s[m.end():m.end() + REACH])[0]
        if role in ("", "previous", "unit") and (again := _PERIODIC.search(sentence_after)):
            role = {"mes": "monthly", "ano": "annual"}.get(again[0].split()[-1], "recurring")
        if not role and _CONDITION_AHEAD.search(sentence_after):
            role = "conditional"
        if role in ("", "previous", "unit") and re.match(rf" (?:a )?cada \d+ {_PERIOD}\b", s[m.end():]):
            role = "recurring"  # "a cada quinze dias"
        if role in ("", "previous", "unit"):
            role = next((r for r, p in _RIGHT if p.search(right if r == "denied" else after)), role)
            if not role and _FOR_A_WHILE.search(right):
                role = "conditional"  # preço promocional por alguns meses
        if not role:
            tail = s[m.end():m.end() + REACH]
            sentence = re.split(r"[.!?;]", tail)
            clause = re.split(r" , | e (?=(?:o|a|os|as|tambem)\b)| mas | ou ", after)[0] if i + 1 < len(found) and after == right else after
            sentences = re.split(r"(?<=[.!?;])", before)
            head = sentences[-1]
            following = sentence[1] if len(sentence) > 1 else ""
            earlier = sentences[:-1]
            role = (_risk(near, clause, head, following.strip())
                    or ("" if _ONCE.search(f"{head} {after}") else _around(near, clause, earlier[-1] if earlier else "", following)))
            if not role and _QUALIFIED.match(after) and not _ONCE.search(f"{head} {after}"):
                role = "qualified"
        rows.append({"value": canon(m[2]), "role": role or "price", "money": money, "near": near, "gap": right,
                     "context": re.sub(r"\s+", " ", (left[-45:] + m[0] + right[:30]).replace("¤", "R$ ")).strip()})
    for one, two in zip(rows, rows[1:]):
        if one["role"] == "price" and two["role"] not in ("percent", "other"):
            if _FROM.search(one["near"]) and _TO.search(one["gap"].rstrip()) or _NOW.search(one["gap"]):
                one["role"] = "previous"
            elif _FIX.search(one["gap"]):
                one["role"] = "denied"
    return [Mention(r["value"], r["role"], r["context"], r["money"]) for r in rows]


_CONDITION = re.compile(r"\b(?:sujeit[oa]s? a [\w ]{3,30}|consulte (?:as )?condicoes|mediante [\w ]{3,30}|(?:com|mais|sem contar|fora) (?:os )?"
                        r"(?:juros|taxas?|frete|impostos?)|enquanto durar\w*[\w ]{0,20}|valid[oa]s? (?:ate|para|somente)[\w ]{0,25})\b")


def conditions(text: str) -> list[str]:
    """Ressalvas ditas junto com o preço ("sujeito a reajuste", "mais taxas"). Não mudam o valor; a pessoa precisa saber."""
    return [m[0].strip() for m in _CONDITION.finditer(fold(text))]


RULES = 2  # sobe quando a leitura passa a duvidar do que antes aceitava; aprovações antigas ficam, com a dúvida à vista


def assess(value: str, heard: str, written: str = "") -> dict:
    """O valor declarado é mesmo o que a fala apresenta? `written` é o texto da peça, que pode já dizer o papel.

    situation: confirmada, conflitante (negado, ou outro preço no lugar), ausente ou ambigua (o valor está lá com outro
    papel). evidence traz os trechos que levaram à resposta.
    """
    said, told = mentions(heard), mentions(written)
    order = ["confirmada", "ambigua", "ausente", "conflitante"]
    worst: dict = {"situation": "confirmada", "role": "", "evidence": []}
    for w in mentions(value):
        same = [m for m in said if m.value == w.value and (m.role == "percent") == (w.role == "percent")]
        roles = {m.role for m in same}
        expected = ({m.role for m in told if m.value == w.value} | {w.role}) - {"price", "other"}
        plain = w.role in ("percent", "other") or not w.money  # "30 dias", "10%": basta o número estar lá
        if not same:
            prices = [m for m in said if m.role == "price" and m.money]
            now = ("conflitante" if prices else "ausente", "", prices)
        elif plain or roles & expected or "price" in roles and not expected:
            now = ("confirmada", "", same)
        elif "price" in roles:
            now = ("ambigua", "preço vigente", same)
        else:
            now = ("conflitante" if roles == {"denied"} else "ambigua", ROLES[same[0].role], same)
        if order.index(now[0]) >= order.index(worst["situation"]):
            worst = {"situation": now[0], "role": now[1], "evidence": [m.context for m in now[2][:2]]}
    return worst
