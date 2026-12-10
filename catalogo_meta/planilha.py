import csv
import io
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

NS_PLANILHA = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
NS_RELACAO_DOCUMENTO = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
NS_RELACAO_PACOTE = "{http://schemas.openxmlformats.org/package/2006/relationships}"
DELIMITADORES_CSV = (",", ";", "\t", "|")
EXTENSOES_CSV = frozenset({".csv", ".tsv", ".txt"})
EXTENSOES_XLSX = frozenset({".xlsx", ".xlsm"})


class ErroPlanilha(Exception):
    pass


@dataclass(frozen=True)
class Tabela:
    cabecalhos: list[str]
    linhas: list[tuple[int, dict[str, str]]]


def ler_planilha(caminho: Path, aba: str | None = None) -> Tabela:
    if not caminho.is_file():
        raise ErroPlanilha(f"Planilha nao encontrada: {caminho}")
    extensao = caminho.suffix.lower()
    if extensao in EXTENSOES_CSV:
        return ler_csv(caminho)
    if extensao in EXTENSOES_XLSX:
        return ler_xlsx(caminho, aba)
    raise ErroPlanilha(f"Formato nao suportado: '{extensao}'. Use .csv ou .xlsx")


def montar_tabela(registros: Iterable[tuple[int, list[str]]]) -> Tabela:
    cabecalhos: list[str] | None = None
    linhas: list[tuple[int, dict[str, str]]] = []
    for numero, valores in registros:
        valores = [valor.strip() for valor in valores]
        if not any(valores):
            continue
        if cabecalhos is None:
            cabecalhos = valores
            nomeados = [cabecalho for cabecalho in cabecalhos if cabecalho]
            if len(set(nomeados)) != len(nomeados):
                raise ErroPlanilha("A planilha possui cabecalhos repetidos")
            continue
        linha = {
            cabecalho: (valores[indice] if indice < len(valores) else "")
            for indice, cabecalho in enumerate(cabecalhos)
            if cabecalho
        }
        linhas.append((numero, linha))
    if cabecalhos is None:
        raise ErroPlanilha("A planilha esta vazia")
    return Tabela([cabecalho for cabecalho in cabecalhos if cabecalho], linhas)


def decodificar(bruto: bytes) -> str:
    try:
        return bruto.decode("utf-8-sig")
    except UnicodeDecodeError:
        return bruto.decode("cp1252")


def detectar_delimitador(texto: str) -> str:
    primeira_linha = texto.split("\n", 1)[0]
    contagens = {delimitador: primeira_linha.count(delimitador) for delimitador in DELIMITADORES_CSV}
    melhor = max(contagens, key=contagens.__getitem__)
    return melhor if contagens[melhor] else ","


def ler_csv(caminho: Path) -> Tabela:
    texto = decodificar(caminho.read_bytes())
    leitor = csv.reader(io.StringIO(texto, newline=""), delimiter=detectar_delimitador(texto))
    registros = []
    for valores in leitor:
        registros.append((leitor.line_num, valores))
    return montar_tabela(registros)


def indice_coluna(referencia: str) -> int:
    letras = re.match(r"[A-Z]+", referencia.upper())
    if letras is None:
        raise ErroPlanilha(f"Referencia de celula invalida: '{referencia}'")
    indice = 0
    for letra in letras.group():
        indice = indice * 26 + (ord(letra) - 64)
    return indice - 1


def texto_rico(no: ET.Element) -> str:
    direto = no.find(f"{NS_PLANILHA}t")
    if direto is not None:
        return direto.text or ""
    return "".join(trecho.findtext(f"{NS_PLANILHA}t") or "" for trecho in no.findall(f"{NS_PLANILHA}r"))


def formatar_numero(texto: str) -> str:
    if re.fullmatch(r"-?\d+\.0+", texto):
        return texto.split(".", 1)[0]
    if re.fullmatch(r"-?\d+\.\d+", texto):
        return texto.replace(".", ",")
    return texto


def valor_celula(celula: ET.Element, compartilhadas: list[str]) -> str:
    tipo = celula.get("t", "n")
    if tipo == "inlineStr":
        no = celula.find(f"{NS_PLANILHA}is")
        return texto_rico(no) if no is not None else ""
    bruto = celula.findtext(f"{NS_PLANILHA}v")
    if bruto is None:
        return ""
    if tipo == "s":
        return compartilhadas[int(bruto)]
    if tipo == "n":
        return formatar_numero(bruto)
    return bruto


def ler_strings_compartilhadas(pacote: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in pacote.namelist():
        return []
    raiz = ET.fromstring(pacote.read("xl/sharedStrings.xml"))
    return [texto_rico(item) for item in raiz.iter(f"{NS_PLANILHA}si")]


def localizar_aba(pacote: zipfile.ZipFile, aba: str | None) -> str:
    livro = ET.fromstring(pacote.read("xl/workbook.xml"))
    abas = [(item.get("name", ""), item.get(f"{NS_RELACAO_DOCUMENTO}id")) for item in livro.iter(f"{NS_PLANILHA}sheet")]
    if not abas:
        raise ErroPlanilha("A planilha nao possui abas")
    if aba is None:
        relacao_id = abas[0][1]
    else:
        encontradas = [relacao for nome, relacao in abas if nome == aba]
        if not encontradas:
            raise ErroPlanilha(f"Aba '{aba}' nao encontrada. Disponiveis: " + ", ".join(nome for nome, _ in abas))
        relacao_id = encontradas[0]
    relacoes = ET.fromstring(pacote.read("xl/_rels/workbook.xml.rels"))
    for relacao in relacoes.iter(f"{NS_RELACAO_PACOTE}Relationship"):
        if relacao.get("Id") == relacao_id:
            alvo = relacao.get("Target", "")
            return alvo.lstrip("/") if alvo.startswith("/") else posixpath.normpath(f"xl/{alvo}")
    raise ErroPlanilha("Estrutura do arquivo .xlsx invalida")


def ler_xlsx(caminho: Path, aba: str | None) -> Tabela:
    try:
        with zipfile.ZipFile(caminho) as pacote:
            compartilhadas = ler_strings_compartilhadas(pacote)
            raiz = ET.fromstring(pacote.read(localizar_aba(pacote, aba)))
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as erro:
        raise ErroPlanilha(f"Arquivo .xlsx invalido: {erro}") from None
    registros = []
    numero_anterior = 0
    for linha in raiz.iter(f"{NS_PLANILHA}row"):
        numero = int(linha.get("r") or numero_anterior + 1)
        numero_anterior = numero
        valores: dict[int, str] = {}
        proxima = 0
        for celula in linha.findall(f"{NS_PLANILHA}c"):
            referencia = celula.get("r")
            indice = indice_coluna(referencia) if referencia else proxima
            proxima = indice + 1
            valores[indice] = valor_celula(celula, compartilhadas)
        largura = max(valores) + 1 if valores else 0
        registros.append((numero, [valores.get(indice, "") for indice in range(largura)]))
    return montar_tabela(registros)
