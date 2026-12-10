import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable

URL_BASE = "https://graph.facebook.com"
STATUS_TERMINAIS = frozenset({"finished", "error", "failed", "canceled", "cancelled"})
CODIGOS_RETENTAVEIS = frozenset({429, 500, 502, 503, 504})


class RecusarRedirecionamento(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, requisicao, resposta, codigo, mensagem, cabecalhos, nova_url):
        return None


ABRIDOR_SEM_REDIRECIONAMENTO = urllib.request.build_opener(RecusarRedirecionamento)


class ErroApiMeta(Exception):
    def __init__(self, mensagem: str, status: int | None = None):
        super().__init__(mensagem)
        self.status = status


class ErroValidacaoLote(ErroApiMeta):
    def __init__(self, validacao: list[dict]):
        super().__init__("Lote recusado na validacao; nenhum item foi ingerido")
        self.validacao = validacao


def extrair_mensagem_erro(bruto: bytes) -> str:
    try:
        erro = json.loads(bruto.decode("utf-8"))["error"]
        return f"{erro.get('message', '')} (code={erro.get('code')}, subcode={erro.get('error_subcode')})"
    except (ValueError, KeyError, TypeError, AttributeError):
        return bruto.decode("utf-8", "replace")[:500]


class ClienteMeta:
    def __init__(
        self,
        versao_api: str,
        token: str,
        catalogo_id: str,
        tentativas: int = 3,
        tempo_limite_http: float = 60.0,
        abrir_url: Callable = ABRIDOR_SEM_REDIRECIONAMENTO.open,
        dormir: Callable[[float], None] = time.sleep,
        relogio: Callable[[], float] = time.monotonic,
    ):
        self.versao_api = versao_api
        self.catalogo_id = catalogo_id
        self.tentativas = tentativas
        self.tempo_limite_http = tempo_limite_http
        self._token = token
        self._abrir_url = abrir_url
        self._dormir = dormir
        self._relogio = relogio

    def montar_url(self, caminho: str, parametros: dict | None = None) -> str:
        url = f"{URL_BASE}/{self.versao_api}/{caminho}"
        return f"{url}?{urllib.parse.urlencode(parametros)}" if parametros else url

    def requisitar(self, metodo: str, url: str, formulario: dict[str, str] | None = None) -> dict:
        if not url.startswith(f"{URL_BASE}/"):
            raise ErroApiMeta(f"URL fora da Graph API recusada: {url.split('?', 1)[0]}")
        dados = urllib.parse.urlencode(formulario).encode("utf-8") if formulario is not None else None
        cabecalhos = {"Authorization": f"Bearer {self._token}"}
        if dados is not None:
            cabecalhos["Content-Type"] = "application/x-www-form-urlencoded"
        for tentativa in range(1, self.tentativas + 1):
            requisicao = urllib.request.Request(url, data=dados, headers=cabecalhos, method=metodo)
            try:
                with self._abrir_url(requisicao, timeout=self.tempo_limite_http) as resposta:
                    return json.loads(resposta.read().decode("utf-8") or "{}")
            except urllib.error.HTTPError as erro:
                mensagem = extrair_mensagem_erro(erro.read())
                if erro.code not in CODIGOS_RETENTAVEIS or tentativa == self.tentativas:
                    raise ErroApiMeta(f"HTTP {erro.code}: {mensagem}", erro.code) from None
            except (urllib.error.URLError, TimeoutError) as erro:
                if tentativa == self.tentativas:
                    raise ErroApiMeta(f"Falha de conexao: {getattr(erro, 'reason', erro)}") from None
            self._dormir(2**tentativa)
        raise ErroApiMeta("Tentativas esgotadas")

    def listar_produtos(self, campos: Iterable[str]) -> list[dict]:
        url = self.montar_url(f"{self.catalogo_id}/products", {"fields": ",".join(campos), "limit": 100})
        produtos: list[dict] = []
        while url:
            resposta = self.requisitar("GET", url)
            produtos.extend(resposta.get("data", []))
            url = resposta.get("paging", {}).get("next")
        return produtos

    def enviar_lote(self, requisicoes: list[dict], tipo_item: str = "PRODUCT_ITEM") -> tuple[str, list[dict]]:
        url = self.montar_url(f"{self.catalogo_id}/items_batch")
        formulario = {"item_type": tipo_item, "requests": json.dumps(requisicoes, ensure_ascii=False)}
        resposta = self.requisitar("POST", url, formulario)
        validacao = resposta.get("validation_status") or []
        handles = resposta.get("handles") or []
        if not handles:
            raise ErroValidacaoLote(validacao)
        return handles[0], validacao

    def consultar_status(self, handle: str) -> dict:
        url = self.montar_url(f"{self.catalogo_id}/check_batch_request_status", {"handle": handle, "load_ids_of_invalid_requests": "true"})
        resposta = self.requisitar("GET", url)
        dados = resposta.get("data")
        if isinstance(dados, list):
            return dados[0] if dados else {}
        return resposta

    def aguardar_lote(self, handle: str, intervalo: float, tempo_limite: float) -> dict:
        inicio = self._relogio()
        while True:
            self._dormir(intervalo)
            status = self.consultar_status(handle)
            if str(status.get("status", "")).lower() in STATUS_TERMINAIS:
                return status
            if self._relogio() - inicio >= tempo_limite:
                return {**status, "tempo_esgotado": True}
