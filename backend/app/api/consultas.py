"""Consulta ao banco em linguagem natural com RAG (simples por palavras-chave ou semântico por embeddings)."""

from fastapi import APIRouter, Depends, Request

from app.api.gemini import get_gemini_service
from app.config import Settings, get_settings
from app.db import Conexao, get_db
from app.rate_limit import limiter
from app.schemas.consulta import ConsultaRequest, ConsultaResponse, DocumentoRecuperado
from app.services import rag_service
from app.services.gemini_service import GeminiService

router = APIRouter(prefix="/consultas", tags=["Consulta com RAG"])


@router.post("/rag", response_model=ConsultaResponse)
@limiter.limit(lambda: get_settings().RATE_LIMIT_CONSULTA)
def consultar(
    request: Request,
    body: ConsultaRequest,
    conn: Conexao = Depends(get_db),
    gemini: GeminiService = Depends(get_gemini_service),
    settings: Settings = Depends(get_settings),
) -> ConsultaResponse:
    r = rag_service.consultar(conn, gemini, body.pergunta, body.modo, max(1, settings.RAG_TOP_K))
    return ConsultaResponse(
        modo=r.modo,
        pergunta=body.pergunta,
        resposta=r.resposta,
        modelo=r.modelo,
        documentos=[
            DocumentoRecuperado(
                id=x.documento.id, tipo=x.documento.tipo, titulo=x.documento.titulo, texto=x.documento.texto, score=x.score
            )
            for x in r.recuperados
        ],
        total_documentos=r.total_documentos,
        embeddings_gerados=r.embeddings_gerados,
        tempo_ms=r.tempo_ms,
        uso=r.uso,
        aviso=r.aviso,
    )
