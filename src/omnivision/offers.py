"""Valores falados ou escritos em português e o papel de cada um na oferta.

`mentions` acha cada quantia (algarismos ou por extenso) e diz se ela é o preço, a parcela, a entrada, o preço anterior,
o desconto... O papel sai das palavras coladas ao valor, nunca do valor em si. É heurística de texto: o que ela não
reconhece vira pedido de revisão em `assess`, não aprovação.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .memory import fold

ONES = {w: i for i, w in enumerate("zero um dois tres quatro cinco seis sete oito nove dez onze doze treze quatorze "
                                   "quinze dezesseis dezessete dezoito dezenove".split())} | {
    "uma": 1, "duas": 2, "catorze": 14}
TENS = {w: 10 * i for i, w in enumerate("vinte trinta quarenta cinquenta sessenta setenta oitenta noventa".split(), 2)}
HUNDREDS = {w: 100 * i for i, w in enumerate("cento duzentos trezentos quatrocentos quinhentos seiscentos setecentos "
                                             "oitocentos novecentos".split(), 1)} | {"cem": 100}
NUMBER = r"\d+(?:[.,]\d+)*"
CURRENCY = {"real", "reais", "centavo", "centavos"}
SCALE = {"milhao", "milhoes"}
COUNTED = {"vezes", "parcelas", "prestacoes", "mensalidades", "pagamentos", "x"}
# sem "reais", um número por extenso só é quantia logo depois destas palavras
BEFORE_BARE = {"custa", "custam", "custava", "custavam", "por", "apenas", "agora", "para", "pra", "era", "somente", "pague",
               "paga", "leve", "leva", "esta", "ta", "sao", "e", "sai", "a", ":", "so", "antes", "digo", "alias", "perdao", "pagar", "cobro", "cobramos", "fica", "ficou", "faz", "faco"}

ROLES = {"price": "preço", "previous": "valor anterior", "denied": "valor negado", "installment": "valor de parcela",
         "entry": "valor de entrada", "remainder": "saldo restante", "monthly": "valor mensal", "annual": "valor anual",
         "minimum": "valor mínimo", "maximum": "valor máximo", "discount": "desconto ou acréscimo", "unit": "valor por unidade",
         "conditional": "valor condicional", "elsewhere": "preço de outro lugar", "credit": "valor de crédito", "unclear": "valor sem indicação de que é o preço", "percent": "porcentagem", "other": "número sem papel de preço"}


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
        cents = out[-2:] in (["reais", "e"], ["real", "e"])
        after = t[j] if j < len(t) else ""
        big = out[-1:] == ["e"] and out[-2:-1] and out[-2] in SCALE  # "um milhão e duzentos mil"
        cue = out[-1:] and (out[-1] in BEFORE_BARE or out[-1] == "," and out[-2:-1] and out[-2] in BEFORE_BARE)
        if not loose and j > i and t[j:j + 1] == ["e"]:  # "vinte e nove e noventa" é 29,90
            small, end = _group(t, j + 1)
            # sem "custa" antes, só quando a frase é o próprio preço: "Chinelo, sessenta e sete e noventa, ..."
            alone = (not out or out[-1] in ",.!:") and (end == len(t) or t[end] in ",.!") and (value % 10 or small in (50, 90))
            if (cue or alone) and 10 <= small < 100 and t[end:end + 1] != ["mil"] and (end == len(t) or t[end] not in CURRENCY | SCALE | COUNTED):
                out.append(f"{value},{small:02d}")
                i = end
                continue
        bare = cue and value > 2 and out[-1] not in ("a", ":")
        decimal = after == "virgula" or out[-1:] == ["virgula"]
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
    text = re.sub(r"(?<=\d) (?=[.,]\d{2,3}(?!\d))", "", fold(text))  # "49 ,90" partido entre palavras da transcrição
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
    s = re.sub(rf"(?<![¤%\d.,])({NUMBER}) (?:reais|real)\b", r"¤\1", s)
    return re.sub(rf"([¤%])({NUMBER})", lambda m: m[1] + canon(m[2]), s)


def numbers(text: str) -> set[str]:
    """Todos os números de um texto, com reais e centavos juntos num valor só; porcentagem leva % no fim."""
    return {canon(n) + ("%" if kind == "%" else "") for kind, n in re.findall(rf"([¤%]?)({NUMBER})", normal(text))}


# -------------------------------------------------------------------------------------- papéis
_ONLY = r"(?:so|apenas|somente|incriveis|exatos|exatamente|simplesmente|uns|cerca de|aproximadamente)"
_LINK = rf"(?:de|por|a|e|em|r|{_ONLY}|:|,)"
_PER = r"(?:por|ao|a cada|cada|todo|/|no|a)"
_UNITS = (r"(?:dia|semana|quinzena|hora|pessoa|unidade|metro|kg|quilo|litro|item|peca|par|cabeca|noite|diaria|aluno|aluna|usuario|"
          r"sessao|aula|convidado|km|quilometro|caixa|pacote|garrafa|foto|visita|veiculo|casal|crianca|funcionario|licenca|dose|"
          r"porcao|fatia|ingresso|lugar|assento|participante)")
_LATER = (r"(?:depois|amanha|em seguida|apos|a partir d[aeo] (?:amanha|segunda|terca|quarta|quinta|sexta|sabado|domingo|proxim\w+|"
          r"dia|mes|ano)|(?:n[ao]|d[ao]) (?:proxim\w+|segund\w+|terceir\w+) (?:mes|ano|compra|unidade))")
_WHO = (r"(?:cupom|codigo|voucher|primeir\w+ (?:compra|mes|mensalidade|parcela|pedido|ano|semana|\d+)|assinantes?|associados?|socios?|"
        r"membros?|estudantes?|professor\w*|aposentados?|idosos?|novos clientes|clientes? (?:nov\w+|vip|ouro|prata|antig\w+|"
        r"cadastrad\w+)|quem|clube|fidelidade|cartao da loja|funcionarios?|indicacao|plano anual|fidelizacao|mais de um|"
        r"dois ou mais|\d+ ou mais)")

# palavras coladas antes do valor (terminam nele)
_LEFT = [(role, re.compile(pattern + r" *$")) for role, pattern in (
    ("maximum", rf"\bnao (?:pass\w+ d[eo]s?|(?:paga\w*|custa\w*|sai|gasta\w*) mais (?:de|do que|que))(?: {_ONLY})*"),
    ("denied", rf"\b(?:nao|nem|nunca)(?: (?:mais|e|sao|custa\w*|sai|saem|fica\w*|vai|paga\w*|cobr\w+|esta|vale|ta|foi|sera|pague|vou|"
               rf"pagar|precisa|{_LINK}))*"),
    ("denied", r"\b(?:em vez d[eo]s?|ao inves d[eo]s?|no lugar d[eo]s?|esqueca(?: os)?)(?: pagar)?"),
    ("elsewhere", r"\b(?:concorren\w+|outr[oa]s? (?:loja|farmacia|lugar|oficina|clinica|academia|posto|escola|empresa|agencia|site|padaria|"
                  r"mercado|otica|pet ?shop|vendedor|corretor)\w*|(?:la fora|por ai)(?= )|vizinh[oa])\b(?:(?!\b(?:aqui|comigo|conosco|nos|a gente)\b)[^¤%])*"),
    ("credit", rf"\bcartas?(?: (?:de credito|contemplada|no valor|{_LINK}))*"),
    ("installment", rf"(?:\bx|\b(?:vezes|vezinhas|parcel\w+|prestac\w+|pagamentos|mensalidades|cotas|boletos|cheques|cada uma|cada parcela))\b"
                    rf"(?: (?:iguais|fixas?|mensais|sem|com|juros|no|cartao|credito|boleto|cada|uma|do|valor|sai\w*|saem|fica\w*|sao|"
                    rf"ate|acrescimo|suaves?|pequenas|leves|custa\w*|{_LINK}))*"),
    ("entry", rf"\b(?:entrada|sinal|adiantamento)(?: (?:no|valor|minima|pequena|facilitada|{_LINK}))*"),
    ("remainder", rf"\b(?:restantes?|saldo|resto|falta(?:m|ndo|ria)?)(?: (?:que|falta|pagar|devedor|final|ainda|fica|sao|{_LINK}))*"),
    ("discount", rf"\b(?:taxa|frete|multa|matricula|instalacao|adesao|seguro|entrega)(?: d[aeo]s? \w+)?(?: (?:custa\w*|sai|fica|{_LINK}))+"),
    ("discount", r"\b(?:caiu|subiu|desceu|(?:baix|abaix|aument|cort|derrub|tir)(?:ou|amos|ei|aram)|reduzi\w+)"),
    ("discount", rf"\b(?:descontos?|cupom|vale compras|abatimento|cashback|economi\w+|poup\w+|bonus|creditos?|abat\w+|frete|entrega|multa|taxas?|juros|"
                 rf"ganh\w+|premios?|vale|acrescimo|adicional|instalacao|matricula|menos|negativo|reembolso)"
                 rf"(?: (?:ate|no|valor|voce|mais|imediat\w+|direto|especial|extra|total|{_LINK}))*"),
    ("minimum", r"\b(?:valor|pedido|compra|consumo|investimento|lance|gasto) minim[oa](?: d[aeo]s? \w+)?(?: (?:e|de|:|sao|fica|em))*"),
    ("minimum", rf"\b(?:a partir d[eo]s?|desde|(?:no )?minim[oa](?: de| e)?|acima de|mais de|partindo de|"
                rf"(?:comec|inici|part)\w+(?: em| por| com| de| a| custando)?)(?: {_ONLY})*"),
    ("maximum", rf"\b(?:ate|(?:no )?maxim[oa](?: de| e)?|abaixo de|menos de|teto(?: de)?|limite(?: de)?)(?: {_ONLY})*"),
    ("previous", rf"\b(?:era|eram|custav\w+|cobrav\w+|saia\w*|vali[ao]\w*|estav\w+|tava|ficav\w+|vendi\w+|pagav\w+|marcav\w+|ja (?:foi|foram|custou)|custou|antes|"
                 rf"antigamente|antig[oa]|(?:preco|valor) (?:normal|cheio|original|de tabela|anterior|antigo)|normalmente|"
                 rf"(?:passou|caiu|baixou|foi|reduzi\w+|desceu|subiu|saiu|despencou) d[eo]s?)"
                 rf"(?: (?:custav\w+|custa|era|eram|o|preco|valor|cobrav\w+|sai|saia|estava|ele|ela|voce|pagava|{_LINK}))*"),
    ("monthly", rf"\b(?:mensalidade(?: d[aeo]s? \w+){{0,2}}|por mes|ao mes|todo mes|mensalmente)(?: (?:sai|fica|voce|paga|custa|vai|ser|{_LINK}))*"),
    ("annual", rf"\b(?:anuidade(?: d[aeo]s? \w+){{0,2}}|por ano|ao ano|todo ano|anualmente)(?: (?:sai|fica|voce|paga|custa|{_LINK}))*"),
    ("unit", rf"\b(?:cada(?: \w+)?|(?:a|por) (?:unidade|hora|diaria|sessao)|o (?:quilo|metro|litro)|diaria)"
             rf"(?: (?:sai|fica|custa|{_LINK}))*"),
    ("conditional", r"\b(?<!sem )(?:cupom|codigo promocional|voucher|primeir[oa] (?:compra|pedido|mes|mensalidade|aula|consulta))\b[^¤%]*"),
    ("conditional", rf"\b(?:(?:para|pra|com|usando|n[ao]|se|caso|so) (?:o |a |os |as |seu |sua |voce (?:for|usar|levar|e) )?{_WHO}|"
                    rf"quem (?![^¤%]*,)[^.!?;¤%]{{2,40}}|se [^,.!?;¤%]{{2,60}}|caso [^.!?;¤%]{{2,60}}|{_LATER}|assinantes?|socios?|membros?)"
                    rf"(?: (?!por\b|sai|fica|custa|paga)\w+){{0,2}}(?: ?,)?(?: (?:o|preco|valor|voce|paga\w*|leva|custa\w*|sai\w*|fica\w*|cai|vai|ser|tem|{_LINK}))*"),
)]
# palavras coladas depois do valor
_IS = r"(?:e|foi|era|sera) (?:so |apenas )?(?:o |a |de )?(?:valor |preco )?(?:d[aeo]s? )?"  # "R$ 50 é o valor da entrada"
_RIGHT = [(role, re.compile(r"^ *" + pattern)) for role, pattern in (
    ("denied", r"\? (?:que |claro que )?nao\b"),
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
                 r"taxas?|frete|multa|premio|mais car\w+|acrescimo|adesao|matricula|instalacao)\b(?! por)"),
    ("installment", r"(?:(?:em )?cada (?:uma|parcela|prestacao|vez)|por parcela|a parcela|(?:de |a )?prestacao|d[ae] parcela)\b"),
    ("previous", r"(?:antes(?! (?:era|custa|de|do|da|que|eu|a |o |valia|saia|cobr))|antigamente|ate (?:ontem|semana passada|mes passado|ano passado|pouco tempo)|(?:n[ao] )?(?:mes|ano|semana) "
                 r"passad[ao])\b"),
    ("conditional", _LATER + r"\b"),
    ("monthly", rf"(?:{_PER} ?mes\b|(?:\w+ )?mensa(?:l|is|lmente)\b|(?:de |a )?mensalidade\b)"),
    ("annual", rf"(?:{_PER} ?(?:ano|semestre)\b|(?:\w+ )?anua(?:l|is|lmente)\b|(?:de |a )?anuidade\b)"),
    ("unit", rf"(?:{_PER} ?{_UNITS}\b|o (?:quilo|kg|metro|litro)\b|cada(?: um)?\b|diari[ao]s?\b|semana(?:l|is)\b)"),
    ("minimum", r"(?:para cima|ou mais|no minimo)\b"),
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
# o que indica preço antes do valor: "custa", "por", "o preço é"; "Banho e tosa: R$ 80"; "digo, R$ 80"
_PRICED = re.compile(rf"(?:\b(?:por|custa\w*|custando|sai\w*|agora|hoje|paga\w*|pague|e|sao|fica\w*|valor|preco|leva\w*|leve|para|pra|vista|total\w*|"
                     rf"esta|ta|fechad\w+|unico|atual|promocao|oferta|digo|dizer|melhor|perdao|errei|alias|faco|faz|cobr\w+|{_ONLY})"
                     rf"(?: {_LINK})*|[,:]) *$")
_PRICE_AFTER = re.compile(r"^ ?,? ?(?:a vista|no (?:pix|dinheiro|debito|boleto|cartao)|em ate|em \d+|(?:e )?(?:so|pronto|ponto|nada mais)|parcelad\w+)\b")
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


def mentions(text: str) -> list[Mention]:
    """Cada quantia do texto, na ordem, com o papel que as palavras em volta dão a ela."""
    s = normal(text)
    found = list(re.finditer(rf"([¤%]?)({NUMBER})", s))
    rows: list[dict] = []
    for i, m in enumerate(found):
        left = s[found[i - 1].end() if i else 0:m.start()]
        right = s[m.end():found[i + 1].start() if i + 1 < len(found) else len(s)]
        near, after = re.split(r"[.!?;]", left)[-1], re.split(r"[.!?;]", right)[0]
        money = m[1] == "¤" or bool(re.fullmatch(r"\d+,\d\d", canon(m[2])))
        role = "percent" if m[1] == "%" else ""
        if not role and m[1] != "¤" and (i and re.fullmatch(r" *[-/:] *", left) or left.endswith("$ - ") or re.match(r" *(?:[-/:] *\d|h\b|horas?\b)", s[m.end():])
                                         or not money and _NOUN.match(right)):
            role = "other"  # telefone, data, hora, "por dois meses", "12 parcelas"
        role = role or next((r for r, p in _LEFT if p.search(near)), "") or "installment" * bool(_AFTER_SPLIT.search(left))
        if role in ("", "previous", "unit"):
            role = next((r for r, p in _RIGHT if p.search(right if r == "denied" else after)), role)
            if not role and _FOR_A_WHILE.search(s[m.end():]):
                role = "conditional"  # preço promocional por alguns meses
        if not role and not money and not _PRICED.search(near):
            role = "other"
        if not role and not (_PRICED.search(near) or _PRICE_AFTER.match(after) or not re.search(r"\w{3}", near)):
            role = "unclear"
        rows.append({"value": canon(m[2]), "role": role or "price", "money": money, "near": near, "gap": right,
                     "context": re.sub(r"\s+", " ", (left[-45:] + m[0] + right[:30]).replace("¤", "R$ ")).strip()})
    for one, two in zip(rows, rows[1:]):
        if one["role"] in ("price", "unclear") and two["role"] not in ("percent", "other"):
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
        expected = ({m.role for m in told if m.value == w.value} | {w.role}) - {"price", "other", "unclear"}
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
