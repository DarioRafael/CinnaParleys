"use client";

import { ArrowsLeftRight, Bomb, CaretDown, Check, Copy, Lightning, Sparkle, Target, Trophy, WarningCircle } from "@phosphor-icons/react";
import clsx from "clsx";
import Link from "next/link";
import { useEffect, useState } from "react";
import { kickoffLabel, pct, useApi } from "@/lib/api";
import { IconTile, PIcon, Tone } from "./icons";
import { useTeams } from "./teams";
import { Empty, Loading, TeamLogo } from "./ui";

type Pata = { game_id: string; equipo: string; rival: string; linea: number | null; texto: string; dec: number; fuente: string; prob: number; sorpresa: boolean };
type Boleto = { n: number; prob: number; pago: number; pago_justo: number | null; precios_reales: boolean; patas: Pata[];
  cambios: { game_id: string; entra: string; sale: string; prob: number }[] };
type Q = { clave: string; titulo: string; desc: string; partidos: number; boletos: Boleto[]; prob_alguna: number; alcanza: number; aciertos_esperados: number };
type Juego = { game_id: string; home: string; away: string; kickoff: string; dia: string; fav: string; dog: string; p: Record<string, number>;
  dec: Record<string, number>; marcador: [number, number]; resultados: { texto: string; prob: number; gana: string }[];
  razones: Record<string, string[]>; avisos: string[]; pata: { equipo: string; linea: number | null; texto: string; prob: number; dec: number; fuente: string };
  playdoit: boolean; principal: Record<string, number>; opciones: Record<string, Op[]> };
type Op = { linea: number; prob: number; dec: number; fuente: string };
type Tam = { semanas: number; partidos: number; aciertos: number; completa: number; con5: number; con8: number };
type Resp = {
  error?: string; semana: number; tipos: Tipo[]; con_playdoit: number; semanas: { semana: number; partidos: number }[]; dias: { dia: string; texto: string; n: number }[];
  juegos: Juego[]; quinielas: Q[]; historial: { temporadas: string; tam: Record<string, Tam> } | null;
  record: { semanas: { semana: number; partidos: number; aciertos: number }[]; partidos: number; aciertos: number; cinna: number; corta: number; completas: number };
};

type Tipo = "gana" | "mas" | "menos";
const TIPOS: { v: Tipo; t: string; d: string }[] = [
  { v: "gana", t: "Ganar", d: "Que tu equipo gane, no importa por cuánto." },
  { v: "mas", t: "Ventaja (+)", d: "Tu equipo empieza con puntos a favor: +3.5 acierta si gana o si pierde por 3 o menos." },
  { v: "menos", t: "Dando puntos (−)", d: "El favorito tiene que ganar por más: −3.5 acierta si gana por 4 o más. Paga mejor y sale menos." },
];
const MEZCLA: Record<string, string> = {
  "gana,mas": "Cinna pone a ganar a los favoritos claros y les da ventaja a los parejos.",
  "gana,menos": "Cinna les quita puntos a los favoritos y deja en ganar a los que no aguantan.",
  "mas,menos": "Cinna les quita puntos a los fuertes y les da ventaja a los parejos.",
  "gana,mas,menos": "Cinna usa de todo: en cada partido, la línea que deja la pata en 70% o más.",
};
const etq = (t: string, l: number | null | undefined) => (l ? `${t} ${l > 0 ? "+" : "−"}${Math.abs(l)}` : `${t} gana`);
const quees = (l: number | null) => !l ? "" : l > 0 ? `gana o pierde por ${Math.floor(l)} o menos` : `gana por ${Math.ceil(-l)} o más`;

const ESTILO: Record<string, { icon: PIcon; tone: Tone }> = {
  cinna: { icon: Sparkle, tone: "rosa" }, corta: { icon: Target, tone: "menta" }, grande: { icon: Trophy, tone: "miel" },
  sorpresas: { icon: Lightning, tone: "lila" }, bomba: { icon: Bomb, tone: "canela" }, tuya: { icon: Check, tone: "cielo" },
};

/** 27% · 1.2% · 0.16% */
const prob = (p: number) => (p >= 0.1 ? pct(p) : p >= 0.01 ? pct(p, 1) : p >= 0.0001 ? pct(p, 2) : "<0.01%");
const deCada = (p: number) => (p <= 0 ? "" : 1 / p < 1.5 ? "casi siempre" : `1 de cada ${Math.round(1 / p).toLocaleString("es-MX")}`);
const veces = (x: number) => `${x >= 100 ? Math.round(x).toLocaleString("es-MX") : x.toFixed(2)}x`;
const lista = (xs: string[]) => xs.length < 2 ? xs.join("") : `${xs.slice(0, -1).join(", ")} y ${xs[xs.length - 1]}`;

function Copiar({ b }: { b: Boleto }) {
  const [ok, setOk] = useState(false);
  return (
    <button onClick={async () => {
      try {
        await navigator.clipboard.writeText(b.patas.map((p) => p.texto).join("\n"));
        setOk(true); setTimeout(() => setOk(false), 1600);
      } catch { /* sin permiso del navegador */ }
    }} className="inline-flex items-center gap-1.5 rounded-xl border border-line bg-s1 px-3 py-1.5 text-xs font-semibold text-ink2 hover:text-ink">
      {ok ? <Check size={14} className="text-good" /> : <Copy size={14} />}{ok ? "Copiada" : "Copiar"}
    </button>
  );
}

type Cambiar = (g: string, t: string, linea?: number, pago?: string) => void;

type Cara = { texto: string; linea: number | null; prob: number; dec: number; fuente: string; pago_justo: number; regresa: number };
type Comp = { error?: string; opinion?: string; cinna?: Cara; actual?: Cara; tuya?: Cara; veredicto?: string; gana?: string; ojo?: string };

/** Cambiar una pata: equipo, línea de la casa o la que viste en otra casa, con la opinión de Cinna. */
function Editor({ j, equipo, linea, dec, fuente, onCambiar, onSoltar }: {
  j: Juego; equipo: string; linea: number | null; dec: number; fuente: string; onCambiar: Cambiar; onSoltar?: () => void;
}) {
  const teams = useTeams();
  const [otra, setOtra] = useState("");
  const [pago, setPago] = useState("");
  const [ver, setVer] = useState<{ l: string; p: string } | null>(null);
  const qs = new URLSearchParams({ game_id: j.game_id, equipo, linea: String(linea ?? 0) });
  if (fuente !== "estimado") qs.set("pago", String(dec));
  if (ver) { qs.set("tuya", ver.l); if (ver.p) qs.set("tu_pago", ver.p); }
  const { data: c, isLoading } = useApi<Comp>(`/api/quiniela/comparar?${qs}`, { keepPreviousData: true, revalidateOnFocus: false });
  const ops = j.opciones[equipo];
  const enLista = ops.some((o) => o.linea === (linea ?? 0));
  const cinnaOtra = c?.cinna && (c.cinna.linea ?? 0) !== (linea ?? 0);
  return (
    <div className="space-y-3 rounded-xl border border-line bg-s2/60 p-3 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        {[j.away, j.home].map((t) => (
          <button key={t} onClick={() => { if (t !== equipo) { setVer(null); onCambiar(j.game_id, t); } }} aria-pressed={t === equipo}
            className={clsx("inline-flex items-center gap-1.5 rounded-lg border px-2 py-1 font-semibold", t === equipo ? "border-brand bg-brand-soft text-ink" : "border-line bg-s1 text-ink2")}>
            <TeamLogo team={teams[t] ?? { abbr: t }} size={18} />{t}
          </button>
        ))}
        <select aria-label={`Línea de ${equipo}`} value={String(linea ?? 0)} onChange={(e) => { setVer(null); onCambiar(j.game_id, equipo, Number(e.target.value)); }}
          className="min-w-0 basis-full rounded-lg border border-line bg-s1 px-2 py-1.5 font-semibold text-ink outline-none focus:border-brand">
          {!enLista && <option value={String(linea ?? 0)}>{etq(equipo, linea)} · la tuya</option>}
          {ops.map((o) => <option key={o.linea} value={String(o.linea)}>{etq(equipo, o.linea)} · sale {pct(o.prob)} · paga {o.dec.toFixed(2)}x{o.linea === j.principal[equipo] ? " · la principal" : ""}</option>)}
        </select>
      </div>
      {c?.error ? <p className="text-critical">{c.error}</p> : c?.opinion && (
        <div className="flex flex-wrap items-center gap-2 leading-relaxed text-ink2">
          <span className="basis-full">{c.opinion}</span>
          {cinnaOtra && c.cinna && (
            <button onClick={() => { setVer(null); onCambiar(j.game_id, equipo, c.cinna?.linea ?? 0); }}
              className="rounded-lg border border-line bg-s1 px-2.5 py-1 font-semibold text-ink hover:bg-s2">Poner {etq(equipo, c.cinna.linea)}</button>
          )}
        </div>
      )}
      <form onSubmit={(e) => { e.preventDefault(); if (otra.trim()) setVer({ l: otra.trim(), p: pago.trim() }); }} className="space-y-2 border-t border-line pt-3">
        <div className="font-semibold text-ink">¿Ves otra línea en tu casa?</div>
        <div className="flex flex-wrap items-center gap-2">
          <input value={otra} onChange={(e) => setOtra(e.target.value)} placeholder="+15.5" aria-label="Línea que viste"
            className="w-20 rounded-lg border border-line bg-s1 px-2 py-1.5 text-ink outline-none focus:border-brand" />
          <input value={pago} onChange={(e) => setPago(e.target.value)} placeholder="Paga 1.74 o -135" aria-label="Pago que viste, opcional"
            className="w-36 rounded-lg border border-line bg-s1 px-2 py-1.5 text-ink outline-none focus:border-brand" />
          <button type="submit" disabled={!otra.trim()} className="rounded-lg bg-brand-fill px-3 py-1.5 font-semibold text-on-brand disabled:opacity-50">Comparar</button>
        </div>
        {ver && isLoading && <p className="text-mute">Comparando…</p>}
        {ver && c?.tuya && c.veredicto && (
          <div className="space-y-2 rounded-lg border border-line bg-s1 p-2.5">
            <p className="leading-relaxed text-ink">{c.veredicto}</p>
            {c.ojo && <p className="flex items-start gap-1.5 text-warning"><WarningCircle size={14} weight="fill" className="mt-0.5 shrink-0" />{c.ojo}</p>}
            <button type="button" onClick={() => { const t = c.tuya; if (t) { onCambiar(j.game_id, equipo, t.linea ?? 0, ver.p ? String(t.dec) : undefined); setVer(null); setOtra(""); setPago(""); } }}
              className="rounded-lg border border-line px-2.5 py-1 font-semibold text-ink hover:bg-s2">Usar {etq(equipo, c.tuya.linea)}</button>
          </div>
        )}
      </form>
      <div className="flex flex-wrap items-center gap-3 border-t border-line pt-2.5">
        {onSoltar && <button onClick={onSoltar} className="font-semibold text-brand hover:underline">Que la escoja Cinna</button>}
        <Link href={`/partido/${j.game_id}`} className="font-semibold text-ink2 hover:text-ink hover:underline">Ver el partido</Link>
        <span className="ml-auto text-mute">Pago: {fuente === "estimado" ? "estimado" : fuente === "tuyo" ? "el que tú pusiste" : fuente === "Playdoit" ? "de Playdoit" : "promedio de 8 casas"}</span>
      </div>
    </div>
  );
}

function Tarjeta({ q, ancha, juegos, fijos, onCambiar, onSoltar }: {
  q: Q; ancha?: boolean; juegos: Record<string, Juego>; fijos: Record<string, string>; onCambiar: Cambiar; onSoltar: (g: string) => void;
}) {
  const teams = useTeams();
  const [n, setN] = useState(1);
  const [todas, setTodas] = useState(false);
  const [abierta, setAbierta] = useState<string | null>(null);
  const b = q.boletos.find((x) => x.n === n) ?? q.boletos[0];
  const E = ESTILO[q.clave] ?? ESTILO.cinna;
  const cambio = new Set(b.cambios.map((c) => c.game_id));
  const vars = todas ? q.boletos : q.boletos.slice(0, 5);
  return (
    <div className={clsx("card flex flex-col overflow-hidden", ancha && "lg:col-span-2")}>
      <div className="flex items-start gap-3 p-4 pb-3">
        <IconTile icon={E.icon} tone={E.tone} size={42} />
        <div className="min-w-0 flex-1">
          <div className="font-display text-[17px] font-semibold leading-tight text-ink">{q.titulo}</div>
          <p className="mt-0.5 text-xs leading-snug text-mute">{q.desc}</p>
        </div>
        <div className="shrink-0 text-right">
          <div className="font-display text-[26px] font-semibold leading-none text-ink tnum">{prob(b.prob)}</div>
          <div className="mt-1 text-[11px] text-mute">sale {deCada(b.prob)}</div>
        </div>
      </div>

      <div className="px-4 pb-3">
        <div className="mb-1.5 text-xs font-semibold text-ink2">¿Sospechas otro resultado?</div>
        <div className="flex flex-wrap gap-1.5">
          {vars.map((x) => (
            <button key={x.n} onClick={() => setN(x.n)} aria-pressed={x.n === b.n}
              className={clsx("rounded-xl border px-2.5 py-1.5 text-left text-xs transition-colors",
                x.n === b.n ? "border-brand bg-brand-soft text-ink" : "border-line bg-s1 text-ink2 hover:text-ink")}>
              <span className="font-semibold">{x.n === 1 ? "Principal" : lista(x.cambios.map((c) => c.entra.endsWith(" gana") ? `Gana ${c.entra.slice(0, -5)}` : c.entra.replace("-", "−")))}</span>
              <span className="tnum ml-1.5 text-mute">{prob(x.prob)}</span>
            </button>
          ))}
          {q.boletos.length > 5 && (
            <button onClick={() => setTodas((v) => !v)} className="inline-flex items-center gap-1 rounded-xl px-2 py-1.5 text-xs font-semibold text-ink2 hover:bg-s2">
              <CaretDown size={13} className={clsx("transition-transform", todas && "rotate-180")} />{todas ? "Menos" : `${q.boletos.length - 5} más`}
            </button>
          )}
        </div>
      </div>

      <ul className={clsx("grid flex-1 content-start gap-1.5 px-4 pb-4", ancha ? "sm:grid-cols-2 xl:grid-cols-3" : "grid-cols-1")}>
        {b.patas.map((p) => (
          <li key={p.game_id} className={clsx(abierta === p.game_id && "col-span-full space-y-1.5")}>
            <button onClick={() => setAbierta(abierta === p.game_id ? null : p.game_id)} aria-expanded={abierta === p.game_id} title="Cambiar esta pata"
              className={clsx("flex w-full items-center gap-2.5 rounded-xl border px-3 py-2 text-left hover:bg-s2",
                cambio.has(p.game_id) || fijos[p.game_id] ? "border-brand bg-brand-soft" : "border-line bg-s1")}>
              <TeamLogo team={teams[p.equipo] ?? { abbr: p.equipo }} size={26} />
              <span className="min-w-0 flex-1 text-sm leading-snug">{p.linea
                ? <><b className="text-ink">{etq(p.equipo, p.linea)}</b> <span className="text-mute">contra {p.rival}</span>
                  <span className="block text-[11px] text-mute">{quees(p.linea)}</span></>
                : <><b className="text-ink">{p.equipo}</b> <span className="text-mute">le gana a {p.rival}</span></>}</span>
              {cambio.has(p.game_id) ? <ArrowsLeftRight size={15} className="shrink-0 text-brand" aria-label="Cambió en esta variante" />
                : fijos[p.game_id] ? <Check size={15} weight="bold" className="shrink-0 text-brand" aria-label="La escogiste tú" />
                : p.sorpresa ? <Lightning size={15} weight="fill" className="shrink-0 text-warning" aria-label="Sorpresa" /> : null}
              <span className="shrink-0 text-right"><span className="tnum block text-sm font-semibold text-ink2">{pct(p.prob)}</span>
                <span className="tnum block text-[11px] text-mute">{p.dec.toFixed(2)}x</span></span>
              <CaretDown size={13} className={clsx("shrink-0 text-mute transition-transform", abierta === p.game_id && "rotate-180")} />
            </button>
            {abierta === p.game_id && juegos[p.game_id] && (
              <Editor j={juegos[p.game_id]} equipo={p.equipo} linea={p.linea} dec={p.dec} fuente={p.fuente}
                onCambiar={(...a) => { setN(1); onCambiar(...a); }} onSoltar={fijos[p.game_id] ? () => onSoltar(p.game_id) : undefined} />
            )}
          </li>
        ))}
      </ul>

      <div className="border-t border-line bg-s2/60 px-4 py-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
          <div><span className="text-mute">Paga aprox. </span><b className="font-display text-base text-ink tnum">{veces(b.pago)}</b></div>
          <div><span className="text-mute">Vale la pena si paga más de </span><b className="font-display text-base text-ink tnum">{b.pago_justo ? veces(b.pago_justo) : "—"}</b></div>
          <div className="ml-auto"><Copiar b={b} /></div>
        </div>
        <p className="mt-2 leading-relaxed text-ink2">
          Con las {q.boletos.length} variantes juntas, hay <b className="tnum text-ink">{prob(q.prob_alguna)}</b> de que una salga completa.{" "}
          {q.alcanza > 1 ? <>Juega máximo {q.alcanza}: con más, aunque pegues una podrías no recuperar lo que costaron todas.</>
            : <>Aquí juega sólo una: si pega la principal, no paga lo que cuestan dos.</>}
        </p>
      </div>
    </div>
  );
}

function Tablero({ d, fijos, sin, onCambiar, onSoltar, onSin }: {
  d: Resp; fijos: Record<string, string>; sin: string[]; onCambiar: Cambiar; onSoltar: (g: string) => void; onSin: (g: string) => void;
}) {
  const teams = useTeams();
  const [abierto, setAbierto] = useState<string | null>(null);
  return (
    <div className="card p-4 sm:p-5">
      <div className="font-display text-base font-semibold text-ink">Partido por partido</div>
      <p className="mb-3 mt-0.5 text-xs text-mute">Toca un equipo para irte con él: todas las quinielas de arriba se rearman con tu elección. Tócalo otra vez para soltarlo.</p>
      <div className="divide-y divide-line">
        {d.juegos.map((j) => {
          const fuera = sin.includes(j.game_id);
          const ab = abierto === j.game_id;
          const mioT = (fijos[j.game_id] ?? "").split(":")[0];
          return (
            <div key={j.game_id} className="py-2.5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="w-full text-[11px] text-mute sm:w-36">{kickoffLabel(j.kickoff)}</span>
                <div className={clsx("grid min-w-0 flex-[1_1_100%] grid-cols-2 gap-2 sm:flex-1", fuera && "opacity-40")}>
                  {[j.away, j.home].map((t) => {
                    const mio = mioT === t;
                    return (
                      <button key={t} disabled={fuera} onClick={() => (mio ? onSoltar(j.game_id) : onCambiar(j.game_id, t))} aria-pressed={mio}
                        className={clsx("flex items-center gap-2 rounded-xl border px-2.5 py-1.5 text-sm transition-colors",
                          mio ? "border-brand bg-brand-soft" : "border-line bg-s1 hover:bg-s2")}>
                        <TeamLogo team={teams[t] ?? { abbr: t }} size={22} />
                        <b className="text-ink">{t}</b>
                        {mio && <Check size={14} weight="bold" className="text-brand" />}
                        <span className={clsx("tnum ml-auto", t === j.fav ? "font-semibold text-ink" : "text-mute")}>{pct(j.p[t])}</span>
                      </button>
                    );
                  })}
                </div>
                <button onClick={() => onSin(j.game_id)} className="ml-auto rounded-lg sm:ml-0 px-2 py-1 text-xs font-semibold text-ink2 hover:bg-s2 hover:text-ink">
                  {fuera ? "Meter" : "Quitar"}
                </button>
                <button onClick={() => setAbierto(ab ? null : j.game_id)} aria-expanded={ab} aria-label={`Ver resultados de ${j.away} contra ${j.home}`}
                  className="rounded-lg p-1.5 text-ink2 hover:bg-s2 hover:text-ink"><CaretDown size={15} className={clsx("transition-transform", ab && "rotate-180")} /></button>
              </div>
              {!fuera && (
                <div className="mt-1.5 text-xs sm:pl-[9.5rem]"><span className="text-mute">{mioT ? "Tú pones" : "Cinna pone"}</span>{" "}
                  <b className="text-ink">{etq(j.pata.equipo, j.pata.linea)}</b> <span className="tnum text-mute">{pct(j.pata.prob)}</span></div>
              )}
              {j.avisos.map((a) => (
                <div key={a} className="mt-1.5 flex items-start gap-1.5 text-xs text-warning"><WarningCircle size={14} weight="fill" className="mt-0.5 shrink-0" />{a}</div>
              ))}
              {ab && !fuera && (
                <div className="mt-2.5"><Editor j={j} equipo={j.pata.equipo} linea={j.pata.linea} dec={j.pata.dec} fuente={j.pata.fuente}
                  onCambiar={onCambiar} onSoltar={mioT ? () => onSoltar(j.game_id) : undefined} /></div>
              )}
              {ab && (
                <div className="mt-2.5 grid gap-4 rounded-xl bg-s2/60 p-3 text-xs md:grid-cols-2">
                  <div>
                    <div className="mb-1.5 font-semibold text-ink">Los tres resultados, del más al menos probable</div>
                    {j.resultados.map((r, i) => (
                      <div key={r.texto} className="flex items-center gap-2 py-0.5">
                        <span className="tnum w-4 text-mute">{i + 1}</span><span className="flex-1 text-ink2">{r.texto}</span>
                        <b className="tnum text-ink">{pct(r.prob)}</b>
                      </div>
                    ))}
                    <div className="mt-1.5 text-mute">Marcador medio: {j.away} {j.marcador[0]}, {j.home} {j.marcador[1]}</div>
                  </div>
                  <div className="space-y-2">
                    {[j.fav, j.dog].map((t) => (j.razones[t]?.length ? (
                      <div key={t}>
                        <div className="font-semibold text-ink">A favor de {t}</div>
                        {j.razones[t].map((x) => <div key={x} className="text-ink2">· {x}</div>)}
                      </div>
                    ) : null))}
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

const chip = (on: boolean) => clsx("rounded-xl border px-3 py-1.5 text-sm font-semibold transition-colors",
  on ? "border-brand bg-brand-soft text-ink" : "border-line bg-s1 text-ink2 hover:text-ink");

const GUARDA = "cinna-quiniela";

export function Quiniela() {
  const [semana, setSemana] = useState<number | null>(null);
  const [dias, setDias] = useState<string[]>([]);
  const [cuantos, setCuantos] = useState(0);
  const [tipos, setTipos] = useState<Tipo[]>(["gana", "mas"]);
  const [fijos, setFijos] = useState<Record<string, string>>({});
  const [sin, setSin] = useState<string[]>([]);
  const [listo, setListo] = useState(false);
  // se acuerda de lo que escogiste (sólo en este navegador)
  useEffect(() => {
    try {
      const g = JSON.parse(localStorage.getItem(GUARDA) ?? "{}");
      if (Array.isArray(g.tipos)) { const t = TIPOS.map((x) => x.v).filter((v) => g.tipos.includes(v)); if (t.length) setTipos(t); }
      if (g.fijos && typeof g.fijos === "object") setFijos(g.fijos);
      if (Array.isArray(g.sin)) setSin(g.sin);
    } catch { /* nada guardado */ }
    setListo(true);
  }, []);
  useEffect(() => {
    if (!listo) return;
    try { localStorage.setItem(GUARDA, JSON.stringify({ tipos, fijos, sin })); } catch { /* navegación privada */ }
  }, [listo, tipos, fijos, sin]);
  const q = new URLSearchParams();
  if (tipos.join() !== "gana,mas") q.set("tipos", tipos.join());
  if (semana) q.set("semana", String(semana));
  if (dias.length) q.set("dias", [...dias].sort().join(","));
  if (cuantos) q.set("n", String(cuantos));
  const fx = Object.entries(fijos).sort().map(([g, t]) => `${g}:${t}`).join(",");
  if (fx) q.set("fijos", fx);
  if (sin.length) q.set("sin", [...sin].sort().join(","));
  const { data: d, error } = useApi<Resp>(listo ? `/api/quiniela${q.size ? `?${q}` : ""}` : null, { keepPreviousData: true, revalidateOnFocus: false });
  if (error && !d) return <Empty>No pude cargar la quiniela. Intenta otra vez en un momento.</Empty>;
  if (!d) return <Loading />;
  if (d.error) return <Empty>{d.error}</Empty>;
  const h = d.historial?.tam;
  const limpio = () => { setDias([]); setCuantos(0); setFijos({}); setSin([]); };
  const porId = Object.fromEntries(d.juegos.map((j) => [j.game_id, j]));
  const cambiar: Cambiar = (g, t, l, p) => setFijos((v) => ({ ...v, [g]: [t, l == null ? null : String(l), p ?? null].filter((x) => x != null).join(":") }));
  const soltar = (g: string) => setFijos((v) => { const c = { ...v }; delete c[g]; return c; });
  const tocado = dias.length > 0 || cuantos > 0 || d.juegos.some((j) => fijos[j.game_id] || sin.includes(j.game_id));
  return (
    <div className="space-y-5">
      <div className="card space-y-3 p-4">
        {d.semanas.length > 1 && (
          <div className="flex flex-wrap items-center gap-2"><span className="w-20 text-xs font-semibold text-mute">Semana</span>
            {d.semanas.map((s) => (
              <button key={s.semana} aria-pressed={d.semana === s.semana} className={chip(d.semana === s.semana)}
                onClick={() => { setSemana(s.semana); limpio(); }}>{s.semana}</button>
            ))}
          </div>
        )}
        <div>
          <div className="flex flex-wrap items-center gap-2"><span className="w-20 text-xs font-semibold text-mute">Que tenga</span>
            {TIPOS.map((m) => {
              const on = tipos.includes(m.v);
              return (
                <button key={m.v} className={clsx(chip(on), "inline-flex items-center gap-1.5")} aria-pressed={on} title={on && tipos.length === 1 ? "Deja al menos una prendida" : undefined}
                  onClick={() => setTipos((v) => on ? (v.length > 1 ? v.filter((x) => x !== m.v) : v) : TIPOS.map((x) => x.v).filter((x) => x === m.v || v.includes(x)))}>
                  {on && <Check size={13} weight="bold" className="text-brand" />}{m.t}</button>
              );
            })}
          </div>
          <p className="mt-1.5 text-xs leading-relaxed text-ink2 sm:pl-[5.5rem]">{tipos.length === 1 ? TIPOS.find((m) => m.v === tipos[0])?.d : MEZCLA[tipos.join()]} Prende o apaga las que quieras.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2"><span className="w-20 text-xs font-semibold text-mute">Días</span>
          <button className={chip(!dias.length)} aria-pressed={!dias.length} onClick={() => setDias([])}>Toda la semana</button>
          {d.dias.map((x) => (
            <button key={x.dia} className={chip(dias.includes(x.dia))} aria-pressed={dias.includes(x.dia)}
              onClick={() => setDias((v) => v.includes(x.dia) ? v.filter((y) => y !== x.dia) : [...v, x.dia])}>
              <span className="capitalize">{x.texto}</span> <span className="tnum text-mute">{x.n}</span>
            </button>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-2"><span className="w-20 text-xs font-semibold text-mute">Partidos</span>
          <button className={chip(!cuantos)} aria-pressed={!cuantos} onClick={() => setCuantos(0)}>Que decida Cinna</button>
          {[2, 4, 6, 7, 10, 12].filter((x) => x <= d.juegos.length).map((x) => (
            <button key={x} className={chip(cuantos === x)} aria-pressed={cuantos === x} onClick={() => setCuantos(x)}>{x}</button>
          ))}
          {tocado && <button onClick={limpio} className="ml-auto text-xs font-semibold text-brand hover:underline">Empezar de cero</button>}
        </div>
      </div>

      {d.quinielas.length === 0
        ? <Empty>Con esa selección queda menos de dos partidos. Agrega otro día o vuelve a meter alguno.</Empty>
        : <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-2">
            {d.quinielas.map((x) => <Tarjeta key={`${d.semana}|${tipos.join()}|${x.clave}`} q={x} ancha={x.partidos > 8} juegos={porId} fijos={fijos} onCambiar={cambiar} onSoltar={soltar} />)}
          </div>}

      <p className="px-1 text-xs leading-relaxed text-mute">
        {d.con_playdoit > 0 ? `${d.con_playdoit} de ${d.juegos.length} partidos traen las líneas y pagos que mandaste de Playdoit; los demás, las que Playdoit suele poner, con pago estimado.`
          : "Las líneas son las que Playdoit suele poner (hasta 11 puntos arriba o abajo de la principal), con pago estimado. Para usar las suyas de verdad, abre el partido en Playdoit con la extensión de Cinna."}
        {" "}Toca cualquier pata para cambiarla o comparar la de otra casa.
      </p>

      <Tablero d={d} fijos={fijos} sin={sin} onCambiar={cambiar} onSoltar={soltar}
        onSin={(g) => { setSin((v) => v.includes(g) ? v.filter((x) => x !== g) : [...v, g]); setFijos((v) => { const c = { ...v }; delete c[g]; return c; }); }} />

      <div className="grid gap-4 lg:grid-cols-2">
        {h && (
          <div className="card p-4 text-sm">
            <div className="font-display text-base font-semibold text-ink">Qué tan seguido sale</div>
            <p className="mb-2 mt-0.5 text-xs text-mute">Con «{tipos.map((t) => TIPOS.find((x) => x.v === t)?.t).join(" + ")}», {h["0"].semanas} semanas ({d.historial?.temporadas}).</p>
            <table className="w-full text-xs">
              <thead><tr className="text-left text-mute"><th className="py-1 font-semibold">Partidos</th><th className="font-semibold">Un boleto</th><th className="font-semibold">Con 5 variantes</th><th className="font-semibold">Con 8</th></tr></thead>
              <tbody>{["3", "5", "8", "10", "0"].map((k) => (
                <tr key={k} className="border-t border-line text-ink2">
                  <td className="py-1.5 font-semibold text-ink">{k === "0" ? "Todos" : `${k} más firmes`}</td>
                  {[h[k].completa, h[k].con5, h[k].con8].map((x, i) => <td key={i} className="tnum">{x} {x === 1 ? "vez" : "veces"} ({pct(x / h[k].semanas, x / h[k].semanas < 0.1 ? 1 : 0)})</td>)}
                </tr>))}</tbody>
            </table>
            <p className="mt-2 text-xs leading-relaxed text-ink2">Con todos los partidos, lo normal es acertar {Math.round(h["0"].aciertos)} de {Math.round(h["0"].partidos)}. La bomba es para jugarle poquito.</p>
          </div>
        )}
        {d.record.semanas.length > 0 && (
          <div className="card p-4 text-sm">
            <div className="font-display text-base font-semibold text-ink">Cómo le ha ido a Cinna este año</div>
            <p className="mb-3 mt-0.5 text-xs text-mute">Con lo que decía antes de cada partido: {d.record.aciertos} patas de {d.record.partidos} ({pct(d.record.aciertos / d.record.partidos)}).</p>
            <div className="flex flex-wrap gap-1.5">
              {d.record.semanas.map((s) => (
                <div key={s.semana} className="min-w-14 rounded-xl bg-s2 px-2.5 py-1.5 text-center"><div className="text-[11px] text-mute">Sem {s.semana}</div><b className="tnum text-ink">{s.aciertos}/{s.partidos}</b></div>
              ))}
            </div>
            <p className="mt-3 text-xs leading-relaxed text-ink2">
              En esas {d.record.semanas.length} semanas, «La de Cinna» habría salido completa {d.record.cinna}, la Corta {d.record.corta} y la bomba {d.record.completas}.
            </p>
          </div>
        )}
      </div>
    </div>
  );
}

/** Tarjeta chica para la página de Armados. */
export function QuinielaResumen() {
  const teams = useTeams();
  const { data: d } = useApi<Resp>("/api/quiniela");
  if (!d || d.error || !d.quinielas.length) return null;
  const ver = d.quinielas.filter((q) => q.clave === "cinna" || q.clave === "bomba");
  return (
    <div className="card p-4">
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <IconTile icon={Trophy} tone="canela" size={38} />
        <div className="min-w-0 flex-1">
          <div className="font-display text-base font-semibold text-ink">Quiniela de la semana {d.semana}</div>
          <div className="text-xs text-mute">Quién gana cada partido, con ventaja en los parejos.</div>
        </div>
        <Link href="/quiniela" className="rounded-xl bg-accent px-3 py-2 text-sm font-semibold text-on-accent">Ver quinielas y variantes</Link>
      </div>
      <div className="grid gap-3 md:grid-cols-2">
        {ver.map((q) => (
          <div key={q.clave} className="rounded-xl border border-line p-3">
            <div className="flex items-baseline justify-between gap-2 text-sm"><b className="text-ink">{q.titulo}</b>
              <span className="tnum text-xs text-mute">sale {prob(q.boletos[0].prob)} · paga ~{veces(q.boletos[0].pago)}</span></div>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {q.boletos[0].patas.map((p) => (
                <span key={p.game_id} className="inline-flex items-center gap-1 rounded-lg bg-s2 px-1.5 py-1 text-xs font-semibold text-ink">
                  <TeamLogo team={teams[p.equipo] ?? { abbr: p.equipo }} size={18} />{p.linea ? etq(p.equipo, p.linea) : p.equipo}</span>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
