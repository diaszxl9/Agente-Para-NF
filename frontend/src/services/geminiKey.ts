import { useSyncExternalStore } from "react";

// Gemini API Key validada, compartilhada pelas telas (extração e consulta com RAG).
// Fica só na memória da aba: não vai para localStorage/sessionStorage e some ao recarregar ou sair.
let chave: string | null = null;
const ouvintes = new Set<() => void>();

export function obterChaveGemini(): string | null {
  return chave;
}

export function definirChaveGemini(valor: string | null): void {
  if (valor === chave) return;
  chave = valor;
  ouvintes.forEach((ouvinte) => ouvinte());
}

function observar(ouvinte: () => void): () => void {
  ouvintes.add(ouvinte);
  return () => {
    ouvintes.delete(ouvinte);
  };
}

export function useChaveGemini(): string | null {
  return useSyncExternalStore(observar, obterChaveGemini);
}
