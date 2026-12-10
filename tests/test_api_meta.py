import io
import json
import unittest
import urllib.error
import urllib.parse
import urllib.request

from catalogo_meta.api_meta import ClienteMeta, ErroApiMeta, ErroValidacaoLote, RecusarRedirecionamento


class RespostaFalsa:
    def __init__(self, corpo: dict):
        self._bruto = json.dumps(corpo).encode("utf-8")

    def read(self) -> bytes:
        return self._bruto

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def erro_http(codigo: int, corpo: dict) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://graph.facebook.com", codigo, "erro", {}, io.BytesIO(json.dumps(corpo).encode("utf-8")))


class TransporteFalso:
    def __init__(self, *respostas):
        self.respostas = list(respostas)
        self.requisicoes = []

    def __call__(self, requisicao, timeout):
        self.requisicoes.append(requisicao)
        resposta = self.respostas.pop(0)
        if isinstance(resposta, Exception):
            raise resposta
        return RespostaFalsa(resposta)


def criar_cliente(transporte: TransporteFalso, esperas: list | None = None) -> ClienteMeta:
    relogio = iter(range(0, 10_000, 10))
    return ClienteMeta(
        "v21.0",
        "token-teste",
        "123",
        abrir_url=transporte,
        dormir=(esperas.append if esperas is not None else lambda _: None),
        relogio=lambda: next(relogio),
    )


class TesteRedirecionamento(unittest.TestCase):
    def test_redirecionamento_recusado(self):
        manipulador = RecusarRedirecionamento()
        requisicao = urllib.request.Request("https://graph.facebook.com/v21.0/x", headers={"Authorization": "Bearer t"})
        self.assertIsNone(manipulador.redirect_request(requisicao, None, 302, "Found", {}, "https://outro.dominio/"))


class TesteClienteMeta(unittest.TestCase):
    def test_enviar_lote(self):
        aviso = [{"retailer_id": "A", "warnings": [{"message": "campo desconhecido"}]}]
        transporte = TransporteFalso({"handles": ["H1"], "validation_status": aviso})
        handle, validacao = criar_cliente(transporte).enviar_lote([{"method": "UPDATE", "data": {"id": "A", "title": "Ação"}}])
        self.assertEqual(handle, "H1")
        self.assertEqual(validacao, aviso)
        requisicao = transporte.requisicoes[0]
        self.assertEqual(requisicao.get_method(), "POST")
        self.assertEqual(requisicao.full_url, "https://graph.facebook.com/v21.0/123/items_batch")
        self.assertEqual(requisicao.get_header("Authorization"), "Bearer token-teste")
        self.assertEqual(requisicao.get_header("Content-type"), "application/x-www-form-urlencoded")
        corpo = urllib.parse.parse_qs(requisicao.data.decode("utf-8"))
        self.assertEqual(corpo["item_type"], ["PRODUCT_ITEM"])
        self.assertEqual(json.loads(corpo["requests"][0]), [{"method": "UPDATE", "data": {"id": "A", "title": "Ação"}}])

    def test_enviar_lote_sem_handle(self):
        validacao = [{"retailer_id": "", "errors": [{"message": "Duplicate retailer_id"}]}]
        with self.assertRaises(ErroValidacaoLote) as contexto:
            criar_cliente(TransporteFalso({"validation_status": validacao})).enviar_lote([])
        self.assertEqual(contexto.exception.validacao, validacao)

    def test_retentativa_em_erro_5xx(self):
        esperas = []
        transporte = TransporteFalso(erro_http(500, {}), urllib.error.URLError("timeout"), {"data": []})
        self.assertEqual(criar_cliente(transporte, esperas).listar_produtos(["name"]), [])
        self.assertEqual(esperas, [2, 4])

    def test_erro_4xx_sem_retentativa(self):
        transporte = TransporteFalso(erro_http(400, {"error": {"message": "Invalid parameter", "code": 100}}))
        with self.assertRaises(ErroApiMeta) as contexto:
            criar_cliente(transporte).listar_produtos(["name"])
        self.assertEqual(contexto.exception.status, 400)
        self.assertIn("Invalid parameter", str(contexto.exception))
        self.assertNotIn("token-teste", str(contexto.exception))

    def test_esgota_tentativas(self):
        transporte = TransporteFalso(erro_http(503, {}), erro_http(503, {}), erro_http(503, {}))
        with self.assertRaises(ErroApiMeta):
            criar_cliente(transporte).listar_produtos(["name"])
        self.assertEqual(len(transporte.requisicoes), 3)

    def test_paginacao(self):
        proxima = "https://graph.facebook.com/v21.0/123/products?after=X"
        transporte = TransporteFalso({"data": [{"name": "A"}], "paging": {"next": proxima}}, {"data": [{"name": "B"}]})
        produtos = criar_cliente(transporte).listar_produtos(["retailer_id", "name"])
        self.assertEqual([p["name"] for p in produtos], ["A", "B"])
        self.assertIn("fields=retailer_id%2Cname", transporte.requisicoes[0].full_url)
        self.assertEqual(transporte.requisicoes[1].full_url, proxima)

    def test_paginacao_fora_da_graph_api_recusada(self):
        transporte = TransporteFalso({"data": [], "paging": {"next": "https://outro.dominio/roubo"}})
        with self.assertRaises(ErroApiMeta):
            criar_cliente(transporte).listar_produtos(["name"])
        self.assertEqual(len(transporte.requisicoes), 1)

    def test_aguardar_lote_ate_finalizar(self):
        transporte = TransporteFalso(
            {"data": [{"status": "started"}]},
            {"data": [{"status": "finished", "errors": []}]},
        )
        status = criar_cliente(transporte).aguardar_lote("H1", 1, 300)
        self.assertEqual(status["status"], "finished")
        self.assertIn("handle=H1", transporte.requisicoes[0].full_url)
        self.assertIn("load_ids_of_invalid_requests=true", transporte.requisicoes[0].full_url)

    def test_aguardar_lote_tempo_esgotado(self):
        transporte = TransporteFalso(*[{"data": [{"status": "started"}]}] * 5)
        status = criar_cliente(transporte).aguardar_lote("H1", 1, 15)
        self.assertTrue(status["tempo_esgotado"])


if __name__ == "__main__":
    unittest.main()
