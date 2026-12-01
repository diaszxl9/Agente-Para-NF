import { Fragment, useState, type ReactNode } from "react";
import { GeminiApiKey } from "../components/GeminiApiKey";
import { Icon } from "../components/Icon";
import { Tabs } from "../components/Tabs";
import { ApiError, mensagemDeErro } from "../services/api";
import { definirChaveGemini, useChaveGemini } from "../services/geminiKey";
import { consultarRag } from "../services/consultaService";
import { CODIGO_CHAVE_RECUSADA } from "../services/notaFiscalService";
import type { ConsultaResponse, ModoRag } from "../types/consulta";

type Opcao = ModoRag | "comparar";

const NOME_MODO: Record<ModoRag, string> = {
  simples: "RAG Simples (palavras-chave)",
  embeddings: "RAG Embeddings (semântica)",
};

const EXEMPLOS = [
  "Qual o valor gasto em peças?",
  "Quais itens foram comprados, com quantidade e valor?",
  "Quantos litros de diesel foram comprados e por quanto?",
  "Quanto gastei com combustível?",
  "Quais contas a pagar ainda estão em aberto?",
  "Quem são os fornecedores com maior valor em compras?",
];

type Resultado = { modo: ModoRag } & ({ ok: true; dados: ConsultaResponse } | { ok: false; erro: string });

// Negrito (**texto**) e listas ("- item"): o suficiente para a resposta do LLM ficar legível sem biblioteca extra.
function negrito(linha: string): ReactNode[] {
  return linha.split(/(\*\*[^*]+\*\*)/g).map((parte, i) =>
    parte.startsWith("**") && parte.endsWith("**") ? (
      <strong key={i}>{parte.slice(2, -2)}</strong>
    ) : (
      <Fragment key={i}>{parte}</Fragment>
    ),
  );
}

function RespostaFormatada({ texto }: { texto: string }) {
  const blocos: ReactNode[] = [];
  let lista: string[] = [];
  const fecharLista = () => {
    if (lista.length) {
      blocos.push(
        <ul key={`l${blocos.length}`}>
          {lista.map((item, i) => (
            <li key={i}>{negrito(item)}</li>
          ))}
        </ul>,
      );
      lista = [];
    }
  };
  for (const linha of texto.split("\n")) {
    const item = linha.match(/^\s*[-*•]\s+(.*)$/);
    if (item) {
      lista.push(item[1]);
      continue;
    }
    fecharLista();
    if (linha.trim()) blocos.push(<p key={`p${blocos.length}`}>{negrito(linha)}</p>);
  }
  fecharLista();
  return <div className="rag-resposta">{blocos}</div>;
}

function ResultadoCard({ resultado }: { resultado: Resultado }) {
  const [verDocs, setVerDocs] = useState(false);
  return (
    <section className="card rag-card">
      <h2 className="card-title">
        <span className={`rag-modo rag-modo-${resultado.modo}`}>
          {resultado.modo === "simples" ? "Simples" : "Semântica"}
        </span>
        {NOME_MODO[resultado.modo]}
      </h2>

      {!resultado.ok ? (
        <div className="alert alert-error" role="alert">
          <Icon name="alert" />
          <span>{resultado.erro}</span>
        </div>
      ) : (
        <>
          <RespostaFormatada texto={resultado.dados.resposta} />
          <p className="muted small rag-meta">
            {resultado.dados.documentos.length} de {resultado.dados.total_documentos} documentos recuperados ·{" "}
            {(resultado.dados.tempo_ms / 1000).toFixed(1)} s · {resultado.dados.modelo}
            {resultado.dados.embeddings_gerados !== null &&
              ` · ${resultado.dados.embeddings_gerados} embedding(s) gerado(s) agora`}
            {resultado.dados.uso && resultado.dados.uso.total > 0 &&
              ` · tokens: ${resultado.dados.uso.entrada.toLocaleString("pt-BR")} entrada, ` +
                `${resultado.dados.uso.saida.toLocaleString("pt-BR")} saída` +
                (resultado.dados.uso.raciocinio ? `, ${resultado.dados.uso.raciocinio.toLocaleString("pt-BR")} raciocínio` : "") +
                ` (total ${resultado.dados.uso.total.toLocaleString("pt-BR")})`}
          </p>
          {resultado.dados.aviso && (
            <div className="alert alert-warning" role="status">
              <Icon name="alert" />
              <span>{resultado.dados.aviso}</span>
            </div>
          )}

          <button
            type="button"
            className="btn btn-ghost btn-sm rag-toggle"
            onClick={() => setVerDocs((v) => !v)}
            aria-expanded={verDocs}
          >
            <Icon name={verDocs ? "arrowUp" : "arrowDown"} size={15} />
            {verDocs ? "Ocultar" : "Ver"} contexto recuperado do banco
          </button>

          {verDocs && (
            <ol className="rag-docs">
              {resultado.dados.documentos.map((d) => (
                <li key={d.id} className="rag-doc">
                  <div className="rag-doc-head">
                    <strong>{d.titulo}</strong>
                    <span className="muted small nowrap">
                      [{d.id}] · {resultado.modo === "simples" ? "BM25" : "cosseno"} {d.score.toFixed(3)}
                    </span>
                  </div>
                  <pre>{d.texto}</pre>
                </li>
              ))}
            </ol>
          )}
        </>
      )}
    </section>
  );
}

export function ConsultaRagPage() {
  const geminiApiKey = useChaveGemini();
  const [versaoChave, setVersaoChave] = useState(0);
  const [pergunta, setPergunta] = useState("");
  const [opcao, setOpcao] = useState<Opcao>("simples");
  const [consultando, setConsultando] = useState(false);
  const [resultados, setResultados] = useState<Resultado[]>([]);
  const [perguntaFeita, setPerguntaFeita] = useState("");

  const texto = pergunta.trim();
  const pode = !!geminiApiKey && texto.length >= 3 && !consultando;

  async function consultar() {
    if (!pode || !geminiApiKey) return;
    const modos: ModoRag[] = opcao === "comparar" ? ["simples", "embeddings"] : [opcao];
    setConsultando(true);
    setResultados([]);
    setPerguntaFeita(texto);
    // Uma consulta de cada vez (nunca em paralelo): no plano gratuito do Gemini, chamadas simultâneas estouram o
    // limite de requisições por minuto.
    const respostas: Resultado[] = [];
    for (const modo of modos) {
      try {
        respostas.push({ modo, ok: true, dados: await consultarRag(texto, modo, geminiApiKey) });
      } catch (e) {
        if (e instanceof ApiError && e.codigo === CODIGO_CHAVE_RECUSADA) {
          definirChaveGemini(null);
          setVersaoChave((v) => v + 1);
        }
        respostas.push({ modo, ok: false, erro: mensagemDeErro(e) });
      }
    }
    setResultados(respostas);
    setConsultando(false);
  }

  return (
    <div className="page page-narrow">
      <header className="page-header">
        <h1>Consulta com Agente Inteligente (RAG)</h1>
        <p>Pergunte em linguagem natural sobre os dados do banco: contas, fornecedores, classificações e parcelas.</p>
      </header>

      <GeminiApiKey key={versaoChave} disabled={consultando} />

      <section className="card">
        <h2 className="card-title">Pergunta</h2>
        <p className="card-hint">Escolha o tipo de busca e digite a pergunta</p>

        <Tabs
          tabs={[
            { id: "simples", label: "RAG Simples" },
            { id: "embeddings", label: "RAG Embeddings" },
            { id: "comparar", label: "Comparar os dois" },
          ]}
          active={opcao}
          onChange={setOpcao}
        />

        <form
          className="rag-form"
          onSubmit={(e) => {
            e.preventDefault();
            consultar();
          }}
        >
          <textarea
            className="input rag-pergunta"
            aria-label="Pergunta"
            placeholder="Ex.: Qual o valor gasto em peças?"
            rows={3}
            maxLength={500}
            value={pergunta}
            disabled={consultando}
            onChange={(e) => setPergunta(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                consultar();
              }
            }}
          />
          <div className="chips" aria-label="Exemplos de perguntas">
            {EXEMPLOS.map((ex) => (
              <button
                key={ex}
                type="button"
                className="rag-exemplo"
                disabled={consultando}
                onClick={() => setPergunta(ex)}
              >
                {ex}
              </button>
            ))}
          </div>
          <button type="submit" className="btn btn-primary btn-block" disabled={!pode}>
            {consultando ? (
              <>
                <span className="spinner" aria-hidden="true" /> CONSULTANDO...
              </>
            ) : (
              <>
                <Icon name="search" /> CONSULTAR
              </>
            )}
          </button>
        </form>

        {!geminiApiKey && <p className="card-hint center">Valide a Gemini API Key para habilitar a consulta.</p>}
        {consultando && (
          <p className="card-hint center" role="status">
            Buscando no banco e elaborando a resposta com o Gemini...
          </p>
        )}
      </section>

      {resultados.length > 0 && (
        <>
          <p className="rag-pergunta-feita">
            <Icon name="search" size={16} /> <strong>{perguntaFeita}</strong>
          </p>
          <div className={resultados.length > 1 ? "rag-grid" : "rag-lista"}>
            {resultados.map((r) => (
              <ResultadoCard key={r.modo} resultado={r} />
            ))}
          </div>
        </>
      )}
    </div>
  );
}
