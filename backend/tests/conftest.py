import os

import pytest
from fastapi.testclient import TestClient

from app.api.gemini import get_gemini_service
from app.auth import criar_token
from app.config import get_settings
from app.db import conectar
from app.main import app
from app.rate_limit import limiter
from app.services.gemini_service import GeminiError

PDF_MINIMO = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"


class FakeGemini:
    model = "gemini-fake"
    modelo_usado = "gemini-fake"

    def __init__(self, respostas: list[str] | None = None, erro: GeminiError | None = None):
        self.respostas = list(respostas or [])
        self.erro = erro
        self.chamadas = 0
        self.ultimo_prompt = ""
        self.lotes_embeddings: list[tuple[str, list[str]]] = []

    def validar_chave(self) -> bool:
        self.chamadas += 1
        if self.erro:
            raise self.erro
        return self.respostas.pop(0) == "valida"

    modelo_embedding = "embedding-fake"
    dimensao_embedding = 3

    def gerar_texto(self, prompt: str) -> str:
        self.chamadas += 1
        self.ultimo_prompt = prompt
        if self.erro:
            raise self.erro
        return self.respostas.pop(0) if self.respostas else "resposta do LLM"

    def gerar_embeddings(self, textos: list[str], tarefa: str) -> list[list[float]]:
        """Vetor "semântico" de brincadeira: presença de 3 temas no texto. Registra cada lote pedido."""
        self.lotes_embeddings.append((tarefa, list(textos)))
        if self.erro:
            raise self.erro
        temas = (("peca", "parafuso", "filtro"), ("diesel", "combust", "oleo"), ("receb", "venda", "cliente"))
        return [[1.0 if any(p in t.lower() for p in tema) else 0.01 for tema in temas] for t in textos]

    def gerar_json(self, pdf_bytes: bytes, prompt: str) -> str:
        self.chamadas += 1
        self.ultimo_prompt = prompt
        if self.erro:
            raise self.erro
        return self.respostas.pop(0)


@pytest.fixture(autouse=True)
def limiter_zerado():
    """O contador do rate limit é global (memória do processo): zera para um teste não afetar o outro."""
    limiter.reset()
    yield


# Para rodar a suíte contra um PostgreSQL (já migrado com o Prisma), defina TEST_DATABASE_URL.
# ATENÇÃO: as tabelas desse banco são esvaziadas a cada teste. Nunca aponte para o banco de produção.
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")


@pytest.fixture(autouse=True)
def banco_temporario(tmp_path, monkeypatch):
    """Cada teste usa um banco vazio, sem tocar no banco de desenvolvimento (nem no PostgreSQL do .env)."""
    monkeypatch.setattr(get_settings(), "DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setattr(get_settings(), "DATABASE_PATH", str(tmp_path / "teste.db"))
    if TEST_DATABASE_URL:
        conn = conectar()
        with conn:
            conn.execute(
                "TRUNCATE rag_embeddings, itensnota, movimento_classificacao, parcelacontas, movimentocontas, classificacao, pessoas "
                "RESTART IDENTITY CASCADE"
            )
        conn.close()
    yield


def auth_headers() -> dict[str, str]:
    token, _ = criar_token(get_settings().AUTH_USUARIO, get_settings())
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client():
    """Cliente já autenticado (login feito). Use `anonimo` para testar requisições sem sessão."""
    with TestClient(app, headers=auth_headers()) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def anonimo():
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def usar_gemini():
    def _usar(fake: FakeGemini) -> FakeGemini:
        app.dependency_overrides[get_gemini_service] = lambda: fake
        return fake

    return _usar
