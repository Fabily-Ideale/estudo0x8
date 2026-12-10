import unittest
from decimal import Decimal

from catalogo_meta.itens import (
    LIMITE_DESCRICAO,
    LIMITE_NOME,
    MODO_PRECO_PLANILHA,
    MODO_PRECO_ZERO,
    ErroMapeamento,
    OpcoesItens,
    converter_preco,
    converter_tabela,
    dividir_em_lotes,
    gerar_slug,
    montar_retailer_id,
    resolver_colunas,
)
from catalogo_meta.planilha import Tabela

CABECALHOS = ["Produto", "Descrição", "Valor", "Valor promocional", "Observação", "Categoria"]


def criar_opcoes(**alteracoes) -> OpcoesItens:
    base = {
        "modo_preco": MODO_PRECO_ZERO,
        "moeda": "BRL",
        "prefixo_id": "",
        "nota_descricao": "Nota final.",
        "imagem_padrao": "https://exemplo.com/imagem.png",
        "url_padrao": "https://exemplo.com",
        "marca_padrao": "Marca Teste",
        "ignorar": frozenset(),
    }
    base.update(alteracoes)
    return OpcoesItens(**base)


def criar_tabela(*linhas: dict[str, str], cabecalhos: list[str] = CABECALHOS) -> Tabela:
    return Tabela(cabecalhos, [(indice + 2, linha) for indice, linha in enumerate(linhas)])


def converter(tabela: Tabela, sobrescritas: dict[str, str] | None = None, **opcoes):
    return converter_tabela(tabela, resolver_colunas(tabela.cabecalhos, sobrescritas or {}), criar_opcoes(**opcoes))


class TesteSlug(unittest.TestCase):
    def test_slug(self):
        self.assertEqual(gerar_slug("Instalação de Tomadas"), "INSTALACAO-DE-TOMADAS")
        self.assertEqual(gerar_slug("  Cabo/Rede (Cat6) "), "CABO-REDE-CAT6")

    def test_retailer_id_com_prefixo_e_limite(self):
        self.assertEqual(montar_retailer_id("Revisão Técnica", "loja x"), "LOJA-X-REVISAO-TECNICA")
        self.assertLessEqual(len(montar_retailer_id("a" * 300, "")), 100)
        with self.assertRaises(ValueError):
            montar_retailer_id("!!!", "")


class TestePreco(unittest.TestCase):
    def test_formatos_aceitos(self):
        casos = {
            "R$ 1.800,00": Decimal("1800.00"),
            "R$ 15,00": Decimal("15.00"),
            "R$15,5": Decimal("15.50"),
            "1800.5": Decimal("1800.50"),
            "1,800.00": Decimal("1800.00"),
            "1.234.567,891": Decimal("1234567.89"),
            "40": Decimal("40.00"),
        }
        for texto, esperado in casos.items():
            with self.subTest(texto=texto):
                self.assertEqual(converter_preco(texto), esperado)

    def test_vazio(self):
        self.assertIsNone(converter_preco("  "))

    def test_invalidos(self):
        for texto in ("R$3,00 - 1m", "abc", "-10"):
            with self.subTest(texto=texto), self.assertRaises(ValueError):
                converter_preco(texto)


class TesteColunas(unittest.TestCase):
    def test_deteccao_por_apelidos(self):
        mapa = resolver_colunas(CABECALHOS, {})
        self.assertEqual(
            mapa,
            {"nome": "Produto", "descricao": "Descrição", "categoria": "Categoria", "preco": "Valor"},
        )

    def test_sobrescrita(self):
        mapa = resolver_colunas(CABECALHOS, {"preco": "valor promocional", "nome": "PRODUTO"})
        self.assertEqual(mapa["preco"], "Valor promocional")
        self.assertEqual(mapa["nome"], "Produto")

    def test_erros(self):
        with self.assertRaises(ErroMapeamento):
            resolver_colunas(CABECALHOS, {"inexistente": "Produto"})
        with self.assertRaises(ErroMapeamento):
            resolver_colunas(CABECALHOS, {"preco": "Coluna fantasma"})
        with self.assertRaises(ErroMapeamento):
            resolver_colunas(["Descrição"], {})


class TesteConversao(unittest.TestCase):
    linha_base = {"Produto": "Revisão Técnica", "Descrição": "Inspeção completa.", "Valor": "R$ 1.800,00", "Categoria": "Segurança"}

    def test_modo_zero_ignora_preco(self):
        resultado = converter(criar_tabela(self.linha_base))
        self.assertEqual(resultado.erros, [])
        requisicao = resultado.requisicoes[0]
        self.assertEqual(set(requisicao), {"method", "data"})
        self.assertEqual(requisicao["method"], "UPDATE")
        self.assertEqual(
            requisicao["data"],
            {
                "id": "REVISAO-TECNICA",
                "title": "Revisão Técnica",
                "description": "Inspeção completa.\n\nNota final.",
                "availability": "in stock",
                "condition": "new",
                "price": "0.00 BRL",
                "link": "https://exemplo.com",
                "image": [{"url": "https://exemplo.com/imagem.png"}],
                "brand": "Marca Teste",
                "product_type": "Segurança",
            },
        )

    def test_modo_planilha(self):
        vazio = {**self.linha_base, "Produto": "Sem preco", "Valor": ""}
        resultado = converter(criar_tabela(self.linha_base, vazio), modo_preco=MODO_PRECO_PLANILHA, moeda="USD")
        self.assertEqual([r["data"]["price"] for r in resultado.requisicoes], ["1800.00 USD", "0.00 USD"])

    def test_modo_planilha_preco_invalido(self):
        invalido = {**self.linha_base, "Valor": "R$3,00 - 1m"}
        resultado = converter(criar_tabela(invalido), modo_preco=MODO_PRECO_PLANILHA)
        self.assertEqual(resultado.requisicoes, [])
        self.assertIn("preco invalido", resultado.erros[0])

    def test_modo_planilha_sem_coluna(self):
        tabela = criar_tabela({"nome": "Item"}, cabecalhos=["nome"])
        with self.assertRaises(ErroMapeamento):
            converter(tabela, modo_preco=MODO_PRECO_PLANILHA)

    def test_ignorar_por_nome_ou_id(self):
        outro = {**self.linha_base, "Produto": "Pintura Geral"}
        terceiro = {**self.linha_base, "Produto": "Backup"}
        resultado = converter(criar_tabela(self.linha_base, outro, terceiro), ignorar=frozenset({"revisao tecnica", "PINTURA geral"}))
        self.assertEqual(resultado.ignorados, ["REVISAO-TECNICA", "PINTURA-GERAL"])
        self.assertEqual([r["data"]["id"] for r in resultado.requisicoes], ["BACKUP"])

    def test_id_repetido_e_nome_vazio(self):
        repetido = {**self.linha_base, "Produto": "revisao tecnica!"}
        vazio = {**self.linha_base, "Produto": "  "}
        resultado = converter(criar_tabela(self.linha_base, repetido, vazio))
        self.assertEqual(len(resultado.requisicoes), 1)
        self.assertEqual(len(resultado.erros), 2)
        self.assertIn("repetido (linha 2)", resultado.erros[0])
        self.assertIn("nome vazio", resultado.erros[1])

    def test_colunas_opcionais_da_planilha(self):
        cabecalhos = ["codigo", "nome", "imagem", "link", "marca"]
        linha = {"codigo": "sku 01", "nome": "Item", "imagem": "https://cdn/x.jpg", "link": "http://site/item", "marca": "Marca Propria"}
        resultado = converter(criar_tabela(linha, cabecalhos=cabecalhos), prefixo_id="cli")
        requisicao = resultado.requisicoes[0]
        self.assertEqual(requisicao["data"]["id"], "CLI-SKU-01")
        self.assertEqual(requisicao["data"]["image"], [{"url": "https://cdn/x.jpg"}])
        self.assertEqual(requisicao["data"]["link"], "http://site/item")
        self.assertEqual(requisicao["data"]["brand"], "Marca Propria")
        self.assertEqual(requisicao["data"]["description"], "Item\n\nNota final.")
        self.assertNotIn("product_type", requisicao["data"])

    def test_imagem_invalida_ou_ausente(self):
        resultado = converter(criar_tabela(self.linha_base), imagem_padrao="")
        self.assertIn("imagem", resultado.erros[0])
        resultado = converter(criar_tabela(self.linha_base), imagem_padrao="http://inseguro/img.png")
        self.assertIn("HTTPS", resultado.erros[0])

    def test_link_opcional(self):
        dados = converter(criar_tabela(self.linha_base), url_padrao="").requisicoes[0]["data"]
        self.assertEqual(dados["link"], "")
        resultado = converter(criar_tabela(self.linha_base), url_padrao="ftp://site")
        self.assertIn("HTTP(S)", resultado.erros[0])

    def test_marca_ausente(self):
        resultado = converter(criar_tabela(self.linha_base), marca_padrao="")
        self.assertEqual(resultado.requisicoes, [])
        self.assertIn("brand ausente", resultado.erros[0])

    def test_limites_de_texto(self):
        longa = {**self.linha_base, "Produto": "N" * 300, "Descrição": "D" * 20000}
        dados = converter(criar_tabela(longa)).requisicoes[0]["data"]
        self.assertEqual(len(dados["title"]), LIMITE_NOME)
        self.assertEqual(len(dados["description"]), LIMITE_DESCRICAO)
        self.assertTrue(dados["description"].endswith("Nota final."))

    def test_nota_nao_duplicada_e_desativavel(self):
        com_nota = {**self.linha_base, "Descrição": "Texto. Nota final."}
        self.assertEqual(converter(criar_tabela(com_nota)).requisicoes[0]["data"]["description"], "Texto. Nota final.")
        self.assertEqual(converter(criar_tabela(self.linha_base), nota_descricao="").requisicoes[0]["data"]["description"], "Inspeção completa.")


class TesteLotes(unittest.TestCase):
    def test_divisao(self):
        itens = [{"i": indice} for indice in range(7)]
        self.assertEqual([len(lote) for lote in dividir_em_lotes(itens, 3)], [3, 3, 1])
        self.assertEqual(dividir_em_lotes([], 3), [])


if __name__ == "__main__":
    unittest.main()
