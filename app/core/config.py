"""Configuracao central: UNICA fonte de variaveis de ambiente e segredos.

Regras atendidas (`.clinerules/01-project-rules.md`):
- Só este módulo lê o `.env`.
- Sem chave obrigatória o processo NÃO sobe (`ValidationError` na importação).
- Nenhum valor de segredo é impresso em log, resposta ou mensagem de erro.
"""

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Variaveis de ambiente do projeto (lidas do `.env` ou do container)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    # --- Aplicacao ---
    APP_ENV: str = "development"
    LOG_LEVEL: str = "INFO"

    # --- Asaas Sandbox (obrigatorias: sem elas o processo nao inicia) ---
    ASAAS_API_KEY: str = Field(min_length=1)
    ASAAS_WEBHOOK_TOKEN: str = Field(min_length=1)
    ASAAS_BASE_URL: str = "https://api-sandbox.asaas.com/v3"
    ASAAS_USER_AGENT: str = "asaas-payment-ledger-v1"

    # --- Banco (SQLAlchemy sincrono com psycopg v3) ---
    DATABASE_URL: str = Field(min_length=1)

    @field_validator("ASAAS_BASE_URL")
    @classmethod
    def _somente_sandbox(cls, valor: str) -> str:
        """Recusa qualquer URL que nao seja a do Sandbox do Asaas."""
        if "api-sandbox.asaas.com" not in valor:
            raise ValueError(
                "ASAAS_BASE_URL deve apontar para o Sandbox (https://api-sandbox.asaas.com/v3)."
            )
        return valor.rstrip("/")

    @field_validator("LOG_LEVEL")
    @classmethod
    def _log_level_valido(cls, valor: str) -> str:
        """Normaliza e valida o nivel de log aceito pelo modulo logging."""
        nivel = valor.upper()
        if nivel not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("LOG_LEVEL invalido; use DEBUG, INFO, WARNING, ERROR ou CRITICAL.")
        return nivel

    def resumo_seguro(self) -> dict[str, str]:
        """Resumo sem segredos, seguro para log de inicializacao."""
        return {
            "app_env": self.APP_ENV,
            "log_level": self.LOG_LEVEL,
            "asaas_base_url": self.ASAAS_BASE_URL,
            "asaas_api_key": "***",
            "asaas_webhook_token": "***",
            "database_url_host": self.DATABASE_URL.rsplit("@", 1)[-1],
        }


settings = Settings()
