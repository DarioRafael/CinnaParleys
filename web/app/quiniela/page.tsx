"use client";

import { Trophy } from "@phosphor-icons/react";
import { Quiniela } from "@/components/quiniela";
import { PageHeader } from "@/components/ui";

export default function QuinielaPage() {
  return (
    <div className="space-y-6">
      <PageHeader duo={Trophy} tone="canela" kicker="a jugar" title="Quiniela">
        <p>
          Quién gana cada partido, con ventaja o dando puntos: tú decides qué lleva. Puedes irte con pocos, con los de un día o con{" "}
          <b>la bomba</b>: la semana completa. Cada una trae variantes, y puedes tocar cualquier pata para cambiarla.
        </p>
      </PageHeader>
      <Quiniela />
    </div>
  );
}
