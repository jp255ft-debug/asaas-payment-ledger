# asaas-payment-ledger

[![CI](https://github.com/jp255ft-debug/asaas-payment-ledger/actions/workflows/ci.yml/badge.svg)](https://github.com/jp255ft-debug/asaas-payment-ledger/actions/workflows/ci.yml) ![License: MIT](https://img.shields.io/badge/license-MIT-green)

Ledger de pagamentos Pix sobre o **Asaas Sandbox (API v3)**: recebe webhooks *at-least-once*, grava cada evento bruto de forma idempotente, lança **partidas dobradas em centavos inteiros** e reconcilia ativamente o que o webhook deixou passar.

> Python 3.12 100% **síncrono** (FastAPI `def`, SQLAlchemy 2.x, `psycopg` v3, `httpx` síncrono). Nenhum `async def` em rota/serviço/repositório, nenhum `float` em dinheiro, nenhum segredo em código ou log.

## O problema que o projeto resolve

Webhooks do Asaas chegam **at-least-once** (duplicados, fora de ordem, atrasados) e o objeto `payment` traz `value` e `netValue` como decimais em reais (`19.99`). Um sistema ingênuo:

- duplica créditos quando o mesmo `evt_...` chega 10 vezes;
- perde dinheiro com `int(19.99 * 100) == 1998`;
- confunde `PAYMENT_CONFIRMED` (receita reconhecida, dinheiro **não** disponível) com `PAYMENT_RECEIVED` (liquidação efetiva, com tarifa);
- não percebe um pagamento pago no painel que nunca virou webhook.

O ledger resolve os quatro pontos: `UNIQUE(event_id)` + `ON CONFLICT DO NOTHING`, `Decimal` com `ROUND_HALF_UP`, contas contábeis separadas para recebível/caixa/tarifa/receita e uma conciliação ativa (`POST /reconcile`) que varre `GET /v3/payments`.

## Arquitetura

| Camada | Onde | Responsabilidade |
|---|---|---|
| HTTP | `app/api/*` | valida entrada, chama serviço, devolve resposta — sem SQL e sem regra de negócio |
| Serviços | `app/services/*` | `charge_service`, `webhook_service`, `payment_service`, `reconcile_service`, `ledger_rules` (puro), `asaas_client` (httpx) |
| Dados | `app/repositories/payment_repo.py` | **único** arquivo com `Session`/SQL; `commit()` fica no serviço |
| Dinheiro | `app/schemas/payment_schemas.py` | **única** casa da conversão reais ↔ centavos (`Decimal`, `ROUND_HALF_UP`, `float` → `TypeError`) |

```mermaid
flowchart LR
    C[Cliente / Docs / curl] -->|GET /ledger, POST /charges, POST /reconcile| H[FastAPI - rotas def]
    A[Asaas Sandbox] -->|POST /webhooks/asaas| H
    H --> S[services]
    S --> R[ledger_rules - puro, centavos]
    S -->|POST /v3/customers, /v3/payments, pixQrCode| K[asaas_client - httpx sincrono]
    K -->|GET /v3/payments| A
    S --> P[payment_repo - unico com Session]
    P --> D[(PostgreSQL: charges, webhook_events, ledger_entries, reconciliation_logs)]
```

### Tabelas

- `charges` — espelho local da cobrança (`asaas_payment_id` único, `amount_cents`/`net_amount_cents` em `BIGINT`).
- `webhook_events` — JSON bruto do webhook; `event_id` **UNIQUE** é a chave de idempotência; `processed_at` nulo = pendente para a conciliação.
- `ledger_entries` — partidas dobradas **append-only** (`entry_type` ∈ `recognition`/`settlement`/`refund`), com índice único parcial `uq_ledger_charge_entry_account`.
- `reconciliation_logs` — resultado de cada conciliação/divergência (`details` JSONB).

## Plano de contas (valores em centavos)

Seja `A = payment.value` e `N = payment.netValue` (convertidos de `"19.99"` para `1999` e `"18.89"` para `1889`).

| Evento | Débito | Crédito | Efeito |
|---|---|---|---|
| `PAYMENT_CONFIRMED` | `asaas_receivable` A | `revenue` A | receita reconhecida, caixa ainda não disponível |
| `PAYMENT_RECEIVED` | `cash_available` N + `fee_expense` A−N | `asaas_receivable` A | liquidação; cria o par de reconhecimento se o `CONFIRMED` não veio |
| `PAYMENT_REFUNDED` (liquidado) | `revenue` A | `cash_available` A | a tarifa `fee_expense` permanece (custo do Asaas) |
| `PAYMENT_REFUNDED` (só confirmado) | `revenue` A | `asaas_receivable` A | cancela o recebível, não mexe no caixa |
| `PAYMENT_REFUNDED` (órfão) | — | — | não lança; `process_error = refund_orphan` + log de divergência |
| qualquer outro evento | — | — | marca `processed_at`, sem lançamento |

Cada evento fecha **exatamente em 0** (`débitos + créditos com sinal`) e `GET /ledger` expõe `summary.balance_cents` para provar isso a qualquer momento.

## Endpoints

| Método | Rota | Descrição |
|---|---|---|
| `GET` | `/health` | `SELECT 1` no banco (`200` ou `503`) |
| `POST` | `/charges` | cria cliente + cobrança Pix no Asaas e espelha em `charges` (`201`) |
| `GET` | `/charges?limit&offset` | lista cobranças locais |
| `POST` | `/webhooks/asaas` | header `asaas-access-token` (comparado com `hmac.compare_digest`) → grava evento bruto e responde `200` rápido |
| `GET` | `/ledger?limit` | lançamentos + resumo global (deve fechar em `0`) |
| `POST` | `/reconcile` | reprocessa pendentes + varre `RECEIVED`/`CONFIRMED` no Asaas + grava log |

## Quickstart

Pré-requisitos: Docker Desktop e `git` (opcionalmente WSL/Git Bash para o `make`). Duplique `.env.example` para `.env` e preencha `ASAAS_API_KEY` (chave do **Sandbox**) e `ASAAS_WEBHOOK_TOKEN` (um token aleatório qualquer) fora do chat e do commit.

```bash
# WSL / Git Bash
cp .env.example .env
make up
curl -s http://localhost:8000/health     # {"status":"ok","database":"connected"}
make test
```

```powershell
# Windows / PowerShell (em C:\Source\Repos\asaas-payment-ledger)
Copy-Item .env.example .env
docker compose up -d --build
Invoke-RestMethod http://localhost:8000/health
docker compose exec api python -m pytest
```

Documentação interativa: <http://localhost:8000/docs>.

## Demo ao vivo (dados fictícios)

Fluxo de exemplo com um pagamento fictício de R$ 19,99 (tarifa 1,10 → líquido 18,89) e CPF fictício de teste `12345678909`. As saídas são ilustrativas e os ids mudam a cada execução.

1. Criar a cobrança Pix:

```bash
curl -s -X POST http://localhost:8000/charges -H "Content-Type: application/json" -d '{
  "customer": {"name": "Cliente Demo", "cpf_cnpj": "12345678909"},
  "amount_cents": 1999, "description": "Pedido demo", "due_date": "2026-12-31"
}'
```

→ `201 Created` com `asaas_payment_id: "pay_demo0001"` e o QR Code Pix.

2. Entregar 10 vezes o mesmo webhook (como o Asaas faz):

```bash
docker compose exec api python scripts/simulate_webhook.py --times 10
```

→ `10 disparos, 10 HTTP 200, 0 falhas` (1 `duplicate:false`, 9 `duplicate:true`) e **1** linha em `webhook_events`.

3. Conferir o ledger:

```bash
curl -s http://localhost:8000/ledger
```

→ `summary.balance_cents: 0` (ex.: em um lote ilustrativo com 56 lançamentos, `total_debit_cents == total_credit_cents == 57983`); cada pagamento liquidado rende 5 lançamentos: 2 de `recognition` + 3 de `settlement`.

4. Conciliar um pagamento marcado como pago no painel do Sandbox sem webhook:

```bash
curl -s -X POST http://localhost:8000/reconcile
```

→ `{"checked_count": 1, "recovered_count": 1, "pending_processed": 0, "pending_errors": 0, "divergences": [], "log_id": 1}`; repetir devolve `recovered_count: 0` e não duplica nada.

5. Ver as partidas por conta:

```bash
docker compose exec db psql -U asaas -d asaas_ledger \
  -c "SELECT account, direction, sum(amount_cents) FROM ledger_entries GROUP BY 1,2 ORDER BY 1,2;"
```

## Testes

```bash
make test                                   # WSL / Git Bash
docker compose exec api python -m pytest    # PowerShell (e equivalente ao alvo make test)
```

- **61 testes** (`pytest` + `respx`), 0 skipped, 0 warnings.
- **Isolamento total**: banco `asaas_ledger_test` criado automaticamente na mesma instância Postgres (via `CREATE DATABASE` em conexão `AUTOCOMMIT`); o banco de desenvolvimento nunca é tocado; `TRUNCATE ... RESTART IDENTITY CASCADE` antes de cada teste.
- **Zero rede real**: `respx.mock(assert_all_mocked=True)` intercepta todo `httpx`; só o `TestClient` (host `testserver`) tem `pass_through`.
- **Zero `float`**: `tests/factories.py::json_com_decimais` serializa `Decimal` como número literal no JSON de entrada.
- Arquivos: `tests/conftest.py` (fixtures), `tests/factories.py` (payloads e helpers), `test_money_and_contract.py`, `test_idempotency.py`, `test_ledger_balance.py`, `test_refunds.py`, `test_reconciliation.py`, `test_pix_brcode.py` (BR Code: TLV, CRC16, txid).

## Troubleshooting

| Sintoma | Causa provável | Correção |
|---|---|---|
| `make` não existe no PowerShell | Windows sem GNU make | use os comandos diretos (`docker compose ...`) |
| `docker` falha dentro do WSL | WSL Integration desligada | Docker Desktop → Settings → Resources → WSL Integration, ou rode no PowerShell |
| `401` em `POST /webhooks/asaas` | `asaas-access-token` ausente/diferente do `.env` | copie o valor de `ASAAS_WEBHOOK_TOKEN` (sem prefixo `Bearer`) |
| Chave do Asaas (`$aact_...`) chega vazia no container | Docker Compose interpola `$...` sem aspas no `.env` | envolva o valor em aspas simples: `ASAAS_API_KEY='$aact_...'` |
| `422` em `POST /charges` | `amount_cents` não é inteiro estrito | envie `1999` (não `1999.5`, não `"1999"`) |
| `503` em `/health` | Postgres desligado ou porta errada | `docker compose ps`; o host publica o banco na porta `5434` |
| `pytest` reclama de módulo `respx` | imagem antiga (sem `.[dev]`) | `docker compose up -d --build api` |
| Webhook real nunca chega | o Asaas não enxerga `localhost` | `cloudflared tunnel --url http://localhost:8000` e cadastre a URL pública no painel |

## Limitações e LGPD

- **Estorno parcial** não é detectável com os campos de `payment` previstos na spec: `PAYMENT_REFUNDED` é tratado como estorno total.
- **BR Code do QR**: o QR é gerado pelo Asaas; o projeto lê o `payload` (Pix Copia e Cola) e valida TLV/CRC16/txid conforme o Manual de Padrões para Iniciação do Pix v2.11.0 (BCB), mas **não persiste** o `txid` (`charges` não tem coluna) nem resolve a URL do QR dinâmico (o payload JSON do arranjo Pix não é endpoint do Asaas). BR Code inválido não derruba a cobrança: gera warning e `txid: null`.
- **Escopo do arranjo Pix**: Pix Automático, cobrança com vencimento (`cobv`), devolução parcial, Pix Saque/Troco e split tributário não têm endpoint em `docs/asaas-spec.md` e estão fora da V1.
- Rotas internas (`/charges`, `/ledger`, `/reconcile`) não têm autenticação: são operacionais, para rede local/privada. O webhook é protegido por token comparado em tempo constante.
- **LGPD**: o projeto não coleta e-mail nem telefone; o documento (`cpf_cnpj`) é enviado ao Asaas como `cpfCnpj`/`externalReference` (exigência do Sandbox) e **não é gravado** em nenhuma tabela local — `charges` guarda apenas ids do Asaas, valores em centavos e metadados da cobrança. Logs nunca imprimem segredos nem payloads de documentos.
- V1 sem Alembic (por regra): o schema nasce de `Base.metadata.create_all` + `CREATE UNIQUE INDEX IF NOT EXISTS` no startup.
- Dados de demonstração neste README são fictícios; nenhum segredo, CPF ou e-mail real está no repositório (`.env` é ignorado por `.gitignore`, `.clineignore` e `.dockerignore`).

## Roadmap curto

- Estorno parcial consultando `GET /v3/payments/{id}` (checar campos na spec antes de implementar).
- Persistir o `txid` do BR Code em `charges` (coluna idempotente no `init_db()`, sem Alembic) e expor `GET /charges/{id}/pix-qr-code` (Fase 8 em `docs/BUILD_PLAN.md`).
- Autenticação de serviço a serviço nas rotas internas.
- Agendador externo chamando o mesmo `reconcile_service.run()` periodicamente.
- Exportação dos lançamentos para BI (CSV/Parquet).

## Governança do projeto

O repositório segue o padrão aberto [`AGENTS.md`](AGENTS.md) (regras de arquitetura, segurança e validação lidas nativamente por agentes de código) e a engenharia orientada a especificação registrada em `docs/asaas-spec.md` (contrato da API Asaas v3 utilizado) e `docs/BUILD_PLAN.md` (fases, critérios de aceite e decisões): cada fase só é marcada como concluída após validação real e registrada no histórico do plano.

## Licença

MIT — veja [LICENSE](LICENSE).

