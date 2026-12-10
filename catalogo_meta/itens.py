import re
import unicodedata
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from .planilha import Tabela

LIMITE_NOME = 100
LIMITE_DESCRICAO = 5000
LIMITE_MARCA = 100
LIMITE_RETAILER_ID = 100
MODO_PRECO_ZERO = "zero"
MODO_PRECO_PLANILHA = "planilha"
NOTA_PADRAO = "Consulte valores e prazos diretamente pelo atendimento."
CENTAVOS = Decimal("0.01")
APELIDOS_COLUNAS: dict[str, tuple[str, ...]] = {
    "nome": ("nome", "servico", "produto", "name", "titulo", "title"),
    "descricao": ("descricao", "description"),
    "categoria": ("categoria", "category", "product_type"),
    "imagem": ("imagem", "image_url", "image", "url_imagem"),
    "id": ("retailer_id", "codigo", "sku", "id"),
    "url": ("url", "link"),
    "preco": ("preco", "preco_inicial", "price", "valor"),
    "marca": ("marca", "brand", "fabricante"),
}


class ErroMapeamento(Exception):
    pass


@dataclass(frozen=True)
class OpcoesItens:
    modo_preco: str
    moeda: str
    prefixo_id: str
    nota_descricao: str
    imagem_padrao: str
    url_padrao: str
    marca_padrao: str = ""
    ignorar: frozenset[str] = frozenset()


@dataclass
class ResultadoConversao:
    requisicoes: list[dict] = field(default_factory=list)
    ignorados: list[str] = field(default_factory=list)
    erros: list[str] = field(default_factory=list)


def remover_acentos(texto: str) -> str:
    return "".join(caractere for caractere in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(caractere))


def normalizar_cabecalho(texto: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", remover_acentos(texto).lower()).strip("_")


def gerar_slug(texto: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "-", remover_acentos(texto).upper()).strip("-")


def montar_retailer_id(base: str, prefixo: str) -> str:
    retailer_id = "-".join(parte for parte in (gerar_slug(prefixo), gerar_slug(base)) if parte)
    retailer_id = retailer_id[:LIMITE_RETAILER_ID].strip("-")
    if not retailer_id:
        raise ValueError("nao foi possivel gerar retailer_id")
    return retailer_id


def resolver_colunas(cabecalhos: list[str], sobrescritas: dict[str, str]) -> dict[str, str]:
    por_normalizado = {normalizar_cabecalho(cabecalho): cabecalho for cabecalho in cabecalhos}
    mapa: dict[str, str] = {}
    for campo, cabecalho in sobrescritas.items():
        if campo not in APELIDOS_COLUNAS:
            raise ErroMapeamento(f"Campo desconhecido '{campo}'. Validos: " + ", ".join(APELIDOS_COLUNAS))
        original = por_normalizado.get(normalizar_cabecalho(cabecalho))
        if original is None:
            raise ErroMapeamento(f"Coluna '{cabecalho}' nao encontrada. Disponiveis: " + ", ".join(cabecalhos))
        mapa[campo] = original
    for campo, apelidos in APELIDOS_COLUNAS.items():
        if campo in mapa:
            continue
        for apelido in apelidos:
            if apelido in por_normalizado:
                mapa[campo] = por_normalizado[apelido]
                break
    if "nome" not in mapa:
        raise ErroMapeamento("Coluna de nome nao encontrada. Use --coluna nome=<cabecalho>")
    return mapa


def converter_preco(texto: str) -> Decimal | None:
    limpo = re.sub(r"\s+", "", texto.replace("R$", ""))
    if not limpo:
        return None
    if re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d+)?", limpo) or re.fullmatch(r"\d+,\d+", limpo):
        limpo = limpo.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", limpo):
        limpo = limpo.replace(",", "")
    elif not re.fullmatch(r"\d+(\.\d+)?", limpo):
        raise ValueError(f"preco invalido: '{texto}'")
    return Decimal(limpo).quantize(CENTAVOS, rounding=ROUND_HALF_UP)


def formatar_preco(valor: Decimal, moeda: str) -> str:
    return f"{valor.quantize(CENTAVOS, rounding=ROUND_HALF_UP)} {moeda}"


def anexar_nota(descricao: str, nota: str) -> str:
    nota = nota.strip()
    if not nota or nota in descricao:
        return descricao[:LIMITE_DESCRICAO]
    sufixo = f"\n\n{nota}"
    return (descricao[: max(LIMITE_DESCRICAO - len(sufixo), 0)].rstrip() + sufixo)[:LIMITE_DESCRICAO]


def ler_campo(linha: dict[str, str], mapa: dict[str, str], campo: str) -> str:
    return linha.get(mapa[campo], "").strip() if campo in mapa else ""


def validar_url(url: str, rotulo: str, somente_https: bool) -> str:
    esquemas = ("https://",) if somente_https else ("https://", "http://")
    if not url:
        raise ValueError(f"{rotulo} ausente")
    if not url.lower().startswith(esquemas):
        raise ValueError(f"{rotulo} deve usar {'HTTPS' if somente_https else 'HTTP(S)'}: '{url}'")
    return url


def montar_dados(linha: dict[str, str], mapa: dict[str, str], retailer_id: str, nome: str, opcoes: OpcoesItens) -> dict:
    descricao = ler_campo(linha, mapa, "descricao") or nome
    imagem = validar_url(ler_campo(linha, mapa, "imagem") or opcoes.imagem_padrao, "imagem (coluna de imagem ou DEFAULT_IMAGE_URL)", True)
    url = ler_campo(linha, mapa, "url") or opcoes.url_padrao
    if url:
        validar_url(url, "link (coluna de url ou DEFAULT_PRODUCT_URL)", False)
    preco = Decimal(0)
    if opcoes.modo_preco == MODO_PRECO_PLANILHA:
        preco = converter_preco(ler_campo(linha, mapa, "preco")) or Decimal(0)
    dados: dict = {
        "id": retailer_id,
        "title": nome[:LIMITE_NOME].rstrip(),
        "description": anexar_nota(descricao, opcoes.nota_descricao),
        "availability": "in stock",
        "condition": "new",
        "price": formatar_preco(preco, opcoes.moeda),
        "link": url,
        "image": [{"url": imagem}],
    }
    marca = (ler_campo(linha, mapa, "marca") or opcoes.marca_padrao)[:LIMITE_MARCA].strip()
    if not marca:
        raise ValueError("brand ausente (coluna de marca ou DEFAULT_BRAND)")
    dados["brand"] = marca
    categoria = ler_campo(linha, mapa, "categoria")
    if categoria:
        dados["product_type"] = categoria
    return dados


def converter_tabela(tabela: Tabela, mapa: dict[str, str], opcoes: OpcoesItens) -> ResultadoConversao:
    if opcoes.modo_preco == MODO_PRECO_PLANILHA and "preco" not in mapa:
        raise ErroMapeamento("Modo de preco 'planilha' exige coluna de preco. Use --coluna preco=<cabecalho>")
    chaves_ignoradas = {gerar_slug(item) for item in opcoes.ignorar}
    resultado = ResultadoConversao()
    linhas_por_id: dict[str, int] = {}
    for numero, linha in tabela.linhas:
        nome = " ".join(ler_campo(linha, mapa, "nome").split())
        if not nome:
            resultado.erros.append(f"Linha {numero}: nome vazio")
            continue
        try:
            retailer_id = montar_retailer_id(ler_campo(linha, mapa, "id") or nome, opcoes.prefixo_id)
            if gerar_slug(nome) in chaves_ignoradas or retailer_id in chaves_ignoradas:
                resultado.ignorados.append(retailer_id)
                continue
            dados = montar_dados(linha, mapa, retailer_id, nome, opcoes)
        except ValueError as erro:
            resultado.erros.append(f"Linha {numero} ({nome}): {erro}")
            continue
        if retailer_id in linhas_por_id:
            resultado.erros.append(f"Linha {numero} ({nome}): retailer_id '{retailer_id}' repetido (linha {linhas_por_id[retailer_id]})")
            continue
        linhas_por_id[retailer_id] = numero
        resultado.requisicoes.append({"method": "UPDATE", "data": dados})
    return resultado


def dividir_em_lotes(itens: list[dict], tamanho: int) -> list[list[dict]]:
    return [itens[inicio : inicio + tamanho] for inicio in range(0, len(itens), tamanho)]
