import pytest
from google.genai import errors

from app.config import Settings
from app.services import gemini_service
from app.services.gemini_service import GeminiError, GeminiService


class _Resp:
    def __init__(self, text):
        self.text = text


class _FakeModels:
    def __init__(self, result):
        self.result = result
        self.kwargs = None

    def generate_content(self, **kwargs):
        self.kwargs = kwargs
        if isinstance(self.result, Exception):
            raise self.result
        return _Resp(self.result)


class _FakeClient:
    instance = None

    def __init__(self, **kwargs):
        self.init_kwargs = kwargs
        self.models = _FakeModels(_FakeClient.result)
        _FakeClient.instance = self


@pytest.fixture
def servico(monkeypatch):
    monkeypatch.setattr(gemini_service.genai, "Client", _FakeClient)
    monkeypatch.setattr(gemini_service.time, "sleep", lambda _s: None)
    # Retentativas ligadas aqui para testar a lógica; o padrão é 1 (sem retentativas).
    return GeminiService(Settings(GEMINI_MODEL="modelo-x", GEMINI_MAX_TENTATIVAS=4, _env_file=None), "chave-teste")


def test_envia_pdf_inline_com_json_e_temperatura_zero(servico):
    _FakeClient.result = '{"ok": true}'
    assert servico.gerar_json(b"%PDF-1.4 conteudo", "meu prompt") == '{"ok": true}'

    kwargs = _FakeClient.instance.models.kwargs
    assert kwargs["model"] == "modelo-x"
    parte_pdf, prompt = kwargs["contents"]
    assert parte_pdf.inline_data.mime_type == "application/pdf"
    assert parte_pdf.inline_data.data == b"%PDF-1.4 conteudo"
    assert prompt == "meu prompt"
    assert kwargs["config"].response_mime_type == "application/json"
    assert kwargs["config"].temperature == 0
    assert kwargs["config"].thinking_config.thinking_level == "MINIMAL"


def test_padrao_faz_uma_unica_chamada_em_503(monkeypatch):
    chamadas = []

    def gerar(self, **kwargs):
        chamadas.append(1)
        raise errors.ServerError(503, {"error": {"message": "high demand"}})

    monkeypatch.setattr(gemini_service.genai, "Client", _FakeClient)
    monkeypatch.setattr(_FakeModels, "generate_content", gerar)
    _FakeClient.result = None
    servico = GeminiService(Settings(_env_file=None), "chave-teste")
    with pytest.raises(GeminiError):
        servico.gerar_json(b"%PDF-", "p")
    assert len(chamadas) == 1


@pytest.mark.parametrize(
    "codigo, status",
    [(429, 429), (401, 502), (403, 502), (404, 502), (400, 422), (500, 502)],
)
def test_mapeia_erros_da_api(servico, codigo, status):
    cls = errors.ClientError if codigo < 500 else errors.ServerError
    _FakeClient.result = cls(codigo, {"error": {"message": "segredo interno"}})
    with pytest.raises(GeminiError) as info:
        servico.gerar_json(b"%PDF-", "p")
    assert info.value.status_code == status
    assert "segredo interno" not in info.value.message


def test_falha_de_rede_vira_erro_amigavel(servico):
    _FakeClient.result = TimeoutError("timeout")
    with pytest.raises(GeminiError) as info:
        servico.gerar_json(b"%PDF-", "p")
    assert info.value.status_code == 502


def test_resposta_vazia(servico):
    _FakeClient.result = "   "
    with pytest.raises(GeminiError):
        servico.gerar_json(b"%PDF-", "p")


def test_sem_chave_nao_cria_cliente():
    servico = GeminiService(Settings(_env_file=None), "")
    with pytest.raises(GeminiError) as info:
        servico.gerar_json(b"%PDF-", "p")
    assert info.value.status_code == 400


def test_usa_a_chave_informada_pelo_usuario(servico):
    _FakeClient.result = '{"ok": true}'
    servico.gerar_json(b"%PDF-", "p")
    assert _FakeClient.instance.init_kwargs["api_key"] == "chave-teste"


def test_validar_chave_valida(servico, monkeypatch):
    chamadas = []
    monkeypatch.setattr(_FakeModels, "get", lambda self, **kw: chamadas.append(kw), raising=False)
    assert servico.validar_chave() is True
    assert chamadas[0]["model"] == "modelo-x"


@pytest.mark.parametrize("codigo", [400, 401, 403])
def test_validar_chave_recusada(servico, monkeypatch, codigo):
    def get(self, **kwargs):
        raise errors.ClientError(codigo, {"error": {"message": "API key not valid"}})

    monkeypatch.setattr(_FakeModels, "get", get, raising=False)
    assert servico.validar_chave() is False


@pytest.mark.parametrize(
    "erro, status",
    [
        (errors.ClientError(429, {"error": {"message": "quota"}}), 429),
        (errors.ServerError(503, {"error": {"message": "indisponivel"}}), 502),
        (ConnectionError("sem rede"), 502),
    ],
)
def test_validar_chave_erros_de_conexao_ou_api(servico, monkeypatch, erro, status):
    def get(self, **kwargs):
        raise erro

    monkeypatch.setattr(_FakeModels, "get", get, raising=False)
    with pytest.raises(GeminiError) as info:
        servico.validar_chave()
    assert info.value.status_code == status


def test_repete_em_503_transitorio_e_acaba_funcionando(servico, monkeypatch):
    respostas = [
        errors.ServerError(503, {"error": {"message": "high demand"}}),
        errors.ServerError(503, {"error": {"message": "high demand"}}),
        '{"ok": true}',
    ]

    def gerar(**kwargs):
        r = respostas.pop(0)
        if isinstance(r, Exception):
            raise r
        return _Resp(r)

    _FakeClient.result = None
    monkeypatch.setattr(_FakeModels, "generate_content", lambda self, **kw: gerar(**kw))
    assert servico.gerar_json(b"%PDF-", "p") == '{"ok": true}'
    assert respostas == []


def test_503_persistente_esgota_tentativas(servico, monkeypatch):
    chamadas = []

    def gerar(self, **kwargs):
        chamadas.append(1)
        raise errors.ServerError(503, {"error": {"message": "high demand"}})

    _FakeClient.result = None
    monkeypatch.setattr(_FakeModels, "generate_content", gerar)
    with pytest.raises(GeminiError) as info:
        servico.gerar_json(b"%PDF-", "p")
    assert info.value.status_code == 502
    assert len(chamadas) == 4


def test_erro_de_cliente_nao_e_repetido(servico, monkeypatch):
    chamadas = []

    def gerar(self, **kwargs):
        chamadas.append(1)
        raise errors.ClientError(400, {"error": {"message": "pdf ruim"}})

    _FakeClient.result = None
    monkeypatch.setattr(_FakeModels, "generate_content", gerar)
    with pytest.raises(GeminiError):
        servico.gerar_json(b"%PDF-", "p")
    assert len(chamadas) == 1


def test_chave_invalida_na_extracao_nao_vira_erro_de_pdf(servico):
    """O Gemini devolve 400 (API_KEY_INVALID) para chave inválida, não 401."""
    _FakeClient.result = errors.ClientError(
        400, {"error": {"message": "API key not valid. Please pass a valid API key.", "status": "INVALID_ARGUMENT"}}
    )
    with pytest.raises(GeminiError) as info:
        servico.gerar_json(b"%PDF-", "p")
    assert info.value.status_code == 502
    assert info.value.codigo == gemini_service.CODIGO_CHAVE_RECUSADA


def test_prazo_total_esgotado_nao_chama_o_gemini(servico, monkeypatch):
    chamadas = []
    monkeypatch.setattr(_FakeModels, "generate_content", lambda self, **kw: chamadas.append(1))
    servico._prazo = gemini_service.time.monotonic()  # prazo já vencido
    with pytest.raises(GeminiError) as info:
        servico.gerar_json(b"%PDF-", "p")
    assert info.value.status_code == 504
    assert chamadas == []


def test_timeout_da_chamada_respeita_o_prazo_restante(servico):
    _FakeClient.result = '{"ok": true}'
    servico._prazo = gemini_service.time.monotonic() + 30
    servico.gerar_json(b"%PDF-", "p")
    timeout = _FakeClient.instance.models.kwargs["config"].http_options.timeout
    assert 25_000 <= timeout <= 30_000


def test_nao_repete_503_se_o_prazo_nao_permite(servico, monkeypatch):
    chamadas = []

    def gerar(self, **kwargs):
        chamadas.append(1)
        servico._prazo = gemini_service.time.monotonic() + 3  # sobra menos que o mínimo para outra chamada
        raise errors.ServerError(503, {"error": {"message": "high demand"}})

    monkeypatch.setattr(_FakeModels, "generate_content", gerar)
    with pytest.raises(GeminiError):
        servico.gerar_json(b"%PDF-", "p")
    assert len(chamadas) == 1


def _erro_429(mensagem, atraso=None):
    erro = {"code": 429, "message": mensagem, "status": "RESOURCE_EXHAUSTED"}
    if atraso:
        erro["details"] = [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": atraso}]
    return errors.ClientError(429, {"error": erro})


class _Embedding:
    def __init__(self, values):
        self.values = values


class _RespEmbeddings:
    def __init__(self, n):
        self.embeddings = [_Embedding([0.1, 0.2]) for _ in range(n)]


def test_429_por_minuto_nos_embeddings_espera_o_tempo_sugerido_e_tenta_de_novo(monkeypatch):
    esperas, chamadas = [], []

    def embed(self, **kwargs):
        chamadas.append(1)
        if len(chamadas) == 1:
            raise _erro_429("Quota exceeded for metric embed_content_free_tier_requests", "12s")
        return _RespEmbeddings(len(kwargs["contents"]))

    monkeypatch.setattr(gemini_service.genai, "Client", _FakeClient)
    monkeypatch.setattr(_FakeModels, "embed_content", embed, raising=False)
    monkeypatch.setattr(gemini_service.time, "sleep", esperas.append)
    _FakeClient.result = None
    servico = GeminiService(Settings(GEMINI_MAX_TENTATIVAS=2, _env_file=None), "chave-teste")
    assert servico.gerar_embeddings(["a", "b"], "RETRIEVAL_DOCUMENT") == [[0.1, 0.2], [0.1, 0.2]]
    assert esperas == [12.0] and len(chamadas) == 2


@pytest.mark.parametrize("operacao", ["extracao", "consulta"])
def test_429_por_minuto_na_extracao_e_consulta_nao_repete(monkeypatch, operacao):
    """Como antes do RAG: um 429 não gera novas chamadas (não gasta mais da cota por minuto)."""
    esperas, chamadas = [], []

    def gerar(self, **kwargs):
        chamadas.append(1)
        raise _erro_429("Quota exceeded for metric generate_content_free_tier_requests", "12s")

    monkeypatch.setattr(gemini_service.genai, "Client", _FakeClient)
    monkeypatch.setattr(_FakeModels, "generate_content", gerar)
    monkeypatch.setattr(gemini_service.time, "sleep", esperas.append)
    _FakeClient.result = None
    servico = GeminiService(Settings(GEMINI_MAX_TENTATIVAS=4, _env_file=None), "chave-teste")
    with pytest.raises(GeminiError) as info:
        if operacao == "extracao":
            servico.gerar_json(b"%PDF-", "p")
        else:
            servico.gerar_texto("pergunta")
    assert info.value.status_code == 429 and "12 s" in info.value.message
    assert len(chamadas) == 1 and esperas == []


def test_503_espera_pelo_menos_2_s_entre_tentativas(servico, monkeypatch):
    esperas = []
    monkeypatch.setattr(gemini_service.time, "sleep", esperas.append)
    _FakeClient.result = errors.ServerError(503, {"error": {"message": "high demand"}})
    with pytest.raises(GeminiError):
        servico.gerar_json(b"%PDF-", "p")
    assert esperas == [2.0, 4.0, 8.0]


def test_429_de_cota_diaria_nao_repete_e_explica(servico):
    _FakeClient.result = _erro_429("Quota exceeded, quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier", "40s")
    with pytest.raises(GeminiError) as info:
        servico.gerar_texto("pergunta")
    assert info.value.status_code == 429 and "DIÁRIA" in info.value.message


def test_429_sem_tentativas_informa_quanto_esperar(monkeypatch):
    monkeypatch.setattr(gemini_service.genai, "Client", _FakeClient)
    _FakeClient.result = _erro_429("Quota exceeded per minute", "20s")
    servico = GeminiService(Settings(GEMINI_MAX_TENTATIVAS=1, _env_file=None), "chave-teste")
    with pytest.raises(GeminiError) as info:
        servico.gerar_texto("pergunta")
    assert info.value.status_code == 429 and "20 s" in info.value.message


def test_registra_tokens_usados(servico):
    from google.genai import types

    resp = _Resp("resposta")
    resp.usage_metadata = types.GenerateContentResponseUsageMetadata(
        prompt_token_count=1200, candidates_token_count=150, thoughts_token_count=30, total_token_count=1380
    )
    _FakeClient.result = "resposta"
    servico._get_client().models.generate_content = lambda **kw: resp
    assert servico.gerar_texto("pergunta") == "resposta"
    assert servico.uso["entrada"] == 1200 and servico.uso["total"] == 1380 and servico.uso["chamadas_llm"] == 1
