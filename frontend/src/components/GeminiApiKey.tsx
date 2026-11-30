import { useEffect, useState } from "react";
import { mensagemDeErro } from "../services/api";
import { definirChaveGemini, useChaveGemini } from "../services/geminiKey";
import { validarGeminiApiKey } from "../services/geminiService";
import { Icon } from "./Icon";

type Status = { tipo: "valida" | "invalida" | "erro"; mensagem: string } | null;

const VALIDA_EM_OUTRA_TELA = "API Key válida (já validada nesta sessão).";

interface GeminiApiKeyProps {
  disabled?: boolean;
}

// A chave validada é compartilhada entre as telas (services/geminiKey), só em memória: não vai para
// localStorage/sessionStorage. Validar em uma tela libera a outra.
export function GeminiApiKey({ disabled }: GeminiApiKeyProps) {
  const chaveValida = useChaveGemini();
  const [apiKey, setApiKey] = useState(chaveValida ?? "");
  const [validando, setValidando] = useState(false);
  const [status, setStatus] = useState<Status>(chaveValida ? { tipo: "valida", mensagem: VALIDA_EM_OUTRA_TELA } : null);

  // Validada ou descartada em outra tela: acompanha.
  useEffect(() => {
    if (chaveValida) {
      setApiKey((atual) => {
        if (atual.trim() !== chaveValida) setStatus({ tipo: "valida", mensagem: VALIDA_EM_OUTRA_TELA });
        return chaveValida;
      });
    } else {
      setStatus((s) => (s?.tipo === "valida" ? null : s));
    }
  }, [chaveValida]);

  function alterar(valor: string) {
    setApiKey(valor);
    setStatus(null);
    definirChaveGemini(null);
  }

  async function validar() {
    const chave = apiKey.trim();
    if (!chave || validando) return;
    setValidando(true);
    setStatus(null);
    try {
      const r = await validarGeminiApiKey(chave);
      setStatus({ tipo: r.valida ? "valida" : "invalida", mensagem: r.mensagem });
      definirChaveGemini(r.valida ? chave : null);
    } catch (e) {
      setStatus({ tipo: "erro", mensagem: mensagemDeErro(e) });
      definirChaveGemini(null);
    } finally {
      setValidando(false);
    }
  }

  return (
    <section className="card">
      <h2 className="card-title">Gemini API Key</h2>
      <p className="card-hint">Informe e valide sua chave para habilitar a extração e a consulta com IA</p>

      <form
        className="key-row"
        onSubmit={(e) => {
          e.preventDefault();
          validar();
        }}
      >
        <input
          className="input"
          type="password"
          aria-label="Gemini API Key"
          placeholder="Cole aqui a sua Gemini API Key"
          autoComplete="off"
          spellCheck={false}
          value={apiKey}
          disabled={disabled || validando}
          onChange={(e) => alterar(e.target.value)}
        />
        <button type="submit" className="btn btn-secondary" disabled={disabled || validando || !apiKey.trim()}>
          {validando ? (
            <>
              <span className="spinner spinner-dark" aria-hidden="true" /> Validando...
            </>
          ) : (
            "Validar API Key"
          )}
        </button>
      </form>

      {status && (
        <div
          className={`alert ${status.tipo === "valida" ? "alert-success" : "alert-error"}`}
          role={status.tipo === "valida" ? "status" : "alert"}
        >
          <Icon name={status.tipo === "valida" ? "check" : "alert"} />
          <span>{status.mensagem}</span>
        </div>
      )}
    </section>
  );
}
