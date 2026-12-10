import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from .ambiente import Configuracao, ErroConfiguracao, carregar_env, ler_configuracao
from .api_meta import ClienteMeta, ErroApiMeta, ErroValidacaoLote
from .itens import (
    MODO_PRECO_PLANILHA,
    MODO_PRECO_ZERO,
    NOTA_PADRAO,
    ErroMapeamento,
    OpcoesItens,
    converter_tabela,
    dividir_em_lotes,
    resolver_colunas,
)
from .planilha import ErroPlanilha, ler_planilha

TIPO_ITEM = "PRODUCT_ITEM"
LIMITE_LOTE = 5000
CAMPOS_EXISTENTES = ("retailer_id", "name")
CAMPOS_AUDITORIA = ("retailer_id", "name", "price", "visibility", "review_status", "errors")


def interpretar_coluna(texto: str) -> tuple[str, str]:
    campo, separador, cabecalho = texto.partition("=")
    if not separador or not campo.strip() or not cabecalho.strip():
        raise argparse.ArgumentTypeError("use o formato campo=Cabecalho")
    return campo.strip().lower(), cabecalho.strip()


def interpretar_tamanho_lote(texto: str) -> int:
    tamanho = int(texto)
    if not 1 <= tamanho <= LIMITE_LOTE:
        raise argparse.ArgumentTypeError(f"o lote deve ter entre 1 e {LIMITE_LOTE} itens")
    return tamanho


def interpretar_moeda(texto: str) -> str:
    moeda = texto.strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", moeda):
        raise argparse.ArgumentTypeError("use um codigo ISO 4217 de 3 letras (ex.: BRL)")
    return moeda


def criar_parser() -> argparse.ArgumentParser:
    ajuda_env = "arquivo de variaveis de ambiente (padrao: .env)"
    opcoes_comuns = argparse.ArgumentParser(add_help=False)
    opcoes_comuns.add_argument("--env", type=Path, default=argparse.SUPPRESS, help=ajuda_env)
    parser = argparse.ArgumentParser(prog="catalogo_meta", description="Cadastro em lote de itens no catalogo da Meta a partir de planilhas.")
    parser.add_argument("--env", type=Path, default=Path(".env"), help=ajuda_env)
    subcomandos = parser.add_subparsers(dest="comando", required=True)

    enviar = subcomandos.add_parser("enviar", parents=[opcoes_comuns], help="cria ou atualiza itens (upsert) a partir de uma planilha")
    enviar.add_argument("planilha", type=Path, help="arquivo .csv ou .xlsx")
    enviar.add_argument("--dry-run", action="store_true", help="apenas imprime o JSON que seria enviado")
    enviar.add_argument("--aba", help="aba do .xlsx (padrao: primeira)")
    enviar.add_argument("--coluna", action="append", type=interpretar_coluna, default=[], metavar="CAMPO=CABECALHO", help="mapeia campo (nome, descricao, categoria, imagem, id, url, preco) para um cabecalho")
    enviar.add_argument("--preco", choices=(MODO_PRECO_ZERO, MODO_PRECO_PLANILHA), default=MODO_PRECO_ZERO, help="zero: todos os itens com 0.00; planilha: usa a coluna de preco")
    enviar.add_argument("--moeda", type=interpretar_moeda, default="BRL")
    enviar.add_argument("--prefixo-id", default="", help="prefixo dos retailer_id gerados")
    enviar.add_argument("--nota-descricao", default=NOTA_PADRAO, help="texto anexado ao fim de cada descricao ('' desativa)")
    enviar.add_argument("--ignorar", action="append", default=[], metavar="NOME_OU_ID", help="pula o item com este nome ou retailer_id")
    enviar.add_argument("--pular-existentes", action="store_true", help="pula itens cujo nome ou retailer_id ja existe no catalogo")
    enviar.add_argument("--lote", type=interpretar_tamanho_lote, default=50, help="itens por requisicao (padrao: 50)")
    enviar.add_argument("--intervalo", type=float, default=5.0, help="segundos entre consultas de status")
    enviar.add_argument("--tempo-limite", type=float, default=300.0, help="segundos maximos aguardando cada lote")
    enviar.add_argument("--dir-logs", type=Path, default=Path("logs"))

    auditar = subcomandos.add_parser("auditar", parents=[opcoes_comuns], help="lista os itens do catalogo com status de revisao")
    auditar.add_argument("--dir-logs", type=Path, default=Path("logs"))
    return parser


def criar_cliente(configuracao: Configuracao) -> ClienteMeta:
    return ClienteMeta(configuracao.versao_api, configuracao.token, configuracao.catalogo_id)


def salvar_log(diretorio: Path, prefixo: str, conteudo: dict) -> Path:
    diretorio.mkdir(parents=True, exist_ok=True)
    caminho = diretorio / f"{prefixo}_{datetime.now():%Y%m%d_%H%M%S}.json"
    caminho.write_text(json.dumps(conteudo, ensure_ascii=False, indent=2), encoding="utf-8")
    return caminho


def avisar(mensagem: str) -> None:
    print(mensagem, file=sys.stderr)


def exibir_validacao(validacao: list[dict]) -> None:
    for item in validacao:
        for tipo in ("errors", "warnings"):
            for mensagem in item.get(tipo) or []:
                avisar(f"  {'erro' if tipo == 'errors' else 'aviso'} [{item.get('retailer_id', '?')}]: {mensagem.get('message', mensagem)}")


def comando_enviar(argumentos: argparse.Namespace) -> int:
    usa_api = not argumentos.dry_run or argumentos.pular_existentes
    configuracao = ler_configuracao(exigir_credenciais=usa_api)
    tabela = ler_planilha(argumentos.planilha, argumentos.aba)
    mapa = resolver_colunas(tabela.cabecalhos, dict(argumentos.coluna))
    cliente = criar_cliente(configuracao) if usa_api else None
    avisar("Colunas: " + ", ".join(f"{campo}='{cabecalho}'" for campo, cabecalho in mapa.items()))

    ignorar = set(argumentos.ignorar)
    if argumentos.pular_existentes:
        for produto in cliente.listar_produtos(CAMPOS_EXISTENTES):
            ignorar.update(valor for valor in (produto.get("retailer_id"), produto.get("name")) if valor)

    opcoes = OpcoesItens(
        modo_preco=argumentos.preco,
        moeda=argumentos.moeda,
        prefixo_id=argumentos.prefixo_id,
        nota_descricao=argumentos.nota_descricao,
        imagem_padrao=configuracao.imagem_padrao,
        url_padrao=configuracao.url_padrao,
        marca_padrao=configuracao.marca_padrao,
        ignorar=frozenset(ignorar),
    )
    resultado = converter_tabela(tabela, mapa, opcoes)
    avisar(f"Itens validos: {len(resultado.requisicoes)} | ignorados: {len(resultado.ignorados)} | erros: {len(resultado.erros)} | preco: {argumentos.preco}")
    for retailer_id in resultado.ignorados:
        avisar(f"  ignorado: {retailer_id}")
    if resultado.erros:
        for erro in resultado.erros:
            avisar(f"  erro: {erro}")
        avisar("Nenhum item enviado. Corrija a planilha e tente novamente.")
        return 1

    lotes = dividir_em_lotes(resultado.requisicoes, argumentos.lote)
    if argumentos.dry_run:
        print(json.dumps([{"item_type": TIPO_ITEM, "requests": lote} for lote in lotes], ensure_ascii=False, indent=2))
        return 0

    registro = {
        "planilha": str(argumentos.planilha),
        "inicio": datetime.now().isoformat(timespec="seconds"),
        "modo_preco": argumentos.preco,
        "ignorados": resultado.ignorados,
        "lotes": [],
    }
    houve_falha = False
    for indice, lote in enumerate(lotes, start=1):
        entrada: dict = {"lote": indice, "retailer_ids": [requisicao["data"]["id"] for requisicao in lote]}
        registro["lotes"].append(entrada)
        try:
            handle, validacao = cliente.enviar_lote(lote, TIPO_ITEM)
            entrada.update(handle=handle, validacao=validacao)
            exibir_validacao(validacao)
            status = cliente.aguardar_lote(handle, argumentos.intervalo, argumentos.tempo_limite)
        except ErroValidacaoLote as erro:
            entrada.update(falha=str(erro), validacao=erro.validacao)
            avisar(f"Lote {indice}/{len(lotes)}: {erro}. Lotes restantes nao enviados.")
            exibir_validacao(erro.validacao)
            houve_falha = True
            break
        except ErroApiMeta as erro:
            entrada["falha"] = str(erro)
            avisar(f"Lote {indice}/{len(lotes)}: falha - {erro}. Lotes restantes nao enviados.")
            houve_falha = True
            break
        entrada["status"] = status
        situacao = str(status.get("status", "desconhecido"))
        erros = status.get("errors") or []
        total_erros = int(status.get("errors_total_count") or len(erros))
        invalidos = status.get("ids_of_invalid_requests") or []
        houve_falha = houve_falha or total_erros > 0 or bool(invalidos) or situacao.lower() != "finished" or bool(status.get("tempo_esgotado"))
        avisar(f"Lote {indice}/{len(lotes)}: {situacao} ({len(lote)} itens, {total_erros} erros)")
        for erro in erros:
            avisar(f"  erro: {json.dumps(erro, ensure_ascii=False)}")
        for aviso in status.get("warnings") or []:
            avisar(f"  aviso: {json.dumps(aviso, ensure_ascii=False)}")
        if invalidos:
            avisar("  ids invalidos: " + ", ".join(map(str, invalidos)))
    registro["fim"] = datetime.now().isoformat(timespec="seconds")
    avisar(f"Log: {salvar_log(argumentos.dir_logs, 'envio', registro)}")
    return 1 if houve_falha else 0


def comando_auditar(argumentos: argparse.Namespace) -> int:
    cliente = criar_cliente(ler_configuracao(exigir_credenciais=True))
    produtos = cliente.listar_produtos(CAMPOS_AUDITORIA)
    for produto in produtos:
        print(" | ".join(str(produto.get(campo, "")) for campo in ("retailer_id", "review_status", "visibility", "price", "name")))
    com_pendencia = [produto for produto in produtos if produto.get("errors") or str(produto.get("review_status", "")).lower() == "rejected"]
    avisar(f"Itens no catalogo: {len(produtos)} | com erros ou rejeitados: {len(com_pendencia)}")
    avisar(f"Log: {salvar_log(argumentos.dir_logs, 'auditoria', {'produtos': produtos})}")
    return 0


COMANDOS = {"enviar": comando_enviar, "auditar": comando_auditar}


def main(argv: list[str] | None = None) -> int:
    for fluxo in (sys.stdout, sys.stderr):
        if hasattr(fluxo, "reconfigure"):
            fluxo.reconfigure(encoding="utf-8")
    argumentos = criar_parser().parse_args(argv)
    carregar_env(argumentos.env)
    try:
        return COMANDOS[argumentos.comando](argumentos)
    except (ErroConfiguracao, ErroPlanilha, ErroMapeamento, ErroApiMeta) as erro:
        avisar(f"Erro: {erro}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
