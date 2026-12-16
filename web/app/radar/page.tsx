"use client";

import { Brain, Crosshair, FirstAid, Lightning, Sparkle, Warning } from "@phosphor-icons/react";
import clsx from "clsx";
import Link from "next/link";
import { useState } from "react";
import { Pick, american, pct, useApi } from "@/lib/api";
import { IconTile, PIcon, Tone } from "@/components/icons";
import { AddToParlay } from "@/components/parlay";
import { Empty, Headshot, Loading, PageHeader, SectionTitle, Segmented } from "@/components/ui";

type Rec = { n: number; hit: number | null; por_temporada?: Record<string, { n: number; hit: number }> } | null;
type Op = {
  pick_id: string; game_id: string; player_id: string; titulo: string; nombre: string; equipo: string; rival?: string;
  posicion: string; headshot?: string | null; partido: string; kickoff: string; lado: string; linea: number;
  momio?: number | null; casa?: string | null; prob: number; prob_mercado?: number | null; proyeccion?: number | null;
  senales: string[]; estrellas: number; por_que: string[]; contexto: string[]; elite: boolean; super_elite: boolean; pick: Pick;
};
type Ben = { game_id: string; equipo: string; volumen: string; total_libre?: number; faltan: [string, number, number][];
  absorben: { nombre: string; posicion: string; headshot?: string | null; ia_pts: number; parejo_pts: number; habitual: number }[] };
type Radar = {
  semana?: number; oportunidades: Op[]; beneficiados: Ben[]; nota?: string;
  tocado?: { activa: boolean; record?: { n?: number; acierto?: number }; min_n: number; min_hit: number };
  record?: Record<string, { n: number; salieron: number; acierto: number; decia: number }>;
  validacion?: { ia_bajas?: Rec; elite_ia?: Rec; tocado?: Rec; obvio_mas?: Rec; referencia_elite_menos?: Rec;
    absorcion?: { tgt?: { con_bajas?: { mae_proporcional: number; mae_ia: number } }; car?: { con_bajas?: { mae_proporcional: number; mae_ia: number } } } };
};

const SEN: Record<string, { label: string; icon: PIcon; tone: Tone; desc: string }> = {
  ia_bajas: { label: "IA de bajas", icon: Brain, tone: "lila",
    desc: "Faltan compañeros y todos esperan que este jugador herede su volumen. La IA, que aprendió de 10 temporadas cómo se reparte de verdad, dice que no le va a tocar tanto. Cinna también va al Menos." },
  elite_ia: { label: "Élite + IA", icon: Lightning, tone: "miel",
    desc: "Una Más/Menos Élite al Menos, en un equipo con bajas, donde la IA de bajas está de acuerdo." },
  tocado: { label: "Llega tocado", icon: FirstAid, tone: "rosa",
    desc: "Receptor o corredor con noticia de lesión, práctica limitada o en duda en los últimos 6 días, que sí juega. En prueba: el 64% salió de los mismos datos con que se descubrió y en semanas reales no se sostuvo, así que sólo es contexto hasta que acierte en semanas nuevas." },
  elite: { label: "Élite", icon: Sparkle, tone: "canela",
    desc: "Cinna y el meta-modelo (entrenado con apuestas reales) van del mismo lado." },
};

function RecTxt({ r }: { r?: Rec }) {
  if (!r?.n || r.hit == null) return <span className="text-mute">sin récord todavía</span>;
  return <><b className="text-ink">{pct(r.hit)}</b> <span className="text-mute">en {r.n.toLocaleString("es-MX")} casos</span></>;
}

function Badge({ s }: { s: string }) {
  const d = SEN[s];
  if (!d) return null;
  return (
    <span className={clsx("inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 text-[11px] font-semibold", `tone-${d.tone}`)}
      style={{ background: "var(--tb)", color: "var(--ti)" }}>
      <d.icon size={13} weight="duotone" />{d.label}
    </span>
  );
}

function OpCard({ o, i }: { o: Op; i: number }) {
  const [open, setOpen] = useState(i < 3);
  return (
    <div className="card card-lift p-4">
      <div className="flex items-start gap-3">
        <Headshot src={o.headshot} name={o.nombre} size={46} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">{o.senales.map((s) => <Badge key={s} s={s} />)}</div>
          <Link href={`/jugador/${o.player_id}`} className="mt-1 block font-display text-[16px] font-bold leading-snug text-ink hover:underline">{o.titulo}</Link>
          <div className="mt-0.5 text-xs text-mute">
            {o.partido} · {o.posicion}{o.proyeccion != null && <> · proyecta {o.proyeccion}</>}
            {o.momio != null && <> · {o.casa} {american(o.momio)}</>}
          </div>
        </div>
        <div className="shrink-0 text-right">
          <div className="font-display text-[26px] font-bold leading-none text-ink tnum">{pct(o.prob)}</div>
          <div className="mt-1 text-[11px] text-mute">casa {pct(o.prob_mercado)}</div>
        </div>
      </div>
      <div className="mt-3 space-y-1.5">
        {o.por_que.map((t, k) => (
          <div key={k} className="flex gap-2 text-sm text-ink2"><span className="mt-[7px] h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--brand)]" />{t}</div>
        ))}
      </div>
      {open && o.contexto.length > 0 && (
        <div className="mt-3 space-y-1 rounded-lg bg-s2 px-3 py-2.5">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-mute">Contexto</div>
          {o.contexto.map((t, k) => <div key={k} className="text-[13px] leading-snug text-ink2">{t}</div>)}
        </div>
      )}
      <div className="mt-3 flex items-center justify-between gap-2">
        <button onClick={() => setOpen(!open)} className="text-xs font-medium text-brand hover:underline">
          {open ? "Ocultar contexto" : "Ver contexto"}
        </button>
        <AddToParlay pick={o.pick} />
      </div>
    </div>
  );
}

export default function RadarPage() {
  const { data, isLoading } = useApi<Radar>("/api/radar");
  const [f, setF] = useState<"todas" | "ia" | "tocado" | "elite">("todas");
  const v = data?.validacion ?? {};
  const ops = (data?.oportunidades ?? []).filter((o) =>
    f === "todas" ? true : f === "ia" ? o.senales.some((s) => s === "ia_bajas" || s === "elite_ia")
      : f === "tocado" ? o.senales.includes("tocado") : o.senales.includes("elite"));
  const abT = v.absorcion?.tgt?.con_bajas, abC = v.absorcion?.car?.con_bajas;
  const mejora = (x?: { mae_proporcional: number; mae_ia: number }) => (x ? Math.round((1 - x.mae_ia / x.mae_proporcional) * 100) : null);
  const rec = data?.record ?? {};

  return (
    <div className="space-y-6">
      <PageHeader duo={Crosshair} tone="lila" kicker="a jugar" title={`Radar de oportunidades${data?.semana ? ` · semana ${data.semana}` : ""}`}>
        <p>A quién apostarle y por qué. Cinna cruza las bajas de cada equipo, las noticias de lesiones y prácticas, y sus picks Élite,
          y sólo usa señales que le ganaron a la línea real en temporadas que no vio.</p>
      </PageHeader>

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {(["ia_bajas", "elite_ia", "tocado"] as const).map((k) => {
          const d = SEN[k];
          const r = v[k];
          if (k === "tocado") {
            const t = data?.tocado;
            return (
              <div key={k} className="card p-4">
                <div className="flex items-center gap-2.5">
                  <IconTile icon={d.icon} tone={d.tone} size={34} iconSize={19} />
                  <div className="font-display text-[15px] font-bold text-ink">{d.label}</div>
                  <span className="ml-auto rounded-md bg-s2 px-2 py-0.5 text-[11px] font-semibold text-mute">{t?.activa ? "Activa" : "En prueba"}</span>
                </div>
                <div className="mt-2 text-sm">
                  {t?.record?.n ? <><b className="text-ink">{pct(t.record.acierto)}</b> <span className="text-mute">en {t.record.n} casos reales</span></>
                    : <span className="text-mute">sin récord todavía</span>}
                </div>
                <div className="mt-0.5 text-[11px] text-mute">Vuelve a contar con {t?.min_n ?? 60} casos y {pct(t?.min_hit ?? 0.55)} o más</div>
                <p className="mt-2 text-[13px] leading-snug text-ink2">{d.desc}</p>
              </div>
            );
          }
          return (
            <div key={k} className="card p-4">
              <div className="flex items-center gap-2.5">
                <IconTile icon={d.icon} tone={d.tone} size={34} iconSize={19} />
                <div className="font-display text-[15px] font-bold text-ink">{d.label}</div>
              </div>
              <div className="mt-2 text-sm"><RecTxt r={r} /></div>
              {r?.por_temporada && (
                <div className="mt-0.5 text-[11px] text-mute tnum">
                  {Object.entries(r.por_temporada).filter(([, x]) => x.n >= 20).map(([s, x]) => `${s}: ${pct(x.hit)}`).join(" · ")}
                </div>
              )}
              <p className="mt-2 text-[13px] leading-snug text-ink2">{d.desc}</p>
            </div>
          );
        })}
        <div className="card p-4">
          <div className="flex items-center gap-2.5">
            <IconTile icon={Warning} tone="neutro" size={34} iconSize={19} />
            <div className="font-display text-[15px] font-bold text-ink">Lo obvio no paga</div>
          </div>
          <div className="mt-2 text-sm"><RecTxt r={v.obvio_mas} /></div>
          <p className="mt-2 text-[13px] leading-snug text-ink2">
            El Más del que «hereda» el volumen de una baja. La casa ya lo mete en la línea, por eso aquí sale como contexto, no como apuesta.
          </p>
        </div>
      </div>

      {Object.keys(rec).length > 0 && (
        <div className="card p-4 text-sm text-ink2">
          <b className="text-ink">Récord real del radar:</b>{" "}
          {Object.entries(rec).map(([k, x]) => `${k === "todas" ? "todas" : SEN[k]?.label ?? k} ${pct(x.acierto)} (${x.salieron}/${x.n}, decía ${pct(x.decia)})`).join(" · ")}
        </div>
      )}

      <div>
        <SectionTitle icon={Crosshair} tone="lila">Las oportunidades</SectionTitle>
        <div className="-mt-1 mb-3 overflow-x-auto">
          <Segmented value={f} onChange={setF} options={[
            { value: "todas", label: "Todas" }, { value: "ia", label: "IA de bajas" },
            { value: "elite", label: "Élite" },
          ]} />
        </div>
        {isLoading && !data ? <Loading label="Buscando oportunidades…" /> : ops.length === 0 ? (
          <Empty mood="think">No hay oportunidades con esta señal por ahora. Se actualiza cada hora con noticias y líneas nuevas.</Empty>
        ) : (
          <div className="grid gap-3 lg:grid-cols-2">{ops.map((o, i) => <OpCard key={o.pick_id} o={o} i={i} />)}</div>
        )}
        {data?.nota && <p className="mt-3 text-xs text-mute">{data.nota}</p>}
      </div>

      {(data?.beneficiados ?? []).length > 0 && (
        <div>
          <SectionTitle icon={Brain} tone="lila">Quién se queda con el volumen de los que faltan</SectionTitle>
          <p className="-mt-1 mb-3 max-w-3xl text-sm text-ink2">
            La IA de absorción aprendió de 2016 a 2025 cómo se reparten de verdad los pases y acarreos cuando falta alguien.
            Con bajas se equivoca {mejora(abT) ?? "—"}% menos en targets y {mejora(abC) ?? "—"}% menos en acarreos que el reparto parejo.
            Esto explica la semana; para apostar, mira las oportunidades de arriba.
          </p>
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {(data?.beneficiados ?? []).map((b) => (
              <Link key={`${b.game_id}${b.equipo}${b.volumen}`} href={`/partido/${b.game_id}`} className="card card-lift block p-4">
                <div className="flex items-baseline justify-between gap-2">
                  <div className="font-display text-[15px] font-bold text-ink">{b.equipo} · {b.volumen}</div>
                  {b.total_libre != null && <div className="text-xs text-mute">{pct(b.total_libre)} libre</div>}
                </div>
                {b.faltan.length > 0 && (
                  <div className="mt-1 text-xs text-ink2">
                    Faltan o en duda: {b.faltan.map(([n, , pp]) => `${n}${pp > 0 ? ` (${pct(pp)} de jugar)` : ""}`).join(", ")}
                  </div>
                )}
                <div className="mt-3 space-y-2">
                  {b.absorben.map((a) => (
                    <div key={a.nombre} className="flex items-center gap-2.5">
                      <Headshot src={a.headshot} name={a.nombre} size={28} />
                      <div className="min-w-0 flex-1">
                        <div className="truncate text-sm text-ink">{a.nombre} <span className="text-[11px] text-mute">{a.posicion}</span></div>
                        <div className="text-[11px] text-mute tnum">
                          IA {a.ia_pts > 0 ? "+" : ""}{a.ia_pts} pts · parejo {a.parejo_pts > 0 ? "+" : ""}{a.parejo_pts} · habitual {a.habitual}%
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              </Link>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
