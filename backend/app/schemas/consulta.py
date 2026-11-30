from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.services.sanitize import clean_text


class ConsultaRequest(BaseModel):
    pergunta: str = Field(min_length=3, max_length=500, examples=["Qual o valor gasto em peças?"])
    # simples = RAG por palavras-chave; embeddings = RAG semântico (vetores do Gemini).
    modo: Literal["simples", "embeddings"] = "simples"

    @field_validator("pergunta")
    @classmethod
    def _limpar(cls, valor: str) -> str:
        texto = clean_text(valor, max_len=500)
        if not texto or len(texto) < 3:
            raise ValueError("Digite uma pergunta.")
        return texto


class DocumentoRecuperado(BaseModel):
    id: str
    tipo: str
    titulo: str
    texto: str
    score: float


class ConsultaResponse(BaseModel):
    modo: Literal["simples", "embeddings"]
    pergunta: str
    resposta: str
    modelo: str
    documentos: list[DocumentoRecuperado]
    total_documentos: int
    # Só na busca semântica: quantos embeddings precisaram ser (re)calculados nesta consulta.
    embeddings_gerados: int | None = None
    tempo_ms: int
    # Tokens do LLM (entrada, saida, raciocinio, total), chamadas e textos vetorizados nesta consulta.
    uso: dict[str, int] | None = None
    # Ex.: base semântica incompleta porque a cota por minuto do Gemini acabou durante os embeddings.
    aviso: str | None = None
