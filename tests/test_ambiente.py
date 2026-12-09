import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from catalogo_meta.ambiente import ErroConfiguracao, carregar_env, interpretar_env, ler_configuracao


class TesteInterpretarEnv(unittest.TestCase):
    def test_aspas_comentarios_e_export(self):
        texto = '# comentario\nA="valor com espaco"\nexport B=simples\nC=\'x=y\'\n\nD=sem_aspas # nota\nINVALIDA\n'
        self.assertEqual(
            interpretar_env(texto),
            {"A": "valor com espaco", "B": "simples", "C": "x=y", "D": "sem_aspas"},
        )


class TesteCarregarEnv(unittest.TestCase):
    def test_variavel_do_sistema_tem_prioridade(self):
        with tempfile.TemporaryDirectory() as diretorio:
            caminho = Path(diretorio) / ".env"
            caminho.write_text("META_CATALOG_ID=arquivo\nMETA_API_VERSION=v1\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"META_CATALOG_ID": "sistema"}, clear=True):
                carregar_env(caminho)
                self.assertEqual(os.environ["META_CATALOG_ID"], "sistema")
                self.assertEqual(os.environ["META_API_VERSION"], "v1")

    def test_arquivo_inexistente_e_ignorado(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            carregar_env(Path("inexistente.env"))
            self.assertEqual(dict(os.environ), {})


class TesteLerConfiguracao(unittest.TestCase):
    def test_credenciais_ausentes(self):
        with mock.patch.dict(os.environ, {"META_API_VERSION": "v21.0"}, clear=True):
            with self.assertRaises(ErroConfiguracao) as contexto:
                ler_configuracao(exigir_credenciais=True)
            self.assertIn("META_ACCESS_TOKEN", str(contexto.exception))
            self.assertIn("META_CATALOG_ID", str(contexto.exception))

    def test_sem_exigir_credenciais(self):
        with mock.patch.dict(os.environ, {"DEFAULT_IMAGE_URL": " https://a/b.png "}, clear=True):
            configuracao = ler_configuracao(exigir_credenciais=False)
            self.assertEqual(configuracao.imagem_padrao, "https://a/b.png")
            self.assertEqual(configuracao.token, "")


if __name__ == "__main__":
    unittest.main()
