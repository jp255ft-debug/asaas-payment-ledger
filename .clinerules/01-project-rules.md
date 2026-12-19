# 01 — Regras Invioláveis do Projeto asaas-payment-ledger

Leia estas leis antes de qualquer alteração. Em conflito entre um pedido e uma regra daqui, a regra vence.
Escopo atual, arquivos por fase e critérios de aceite: `docs/BUILD_PLAN.md`. Contrato da API Asaas: `docs/asaas-spec.md`.

## 1. Escopo e disciplina de fase

- Execute APENAS a fase indicada pelo usuário: o primeiro bloco `[ ]` de `docs/BUILD_PLAN.md`.
- Só crie/altere os arquivos listados naquela fase. Arquivo fora da lista = fora de escopo: pare e pergunte.
- Ao concluir e validar, marque o checkbox da fase com `[x]` por edição pontual (nunca reescreva o arquivo todo).
- Nunca avance para a fase seguinte sem autorização explícita do usuário.

## 2. Stack travada (Python síncrono, sem async)

- Python 3.12, FastAPI, SQLAlchemy 2.x **síncrono**, `psycopg` v3, Pydantic v2, `pydantic-settings`, `httpx` síncrono, `pytest`.
- PROIBIDO: `async def` em rotas/serviços/repositórios, `asyncpg`, `await`, `asyncio`, `BackgroundTasks`, Redis, Celery, worker separado, Alembic (a V1 cria tabelas com `Base.metadata.create_all`).
- Rotas FastAPI são `def` (o FastAPI já executa em threadpool). Nenhuma chamada de rede/banco com `await`.

## 3. Dinheiro: NUNCA float

- Nenhum `float` toca valor monetário em nenhuma camada: JSON, schema, serviço, modelo, banco, teste.
- Valores do Asaas (`value`, `netValue`) entram como `Decimal` (via `json.loads(..., parse_float=Decimal)` ou `Decimal(str(valor))`) e viram `int` de centavos com arredondamento financeiro:
  `int((Decimal(str(valor)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))`
- `19.99` DEVE virar `1999`. `int(float * 100)` é PROIBIDO (gera `1998`).
- A conversão reais↔centavos vive SOMENTE em `app/schemas/payment_schemas.py`. O resto do sistema usa sempre centavos (`*_cents`).
- No banco, dinheiro é `BigInteger` em centavos.

## 4. API Asaas v3 (somente Sandbox)

- Base: `https://api-sandbox.asaas.com/v3`. Nunca a URL de produção.
- Caminhos são SEMPRE em inglês: `POST /v3/customers`, `POST /v3/payments`, `GET /v3/payments`, `GET /v3/payments/{id}`, `GET /v3/payments/{id}/pixQrCode`. **`/v3/cobranças` NÃO EXISTE.**
- Headers obrigatórios em toda chamada: `access_token: <chave>` (apiKey, sem prefixo `Bearer`) e `User-Agent: asaas-payment-ledger-v1`.
- GET nunca envia body (o Asaas responde 403 se houver body em GET).
- `PAYMENT_CONFIRMED` ≠ `PAYMENT_RECEIVED`: CONFIRMED = pagamento confirmado, dinheiro ainda não disponível; RECEIVED = liquidação efetiva. O ledger distingue os dois.
- Webhook: o header `asaas-access-token` precisa ser igual a `ASAAS_WEBHOOK_TOKEN` (comparar com `hmac.compare_digest`). Ausente ou errado → `401`.
- Webhook do Asaas é *at-least-once*: o campo `id` (`evt_...`) é a chave de idempotência. Duplicata → ignora e responde `200`.
- Resposta do webhook: persistir o JSON bruto e devolver `200 OK` rápido, sem chamadas externas na mesma requisição.
- Todo campo/endpoint/evento usado precisa existir em `docs/asaas-spec.md`. É PROIBIDO inventar campo, path ou nome de evento.

## 5. Arquitetura e camadas

- `app/api/*` = HTTP puro: valida entrada, chama serviço, devolve resposta. Sem SQL e sem regra de negócio.
- `app/services/*` = regras de negócio e orquestração; não abrem conexão direta.
- `app/repositories/payment_repo.py` = ÚNICO arquivo autorizado a usar `Session`/SQL. Todo acesso ao banco passa por ele.
- `app/models/tables.py` = 4 tabelas: `charges`, `webhook_events`, `ledger_entries`, `reconciliation_logs`.
- `app/core/config.py` = única fonte de variáveis de ambiente e segredos.
- Nomes de tabelas, colunas, funções e campos JSON de nossa autoria: inglês. Docstrings, comentários e mensagens: pt-BR.

## 6. Idempotência e ledger (não negociável)

- `webhook_events.event_id` tem restrição `UNIQUE`. Violação de unique = duplicata = ignorar (não é erro 500).
- `ledger_entries` guarda partidas dobradas imutáveis: nunca `UPDATE`/`DELETE`; correção é lançamento compensatório novo.
- Para cada `webhook_event`, a soma dos lançamentos (débitos + créditos com sinal) DEVE fechar exatamente em `0`.
- Os lançamentos de um mesmo evento são gravados em uma única transação.
- 10 webhooks idênticos = 1 evento + 1 conjunto de lançamentos.

## 7. Segurança

- ZERO segredo em código, log, teste ou resposta HTTP.
- Só `app/core/config.py` lê o `.env`; ele falha na importação se faltar chave obrigatória.
- O agente NUNCA cria, edita ou imprime o `.env` real. No repositório existe apenas `.env.example`.
- `.gitignore` e `.clineignore` bloqueiam `.env` e `.env.*` (exceto `.env.example`).
- Mensagens de erro do Asaas nunca podem imprimir a API Key nem o header `access_token`.

## 8. Código, tamanho e testes

- Arquivo com **no máximo 250 linhas**; acima disso, divida em módulos menores.
- Tipagem em todas as funções públicas; Pydantic v2 para entrada/saída HTTP.
- Zero `print()`. Use `logging`.
- Testes: `pytest`, banco isolado (`asaas_ledger_test`) e HTTP do Asaas sempre mockado com `respx`. Teste nunca chama o Sandbox real nem apaga dados de desenvolvimento.

## 9. Encerramento de tarefa

1. Rodar de fato os comandos de validação da fase (WSL/`make` ou equivalente PowerShell) e colar a saída real.
2. Responder em pt-BR, em até 5 frases: o que mudou, arquivos alterados e o comando exato para o usuário validar.
3. NÃO declarar "pronto" sem ter executado o teste/comando.
4. NÃO iniciar a fase seguinte.
