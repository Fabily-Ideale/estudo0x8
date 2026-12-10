# catalogo_meta

Cadastra ou atualiza (upsert) itens em lote no catálogo da Meta (WhatsApp/Facebook) a partir de uma planilha `.csv` ou `.xlsx`, via Graph API (`items_batch`). Sem dependências: apenas Python 3.10+.

## Configuração

1. Copie `.env.example` para `.env` e preencha:
   - `META_ACCESS_TOKEN`: token de usuário do sistema com `catalog_management` (e `whatsapp_business_management` para catálogos vinculados ao WhatsApp).
   - `META_CATALOG_ID`: ID do catálogo.
   - `DEFAULT_IMAGE_URL`: imagem HTTPS (JPG/PNG, mín. 500x500) usada quando a planilha não tem coluna de imagem.
   - `DEFAULT_PRODUCT_URL` (opcional): link usado quando a planilha não tem coluna de URL. Vazio envia os itens sem link.
   - `DEFAULT_BRAND`: marca (obrigatória na Meta) usada quando a planilha não tem coluna de marca.
2. A planilha precisa de uma coluna de nome. Colunas reconhecidas automaticamente (sem diferenciar acentos/maiúsculas): `nome|servico|produto`, `descricao`, `categoria`, `imagem|image_url`, `retailer_id|codigo|sku|id`, `url|link`, `marca|brand`, `preco|preco_inicial|valor`. Veja `exemplos/servicos.csv`.

## Uso

```sh
python -m catalogo_meta enviar planilha.csv --dry-run   # mostra o JSON sem enviar
python -m catalogo_meta enviar planilha.csv             # envia e acompanha o processamento
python -m catalogo_meta excluir ID1 ID2                  # exclui itens pelo retailer_id
python -m catalogo_meta auditar                         # lista itens e status de revisão
```

Opções úteis de `enviar` (`--help` para todas):

| Opção | Efeito |
|---|---|
| `--preco planilha` | Usa o preço da planilha (padrão `zero`: todos com `0.00`) |
| `--coluna nome="Meu Cabeçalho"` | Mapeia um campo para um cabeçalho específico |
| `--prefixo-id LOJA` | Prefixo dos `retailer_id` gerados a partir do nome |
| `--ignorar "Nome do item"` | Pula um item (repetível) |
| `--pular-existentes` | Pula itens cujo nome/ID já existe no catálogo |
| `--remover-ausentes` | Após envio sem falhas, exclui do catálogo os itens fora da planilha (exceto `--ignorar`) |
| `--aba Nome` | Aba do `.xlsx` |
| `--lote 50` | Itens por requisição |

Para vários catálogos, use um arquivo por cliente: `python -m catalogo_meta --env clientes/x.env enviar ...`.

O `retailer_id` é gerado de forma determinística a partir do nome (ou da coluna de ID); reenviar a mesma planilha atualiza os itens em vez de duplicá-los. Logs de cada execução ficam em `logs/`.

## Testes

```sh
python -m unittest
```
