# Plano de Construção — asaas-payment-ledger

Roteiro de obra em 8 fases. Cada fase é um bloco fechado de arquivos; a próxima só abre quando o critério de aceite for validado com comando real no terminal.

Arquivos de controle (sempre ler os três antes de agir):

- `.clinerules/01-project-rules.md` — leis invioláveis, lidas automaticamente pelo Cline em toda conversa.
- `docs/asaas-spec.md` — contrato real da API v3 do Asaas Sandbox (anti-alucinação).
- `docs/BUILD_PLAN.md` — este roteiro, com checkboxes de estado.

## Como operar (protocolo do Cline)

1. Abrir uma tarefa limpa (**New Task**) a cada fase e pedir: *"Leia `docs/BUILD_PLAN.md`, `docs/asaas-spec.md` e `.clinerules/01-project-rules.md` e execute apenas a próxima fase marcada com `[ ]`."*
2. Antes de codar, conferir em **Plan Mode**: o plano precisa listar exatamente os arquivos da fase.
3. Ao concluir: rodar o comando de aceite, marcar `[x]` na fase e no bloco de aceite (edição pontual, nunca reescrita total), e fazer o commit `fase N: <resumo>`.
4. Se algo quebrar: colar o erro cru do terminal e pedir *"Corrija esse erro sem alterar o escopo da Fase N e sem desativar nenhuma regra do `.clinerules`."*
5. O agente **nunca** cria, edita ou imprime o `.env` real; só existe `.env.example` no repositório.

## Mapa das fases

- [x] **Fase 1** — Governança (regras, spec, build plan, `.env.example`, `.gitignore`, `.clineignore`, `.gitattributes`)
- [x] **Fase 2** — Esqueleto Docker + FastAPI + PostgreSQL (aceite Docker validado em 2026-12-18)
- [x] **Fase 3** — Banco (4 tabelas), moldes de dinheiro (`Decimal` ↔ centavos) e repositório (aceite validado em 2026-12-18)
- [x] **Fase 4** — Cliente Asaas Sandbox e rota `POST /charges` (aceite validado em 2026-12-19)
- [x] **Fase 5** — Webhooks com trava de duplicidade + simulador local (aceite validado em 2026-12-19)
- [x] **Fase 6** — Ledger (partidas dobradas) + conciliação ativa (aceite validado em 2026-12-19)
- [x] **Fase 7** — Suíte de testes automatizados + README de portfólio (aceite validado em 2026-12-19)
- [x] **Fase 8** — Conformidade BR Code (Pix Copia e Cola) e txid (aceite validado em 2026-12-22)

## Equivalência de comandos (WSL/Git Bash x Windows/PowerShell)

| Ação | WSL / Git Bash (`make`) | PowerShell (Windows, em `C:\Source\Repos\asaas-payment-ledger`) |
|---|---|---|
| Subir a stack | `make up` | `docker compose up -d --build` |
| Derrubar | `make down` | `docker compose down` |
| Logs da API | `make logs` | `docker compose logs -f api` |
| Banco interativo | `make psql` | `docker compose exec db psql -U asaas -d asaas_ledger` |
| Tabelas | (no psql) `\dt` | `docker compose exec db psql -U asaas -d asaas_ledger -c "\dt"` |
| Testes | `make test` | `docker compose exec api python -m pytest` |
| Health | `curl -s http://localhost:8000/health` | `Invoke-RestMethod http://localhost:8000/health` |
| Simular webhook | `make sim-webhook` | `docker compose exec api python scripts/simulate_webhook.py --times 10` |

Notas específicas de Windows:

- `make` pode não existir no PowerShell: usar os comandos diretos da coluna da direita a partir de `cd C:\Source\Repos\asaas-payment-ledger`.
- No PowerShell, `curl` é apelido de `Invoke-WebRequest`. Para o curl de verdade, escrever `curl.exe` — ex.: `curl.exe -s -o NUL -w "%{http_code}" http://localhost:8000/health`.
- Docker Desktop precisa estar aberto e com *Settings → Resources → WSL Integration* ligado para usar `docker`/`make` dentro do WSL.
- Porta do Postgres no host é **5434** (a 5433 já é usada pelo PostgreSQL 16 local do WSL). O `.env` precisa bater com o modo escolhido:
  - **Docker (padrão):** `DATABASE_URL=postgresql+psycopg://asaas:asaas@localhost:5434/asaas_ledger` (host); dentro do container o compose injeta `DOCKER_DATABASE_URL=...@db:5432/...`.
  - **Plano B nativo (`make dev`):** `DATABASE_URL=postgresql+psycopg://postgres:<senha>@localhost:5433/asaas_ledger`.
- Para webhook real do Asaas é obrigatório túnel HTTPS (`cloudflared tunnel --url http://localhost:8000`) — o Asaas não enxerga `localhost`. Sem túnel, usar o simulador local da Fase 5.

## Fase 1 — Governança (nenhum código Python)

- [x] `.clinerules/01-project-rules.md`
- [x] `docs/asaas-spec.md`
- [x] `docs/BUILD_PLAN.md`
- [x] `.env.example`
- [x] `.gitignore`
- [x] `.clineignore`
- [x] `.gitattributes` (`* text=auto eol=lf` — o `Makefile` e os `.py` precisam de LF para rodar no container Linux; arquivos criados no Windows saem com CRLF)
- [x] `git init -b main` + `git config --local user.name` / `user.email` do GitHub do dono do projeto — aplicado localmente: autor local configurado via `git config --local` (sem e-mail literal neste repositório; o `~/.gitconfig` do WSL tinha identidade de auditor e não podia ser usado) — commit `af27978`

Travas registradas nesta fase:

- Endpoints oficiais da API v3 são em inglês: `POST /v3/customers`, `POST /v3/payments`, `GET /v3/payments`, `GET /v3/payments/{id}`, `GET /v3/payments/{id}/pixQrCode`. **`/v3/cobranças` não existe.**
- Headers obrigatórios: `access_token` (apiKey, sem `Bearer`) e `User-Agent: asaas-payment-ledger-v1`.
- `.env` real nunca é criado pelo agente: o dono duplica `.env.example` e cola a chave do Sandbox fora do chat.

Validação (rodar e colar a saída real):

- WSL: `git check-ignore -v .env` → deve exibir a regra do `.gitignore` (prova de que o `.env` nunca será commitado).
- PowerShell: `Copy-Item .env.example .env` e depois `git check-ignore -v .env`.
- `git status --short` mostra só os arquivos de governança (e nenhum segredo).

## Fase 2 — Esqueleto Docker + FastAPI + PostgreSQL

Arquivos: `Dockerfile`, `docker-compose.yml`, `pyproject.toml`, `Makefile`, `app/__init__.py`, `app/core/__init__.py`, `app/core/config.py`, `app/core/database.py`, `app/main.py` (+ `.dockerignore`, exceção aprovada: impede que `.env`/`.git` entrem no contexto de build).

Detalhes obrigatórios:

- Compose com 2 serviços: `db` (`postgres:16-alpine`, host `5434` → container `5432`, volume nomeado, healthcheck `pg_isready`) e `api` (build do `Dockerfile`, porta `8000`, `depends_on: db (service_healthy)`, `DATABASE_URL=$DOCKER_DATABASE_URL`).
- `config.py`: `pydantic-settings` lendo `.env`; campos `ASAAS_API_KEY`, `ASAAS_WEBHOOK_TOKEN`, `ASAAS_BASE_URL`, `ASAAS_USER_AGENT`, `DATABASE_URL`, `LOG_LEVEL`; falha na importação se faltar chave obrigatória.
- `database.py`: engine **síncrono** SQLAlchemy 2.x (`postgresql+psycopg://`), `SessionLocal`, dependency `get_db()`, `init_db()` chamando `Base.metadata.create_all`.
- `main.py`: `FastAPI(title="asaas-payment-ledger")`; `init_db()` no startup; `GET /health` executa `SELECT 1` e responde `{"status":"ok","database":"connected"}` (ou HTTP 503 com `{"status":"error","database":"disconnected"}`).
- `Makefile` (`.RECIPEPREFIX := >`): alvos `up`, `down`, `logs`, `psql`, `dev` (uvicorn nativo em plano B), `test`, `sim-webhook`.
- `pyproject.toml`: `requires-python >=3.12`; deps `fastapi`, `uvicorn[standard]`, `sqlalchemy>=2`, `psycopg[binary]`, `pydantic>=2`, `pydantic-settings`, `httpx`, `python-dotenv`; dev: `pytest`, `respx`, `ruff`.

Aceite:

- [x] `make up` (ou `docker compose up -d --build`) sobe os 2 serviços sem erro. *(2026-12-18: `db` Up healthy em `0.0.0.0:5434->5432/tcp`, `api` Up em `0.0.0.0:8000->8000/tcp`)*
- [x] `http://localhost:8000/docs` abre no navegador sem erro. *(HTTP 200 na stack Docker)*
- [x] `GET /health` devolve `{"status":"ok","database":"connected"}`. *(HTTP 200 na stack Docker; 503 `{"status":"error","database":"disconnected"}` validado ao derrubar o banco)*
- [x] `make down` (ou `docker compose down`) derruba tudo limpo. *(2026-12-18: containers `db`/`api` e a rede `asaas-payment-ledger_default` removidos; `docker compose ps` vazio; `up -d` seguinte volta healthy)*

> Nota de ambiente (2026-12-18): o `docker` dentro do WSL não enxerga o socket (WSL Integration desligada); a partir do WSL os comandos foram rodados como `"/mnt/c/Program Files/Docker/Docker/resources/bin/docker.exe" compose ...`. No PowerShell, `docker compose ...` funciona direto.

Validação feita sem Docker (2026-12-18): `py_compile` OK; YAML/TOML parseiam; `make -n` imprime os comandos certos; `pip install .` num venv temporário instalou `asaas-payment-ledger==0.1.0` com fastapi 0.168.3 / sqlalchemy 2.1.10 / psycopg 3.3.10; `import app.core.config` falha sem as chaves; recusa `ASAAS_BASE_URL` de produção e `LOG_LEVEL` inválido; log de startup sem segredo (`***`).

## Fase 3 — Banco (4 tabelas), moldes de dinheiro e repositório

Arquivos: `app/models/__init__.py`, `app/models/tables.py`, `app/schemas/__init__.py`, `app/schemas/payment_schemas.py`, `app/repositories/__init__.py`, `app/repositories/payment_repo.py`.

Tabelas (todas com `id` inteiro PK e timestamps):

- `charges`: `asaas_payment_id` (único), `asaas_customer_id`, `billing_type`, `amount_cents` (BIGINT), `net_amount_cents` (BIGINT, nulo até liquidar), `status`, `due_date`, `external_reference`, `description`.
- `webhook_events`: `event_id` (**UNIQUE**), `event_type`, `payment_id`, `raw_payload` (JSONB), `received_at`, `processed_at` (nulo = pendente), `process_error`.
- `ledger_entries`: `webhook_event_id` (FK), `charge_id` (FK, nulo quando não houver), `entry_type`, `account`, `direction` (`debit`/`credit`), `amount_cents` (BIGINT), `created_at`. **UNIQUE(`webhook_event_id`, `entry_type`, `account`)**. Sem update/delete.
- `reconciliation_logs`: `started_at`, `finished_at`, `checked_count`, `recovered_count`, `details` (JSONB).

`payment_schemas.py` (única casa da conversão):

- `reais_para_centavos(valor: Decimal | str | int) -> int` usando `Decimal(str(valor)) * 100` com `ROUND_HALF_UP`; se receber `float`, levantar `TypeError` (zero `float`).
- `centavos_para_reais_str(centavos: int) -> str` (ex.: `1999` → `"19.99"`).
- Schemas Pydantic v2 de entrada/saída HTTP (usar `amount_cents: int` na API).

`payment_repo.py`: único arquivo que usa `Session`; funções para criar/obter cobrança, inserir evento de webhook ignorando duplicata (`ON CONFLICT (event_id) DO NOTHING`), listar eventos pendentes, inserir lançamentos do ledger, somar lançamentos, registrar conciliação.

Aceite:

- [x] `make up` (rebuild) e `\dt` mostram as 4 tabelas: `charges`, `webhook_events`, `ledger_entries`, `reconciliation_logs`.
- [x] `docker compose exec api python -c "from app.schemas.payment_schemas import reais_para_centavos; print(reais_para_centavos('19.99'))"` imprime `1999`.
- [x] `reais_para_centavos(19.99)` (float) levanta `TypeError`.

## Fase 4 — Cliente Asaas Sandbox e rota `POST /charges`

Arquivos: `app/services/__init__.py`, `app/services/asaas_client.py`, `app/api/__init__.py`, `app/api/routes_charges.py` (e registro do router em `app/main.py`).

Detalhes obrigatórios:

- `asaas_client.py`: `httpx.Client` **síncrono** com `base_url=settings.ASAAS_BASE_URL` e headers fixos `access_token` e `User-Agent`; JSON lido com `parse_float=Decimal`; métodos `create_customer`, `create_payment`, `get_payment`, `list_payments(status, limit, offset)`, `get_pix_qr_code(payment_id)`; GET sem body; erro não-2xx vira `AsaasError` sem expor a chave.
- `POST /charges`: corpo `{"customer": {"name": "...", "cpf_cnpj": "..."}, "amount_cents": 1999, "description": "...", "due_date": "YYYY-MM-DD"}`. Cria cliente em `POST /v3/customers`, cria cobrança Pix em `POST /v3/payments` (`billingType: "PIX"`, `value` em reais derivado de `amount_cents` com `Decimal`), grava em `charges` e devolve o `asaas_payment_id` (`pay_...`), status, `amount_cents` e `invoice_url`.

Aceite:

- [x] Em `http://localhost:8000/docs`, `POST /charges` com `amount_cents = 1999` devolve um `pay_...`. *(2026-12-19: HTTP 201, `id: 6`, `asaas_payment_id: pay_0_nfypc3gft70dx6`, `asaas_customer_id: cus_000010465048`, `amount_cents: 1999`, `status: PENDING`, QR Code Pix completo; `amount_cents: 1999.5` → HTTP 422 `int_type` em `["body","amount_cents"]`)*
- [x] A cobrança de R$ 19,99 aparece no painel `sandbox.asaas.com` com o mesmo ID. *(2026-12-19: `pay_0_nfypc3gft70dx6` conferido visualmente em `sandbox.asaas.com/payment/list`)*
- [x] No banco, `charges.amount_cents` = `1999`. *(2026-12-19: `psql` → `6 | pay_0_nfypc3gft70dx6 | 1999 | PENDING`)*

## Fase 5 — Webhooks com trava de duplicidade + simulador local

Arquivos: `app/api/routes_webhooks.py`, `scripts/simulate_webhook.py` (e registro do router em `app/main.py`).

Detalhes obrigatórios:

- `POST /webhooks/asaas`: valida `asaas-access-token` contra `ASAAS_WEBHOOK_TOKEN` com `hmac.compare_digest` (ausente/errado → `401`); grava o JSON bruto em `webhook_events` ignorando `event_id` repetido; responde `200 OK` (`{"received": true, "duplicate": false|true}`) sem chamadas externas na requisição.
- `scripts/simulate_webhook.py`: envia o JSON real do Asaas (`id` `evt_...`, `event`, `dateCreated`, `payment`) para `http://localhost:8000/webhooks/asaas` com o token correto; aceita `--times N` e dispara em paralelo (`ThreadPoolExecutor`); imprime o código HTTP de cada disparo.

Aceite:

- [x] Com token errado: `401 Unauthorized`.
- [x] `make sim-webhook` (10 disparos idênticos): apenas **1** linha em `webhook_events` para aquele `evt_...` (`SELECT count(*) FROM webhook_events WHERE event_id = '...';`).

## Fase 6 — Ledger (partidas dobradas) + conciliação ativa

Arquivos: `app/services/payment_service.py`, `app/services/reconcile_service.py`, `app/services/ledger_rules.py` (regras puras; contingência aprovada), `app/repositories/payment_repo.py`, `app/models/tables.py`, `app/core/database.py`, `app/api/routes_charges.py` (novas rotas `GET /ledger` e `POST /reconcile`), `app/api/routes_webhooks.py`, `app/services/webhook_service.py`, `app/main.py` e este `docs/BUILD_PLAN.md`.

Plano de contas e lançamentos (valores em centavos; `A` = `payment.value`, `N` = `payment.netValue`, `F` = `A - N`):

- `PAYMENT_CONFIRMED`: débito `asaas_receivable` A / crédito `revenue` A → soma **0** (dinheiro confirmado, ainda não disponível).
- `PAYMENT_RECEIVED`: garante que o par de reconhecimento de receita exista (cria-o se o CONFIRMED não veio) e lança a liquidação: crédito `asaas_receivable` A / débito `cash_available` N / débito `fee_expense` F → soma **0** (linhas de valor zero são omitidas).
- `PAYMENT_REFUNDED`: estorno total (parcial não é detectável com os campos da spec — limitação registrada para a Fase 7). Se a cobrança já foi liquidada (`settlement` existe): débito `revenue` A / crédito `cash_available` A → soma **0** (a `fee_expense` permanece). Se só houve confirmação (`recognition` sem `settlement`): débito `revenue` A / crédito `asaas_receivable` A → soma **0**. Se não há lançamento algum (órfão): não lança, marca `processed_at` com `process_error = "refund_orphan"` e registra divergência em `reconciliation_logs` (`details.kind = "refund_orphan"`).
- Qualquer outro evento: marca `processed_at` e não gera lançamento.
- `entry_type` ∈ {`recognition`, `settlement`, `refund`}, com índice único parcial `uq_ledger_charge_entry_account (charge_id, entry_type, account)`: no máximo 1 lançamento de cada tipo por cobrança, venha de webhook real ou de evento sintético `reconcile_...`. A `charge` do pagamento é espelhada via `ensure_charge` (`ON CONFLICT (asaas_payment_id) DO NOTHING`) quando o pagamento não nasceu em `POST /charges`.

Regras:

- `process_event(webhook_event)` é idempotente: se `processed_at` já preenchido, retorna sem fazer nada; se já existirem lançamentos do evento (unique), apenas conclui.
- `GET /ledger` devolve os lançamentos e o resumo: `total_debit_cents`, `total_credit_cents`, `balance_cents` (deve ser **0**), com totais por conta.
- `reconcile_service.run()`: (a) reprocessa `webhook_events` com `processed_at IS NULL`; (b) consulta `GET /v3/payments?status=RECEIVED` e `status=CONFIRMED` (paginado, `limit<=100`) e, para cada cobrança paga sem lançamento, grava um evento sintético em `webhook_events` com `event_id = "reconcile_<payment_id>_<status>"` (mesma trava UNIQUE) e processa pelo `payment_service`; (c) grava `reconciliation_logs` com `checked_count`, `recovered_count` e `details`.

Aceite:

- [x] `GET /ledger` após webhook simulado mostra `balance_cents = 0`.
- [x] Marcar cobrança como paga direto no painel `sandbox.asaas.com` (sem webhook) e chamar `POST /reconcile` → o sistema baixa e registra a cobrança sozinho.
- [x] Rodar `POST /reconcile` duas vezes seguidas não duplica lançamentos.

## Fase 7 — Suíte de testes automatizados

Arquivos: `tests/conftest.py`, `tests/test_idempotency.py`, `tests/test_ledger_balance.py`, `tests/test_reconciliation.py`; extras aprovados em 2026-12-19 para manter todo arquivo ≤ 250 linhas: `tests/factories.py` (payloads/helpers puros), `tests/test_money_and_contract.py`, `tests/test_refunds.py`, além de `README.md`, `Dockerfile` (`COPY tests ./tests` + `pip install ".[dev]"`), `.dockerignore` (remove `tests`), `Makefile` (`test` → `docker compose exec -T api python -m pytest`) e `pyproject.toml` (`httpx2` no extra `dev`: starlette ≥ 1.11 usa `httpx2` no `TestClient` e sem ele emite `StarletteDeprecationWarning`). Zero alteração em `app/`, `.env` e `.env.example`.

Detalhes obrigatórios:

- `conftest.py`: usa `TEST_DATABASE_URL` (banco `asaas_ledger_test`, nunca o de desenvolvimento); cria/destrói o schema a cada sessão e limpa tabelas entre testes; `TestClient` do FastAPI com `get_db` sobrescrito; helper para montar payload de webhook do Asaas.
- `test_idempotency.py`: 10 POSTs idênticos com o mesmo `evt_...` → 1 linha em `webhook_events`, 1 conjunto de lançamentos no ledger, nenhum crédito duplicado.
- `test_ledger_balance.py`: para `19.99` → `1999` (e rejeição de `float`); após CONFIRMED e RECEIVED, soma de débitos + créditos = `0` e o líquido em `cash_available` = `netValue` - tarifa corretamente.
- `test_reconciliation.py`: cobrança paga no Asaas sem webhook é recuperada por `run()`; HTTP do Asaas mockado com `respx`; segunda execução não duplica nada.

Aceite:

- [x] `make test` (ou `docker compose exec api python -m pytest`) com 100% dos testes passando, **0 skipped** e sem warnings. *(2026-12-19: `36 passed in 3.37s`, 0 skipped, 0 warnings; `make test` equivale a `docker compose exec -T api python -m pytest`)*
- [x] Nenhum teste chama o Sandbox real (tudo mockado com `respx`). *(2026-12-19: fixture autouse `http_falso = respx.mock(assert_all_called=False, assert_all_mocked=True)` com `router.route(host="testserver").pass_through()`; só o `TestClient` escapa do bloqueio; `asaas_ledger_test` criado automaticamente e `asaas_ledger` de dev intacto com 56 lançamentos)*

## Fase 8 — Conformidade BR Code (Pix Copia e Cola) e txid

Origem: cruzamento do Manual de Padrões para Iniciação do Pix v2.11.0 (BCB) com o projeto (2026-12-22). O manual do BCB governa a API Pix PSP↔PSP (DICT, `/cob`, `/cobv`, `/rec`, JWS no payload JSON, devolução, mTLS, Pix Automático, split tributário) — **nada disso é endpoint do Asaas**, então `docs/asaas-spec.md` continua sendo o teto e não há mudança obrigatória de runtime por causa do manual. O único ponto que cruza a fronteira é o `payload` de `GET /v3/payments/{id}/pixQrCode`: ele é o BR Code EMV (Pix Copia e Cola) e o projeto o tratava como string opaca.

Arquivos: `app/services/pix_brcode.py` (novo, puro: TLV, GUI `br.gov.bcb.pix` em 26–51, moeda `986`, país `BR`, valor `54`, URL `26-25` sem protocolo e ≤ 77 chars, txid `62-05`, CRC16-CCITT com polinômio `0x1021`/inicial `0xFFFF`; "informa, nunca rejeita"), `app/schemas/payment_schemas.py` (`PixQrCodeResponse.txid` e `expiration_date` normalizada para `YYYY-MM-DD HH:MM:SS` ou `None`), `app/services/charge_service.py` (`_buscar_qr_code` chama o parser, loga aviso se inválido e devolve `txid` só quando o CRC confere), `tests/factories.py` (exemplos oficiais do manual p. 14/p. 29 + `montar_brcode`), `tests/test_pix_brcode.py` (novo, 22 casos), `tests/test_money_and_contract.py` (mock do QR com BR Code real, txid, tolerância a BR Code inválido, normalização da expiração), `README.md`, `AGENTS.md`, `docs/asaas-spec.md` e este plano.

Regras:

- BR Code inválido **nunca** derruba a cobrança: `POST /charges` segue 201 com `pix_qr_code.payload` intacto e `txid: null` (só `logger.warning` com os motivos).
- Dinheiro continua só em centavos: o campo `54` é exposto como texto (`valor`) e não é convertido no parser; a conversão reais ↔ centavos segue exclusiva de `payment_schemas.py`.
- Persistir o `txid` (`charges.pix_txid`) e criar rota `GET /charges/{id}/pix-qr-code` **não** entram nesta fase (mudança de schema sem Alembic + novo contrato HTTP); ficam no roadmap do `README.md`.
- Fora de escopo por completo (sem endpoint em `docs/asaas-spec.md`): Pix Automático, cobrança com vencimento (`cobv`), `/rec`, devolução parcial, Pix Saque/Troco e split tributário.

Aceite:

- [x] `interpretar_brcode` valida os dois BR Codes oficiais do manual (CRCs `1D3D` e `64E4`) e rejeita CRC inválido, txid fora de `[A-Za-z0-9]`/limite 25–35, URL com protocolo, moeda ≠ `986`, país ≠ `BR`, GUI errada e payload truncado. *(2026-12-22: `tests/test_pix_brcode.py`, 22 casos)*
- [x] `POST /charges` devolve o `txid` do BR Code válido e tolera BR Code inválido (`txid: null`, ainda 201). *(2026-12-22: `test_post_charges_devolve_txid_do_brcode_valido`, `test_post_charges_tolera_brcode_invalido`, `test_pix_qr_code_normaliza_expiracao_e_aceita_txid`)*
- [x] Suíte completa com 100% dos testes passando, **0 skipped** e sem warnings. *(2026-12-22: `61 passed in 2.91s` — WSL nativo com venv do `pyproject.toml` + PostgreSQL 16.16 temporário em `/tmp` na porta 5455, pois o Docker Desktop estava parado; `asaas_ledger_test` criado automaticamente)*
- [x] `py_compile` em todos os `.py` de `app/` e `tests/`. *(2026-12-22: OK)*

## Armadilhas conhecidas (checar antes de cada fase)

| Armadilha | Como evitar |
|---|---|
| `float` em dinheiro (`int(19.99 * 100)` = `1998`) | `Decimal(str(x)) * 100` com `ROUND_HALF_UP`; `payment_schemas.py` rejeita `float` |
| Path errado `/v3/cobranças` | Sempre `/v3/payments` (ver `docs/asaas-spec.md`) |
| Chamada sem `User-Agent` ou com `Bearer` no token | Headers fixos no `asaas_client.py`: `access_token` + `User-Agent: asaas-payment-ledger-v1` |
| `GET` com body (Asaas devolve `403`) | Nunca enviar `json=` em GET |
| SQLAlchemy async (`MissingGreenlet`) | Só `def` + engine síncrono + `psycopg` v3 |
| Agente criando `.env` real | Só existe `.env.example`; `.env` é criado pelo dono e está bloqueado no `.gitignore`/`.clineignore` |
| Agente mexendo em arquivo de outra fase | Escopo fechado por fase; pare e pergunte |
| Assumir webhook real sem túnel | `cloudflared tunnel --url http://localhost:8000`; localmente, `scripts/simulate_webhook.py` |
| Docker Desktop desligado / WSL sem integração | Usar `docker compose` pelo PowerShell ou ativar WSL Integration; plano B nativo: `make dev` com o Postgres 16 local (porta 5433) |
| Porta 5433 ocupada pelo Postgres local do WSL | Compose publica o Postgres do projeto em `5434` |
| Testes apagando dados de desenvolvimento | `pytest` só usa `TEST_DATABASE_URL` (`asaas_ledger_test`) |
| `StarletteDeprecationWarning` no `TestClient` (starlette ≥ 1.11) | manter `httpx2` no extra `dev` do `pyproject.toml`; sem ele o `TestClient` cai em `httpx` |
| Tratar o `payload` do QR Pix como string opaca (ou rejeitar cobrança por BR Code inválido) | Validar com `app/services/pix_brcode.py` (TLV, CRC16, txid); inválido só gera warning e `txid: null` |
| `curl` no PowerShell é `Invoke-WebRequest` | Usar `Invoke-RestMethod` ou `curl.exe` |
| Commits com autor errado | `git config --local user.name/user.email` logo após `git init -b main` |

## Histórico de validação

- **Fase 1 (2026-12-18)** — arquivos de governança criados: `.clinerules/01-project-rules.md`, `docs/asaas-spec.md`, `docs/BUILD_PLAN.md`, `.env.example`, `.gitignore`, `.clineignore`. Validado com `git check-ignore -v .env` (regra do `.gitignore` aplicada, `.env` não criado). Endpoints e payloads conferidos na documentação oficial `.md` do Asaas em 2026-12-18.
- **Fase 2 (2026-12-18)** — criados `pyproject.toml`, `Dockerfile`, `docker-compose.yml`, `Makefile`, `.dockerignore`, `app/__init__.py`, `app/core/__init__.py`, `app/core/config.py`, `app/core/database.py`, `app/main.py`. Aceite validado por execução real de `uvicorn` + Postgres 16 descartável (`/health` 200 connected e 503 disconnected, `/docs` 200). **Fase 2 fechada** em 2026-12-18: `docker compose up -d --build` OK (`db` healthy, `api` Up), `GET /health` → `{"status":"ok","database":"connected"}` HTTP 200, `GET /docs` HTTP 200, `docker compose down` removeu containers e rede e `up -d` seguinte voltou healthy. Commits: Fase 1 `af27978`, Fase 2 `41770ea`. Repositório ainda sem `origin` (push para o GitHub não autorizado).
- **Fase 3 (2026-12-18)** — criados `app/models/__init__.py`, `app/models/tables.py` (4 tabelas com UNIQUE/CHECKs/FKs `RESTRICT` e listeners que bloqueiam update/delete de `ledger_entries`), `app/schemas/__init__.py`, `app/schemas/payment_schemas.py` (`reais_para_centavos`, `centavos_para_reais_str`, `ChargeCreate`, `ChargeResponse`), `app/repositories/__init__.py`, `app/repositories/payment_repo.py`; `app/main.py` só ganhou o import de `app.models`. Aceite validado por execução real: `docker compose up -d --build` OK, `\dt` com as 4 tabelas (`init_db` logou `['charges', 'ledger_entries', 'reconciliation_logs', 'webhook_events']`), `reais_para_centavos('19.99')` → `1999`, `reais_para_centavos(19.99)` → `TypeError`, extras `'19.995'→2000`, `'0.005'→1`, `centavos_para_reais_str(1999)→'19.99'`, `ChargeCreate(amount_cents=1999.0)` → `ValidationError`. Smoke do repositório em transação revertida: duplicata de `event_id` → `False`, ledger repetido → `0` inseridos, `sum_ledger_by_event` → `0`, CHECK de `direction`/`amount_cents` rejeitados, update/delete de `LedgerEntry` bloqueados, contagem final `(0, 0, 0)`. `GET /health` 200 connected.
- **Fase 4 (2026-12-19)** — criados `app/services/__init__.py`, `app/services/asaas_client.py` (241 linhas; `httpx.Client` síncrono, base `ASAAS_BASE_URL`, headers `access_token` sem `Bearer` + `User-Agent`, JSON com `parse_float=Decimal`, GET sem body forçado, `AsaasError` sanitizado, `value` de `POST /payments` como literal numérico vindo de `centavos_para_reais_str`), `app/services/charge_service.py` (opção A aprovada: cria cliente com `externalReference` = documento, cria pagamento PIX, confere `value` do Asaas via `reais_para_centavos` sendo o Asaas autoritativo, busca QR Code tolerando 404, `payment_repo.create_charge` + `db.commit()` com rollback), `app/api/__init__.py`, `app/api/routes_charges.py` (`POST /charges` 201 e `GET /charges?limit&offset`, Asaas 400/404 → 400, demais `AsaasError` → 502, sem SQL na rota); alterados `app/schemas/payment_schemas.py` (`CustomerInput` com CPF 11 / CNPJ 14 dígitos normalizados, novo `ChargeCreate` com `customer`/`amount_cents`/`due_date`, `PixQrCodeResponse`, `ChargeCreatedResponse`) e `app/main.py` (registro do router). Exceção autorizada: comentário no `.env.example` avisando que chave iniciada com `$` precisa de aspas simples no `.env`. Smoke offline no container com `httpx.MockTransport`: headers corretos, GET sem body (inclusive forçado), `value` literal `19.99`, `Decimal` em `value`/`netValue`, `list_payments(limit=101)` rejeitado, erros 400/401/rede virando `AsaasError` sem a chave no texto. Aceite real validado em 2026-12-19 (PowerShell + painel Sandbox): `GET /health` 200 connected com `ASAAS_API_KEY` íntegra (len 166, iniciando com `$`); `POST /charges` (R$ 19,99) → HTTP 201 com `id: 6`, `asaas_payment_id: pay_0_nfypc3gft70dx6`, `asaas_customer_id: cus_000010465048`, `amount_cents: 1999`, `status: PENDING`, QR Code Pix completo e cobrança conferida em `sandbox.asaas.com/payment/list`; `psql` em `charges` → `6 | pay_0_nfypc3gft70dx6 | 1999 | PENDING`; `amount_cents: 1999.5` → HTTP 422 (`int_type`, `["body","amount_cents"]`). Incidente de ambiente: a chave real começa com `$` e o Compose interpolava o valor sem aspas do `.env` (container subia com chave vazia); corrigido pelo dono com aspas simples no `.env` — agente não toca no `.env`.
- **Fase 5 (2026-12-19)** — criados `app/services/webhook_service.py` (`WebhookReceiveResult`, `payload_para_jsonb` com `Decimal` → `str` recursivo, `receber_evento` chamando `payment_repo.insert_webhook_event` + `db.commit()`/`rollback()`, log só com `event_id`/`event`/`payment_id`), `app/api/routes_webhooks.py` (`POST /webhooks/asaas`: token conferido com `hmac.compare_digest` — ausente/errado → 401; JSON inválido → 400; schema fora do contrato (`evt_`/`pay_`/13 eventos da spec) → 422; resposta `{"received": true, "duplicate": false|true}` 200 sem chamadas externas), `scripts/simulate_webhook.py` (`--times`/`--count`, `--event-id` padrão `evt_sim<uuid>`, `--event`, `--payment-id`, `--value`, `--net-value`, `--url`, `--timeout`, token padrão de `settings.ASAAS_WEBHOOK_TOKEN` nunca impresso, `httpx.Client` + `ThreadPoolExecutor`, exit 1 se houver não-200); alterados `app/main.py` (registro do router) e `Dockerfile` (`COPY scripts ./scripts`, exceção autorizada). Decisões: corpo cru lido com `anyio.from_thread.run(request.body)` numa rota `def` (FastAPI 0.168.3 parseia JSON antes de `Body(bytes)` e devolvia 422 `bytes_type`; `anyio` é dependência transitiva de FastAPI/Starlette, sem `async def`/`await` no código do projeto); Opção A aprovada: `raw_payload` JSONB grava decimais como string exata (`"value": "19.99"`), a Fase 6 converte com `reais_para_centavos(str)`. Aceite validado por execução real (WSL, `docker compose up -d --build`): `/health` 200 connected; token errado → 401; sem header → 401; JSON inválido → 400; schema inválido → 422; evento novo → `{"received":true,"duplicate":false}` 200 e `psql` com 1 linha (`processed_at NULL`, `value_raw = 19.99`, `net_raw = 18.89`); duplicata sequencial → `duplicate:true` 200; `--times 10 --event-id evt_fase5paralelo1797685626` → `10 disparos, 10 HTTP 200, 0 falhas` (1 `duplicate:false`, 9 `duplicate:true`) e `SELECT count(*)` = 1; alias `--count 3` e padrão `--times 10` OK. Aceite reproduzido pelo dono no PowerShell com `--times 10 --event-id evt_fase5manual` → 10×200 e `psql` `count(*) = 1` (id 46 | `evt_fase5manual` | `PAYMENT_RECEIVED` | `processed_at NULL` | `value_raw 19.99`). **Fase 5 fechada** em 2026-12-19; script temporário de aceite removido, `__pycache__` ignorado.
- **Fase 6 (2026-12-19)** — criados `app/services/ledger_rules.py` (regras puras: contas `asaas_receivable`/`revenue`/`cash_available`/`fee_expense`, `PagamentoInfo`, `interpretar_payload`, `par_reconhecimento`/`par_liquidacao`/`par_estorno`, linhas de valor zero omitidas), `app/services/payment_service.py` (`process_event` idempotente por `processed_at`, transação por evento com `commit()`/`rollback()` no serviço, `_garantir_soma_zero` via `sum_ledger_by_event`, `processar_evento_recebido` engolindo falha para o webhook seguir 200, `processar_pendentes` com `FOR UPDATE SKIP LOCKED` e re-leitura por evento, `consultar_ledger`), `app/services/reconcile_service.py` (`run`: pendentes → `GET /payments?status=RECEIVED|CONFIRMED` paginado com `limit=100` → evento sintético `reconcile_<payment_id>_<status>` → ledger → `reconciliation_logs` com `details.by_status`/`divergences`; `AsaasError` grava log com `asaas_error` sanitizado e é re-lançado para 502); alterados `app/models/tables.py` (índice único parcial `uq_ledger_charge_entry_account` + constantes `ENTRY_TYPE_*`/`LEDGER_SINGLE_CYCLE_WHERE`), `app/core/database.py` (`CREATE UNIQUE INDEX IF NOT EXISTS` no `init_db`), `app/repositories/payment_repo.py` (`ensure_charge` com `ON CONFLICT (asaas_payment_id) DO NOTHING`, `list_ledger_entry_types_by_charge`, `list_pending_webhook_events(for_update=True)`, `insert_ledger_entries` com `ON CONFLICT DO NOTHING` sem alvo), `app/api/routes_charges.py` (`ledger_router` com `GET /ledger` e `POST /reconcile` + schemas de resposta), `app/api/routes_webhooks.py` (aciona `payment_service.processar_evento_recebido` após inserir evento novo), `app/services/webhook_service.py` (docstring) e `app/main.py`. Decisões: Opção A aprovada (webhook aciona o ledger localmente, sem chamada externa); `fee_expense` em vez de `asaas_fee`; `ledger_router` dentro de `routes_charges.py`; estorno parcial não é detectável com os campos da spec → `PAYMENT_REFUNDED` tratado como estorno total (limitação registrada para a Fase 7). Aceite validado por execução real (WSL, `docker compose up -d --build api`): índice parcial presente; out-of-order `PAYMENT_RECEIVED` (`pay_f6oo1797689254`, 19.99/18.89) → 5 linhas no mesmo `webhook_event_id` (recognition 2 + settlement 3: cash 1889, fee 110, receivable 1999), charge espelhada `RECEIVED|1999|1889`, soma 0, `PAYMENT_CONFIRMED` tardio não cresce (segue 5); estorno liquidado → 7 linhas (D revenue / C cash_available) soma 0; estorno só confirmado → 4 linhas (D revenue / C asaas_receivable) soma 0; estorno órfão → 0 linhas, `processed_at` preenchido, `process_error=refund_orphan`, `reconciliation_logs` `kind=refund_orphan`; reenvio `evt_f6rsr1797689254` → `duplicate:true`; `GET /ledger` → `balance_cents: 0` (56 lançamentos, total_debit_cents = total_credit_cents = 57983; por conta: receivable 27992/27992, cash 24926/1999, fee 1067/0, revenue 3998/27992); smoke determinístico da conciliação com cliente falso: `run1 checked=1 recovered=1 log_id=12`, `run2 checked=1 recovered=0 log_id=13`, evento sintético `reconcile_pay_f6manualtest1_RECEIVED` processado sem erro, 5 linhas com soma 0, charge espelhada `cus_f6fake|PIX|1999|1889|RECEIVED`, webhook real tardio `evt_f6late1797689503` → 5 linhas (não duplica), `AsaasError` simulado propagado e log com `asaas_error` sem segredo; `POST /reconcile` real no Sandbox: 1ª chamada → `{"checked_count":3,"recovered_count":3,"pending_processed":0,"pending_errors":0,"divergences":[],"log_id":15}` (ex.: `pay_pw852rk0x50hjxem` 1000/901 recuperado sem webhook: recognition 1000 + settlement 901/99/1000), 2ª chamada → `{"checked_count":3,"recovered_count":0,...}` e ledger 56→56 linhas; soma global 0 e nenhum evento com soma ≠ 0. **Fase 6 fechada** em 2026-12-19; scripts temporários de aceite removidos.
- **Fase 7 (2026-12-19)** — criados `tests/conftest.py` (`engine_teste` cria `asaas_ledger_test` com `CREATE DATABASE` em conexão `AUTOCOMMIT`; URL derivada de `settings.DATABASE_URL` trocando só o banco, `TEST_DATABASE_URL` só aceito na mesma instância e com nome `_test`; `drop_all`/`create_all` por sessão; `TRUNCATE ... RESTART IDENTITY CASCADE` autouse por teste; `client` = `TestClient(app)` SEM `with` para não disparar o lifespan/`init_db()` do banco de dev, com `get_db` sobrescrito; `http_falso` autouse = `respx.mock(assert_all_called=False, assert_all_mocked=True)` + `router.route(host="testserver").pass_through()`), `tests/factories.py` (`json_com_decimais` sem `float`, `payload_webhook`, `resposta_listagem`, `contar`, `linhas_do_ledger`, `somas_por_evento`), `tests/test_money_and_contract.py` (valores não inteiros → 422 sem chamar o Asaas; `19.99` → `1999` com `ROUND_HALF_UP`; `19.99` float → `TypeError`, teste negativo autorizado; `POST /charges` com respx conferindo `access_token` sem `Bearer`, `User-Agent` e `b'"value": 19.99'`), `tests/test_idempotency.py` (401 sem token/errado/com `Bearer `; 200 `duplicate:false/true`; 10 webhooks concorrentes em `ThreadPoolExecutor` → 10× 200, 1 evento, 5 lançamentos), `tests/test_ledger_balance.py` (RECEIVED antes de CONFIRMED, fluxo normal, `balance_cents = 0` global e por conta, ORM bloqueando UPDATE/DELETE em `ledger_entries`), `tests/test_refunds.py` (estorno liquidado mantém `fee_expense`; só confirmado usa `asaas_receivable`; órfão → `refund_orphan` + log; reenvio sem duplicar), `tests/test_reconciliation.py` (recuperação sem webhook, 2ª execução sem duplicar, webhook real atrasado sem linhas novas, CONFIRMED só reconhecimento, pendentes, paginação `hasMore`, HTTP 500 do Asaas → 502 com log sanitizado), `README.md` (dados 100% fictícios, Mermaid, plano de contas, demo, testes, LGPD); alterados `Dockerfile` (`COPY tests ./tests`, `pip install ".[dev]"`), `.dockerignore` (removeu `tests`), `Makefile` (`test` → `docker compose exec -T api python -m pytest`), `pyproject.toml` (`httpx2>=2.18` no extra `dev`: sem ele o `TestClient` da starlette 1.11.2 cai em `httpx` e emite `StarletteDeprecationWarning`). Aceite validado por execução real (WSL, `docker compose up -d --build api`): `docker compose exec -T api python -m pytest` → `36 passed in 3.98s` (0 skipped, 0 warnings); `asaas_ledger_test` criado automaticamente e `asaas_ledger` de dev intacto (`23|56|13` em `webhook_events|ledger_entries|charges`); `GET /health` → `{"status":"ok","database":"connected"}`; `py_compile` OK nos 7 arquivos de teste; `wc -l` máximo 245 (`test_reconciliation.py`, README 184). Exceções 1–8 aprovadas pelo dono em 2026-12-19; `app/`, `.env` e `.env.example` não foram alterados. **Fase 7 fechada** (última fase do plano).
- **Fase 8 (2026-12-22)** — origem no cruzamento do Manual de Padrões para Iniciação do Pix v2.11.0 (BCB) com o projeto: diagnóstico concluiu que o manual do BCB não cria endpoint novo no Asaas (fica valendo `docs/asaas-spec.md`), e o único ponto de contato real é o `payload` do QR (`GET /v3/payments/{id}/pixQrCode`) ser o BR Code EMV. Criado `app/services/pix_brcode.py` (197 linhas; `crc16_ccitt`, `_ler_tlv`, `_template_pix`, `_validar_url`, `_validar_txid`, `_validar_crc`, `interpretar_brcode` → `BrCodeInfo`; nunca levanta exceção e só devolve campos com `valido=True`; limite de 77 da URL decorre do template 26 de 99 caracteres); alterados `app/schemas/payment_schemas.py` (`PixQrCodeResponse.txid` novo e `expiration_date` normalizada via `field_validator(mode="before")`: só `YYYY-MM-DD HH:MM:SS` real sobrevive, resto vira `None`), `app/services/charge_service.py` (`_buscar_qr_code` valida o BR Code, loga `BR Code do QR Code invalido para <payment_id>: <motivos>` e devolve `txid` só quando válido), `tests/factories.py` (`BRCODE_ESTATICO_MANUAL` p. 14/CRC `1D3D`, `BRCODE_DINAMICO_MANUAL` p. 29/CRC `64E4`, `_tlv`, `montar_brcode`), `tests/test_pix_brcode.py` (novo, 22 casos: vetores oficiais, txid 25/35, charset, CRC trocado, moeda/país/GUI/valor, URL com protocolo, URL de 77 no limite do TLV, payload ausente/vazio/lixo/truncado), `tests/test_money_and_contract.py` (helper `_mock_asaas_pix`; happy path agora usa o BR Code dinâmico do manual; novos: `txid` no `POST /charges`, BR Code inválido ainda 201 com `txid: null`, normalização de `expiration_date`), `README.md` (61 testes, limitações BR Code/escopo do arranjo Pix, roadmap), `AGENTS.md` (61 testes, invariante do BR Code, referência ao manual), `docs/asaas-spec.md` (§2.5 com a tabela de campos do BR Code) e este plano. Validação real (2026-12-22): Docker Desktop estava parado, então a suíte rodou no plano B nativo em WSL (`python3 -m venv /tmp/venv-ledger` + `pip install '.[dev]'`) contra um PostgreSQL 16.16 temporário (`initdb`/`pg_ctl` em `/tmp/pgledger`, porta 5455): baseline antes das mudanças `36 passed in 4.23s`; depois `61 passed in 2.91s` (0 skipped, 0 warnings; `asaas_ledger_test` criado automaticamente; banco de dev intocado); `py_compile` OK em `app/` e `tests/`; `ruff check` sem novos avisos em `app/` (o arquivo de teste novo segue o mesmo padrão de imports dos demais testes, que já tinham `I001` no baseline). Nenhuma alteração de schema, `.env` ou `.env.example`; persistência do `txid` e rota `GET /charges/{id}/pix-qr-code` ficaram no roadmap. **Fase 8 fechada** em 2026-12-22.

