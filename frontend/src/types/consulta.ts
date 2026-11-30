export type ModoRag = "simples" | "embeddings";

export interface DocumentoRecuperado {
  id: string;
  tipo: string;
  titulo: string;
  texto: string;
  score: number;
}

export interface ConsultaResponse {
  modo: ModoRag;
  pergunta: string;
  resposta: string;
  modelo: string;
  documentos: DocumentoRecuperado[];
  total_documentos: number;
  embeddings_gerados: number | null;
  tempo_ms: number;
  uso: UsoGemini | null;
  aviso: string | null;
}

export interface UsoGemini {
  entrada: number;
  saida: number;
  raciocinio: number;
  total: number;
  chamadas_llm: number;
  textos_embedding: number;
}
