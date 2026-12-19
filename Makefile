# Atalhos de desenvolvimento (WSL / Git Bash).
# No Windows/PowerShell sem `make`, use os equivalentes da secao
# "Equivalencia de comandos" em docs/BUILD_PLAN.md.
#
# .RECIPEPREFIX: obrigatorio porque o arquivo e editado no Windows (TAB vira espaco).
.RECIPEPREFIX := >
SHELL := /bin/sh

.PHONY: up down logs psql dev test sim-webhook

# Sobe Postgres + API com rebuild da imagem.
up:
>docker compose up -d --build

# Derruba a stack (mantem o volume pgdata).
down:
>docker compose down

# Acompanha os logs da API.
logs:
>docker compose logs -f api

# psql dentro do container do banco.
psql:
>docker compose exec db psql -U asaas -d asaas_ledger

# Plano B nativo (sem Docker): precisa de `python3 -m venv .venv` + `pip install -e ".[dev]"`
# e de DATABASE_URL apontando para o Postgres local do WSL (porta 5433).
dev:
>.venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

# Suite de testes dentro do container da API (Fase 7: isolada em asaas_ledger_test,
# sem rede real do Asaas). `-T` evita TTY pendurado; `-q` ja vem do pyproject.
test:
>docker compose exec -T api python -m pytest

# Simulador local de webhook — so funciona a partir da Fase 5,
# quando scripts/simulate_webhook.py existir.
sim-webhook:
>docker compose exec api python scripts/simulate_webhook.py --times 10
