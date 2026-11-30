-- CreateTable
CREATE TABLE "rag_embeddings" (
    "documento_id" VARCHAR(80) NOT NULL,
    "hash" VARCHAR(64) NOT NULL,
    "modelo" VARCHAR(120) NOT NULL,
    "vetor" TEXT NOT NULL,
    "data_atualizacao" TIMESTAMPTZ(0) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "rag_embeddings_pkey" PRIMARY KEY ("documento_id")
);
