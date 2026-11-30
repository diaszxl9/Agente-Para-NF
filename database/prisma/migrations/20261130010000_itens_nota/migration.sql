-- CreateTable
CREATE TABLE "itensnota" (
    "id" SERIAL NOT NULL,
    "movimento_id" INTEGER NOT NULL,
    "numero" INTEGER NOT NULL,
    "descricao" VARCHAR(500) NOT NULL,
    "quantidade" DECIMAL(18,4),
    "unidade" VARCHAR(20),
    "valor_unitario" DECIMAL(18,4),
    "valor_total" DECIMAL(14,2),

    CONSTRAINT "itensnota_pkey" PRIMARY KEY ("id")
);

-- CreateIndex
CREATE INDEX "itensnota_movimento_id_idx" ON "itensnota"("movimento_id");

-- CreateIndex
CREATE UNIQUE INDEX "itensnota_movimento_id_numero_key" ON "itensnota"("movimento_id", "numero");

-- AddForeignKey
ALTER TABLE "itensnota" ADD CONSTRAINT "itensnota_movimento_id_fkey" FOREIGN KEY ("movimento_id") REFERENCES "movimentocontas"("id") ON DELETE RESTRICT ON UPDATE CASCADE;

-- Restrições de domínio (CHECK), como na migration inicial.
ALTER TABLE "itensnota" ADD CONSTRAINT "itensnota_numero_check" CHECK ("numero" >= 1);
