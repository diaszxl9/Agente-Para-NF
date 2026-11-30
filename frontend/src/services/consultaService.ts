import type { ConsultaResponse, ModoRag } from "../types/consulta";
import { request } from "./api";

// O backend pode levar até GEMINI_TEMPO_MAXIMO_SECONDS (240 s): na primeira consulta semântica gera os embeddings
// de toda a base e, se a cota por minuto do Gemini acabar, espera o tempo sugerido pelo Google e tenta de novo.
const CONSULTA_TIMEOUT_MS = 260_000;

export function consultarRag(pergunta: string, modo: ModoRag, geminiApiKey: string): Promise<ConsultaResponse> {
  return request<ConsultaResponse>(
    "/api/consultas/rag",
    {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Gemini-Api-Key": geminiApiKey },
      body: JSON.stringify({ pergunta, modo }),
    },
    CONSULTA_TIMEOUT_MS,
  );
}
