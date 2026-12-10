import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from catalogo_meta import __main__ as cli
from catalogo_meta.api_meta import ErroValidacaoLote

PLANILHA_EXEMPLO = Path(__file__).resolve().parent.parent / "exemplos" / "servicos.csv"
AMBIENTE = {
    "META_API_VERSION": "v21.0",
    "META_ACCESS_TOKEN": "token-teste",
    "META_CATALOG_ID": "123",
    "DEFAULT_IMAGE_URL": "https://exemplo.com/imagem.png",
    "DEFAULT_PRODUCT_URL": "https://exemplo.com",
    "DEFAULT_BRAND": "Marca Teste",
}


class ClienteFalso:
    def __init__(self, produtos=None, status=None, recusa=None):
        self.produtos = produtos or []
        self.recusa = recusa
        self.status = status or {"status": "finished", "errors": []}
        self.lotes = []

    def listar_produtos(self, campos):
        return self.produtos

    def enviar_lote(self, requisicoes, tipo_item):
        self.lotes.append(requisicoes)
        if self.recusa is not None:
            raise ErroValidacaoLote(self.recusa)
        return f"H{len(self.lotes)}", []

    def aguardar_lote(self, handle, intervalo, tempo_limite):
        return self.status


def executar(argumentos: list[str], ambiente: dict[str, str] = AMBIENTE) -> tuple[int, str, str]:
    saida, erros = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, ambiente, clear=True), contextlib.redirect_stdout(saida), contextlib.redirect_stderr(erros):
        codigo = cli.main(["--env", "inexistente.env", *argumentos])
    return codigo, saida.getvalue(), erros.getvalue()


class TesteCli(unittest.TestCase):
    def setUp(self):
        self.diretorio = tempfile.TemporaryDirectory()
        self.logs = Path(self.diretorio.name) / "logs"

    def tearDown(self):
        self.diretorio.cleanup()

    def test_dry_run_sem_credenciais(self):
        ambiente = {chave: valor for chave, valor in AMBIENTE.items() if chave.startswith("DEFAULT_")}
        codigo, saida, _ = executar(["enviar", str(PLANILHA_EXEMPLO), "--dry-run", "--lote", "2"], ambiente)
        self.assertEqual(codigo, 0)
        lotes = json.loads(saida)
        self.assertEqual([len(lote["requests"]) for lote in lotes], [2, 1])
        precos = {r["data"]["price"] for lote in lotes for r in lote["requests"]}
        self.assertEqual(precos, {"0.00 BRL"})

    def test_dry_run_preco_da_planilha(self):
        codigo, saida, _ = executar(["enviar", str(PLANILHA_EXEMPLO), "--dry-run", "--preco", "planilha"])
        self.assertEqual(codigo, 0)
        precos = [r["data"]["price"] for r in json.loads(saida)[0]["requests"]]
        self.assertEqual(precos, ["250.00 BRL", "1200.00 BRL", "0.00 BRL"])

    def test_env_apos_subcomando(self):
        with tempfile.TemporaryDirectory() as diretorio:
            arquivo_env = Path(diretorio) / "cliente.env"
            arquivo_env.write_text("DEFAULT_IMAGE_URL=https://cliente/img.png\nDEFAULT_PRODUCT_URL=https://cliente\nDEFAULT_BRAND=Cliente\n", encoding="utf-8")
            saida = io.StringIO()
            with mock.patch.dict(os.environ, {}, clear=True), contextlib.redirect_stdout(saida), contextlib.redirect_stderr(io.StringIO()):
                codigo = cli.main(["enviar", str(PLANILHA_EXEMPLO), "--dry-run", "--env", str(arquivo_env)])
        self.assertEqual(codigo, 0)
        self.assertEqual(json.loads(saida.getvalue())[0]["requests"][0]["data"]["link"], "https://cliente")

    def test_envio_real_exige_credenciais(self):
        codigo, _, erros = executar(["enviar", str(PLANILHA_EXEMPLO)], {})
        self.assertEqual(codigo, 2)
        self.assertIn("META_ACCESS_TOKEN", erros)

    def test_envio_com_log(self):
        cliente = ClienteFalso(produtos=[{"retailer_id": "X", "name": "Suporte mensal"}])
        with mock.patch.object(cli, "criar_cliente", return_value=cliente):
            codigo, _, erros = executar(["enviar", str(PLANILHA_EXEMPLO), "--pular-existentes", "--dir-logs", str(self.logs)])
        self.assertEqual(codigo, 0, erros)
        self.assertEqual([r["data"]["id"] for r in cliente.lotes[0]], ["CONSULTORIA-INICIAL", "INSTALACAO-PADRAO"])
        registro = json.loads(next(self.logs.glob("envio_*.json")).read_text(encoding="utf-8"))
        self.assertEqual(registro["ignorados"], ["SUPORTE-MENSAL"])
        self.assertEqual(registro["lotes"][0]["handle"], "H1")
        self.assertNotIn("token-teste", json.dumps(registro))

    def test_lote_recusado_na_validacao(self):
        cliente = ClienteFalso(recusa=[{"retailer_id": "CONSULTORIA-INICIAL", "errors": [{"message": "campo obrigatorio"}]}])
        with mock.patch.object(cli, "criar_cliente", return_value=cliente):
            codigo, _, erros = executar(["enviar", str(PLANILHA_EXEMPLO), "--dir-logs", str(self.logs)])
        self.assertEqual(codigo, 1)
        self.assertIn("[CONSULTORIA-INICIAL]: campo obrigatorio", erros)
        registro = json.loads(next(self.logs.glob("envio_*.json")).read_text(encoding="utf-8"))
        self.assertEqual(registro["lotes"][0]["validacao"][0]["retailer_id"], "CONSULTORIA-INICIAL")

    def test_status_com_contagem_de_erros(self):
        cliente = ClienteFalso(status={"status": "finished", "errors_total_count": 2, "ids_of_invalid_requests": ["SUPORTE-MENSAL"]})
        with mock.patch.object(cli, "criar_cliente", return_value=cliente):
            codigo, _, erros = executar(["enviar", str(PLANILHA_EXEMPLO), "--dir-logs", str(self.logs)])
        self.assertEqual(codigo, 1)
        self.assertIn("2 erros", erros)
        self.assertIn("ids invalidos: SUPORTE-MENSAL", erros)

    def test_envio_com_erros_no_lote(self):
        cliente = ClienteFalso(status={"status": "finished", "errors": [{"id": "A", "message": "invalid"}]})
        with mock.patch.object(cli, "criar_cliente", return_value=cliente):
            codigo, _, erros = executar(["enviar", str(PLANILHA_EXEMPLO), "--dir-logs", str(self.logs)])
        self.assertEqual(codigo, 1)
        self.assertIn("invalid", erros)

    def test_auditar(self):
        cliente = ClienteFalso(produtos=[{"retailer_id": "A", "name": "Item", "review_status": "rejected"}])
        with mock.patch.object(cli, "criar_cliente", return_value=cliente):
            codigo, saida, erros = executar(["auditar", "--dir-logs", str(self.logs)])
        self.assertEqual(codigo, 0)
        self.assertIn("A | rejected", saida)
        self.assertIn("rejeitados: 1", erros)


if __name__ == "__main__":
    unittest.main()
