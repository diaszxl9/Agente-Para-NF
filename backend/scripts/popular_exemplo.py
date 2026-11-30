"""Popula o banco com notas fiscais de EXEMPLO para demonstrar a consulta com RAG.

Usa o mesmo fluxo do botão "Lançar registro" (cria fornecedor, faturado, classificações, conta e parcelas).
Notas já lançadas são ignoradas, então pode rodar mais de uma vez. Grava no banco configurado no .env
(DATABASE_URL ou o SQLite local): não use em produção.

    cd backend
    .venv\\Scripts\\python.exe -m scripts.popular_exemplo
"""

from app.db import conectar
from app.schemas.nota_fiscal import NotaFiscalExtraida
from app.services import lancamento_service
from app.services.erros import NegocioError

FATURADO = {"nome_completo": "FAZENDA BOA ESPERANÇA - JOÃO PEREIRA", "cpf": "529.982.247-25"}
MANUT = "MANUTENÇÃO E OPERAÇÃO"


def _nota(fornecedor, cnpj, numero, emissao, itens, vencimentos, despesas):
    """itens: (descrição, quantidade, unidade, valor unitário). O total é dividido igualmente pelos vencimentos."""
    linhas = [
        {"descricao": d, "quantidade": q, "unidade": u, "valor_unitario": vu, "valor_total": round(q * vu, 2)}
        for d, q, u, vu in itens
    ]
    total = round(sum(i["valor_total"] for i in linhas), 2)
    base = round(total / len(vencimentos), 2)
    valores = [base] * (len(vencimentos) - 1) + [round(total - base * (len(vencimentos) - 1), 2)]
    return {
        "fornecedor": {"razao_social": fornecedor, "fantasia": None, "cnpj": cnpj},
        "faturado": FATURADO,
        "nota_fiscal": {"numero": numero, "data_emissao": emissao},
        "itens": linhas,
        "parcelas": [
            {"numero": i, "data_vencimento": v, "valor": valor}
            for i, (v, valor) in enumerate(zip(vencimentos, valores), 1)
        ],
        "valor_total": total,
        "despesas": [{"categoria": c, "subcategoria": s} for c, s in despesas],
    }


PECAS = [(MANUT, "Peças, Parafusos, Componentes Mecânicos")]
COMBUSTIVEL = [(MANUT, "Combustíveis e Lubrificantes")]

NOTAS = [
    _nota("AUTO PEÇAS RIO VERDE LTDA", "45.723.174/0001-10", "1001", "2026-09-03",
          [("Rolamento 6205", 4, "UN", 48.90), ("Parafuso sextavado 1/2", 50, "UN", 1.85),
           ("Retentor de óleo", 2, "UN", 36.40)],
          ["2026-10-03"], PECAS),
    _nota("AUTO PEÇAS RIO VERDE LTDA", "45.723.174/0001-10", "1088", "2026-10-14",
          [("Kit embreagem trator", 1, "KIT", 2180.00), ("Cruzeta cardã", 2, "UN", 160.00),
           ("Parafuso sextavado 1/2", 30, "UN", 1.90)],
          ["2026-11-14", "2026-12-14"], PECAS),
    _nota("POSTO TREVÃO COMBUSTÍVEIS LTDA", "11.444.777/0001-61", "55871", "2026-09-20",
          [("Óleo Diesel S10", 1200, "L", 5.89), ("Arla 32", 40, "L", 4.20)],
          ["2026-10-20"], COMBUSTIVEL),
    _nota("POSTO TREVÃO COMBUSTÍVEIS LTDA", "11.444.777/0001-61", "56102", "2026-10-22",
          [("Óleo Diesel S10", 900, "L", 6.05), ("Óleo lubrificante 15W40", 20, "L", 32.50)],
          ["2026-11-22"], COMBUSTIVEL),
    _nota("AGRO SEMENTES CERRADO S.A.", "60.701.190/0001-04", "9932", "2026-09-10",
          [("Semente de soja RR 40kg", 120, "SC", 450.00)],
          ["2026-10-10", "2026-11-10", "2026-12-10"], [("INSUMOS AGRÍCOLAS", "Sementes")]),
    _nota("TRANSPORTADORA GRÃO FORTE LTDA", "33.000.167/0001-01", "4410", "2026-10-30",
          [("Frete soja fazenda-armazém", 1, "SV", 3200.00)],
          ["2026-11-30"], [("SERVIÇOS OPERACIONAIS", "Frete e Transporte")]),
]


def main() -> None:
    conn = conectar()
    try:
        for n in NOTAS:
            dados = NotaFiscalExtraida.model_validate(n)
            try:
                r = lancamento_service.lancar(conn, dados, reativar_inativos=True)
                print(f"NF {n['nota_fiscal']['numero']}: lançada (conta ID {r.movimento.id})")
            except NegocioError as e:
                print(f"NF {n['nota_fiscal']['numero']}: ignorada ({e.message})")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
