import os
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(ROOT_DIR / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,
    )

    GEMINI_MODEL: str = "gemini-3.6-flash"
    GEMINI_TIMEOUT_SECONDS: int = 120  
    GEMINI_MAX_TENTATIVAS: int = 1  
    GEMINI_NIVEL_RACIOCINIO: str = "minimal"
    # Modelo usado quando o GEMINI_MODEL segue sobrecarregado (503 "high demand") após as tentativas. Vazio = desligado.
    GEMINI_MODELO_RESERVA: str = "gemini-2.5-flash"
    GEMINI_TEMPO_MAXIMO_SECONDS: int = 240
    # RAG com embeddings: modelo de embeddings do Gemini e tamanho dos vetores guardados no banco.
    GEMINI_EMBEDDING_MODEL: str = "gemini-embedding-001"
    GEMINI_EMBEDDING_DIMENSAO: int = 768
    # Quantos documentos do banco vão como contexto para o LLM em cada consulta RAG.
    RAG_TOP_K: int = 10

    API_KEY: str = ""

    AUTH_USUARIO: str = "professor"
    AUTH_SENHA: str = "avaliacao123"
    AUTH_SECRET: str = ""
    AUTH_SESSAO_HORAS: int = 8

    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"
    MAX_UPLOAD_MB: int = 10

    # PostgreSQL (ex.: Render): postgresql://usuario:senha@host:5432/banco. As tabelas vêm das migrations do Prisma
    # (pasta database/). Vazio = usa o SQLite local abaixo.
    DATABASE_URL: str = ""
    # Arquivo SQLite (somente quando DATABASE_URL está vazia). Vazio = backend/data/financeiro.db
    # (na Vercel, /tmp/financeiro.db, único diretório gravável e não persistente).
    DATABASE_PATH: str = ""

    RATE_LIMIT_EXTRACAO: str = "5/minute"
    RATE_LIMIT_LOGIN: str = "10/minute"
    RATE_LIMIT_VALIDACAO: str = "20/minute"
    RATE_LIMIT_CONSULTA: str = "15/minute"

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def database_url(self) -> str:
        """DATABASE_URL sem o parâmetro "schema" do Prisma, que o driver do PostgreSQL (libpq) não aceita."""
        url = self.DATABASE_URL.strip()
        if not url:
            return ""
        partes = urlsplit(url)
        query = [(k, v) for k, v in parse_qsl(partes.query) if k != "schema"]
        return urlunsplit(partes._replace(query=urlencode(query)))

    @property
    def database_path(self) -> str:
        if self.DATABASE_PATH:
            return self.DATABASE_PATH
        if os.environ.get("VERCEL"):
            return "/tmp/financeiro.db"
        return str(BACKEND_DIR / "data" / "financeiro.db")

    @property
    def max_upload_bytes(self) -> int:
        return self.MAX_UPLOAD_MB * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()
