# AGENTS.md

Guia para agentes de código (Cline, Codex, Claude Code, Cursor etc.) que trabalham neste repositório.
Padrão aberto [agents.md](https://agents.md). Em conflito entre um pedido e uma regra daqui, a regra vence.

## 1. Visão geral e arquitetura

Ledger de pagamentos Pix sobre o **Asaas Sandbox (API v3)**: webhooks *at-least-once* viram eventos idempotentes, lançados em partidas dobradas (centavos inteiros) e conferidos por conciliação ativa.

| Camada | Onde | Regra |
|---|---|---|
| HTTP | `app/api/*` | valida entrada, chama serviço, devolve resposta; **sem SQL e sem regra de negócio** |
| Serviços | `app/services/*` | regras de negócio e orquestração; transação (`commit()`/`rollback()`) fica aqui |
| Dados | `app/repositories/payment_repo.py` | **único** arquivo com `Session`/SQL |
| Dinheiro | `app/schemas/payment_schemas.py` | **única** conversão reais ↔ centavos |
| Config | `app/core/config.py` | **única** fonte de variáveis de ambiente e segredos |

- `app/models/tables.py`: 4 tabelas — `charges`, `webhook_events`, `ledger_entries`, `reconciliation_logs`.
- Identificadores (tabelas, colunas, funções, JSON) em inglês; docstrings, comentários e mensagens em pt-BR.
- Código com no máximo 250 linhas por arquivo; tipagem nas funções públicas; zero `print()` (use `logging`).

## 2. Invariantes financeiros e técnicos

- **Python 3.12 100% síncrono**: FastAPI `def`, SQLAlchemy 2.x, `psycopg` v3, `httpx` síncrono. Proibido `async def`, `await`, `asyncio`, `asyncpg`, `BackgroundTasks`, Redis, Celery, worker separado e Alembic.
- **Dinheiro nunca é `float`**: só `int` de centavos (`BIGINT` no banco) e `Decimal` com `ROUND_HALF_UP`; `19.99` → `1999` (`int(float * 100)` gera `1998` e é proibido).
- **Ledger append-only**: nunca `UPDATE`/`DELETE` em `ledger_entries`; a soma dos lançamentos de cada evento fecha exatamente em `0` (`GET /ledger` expõe `balance_cents = 0`).
- **Idempotência**: `webhook_events.event_id` é `UNIQUE` (duplicata → ignora e responde `200`); `uq_ledger_charge_entry_account` impede lançamento duplicado por cobrança/tipo/conta.
- **Webhook**: header `asaas-access-token` comparado com `hmac.compare_digest` (ausente/errado → `401`); persiste o JSON bruto e responde `200` sem chamada externa.
- **Asaas Sandbox**: base `https://api-sandbox.asaas.com/v3`; `access_token` sem prefixo `Bearer`; `GET` nunca envia body; `PAYMENT_CONFIRMED` ≠ `PAYMENT_RECEIVED`; nenhum campo, rota ou evento fora de `docs/asaas-spec.md`.
- **BR Code (QR Pix)**: o `payload` do Asaas é o Pix Copia e Cola (EMV-QRCPS); validar com `app/services/pix_brcode.py` (TLV, GUI `br.gov.bcb.pix`, CRC16-CCITT, txid) e **nunca** derrubar a cobrança por BR Code inválido (só warning e `txid: null`). O manual do BCB não cria endpoints novos: o teto continua sendo `docs/asaas-spec.md`.

## 3. Comandos de execução e testes

```bash
docker compose up -d --build                 # Postgres 16 + API (exige .env local; veja .env.example)
docker compose exec api python -m pytest     # suíte completa (61 testes)
make test                                    # alias WSL/Git Bash do comando acima
python -m py_compile app/**/*.py             # checagem rápida de sintaxe
```

- Testes isolados: banco `asaas_ledger_test` (criado automaticamente), `TRUNCATE ... RESTART IDENTITY CASCADE` por teste, HTTP do Asaas sempre mockado com `respx`.
- Antes de qualquer commit: rodar a suíte e confirmar **61 passed**, 0 warnings.

## 4. Documentação de referência

- `docs/asaas-spec.md` — contrato oficial da API v3 do Asaas usado aqui (todo endpoint, campo ou evento precisa existir lá).
- `docs/BUILD_PLAN.md` — fases, critérios de aceite e histórico de validação.
- `README.md` — arquitetura, plano de contas, demo, troubleshooting e LGPD.
- Manual de Padrões para Iniciação do Pix v2.11.0 (BCB) — base normativa do BR Code (`payload` do QR); não é redistribuído no repositório.

## 5. Limites e segurança (Sempre / Nunca)

**Sempre**
- Rodar a suíte de 61 testes (e `py_compile`) e registrar a saída real antes de qualquer commit.
- Manter `app/core/config.py` falhando na importação se faltar variável obrigatória.

**Nunca**
- Ler, logar, imprimir ou commitar `.env` (no repositório existe só `.env.example`); nem expor CPF/CNPJ, chaves ou tokens reais em código, log, teste ou resposta HTTP.
- Alterar o banco de desenvolvimento (`asaas_ledger`) a partir dos testes; os testes usam só `asaas_ledger_test`.
- Usar `float` em valor monetário em qualquer camada (JSON, schema, serviço, modelo, banco, teste).
- Inventar endpoint, campo ou evento fora de `docs/asaas-spec.md`.
