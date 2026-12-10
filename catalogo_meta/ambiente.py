import os
from dataclasses import dataclass, field
from pathlib import Path

VARIAVEIS_CREDENCIAIS = ("META_API_VERSION", "META_ACCESS_TOKEN", "META_CATALOG_ID")


class ErroConfiguracao(Exception):
    pass


@dataclass(frozen=True)
class Configuracao:
    versao_api: str
    token: str = field(repr=False)
    catalogo_id: str
    imagem_padrao: str
    url_padrao: str
    marca_padrao: str


def interpretar_env(texto: str) -> dict[str, str]:
    variaveis: dict[str, str] = {}
    for linha in texto.splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#") or "=" not in linha:
            continue
        if linha.startswith("export "):
            linha = linha[len("export "):]
        chave, valor = linha.split("=", 1)
        chave = chave.strip()
        valor = valor.strip()
        if len(valor) >= 2 and valor[0] == valor[-1] and valor[0] in "\"'":
            valor = valor[1:-1]
        else:
            valor = valor.split(" #", 1)[0].rstrip()
        if chave:
            variaveis[chave] = valor
    return variaveis


def carregar_env(caminho: Path) -> None:
    if not caminho.is_file():
        return
    for chave, valor in interpretar_env(caminho.read_text(encoding="utf-8-sig")).items():
        os.environ.setdefault(chave, valor)


def ler_variavel(nome: str) -> str:
    return os.environ.get(nome, "").strip()


def ler_configuracao(exigir_credenciais: bool) -> Configuracao:
    if exigir_credenciais:
        ausentes = [nome for nome in VARIAVEIS_CREDENCIAIS if not ler_variavel(nome)]
        if ausentes:
            raise ErroConfiguracao("Variaveis de ambiente ausentes: " + ", ".join(ausentes))
    return Configuracao(
        versao_api=ler_variavel("META_API_VERSION"),
        token=ler_variavel("META_ACCESS_TOKEN"),
        catalogo_id=ler_variavel("META_CATALOG_ID"),
        imagem_padrao=ler_variavel("DEFAULT_IMAGE_URL"),
        url_padrao=ler_variavel("DEFAULT_PRODUCT_URL"),
        marca_padrao=ler_variavel("DEFAULT_BRAND"),
    )
