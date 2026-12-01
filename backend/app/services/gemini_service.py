import logging
import re
import time
from collections.abc import Callable
from typing import TypeVar

from google import genai
from google.genai import errors, types

from app.config import Settings

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Textos por requisição de embeddings. A API aceita até 100, mas no plano gratuito cada texto do lote conta na cota
# por minuto: lotes menores (gravados um a um pelo RAG) evitam perder todo o trabalho num 429.
LOTE_EMBEDDINGS = 50
# Em 429 (cota por minuto), espera o tempo sugerido pelo Google se for até este limite, e tenta de novo.
_ESPERA_MAXIMA_429_S = 30.0

# Erros transitórios do lado do Google (ex.: 503 "high demand"): vale tentar de novo.
_CODIGOS_TRANSITORIOS = {500, 502, 503, 504}
# Picos de demanda do Google duram segundos a minutos: esperas de 2 s, 4 s, 8 s... (até 10 s) entre as tentativas.
_ESPERA_INICIAL_S = 2.0
_ESPERA_MAXIMA_S = 10.0


class GeminiError(Exception):
    """Erro de comunicação com o Gemini, já com mensagem apresentável ao usuário."""

    def __init__(self, message: str, status_code: int = 502, codigo: str | None = None):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        # Identificador estável para o frontend reagir ao erro (ex.: pedir a chave de novo).
        self.codigo = codigo


# Enviado ao frontend quando o Gemini recusa a chave durante a extração.
CODIGO_CHAVE_RECUSADA = "gemini_api_key_recusada"
# O modelo continuou indisponível (5xx, ex.: 503 "high demand") depois de todas as tentativas.
CODIGO_SOBRECARGA = "gemini_sobrecarregado"

# A validação só consulta os metadados do modelo: resposta rápida e sem consumo de tokens.
_TIMEOUT_VALIDACAO_MS = 15_000
# Abaixo disso não vale começar uma nova chamada ao Gemini: ela não teria tempo de terminar.
_TEMPO_MINIMO_CHAMADA_S = 5.0


def _espera_sugerida(exc: errors.APIError) -> float | None:
    """Segundos do RetryInfo ("retryDelay": "17s") que o Google manda junto do 429."""
    for detalhe in ((exc.details or {}).get("error") or {}).get("details") or []:
        atraso = str(detalhe.get("retryDelay") or "")
        if m := re.fullmatch(r"(\d+(?:\.\d+)?)s", atraso):
            return float(m.group(1))
    return None


def _cota_diaria(exc: errors.APIError) -> bool:
    texto = f"{exc.message or ''} {exc.details or ''}".lower()
    return "perday" in texto or "per_day" in texto or "per day" in texto


def _resumo(exc: errors.APIError) -> str:
    """Mensagem do Google (nunca contém a chave), curta, para log e para o usuário entender o erro."""
    return re.sub(r"\s+", " ", exc.message or exc.status or "").strip()[:220]


def _chave_invalida(exc: errors.APIError) -> bool:
    """Chave inexistente/malformada volta 400 (e não 401), com o motivo API_KEY_INVALID."""
    detalhes = f"{exc.message or ''} {getattr(exc, 'details', '')}".lower()
    return "api_key_invalid" in detalhes or "api key not valid" in detalhes


class GeminiService:
    """Cliente do Gemini com a API Key informada pelo usuário (nunca armazenada nem registrada em log).

    Uma instância é criada por requisição; o prazo total (GEMINI_TEMPO_MAXIMO_SECONDS) conta a partir daí e
    vale para todas as chamadas feitas por ela, inclusive retentativas.
    """

    def __init__(self, settings: Settings, api_key: str):
        self.model = settings.GEMINI_MODEL
        reserva = settings.GEMINI_MODELO_RESERVA.strip()
        # Usado só quando o modelo principal segue sobrecarregado (5xx) depois das retentativas.
        self.modelo_reserva = reserva if reserva and reserva != self.model else None
        # Modelo que efetivamente respondeu na última geração (o principal ou o reserva).
        self.modelo_usado = self.model
        self.modelo_embedding = settings.GEMINI_EMBEDDING_MODEL
        self.dimensao_embedding = settings.GEMINI_EMBEDDING_DIMENSAO
        self._api_key = api_key
        self._timeout_s = float(settings.GEMINI_TIMEOUT_SECONDS)
        self._tentativas = max(1, settings.GEMINI_MAX_TENTATIVAS)
        nivel = settings.GEMINI_NIVEL_RACIOCINIO.strip()
        self._thinking = types.ThinkingConfig(thinking_level=nivel.upper()) if nivel else None
        self._prazo = time.monotonic() + settings.GEMINI_TEMPO_MAXIMO_SECONDS
        self._client: genai.Client | None = None
        # Consumo desta requisição (consulta RAG mostra na tela): tokens do LLM e textos vetorizados.
        self.uso = {"entrada": 0, "saida": 0, "raciocinio": 0, "total": 0, "chamadas_llm": 0, "textos_embedding": 0}

    def _registrar_uso(self, response: types.GenerateContentResponse) -> None:
        meta = getattr(response, "usage_metadata", None)
        self.uso["chamadas_llm"] += 1
        if meta:
            self.uso["entrada"] += meta.prompt_token_count or 0
            self.uso["saida"] += meta.candidates_token_count or 0
            self.uso["raciocinio"] += meta.thoughts_token_count or 0
            self.uso["total"] += meta.total_token_count or 0
            logger.info(
                "Gemini %s: tokens entrada=%s saida=%s raciocinio=%s total=%s",
                self.modelo_usado, meta.prompt_token_count, meta.candidates_token_count, meta.thoughts_token_count,
                meta.total_token_count,
            )

    def _tempo_restante(self) -> float:
        return self._prazo - time.monotonic()

    def _get_client(self) -> genai.Client:
        if not self._api_key:
            raise GeminiError("Informe e valide a Gemini API Key antes de continuar.", status_code=400)
        if self._client is None:
            self._client = genai.Client(
                api_key=self._api_key,
                http_options=types.HttpOptions(timeout=int(self._timeout_s * 1000)),
            )
        return self._client

    def validar_chave(self) -> bool:
        """Faz uma chamada de teste ao Gemini. False = chave recusada; demais falhas viram GeminiError."""
        client = self._get_client()
        try:
            client.models.get(
                model=self.model,
                config=types.GetModelConfig(http_options=types.HttpOptions(timeout=_TIMEOUT_VALIDACAO_MS)),
            )
        except errors.APIError as exc:
            logger.warning("Validação da API Key do Gemini recusada: code=%s", exc.code)
            # Chave inexistente/malformada volta 400 (API_KEY_INVALID); sem permissão, 401/403.
            if exc.code in (400, 401, 403):
                return False
            if exc.code == 429:
                raise GeminiError("Limite de uso do Gemini atingido. Tente novamente em instantes.", 429) from exc
            if exc.code == 404:
                raise GeminiError(
                    f"Modelo '{self.model}' não encontrado. Ajuste GEMINI_MODEL no servidor.", 502
                ) from exc
            raise GeminiError("O serviço do Gemini está indisponível no momento. Tente novamente.", 502) from exc
        except Exception as exc:  # timeout, DNS, rede, etc.
            logger.warning("Falha de conexão ao validar a API Key do Gemini: %s", type(exc).__name__)
            raise GeminiError(
                "Não foi possível se comunicar com o Gemini. Verifique a conexão e tente novamente.", 502
            ) from exc
        return True

    def _chamar(self, chamada: Callable[[int], T], *, modelo: str, erro_400: str, operacao: str) -> T:
        """Executa uma chamada ao Gemini com retentativas em erros 5xx e mapeia os erros para GeminiError.

        `chamada` recebe o timeout (ms) já limitado ao tempo que resta do prazo total.
        """
        espera = _ESPERA_INICIAL_S
        for tentativa in range(1, self._tentativas + 1):
            restante = self._tempo_restante()
            if restante < _TEMPO_MINIMO_CHAMADA_S:
                raise GeminiError(f"A {operacao} excedeu o tempo máximo. Tente novamente em instantes.", 504)
            timeout_ms = int(min(self._timeout_s, restante) * 1000)
            try:
                return chamada(timeout_ms)
            except errors.APIError as exc:
                logger.warning(
                    "Erro da API Gemini na %s (modelo %s): code=%s status=%s tentativa %s/%s: %s",
                    operacao, modelo, exc.code, exc.status, tentativa, self._tentativas, _resumo(exc),
                )
                pode_repetir = tentativa < self._tentativas and self._tempo_restante() - espera >= _TEMPO_MINIMO_CHAMADA_S
                if exc.code in _CODIGOS_TRANSITORIOS and pode_repetir:
                    time.sleep(espera)
                    espera = min(espera * 2, _ESPERA_MAXIMA_S)
                    continue
                if exc.code == 429:
                    if _cota_diaria(exc):
                        raise GeminiError(
                            f"Cota DIÁRIA do Gemini esgotada para esta chave (modelo '{modelo}'). Tente amanhã, use "
                            "outra chave ou um modelo com mais cota.",
                            429,
                        ) from exc
                    sugerida = _espera_sugerida(exc) or espera
                    if (
                        tentativa < self._tentativas
                        and sugerida <= _ESPERA_MAXIMA_429_S
                        and self._tempo_restante() - sugerida >= _TEMPO_MINIMO_CHAMADA_S
                    ):
                        logger.info("Cota por minuto do Gemini atingida: aguardando %.0f s para tentar de novo.", sugerida)
                        time.sleep(sugerida)
                        continue
                    raise GeminiError(
                        f"Limite de requisições por minuto do Gemini atingido (modelo '{modelo}'). Aguarde cerca de "
                        f"{int(sugerida) if sugerida else 60} s e tente novamente.",
                        429,
                    ) from exc
                if exc.code in (401, 403) or (exc.code == 400 and _chave_invalida(exc)):
                    raise GeminiError(
                        "A Gemini API Key foi recusada. Informe e valide a chave novamente.",
                        502,
                        codigo=CODIGO_CHAVE_RECUSADA,
                    ) from exc
                if exc.code == 404:
                    raise GeminiError(f"Modelo '{modelo}' não encontrado. Ajuste a configuração no .env.", 502) from exc
                if exc.code == 400:
                    # O detalhe do Google fica só no log do servidor (pode expor informações internas).
                    raise GeminiError(f"{erro_400} Veja o motivo no log do backend.", 422) from exc
                if exc.code in _CODIGOS_TRANSITORIOS:
                    raise GeminiError(
                        f"O modelo '{modelo}' do Gemini está sobrecarregado no momento (alta demanda no Google, "
                        f"HTTP {exc.code}). Tente novamente em alguns minutos.",
                        503,
                        codigo=CODIGO_SOBRECARGA,
                    ) from exc
                raise GeminiError(
                    f"O serviço de IA está indisponível no momento (HTTP {exc.code}). Tente novamente.", 502
                ) from exc
            except Exception as exc:  # timeout, rede, etc.
                logger.exception("Falha ao chamar o Gemini na %s (modelo %s)", operacao, modelo)
                if "timeout" in type(exc).__name__.lower() or "timed out" in str(exc).lower():
                    raise GeminiError(
                        f"O Gemini demorou demais para responder na {operacao}. Tente novamente.", 502
                    ) from exc
                raise GeminiError("Não foi possível se comunicar com o serviço de IA.", 502) from exc
        raise GeminiError("O serviço de IA está indisponível no momento. Tente novamente.", 502)  # pragma: no cover

    def _gerar_conteudo(
        self,
        contents: object,
        config: Callable[[int, types.ThinkingConfig | None], types.GenerateContentConfig],
        *,
        erro_400: str,
        operacao: str,
    ) -> types.GenerateContentResponse:
        """generate_content no modelo principal; se ele seguir sobrecarregado (5xx), tenta no modelo reserva.

        `config` recebe o timeout (ms) e o thinking. O nível de raciocínio (GEMINI_NIVEL_RACIOCINIO) só vale para o
        modelo principal: modelos anteriores ao Gemini 3 não aceitam thinking_level, então o reserva usa o padrão.
        """
        client = self._get_client()

        def chamar(modelo: str, thinking: types.ThinkingConfig | None) -> types.GenerateContentResponse:
            return self._chamar(
                lambda timeout_ms: client.models.generate_content(
                    model=modelo, contents=contents, config=config(timeout_ms, thinking)
                ),
                modelo=modelo,
                erro_400=erro_400,
                operacao=operacao,
            )

        try:
            response = chamar(self.model, self._thinking)
            self.modelo_usado = self.model
        except GeminiError as exc:
            if exc.codigo != CODIGO_SOBRECARGA or not self.modelo_reserva:
                raise
            logger.warning(
                "Modelo %s sobrecarregado na %s: tentando o modelo reserva %s.", self.model, operacao, self.modelo_reserva
            )
            try:
                response = chamar(self.modelo_reserva, None)
            except GeminiError as exc_reserva:
                # Reserva também sobrecarregado: mostra o erro do principal. Outros erros (ex.: modelo reserva
                # inexistente) aparecem como são, para o problema de configuração ficar visível.
                if exc_reserva.codigo == CODIGO_SOBRECARGA:
                    raise exc from exc_reserva
                raise
            self.modelo_usado = self.modelo_reserva
        self._registrar_uso(response)
        return response

    def gerar_json(self, pdf_bytes: bytes, prompt: str) -> str:
        """Envia o PDF + prompt e devolve o texto bruto retornado pela IA."""
        response = self._gerar_conteudo(
            [types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"), prompt],
            lambda timeout_ms, thinking: types.GenerateContentConfig(
                temperature=0,
                response_mime_type="application/json",
                thinking_config=thinking,
                http_options=types.HttpOptions(timeout=timeout_ms),
            ),
            erro_400="O Gemini não conseguiu processar este PDF.",
            operacao="extração",
        )
        text = response.text
        if not text or not text.strip():
            raise GeminiError("O Gemini não retornou conteúdo para este documento.", 502)
        return text

    def gerar_texto(self, prompt: str) -> str:
        """Resposta em texto livre (consulta RAG): o prompt já traz a pergunta e o contexto recuperado do banco."""
        response = self._gerar_conteudo(
            prompt,
            # Sem "temperature": nos modelos Gemini 3 o Google recomenda o valor padrão (valores baixos podem
            # causar respostas repetitivas/em loop). A fidelidade vem do prompt: responder só com o contexto.
            lambda timeout_ms, thinking: types.GenerateContentConfig(
                thinking_config=thinking,
                http_options=types.HttpOptions(timeout=timeout_ms),
            ),
            erro_400="O Gemini não conseguiu processar a pergunta.",
            operacao="consulta",
        )
        text = response.text
        if not text or not text.strip():
            raise GeminiError(f"O Gemini não retornou uma resposta para esta pergunta ({_motivo_vazio(response)}).", 502)
        return text.strip()

    def gerar_embeddings(self, textos: list[str], tarefa: str) -> list[list[float]]:
        """Vetores semânticos dos textos. `tarefa`: RETRIEVAL_DOCUMENT (base) ou RETRIEVAL_QUERY (pergunta)."""
        client = self._get_client()
        vetores: list[list[float]] = []
        for inicio in range(0, len(textos), LOTE_EMBEDDINGS):
            lote = textos[inicio : inicio + LOTE_EMBEDDINGS]
            response = self._chamar(
                lambda timeout_ms, lote=lote: client.models.embed_content(
                    model=self.modelo_embedding,
                    contents=lote,
                    config=types.EmbedContentConfig(
                        task_type=tarefa,
                        output_dimensionality=self.dimensao_embedding,
                        http_options=types.HttpOptions(timeout=timeout_ms),
                    ),
                ),
                modelo=self.modelo_embedding,
                erro_400="O Gemini não conseguiu gerar os embeddings.",
                operacao="geração de embeddings",
            )
            self.uso["textos_embedding"] += len(lote)
            embeddings = response.embeddings or []
            if len(embeddings) != len(lote) or any(not e.values for e in embeddings):
                raise GeminiError("O Gemini retornou embeddings incompletos. Tente novamente.", 502)
            vetores.extend(list(e.values) for e in embeddings)
        return vetores


def _motivo_vazio(response: types.GenerateContentResponse) -> str:
    """Por que a resposta veio sem texto: bloqueio de segurança, limite de tokens, etc."""
    feedback = getattr(response, "prompt_feedback", None)
    if feedback and feedback.block_reason:
        return f"pergunta bloqueada pelo Gemini: {feedback.block_reason}"
    candidatos = getattr(response, "candidates", None)
    if candidatos and candidatos[0].finish_reason:
        motivo = str(candidatos[0].finish_reason)
        if "MAX_TOKENS" in motivo:
            return "a resposta atingiu o limite de tokens"
        if "SAFETY" in motivo:
            return "resposta bloqueada pelo filtro de segurança"
        return f"motivo: {motivo}"
    return "resposta vazia"
