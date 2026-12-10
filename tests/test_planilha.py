import tempfile
import unittest
import zipfile
from pathlib import Path

from catalogo_meta.planilha import ErroPlanilha, indice_coluna, ler_planilha

XML_WORKBOOK = """<?xml version="1.0" encoding="UTF-8"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<sheets><sheet name="Capa" sheetId="1" r:id="rId1"/><sheet name="Servicos" sheetId="2" r:id="rId2"/></sheets>
</workbook>"""

XML_RELACOES = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="worksheet" Target="worksheets/sheet1.xml"/>
<Relationship Id="rId2" Type="worksheet" Target="/xl/worksheets/sheet2.xml"/>
</Relationships>"""

XML_STRINGS = """<?xml version="1.0" encoding="UTF-8"?>
<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<si><t>Nome</t></si><si><t>Preço</t></si><si><r><t>Manutenção </t></r><r><t>Elétrica</t></r></si>
</sst>"""

XML_ABA_CAPA = """<?xml version="1.0" encoding="UTF-8"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>
<row r="1"><c r="A1" t="inlineStr"><is><t>capa</t></is></c></row>
</sheetData></worksheet>"""

XML_ABA_SERVICOS = """<?xml version="1.0" encoding="UTF-8"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>
<row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1" t="s"><v>1</v></c></row>
<row r="2"><c r="A2" t="s"><v>2</v></c><c r="C2"><v>1800.5</v></c></row>
<row r="4"><c r="A4" t="inlineStr"><is><t>Outro</t></is></c><c r="C4"><v>15.0</v></c></row>
</sheetData></worksheet>"""


class TesteCsv(unittest.TestCase):
    def setUp(self):
        self.diretorio = tempfile.TemporaryDirectory()
        self.base = Path(self.diretorio.name)

    def tearDown(self):
        self.diretorio.cleanup()

    def escrever(self, nome: str, conteudo: bytes) -> Path:
        caminho = self.base / nome
        caminho.write_bytes(conteudo)
        return caminho

    def test_virgula_aspas_e_utf8_crlf(self):
        conteudo = 'Produto,Descrição,Preço\r\nRevisão Técnica,"Limpa, protege","R$ 1.800,00"\r\n,,\r\nOutro,Texto,\r\n'
        tabela = ler_planilha(self.escrever("a.csv", conteudo.encode("utf-8")))
        self.assertEqual(tabela.cabecalhos, ["Produto", "Descrição", "Preço"])
        self.assertEqual(len(tabela.linhas), 2)
        numero, linha = tabela.linhas[0]
        self.assertEqual(numero, 2)
        self.assertEqual(linha, {"Produto": "Revisão Técnica", "Descrição": "Limpa, protege", "Preço": "R$ 1.800,00"})
        self.assertEqual(tabela.linhas[1][0], 4)

    def test_ponto_e_virgula_cp1252(self):
        conteudo = "nome;descrição\nCabo;Conexão estável\n".encode("cp1252")
        tabela = ler_planilha(self.escrever("b.csv", conteudo))
        self.assertEqual(tabela.linhas[0][1], {"nome": "Cabo", "descrição": "Conexão estável"})

    def test_bom_utf8(self):
        tabela = ler_planilha(self.escrever("c.csv", "﻿nome\nItem\n".encode("utf-8")))
        self.assertEqual(tabela.cabecalhos, ["nome"])

    def test_cabecalho_repetido(self):
        with self.assertRaises(ErroPlanilha):
            ler_planilha(self.escrever("d.csv", b"nome,nome\na,b\n"))

    def test_extensao_nao_suportada(self):
        with self.assertRaises(ErroPlanilha):
            ler_planilha(self.escrever("e.ods", b"x"))

    def test_arquivo_inexistente(self):
        with self.assertRaises(ErroPlanilha):
            ler_planilha(self.base / "nao_existe.csv")


class TesteXlsx(unittest.TestCase):
    def setUp(self):
        self.diretorio = tempfile.TemporaryDirectory()
        self.caminho = Path(self.diretorio.name) / "planilha.xlsx"
        with zipfile.ZipFile(self.caminho, "w") as pacote:
            pacote.writestr("xl/workbook.xml", XML_WORKBOOK)
            pacote.writestr("xl/_rels/workbook.xml.rels", XML_RELACOES)
            pacote.writestr("xl/sharedStrings.xml", XML_STRINGS)
            pacote.writestr("xl/worksheets/sheet1.xml", XML_ABA_CAPA)
            pacote.writestr("xl/worksheets/sheet2.xml", XML_ABA_SERVICOS)

    def tearDown(self):
        self.diretorio.cleanup()

    def test_primeira_aba_por_padrao(self):
        self.assertEqual(ler_planilha(self.caminho).cabecalhos, ["capa"])

    def test_aba_nomeada_com_strings_e_numeros(self):
        tabela = ler_planilha(self.caminho, "Servicos")
        self.assertEqual(tabela.cabecalhos, ["Nome", "Preço"])
        self.assertEqual(tabela.linhas[0], (2, {"Nome": "Manutenção Elétrica", "Preço": "1800,5"}))
        self.assertEqual(tabela.linhas[1], (4, {"Nome": "Outro", "Preço": "15"}))

    def test_aba_inexistente(self):
        with self.assertRaises(ErroPlanilha) as contexto:
            ler_planilha(self.caminho, "Nada")
        self.assertIn("Servicos", str(contexto.exception))

    def test_arquivo_corrompido(self):
        self.caminho.write_bytes(b"nao e zip")
        with self.assertRaises(ErroPlanilha):
            ler_planilha(self.caminho)

    def test_indice_coluna(self):
        self.assertEqual(indice_coluna("A1"), 0)
        self.assertEqual(indice_coluna("Z9"), 25)
        self.assertEqual(indice_coluna("AB3"), 27)


if __name__ == "__main__":
    unittest.main()
