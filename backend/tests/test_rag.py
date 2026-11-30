from app.db import conectar
from app.services import rag_service
from app.services.gemini_service import CODIGO_CHAVE_RECUSADA, GeminiError
from tests.conftest import FakeGemini
from tests.test_financeiro import nota

NOTA_DIESEL = nota()  # R$ 2.500,00: Combustíveis e Lubrificantes + Pneus, Filtros, Correias
NOTA_PECAS = nota(
    fornecedor={"razao_social": "AUTO PEÇAS RIO VERDE LTDA", "fantasia": None, "cnpj": "45.723.174/0001-10"},
    nota_fiscal={"numero": "777", "data_emissao": "2026-10-05"},
    itens=[
        {"descricao": "Parafuso sextavado", "quantidade": 50, "unidade": "UN", "valor_unitario": 1.5, "valor_total": 75.0},
        {"descricao": "Rolamento 6205", "quantidade": 2, "unidade": "UN", "valor_unitario": 385.45, "valor_total": 770.9},
    ],
    parcelas=[{"numero": 1, "data_vencimento": "2026-11-05", "valor": 845.9}],
    valor_total=845.9,
    despesas=[{"categoria": "MANUTENÇÃO E OPERAÇÃO", "subcategoria": "Peças, Parafusos, Componentes Mecânicos"}],
)


def lancar(client, *notas):
    for n in notas:
        r = client.post("/api/lancamentos", json={"dados": n})
        assert r.status_code == 201, r.text


def documentos():
    conn = conectar()
    try:
        return rag_service.montar_documentos(conn)
    finally:
        conn.close()


def test_documentos_trazem_totais_por_classificacao(client):
    lancar(client, NOTA_DIESEL, NOTA_PECAS)
    docs = {d.id: d for d in documentos()}

    # O lançamento classifica pela categoria: as duas notas caem em "MANUTENÇÃO E OPERAÇÃO".
    manutencao = next(d for d in docs.values() if d.titulo.startswith("Resumo da classificação MANUTENÇÃO"))
    assert "2 conta(s); valor total R$ 3.345,90; em aberto R$ 3.345,90" in manutencao.texto
    assert "AUTO PEÇAS RIO VERDE LTDA: R$ 845,90" in manutencao.texto
    assert "Valor total: R$ 845,90" in docs["pessoa:3"].texto or "R$ 845,90" in docs["pessoa:3"].texto
    assert "Contas a pagar (despesas, gastos): 2 conta(s); valor total R$ 3.345,90" in docs["geral"].texto
    assert "mes:2026-10" in docs and "mes:2026-09" in docs
    conta = docs["movimento:2"]
    assert "Nota fiscal nº 777" in conta.texto and "05/10/2026" in conta.texto


def test_radical_simples():
    assert rag_service.tokenizar("Qual o valor gasto em peças?") == ["valor", "gasto", "peca"]
    assert rag_service.tokenizar("fornecedores combustíveis notas") == ["fornecedor", "combustivel", "nota"]


def test_rag_simples_recupera_classificacao_de_pecas(client, usar_gemini):
    lancar(client, NOTA_DIESEL, NOTA_PECAS)
    fake = usar_gemini(FakeGemini(["Foram gastos **R$ 845,90** em peças."]))

    r = client.post("/api/consultas/rag", json={"pergunta": "Qual o valor gasto em peças?", "modo": "simples"})

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["resposta"] == "Foram gastos **R$ 845,90** em peças."
    assert body["modo"] == "simples" and body["embeddings_gerados"] is None
    ids = [d["id"] for d in body["documentos"]]
    # A nota e o fornecedor de peças vêm antes da nota de diesel.
    assert set(ids[:2]) == {"movimento:2", "pessoa:3"}
    assert "movimento:1" not in ids or ids.index("movimento:2") < ids.index("movimento:1")
    # O contexto recuperado e a pergunta vão no prompt; o modo simples não gera embeddings.
    assert "Qual o valor gasto em peças?" in fake.ultimo_prompt
    assert "R$ 845,90" in fake.ultimo_prompt
    assert fake.lotes_embeddings == []


def test_rag_simples_sem_termos_em_comum_envia_visao_geral(client, usar_gemini):
    fake = usar_gemini(FakeGemini())
    body = client.post("/api/consultas/rag", json={"pergunta": "xyzzy plugh?"}).json()
    assert [d["id"] for d in body["documentos"]] == ["geral"]
    assert "[geral]" in fake.ultimo_prompt


def test_rag_embeddings_busca_semantica_e_cache(client, usar_gemini):
    lancar(client, NOTA_DIESEL, NOTA_PECAS)
    fake = usar_gemini(FakeGemini())

    r = client.post("/api/consultas/rag", json={"pergunta": "quanto gastei com diesel?", "modo": "embeddings"})
    assert r.status_code == 200, r.text
    body = r.json()
    total = body["total_documentos"]
    assert body["embeddings_gerados"] == total
    # O tema "diesel/combustível" fica no topo, sem precisar da palavra exata.
    assert "Combust" in body["documentos"][0]["titulo"] or "Diesel" in body["documentos"][0]["texto"]
    tarefas = [t for t, _ in fake.lotes_embeddings]
    assert tarefas == ["RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"]

    # Segunda consulta: os documentos não mudaram, então só a pergunta é vetorizada.
    fake.lotes_embeddings.clear()
    body = client.post("/api/consultas/rag", json={"pergunta": "peças", "modo": "embeddings"}).json()
    assert body["embeddings_gerados"] == 0
    assert [t for t, _ in fake.lotes_embeddings] == ["RETRIEVAL_QUERY"]

    # Uma conta nova muda alguns documentos: só eles são recalculados.
    lancar(client, nota(nota_fiscal={"numero": "999", "data_emissao": "2026-09-30"}))
    body = client.post("/api/consultas/rag", json={"pergunta": "peças", "modo": "embeddings"}).json()
    assert 0 < body["embeddings_gerados"] < body["total_documentos"]


def test_embeddings_obsoletos_sao_removidos(client, usar_gemini):
    lancar(client, NOTA_PECAS)
    fake = usar_gemini(FakeGemini())
    conn = conectar()
    try:
        docs = rag_service.montar_documentos(conn)
        rag_service.sincronizar_embeddings(conn, docs, fake)
        conn.execute("INSERT INTO rag_embeddings (documento_id, hash, modelo, vetor) VALUES ('velho', 'x', 'y', '[1]')")
        conn.commit()
        vetores, gerados, _ = rag_service.sincronizar_embeddings(conn, docs, fake)
        ids = {r["documento_id"] for r in conn.execute("SELECT documento_id FROM rag_embeddings")}
    finally:
        conn.close()
    assert gerados == 0
    assert ids == {d.id for d in docs} == set(vetores)


def test_pergunta_invalida(client, usar_gemini):
    usar_gemini(FakeGemini())
    assert client.post("/api/consultas/rag", json={"pergunta": "  "}).status_code == 422
    assert client.post("/api/consultas/rag", json={"pergunta": "oi?", "modo": "outro"}).status_code == 422


def test_chave_recusada_propaga_codigo(client, usar_gemini):
    usar_gemini(FakeGemini(erro=GeminiError("recusada", 502, codigo=CODIGO_CHAVE_RECUSADA)))
    r = client.post("/api/consultas/rag", json={"pergunta": "total a pagar?"})
    assert r.status_code == 502
    assert r.json()["codigo"] == CODIGO_CHAVE_RECUSADA


def test_consulta_exige_login(anonimo):
    assert anonimo.post("/api/consultas/rag", json={"pergunta": "total a pagar?"}).status_code == 401


# ---------- Itens das notas ----------
NOTA_PECAS_2 = nota(
    fornecedor={"razao_social": "AUTO PEÇAS RIO VERDE LTDA", "fantasia": None, "cnpj": "45.723.174/0001-10"},
    nota_fiscal={"numero": "801", "data_emissao": "2026-11-02"},
    itens=[{"descricao": "PARAFUSO SEXTAVADO", "quantidade": 30, "unidade": "UN", "valor_unitario": 1.7}],
    parcelas=[{"numero": 1, "data_vencimento": "2026-12-02", "valor": 51.0}],
    valor_total=51.0,
    despesas=[{"categoria": "MANUTENÇÃO E OPERAÇÃO", "subcategoria": "Peças, Parafusos, Componentes Mecânicos"}],
)


def test_lancamento_grava_itens_da_nota(client):
    lancar(client, NOTA_PECAS)
    conta = client.get("/api/contas/1").json()
    assert conta["itens"] == [
        {"numero": 1, "descricao": "Parafuso sextavado", "quantidade": 50.0, "unidade": "UN",
         "valor_unitario": 1.5, "valor_total": 75.0},
        {"numero": 2, "descricao": "Rolamento 6205", "quantidade": 2.0, "unidade": "UN",
         "valor_unitario": 385.45, "valor_total": 770.9},
    ]


def test_documentos_de_itens_somam_todas_as_compras(client):
    lancar(client, NOTA_DIESEL, NOTA_PECAS, NOTA_PECAS_2)
    docs = {d.id: d for d in documentos()}

    # O mesmo item escrito de formas diferentes é agrupado: 50 + 30 unidades, R$ 75,00 + R$ 51,00.
    parafuso = docs["item:parafusosextavado"]
    assert "Comprado em 2 nota(s)" in parafuso.texto
    assert "Quantidade total comprada: 80 UN." in parafuso.texto
    assert "Valor total gasto com este item: R$ 126,00." in parafuso.texto
    assert "NF 777 de 05/10/2026, AUTO PEÇAS RIO VERDE LTDA: Parafuso sextavado: 50 UN × R$ 1,50 = R$ 75,00" in parafuso.texto
    assert "NF 801 de 02/11/2026" in parafuso.texto and "30 UN × R$ 1,70 = R$ 51,00" in parafuso.texto

    # A conta lista todos os itens e o catálogo traz todos os produtos.
    assert "- Rolamento 6205: 2 UN × R$ 385,45 = R$ 770,90" in docs["movimento:2"].texto
    catalogo = docs["itens"].texto
    for nome in ("Óleo Diesel S10", "Filtro", "Parafuso sextavado", "Rolamento 6205"):
        assert f"- {nome}:" in catalogo
    assert "4 item(ns) distinto(s)" in catalogo


def test_pergunta_sobre_item_recupera_o_item(client, usar_gemini):
    lancar(client, NOTA_DIESEL, NOTA_PECAS, NOTA_PECAS_2)
    fake = usar_gemini(FakeGemini())
    body = client.post(
        "/api/consultas/rag", json={"pergunta": "Quantos parafusos foram comprados e qual o valor?", "modo": "simples"}
    ).json()
    assert body["documentos"][0]["id"] == "item:parafusosextavado"
    assert "Quantidade total comprada: 80 UN" in fake.ultimo_prompt
    assert "liste TODOS os itens" in fake.ultimo_prompt


def test_documento_longo_e_dividido_em_partes():
    texto = "\n".join(f"- item {i}: " + "x" * 90 for i in range(80))
    doc = rag_service.Documento("itens", "resumo", "Catálogo", texto)
    partes = rag_service._dividir(doc)
    assert len(partes) > 1
    assert [p.id for p in partes[:2]] == ["itens", "itens#2"]
    assert all(len(p.texto) <= rag_service._TAMANHO_CHUNK for p in partes)
    assert partes[0].titulo == f"Catálogo (parte 1/{len(partes)})"
    assert "\n".join(p.texto for p in partes) == texto  # nada se perde


def test_pergunta_sobre_itens_leva_o_catalogo_completo(client, usar_gemini):
    lancar(client, NOTA_DIESEL, NOTA_PECAS, NOTA_PECAS_2)
    fake = usar_gemini(FakeGemini())
    body = client.post("/api/consultas/rag", json={"pergunta": "Quais itens foram comprados?"}).json()
    assert "itens" in [d["id"] for d in body["documentos"]]
    assert "Catálogo com TODOS os itens" in fake.ultimo_prompt


def test_nota_lancada_sem_itens_pode_ter_os_itens_completados(client):
    # Simula uma nota lançada antes de os itens serem gravados.
    lancar(client, nota(itens=[]))
    assert client.get("/api/contas/1").json()["itens"] == []

    analise = client.post("/api/lancamentos/analisar", json=NOTA_DIESEL).json()
    assert analise["completar_itens_movimento_id"] == 1 and analise["pendencias"] == []

    r = client.post("/api/lancamentos", json={"dados": NOTA_DIESEL})
    assert r.status_code == 201, r.text
    assert r.json()["mensagem"] == "Itens da nota registrados com sucesso."
    assert [i["descricao"] for i in client.get("/api/contas/1").json()["itens"]] == ["Óleo Diesel S10", "Filtro"]
    assert len(client.get("/api/contas?tipo=PAGAR").json()) == 1  # nenhuma conta nova

    # Com os itens já gravados, volta a ser bloqueada como nota duplicada.
    analise = client.post("/api/lancamentos/analisar", json=NOTA_DIESEL).json()
    assert analise["completar_itens_movimento_id"] is None
    assert any("já foi lançada" in p for p in analise["pendencias"])


def test_cota_acaba_no_meio_dos_embeddings_segue_com_base_parcial(client, usar_gemini, monkeypatch):
    lancar(client, NOTA_DIESEL, NOTA_PECAS)
    monkeypatch.setattr(rag_service, "LOTE_EMBEDDINGS", 5)
    fake = usar_gemini(FakeGemini())
    original = fake.gerar_embeddings
    lotes_documento = []

    def com_cota(textos, tarefa):
        if tarefa == "RETRIEVAL_DOCUMENT":
            lotes_documento.append(1)
            if len(lotes_documento) == 2:
                raise GeminiError("Limite por minuto", 429)
        return original(textos, tarefa)

    fake.gerar_embeddings = com_cota
    r = client.post("/api/consultas/rag", json={"pergunta": "diesel", "modo": "embeddings"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["embeddings_gerados"] == 5 and "cota por minuto" in body["aviso"]
    assert len(body["documentos"]) <= 5 + 4

    # Na próxima consulta (cota renovada), só o que faltou é vetorizado.
    fake.gerar_embeddings = original
    body = client.post("/api/consultas/rag", json={"pergunta": "diesel", "modo": "embeddings"}).json()
    assert body["aviso"] is None
    assert body["embeddings_gerados"] == body["total_documentos"] - 5


def test_sem_nenhum_embedding_o_429_chega_ao_usuario(client, usar_gemini):
    lancar(client, NOTA_DIESEL)
    usar_gemini(FakeGemini(erro=GeminiError("Limite por minuto", 429)))
    r = client.post("/api/consultas/rag", json={"pergunta": "diesel", "modo": "embeddings"})
    assert r.status_code == 429
