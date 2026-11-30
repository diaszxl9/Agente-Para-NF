"""Diagnóstico do Gemini e do RAG: testa cada etapa separadamente e mostra o erro exato do Google.

A chave é lida da variável GEMINI_API_KEY ou pedida no terminal (sem aparecer na tela). Ela não é gravada.
Faz poucas chamadas: 2 validações, 2 respostas curtas do LLM e os embeddings da base (só os que faltam).

    cd backend
    .venv\\Scripts\\python.exe -m scripts.diagnostico_gemini
"""

import getpass
import os
import time

from google.genai import errors

from app.config import get_settings
from app.db import conectar
from app.services import rag_service
from app.services.gemini_service import GeminiError, GeminiService


def _causa(exc: BaseException) -> str:
    causa = exc.__cause__
    if isinstance(causa, errors.APIError):
        return f"HTTP {causa.code} {causa.status}: {causa.message}"
    return f"{type(causa).__name__}: {causa}" if causa else ""


def etapa(nome: str, funcao):
    print(f"\n== {nome}")
    inicio = time.monotonic()
    try:
        resultado = funcao()
        print(f"   OK ({time.monotonic() - inicio:.1f} s)")
        return resultado
    except GeminiError as exc:
        print(f"   FALHOU ({time.monotonic() - inicio:.1f} s): {exc.message}")
        if detalhe := _causa(exc):
            print(f"   Motivo do Google: {detalhe}")
    except Exception as exc:  # noqa: BLE001 - diagnóstico: mostra qualquer falha
        print(f"   FALHOU: {type(exc).__name__}: {exc}")
    return None


def main() -> None:
    settings = get_settings()
    chave = os.environ.get("GEMINI_API_KEY", "").strip() or getpass.getpass("Gemini API Key (não aparece): ").strip()
    print(
        f"Modelo: {settings.GEMINI_MODEL} | embeddings: {settings.GEMINI_EMBEDDING_MODEL}/"
        f"{settings.GEMINI_EMBEDDING_DIMENSAO} | raciocínio: {settings.GEMINI_NIVEL_RACIOCINIO or 'padrão'} | "
        f"tentativas: {settings.GEMINI_MAX_TENTATIVAS} | top-k: {settings.RAG_TOP_K} | "
        f"banco: {'PostgreSQL' if settings.database_url else 'SQLite'}"
    )

    def novo() -> GeminiService:
        return GeminiService(settings, chave)

    def validar():
        if not novo().validar_chave():
            raise GeminiError("A chave foi recusada pelo Google (inválida ou sem permissão).")

    etapa("1. Chave + modelo do LLM", validar)

    def texto():
        g = novo()
        print("   Resposta:", g.gerar_texto("Responda apenas: OK")[:80])
        print("   Tokens:", g.uso)

    etapa("2. Geração de texto (LLM)", texto)

    def embeddings():
        g = novo()
        v = g.gerar_embeddings(["teste de embedding", "segundo texto"], "RETRIEVAL_DOCUMENT")
        print(f"   {len(v)} vetores de dimensão {len(v[0])}")

    etapa("3. Embeddings", embeddings)

    conn = conectar()
    try:
        docs = etapa("4. Base de conhecimento (banco)", lambda: rag_service.montar_documentos(conn))
        if docs:
            caracteres = sum(len(d.conteudo) for d in docs)
            print(f"   {len(docs)} documentos, {caracteres:,} caracteres (~{caracteres // 4:,} tokens para vetorizar)")
            itens = conn.execute("SELECT COUNT(*) AS n FROM itensnota").fetchone()["n"]
            print(f"   {itens} item(ns) de nota gravados", "(lance/complete as notas para consultar itens)" if not itens else "")

        for modo in ("simples", "embeddings"):
            def consulta(modo=modo):
                g = novo()
                r = rag_service.consultar(conn, g, "Qual o valor total gasto e com quais itens?", modo, settings.RAG_TOP_K)
                print(f"   {len(r.recuperados)} documentos no contexto; embeddings gerados: {r.embeddings_gerados}")
                print(f"   Tokens: {r.uso}")
                if r.aviso:
                    print(f"   AVISO: {r.aviso}")
                print("   Resposta:", r.resposta[:300].replace("\n", " "), "...")

            etapa(f"5. Consulta RAG {modo}", consulta)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
