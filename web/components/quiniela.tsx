"use client";

import { ArrowsLeftRight, Bomb, CaretDown, Check, Copy, Lightning, Sparkle, Target, Trophy, WarningCircle } from "@phosphor-icons/react";
import clsx from "clsx";
import Link from "next/link";
import { useState } from "react";
import { kickoffLabel, pct, useApi } from "@/lib/api";
import { IconTile, PIcon, Tone } from "./icons";
import { useTeams } from "./teams";
import { Empty, Loading, TeamLogo } from "./ui";

type Pata = { game_id: string; equipo: string; rival: string; linea: number | null; texto: string; prob: number; sorpresa: boolean };
type Boleto = { n: number; prob: number; pago: number; pago_justo: number | null; precios_reales: boolean; patas: Pata[];
  cambios: { game_id: string; entra: string; sale: string; prob: number }[] };
type Q = { clave: string; titulo: string; desc: string; partidos: number; boletos: Boleto[]; prob_alguna: number; alcanza: number; aciertos_esperados: number };
type Juego = { game_id: string; home: string; away: string; kickoff: string; dia: string; fav: string; dog: string; p: Record<string, number>;
  dec: Record<string, number>; marcador: [number, number]; resultados: { texto: string; prob: number; gana: string }[];
  razones: Record<string, string[]>; avisos: string[]; pata: { equipo: string; linea: number | null; texto: string; prob: number };
  opciones: Record<string, { linea: number; prob: number; dec: number }[]> };
type Tam = { semanas: number; partidos: number; aciertos: number; completa: number; con5: number; con8: number };
type Resp = {
  error?: string; semana: number; semanas: { semana: number; partidos: number }[]; dias: { dia: string; texto: string; n: number }[];
  juegos: Juego[]; quinielas: Q[]; historial: { temporadas: string; tam: Record<string, Tam> } | null;
  record: { semanas: { semana: number; partidos: number; aciertos: number }[]; partidos: number; aciertos: number; cinna: number; corta: number; completas: number };
};

type Modo = "gana" | "mas" | "menos" | "mixta";
const MODOS: { v: Modo; t: string; d: string }[] = [
  { v: "gana", t: "Sólo ganar", d: "Tu equipo tiene que ganar, no importa por cuánto." },
  { v: "mas", t: "Con ventaja (+)", d: "Tu equipo empieza con puntos a favor. PHI +3.5 acierta si gana o si pierde por 3 o menos." },
  { v: "menos", t: "Dando puntos (−)", d: "El favorito tiene que ganar por más. SEA −3.5 acierta si gana por 4 o más: paga mejor, sale menos. Donde no conviene dar puntos, se queda en ganar." },
  { v: "mixta", t: "Mixta", d: "Cinna escoge en cada partido la línea que deja al favorito en 70% o más: a los fuertes les quita puntos y a los parejos les da ventaja." },
];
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

function Tarjeta({ q, ancha }: { q: Q; ancha?: boolean }) {
  const teams = useTeams();
  const [n, setN] = useState(1);
  const [todas, setTodas] = useState(false);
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
          <li key={p.game_id}>
            <Link href={`/partido/${p.game_id}`} className={clsx("flex items-center gap-2.5 rounded-xl border px-3 py-2 hover:bg-s2",
              cambio.has(p.game_id) ? "border-brand bg-brand-soft" : "border-line bg-s1")}>
              <TeamLogo team={teams[p.equipo] ?? { abbr: p.equipo }} size={26} />
              <span className="min-w-0 flex-1 truncate text-sm">{p.linea
                ? <><b className="text-ink">{etq(p.equipo, p.linea)}</b> <span className="text-mute">contra {p.rival}</span>
                  <span className="block truncate text-[11px] text-mute">{quees(p.linea)}</span></>
                : <><b className="text-ink">{p.equipo}</b> <span className="text-mute">le gana a {p.rival}</span></>}</span>
              {cambio.has(p.game_id) ? <ArrowsLeftRight size={15} className="shrink-0 text-brand" aria-label="Cambió en esta variante" />
                : p.sorpresa ? <Lightning size={15} weight="fill" className="shrink-0 text-warning" aria-label="Sorpresa" /> : null}
              <span className="tnum shrink-0 text-sm font-semibold text-ink2">{pct(p.prob)}</span>
            </Link>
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

function Tablero({ d, modo, fijos, sin, onFijo, onLinea, onSin }: {
  d: Resp; modo: Modo; onLinea: (g: string, t: string, l: string) => void; fijos: Record<string, string>; sin: string[]; onFijo: (g: string, t: string) => void; onSin: (g: string) => void;
}) {
  const teams = useTeams();
  const [abierto, setAbierto] = useState<string | null>(null);
  return (
    <div className="card p-4 sm:p-5">
      <div className="font-display text-base font-semibold text-ink">Partido por partido</div>
      <p className="mb-3 mt-0.5 text-xs text-mute">Toca un equipo para irte con él: todas las quinielas de arriba se rearman con tu elección. Tócalo otra vez para soltarlo. Ya escogido, puedes cambiarle la línea: que sólo gane, con puntos a favor (+) o dando puntos (−).</p>
      <div className="divide-y divide-line">
        {d.juegos.map((j) => {
          const fuera = sin.includes(j.game_id);
          const ab = abierto === j.game_id;
          const [mioT, mioL] = (fijos[j.game_id] ?? "").split(":");
          return (
            <div key={j.game_id} className="py-2.5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="w-full text-[11px] text-mute sm:w-36">{kickoffLabel(j.kickoff)}</span>
                <div className={clsx("grid min-w-0 flex-[1_1_100%] grid-cols-2 gap-2 sm:flex-1", fuera && "opacity-40")}>
                  {[j.away, j.home].map((t) => {
                    const mio = mioT === t;
                    return (
                      <button key={t} disabled={fuera} onClick={() => onFijo(j.game_id, t)} aria-pressed={mio}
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
              {!fuera && (mioT || modo !== "gana") && (
                <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs sm:pl-[9.5rem]">
                  {mioT ? (
                    <label className="inline-flex items-center gap-2 text-ink2">Tu línea
                      <select value={mioL ?? ""} onChange={(e) => onLinea(j.game_id, mioT, e.target.value)}
                        className="rounded-lg border border-line bg-s1 px-2 py-1 font-semibold text-ink outline-none focus:border-brand">
                        <option value="">La que diga Cinna</option>
                        {j.opciones[mioT].map((o) => <option key={o.linea} value={String(o.linea)}>{etq(mioT, o.linea)} · {pct(o.prob)} · paga {o.dec.toFixed(2)}x</option>)}
                      </select>
                    </label>
                  ) : <span className="text-mute">Cinna pone</span>}
                  {(!mioT || !mioL) && <span><b className="text-ink">{etq(j.pata.equipo, j.pata.linea)}</b> <span className="tnum text-mute">{pct(j.pata.prob)}</span></span>}
                </div>
              )}
              {j.avisos.map((a) => (
                <div key={a} className="mt-1.5 flex items-start gap-1.5 text-xs text-warning"><WarningCircle size={14} weight="fill" className="mt-0.5 shrink-0" />{a}</div>
              ))}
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

export function Quiniela() {
  const [semana, setSemana] = useState<number | null>(null);
  const [dias, setDias] = useState<string[]>([]);
  const [cuantos, setCuantos] = useState(0);
  const [modo, setModo] = useState<Modo>("gana");
  const [fijos, setFijos] = useState<Record<string, string>>({});
  const [sin, setSin] = useState<string[]>([]);
  const q = new URLSearchParams();
  if (modo !== "gana") q.set("modo", modo);
  if (semana) q.set("semana", String(semana));
  if (dias.length) q.set("dias", [...dias].sort().join(","));
  if (cuantos) q.set("n", String(cuantos));
  const fx = Object.entries(fijos).sort().map(([g, t]) => `${g}:${t}`).join(",");
  if (fx) q.set("fijos", fx);
  if (sin.length) q.set("sin", [...sin].sort().join(","));
  const { data: d, error } = useApi<Resp>(`/api/quiniela${q.size ? `?${q}` : ""}`, { keepPreviousData: true, revalidateOnFocus: false });
  if (error && !d) return <Empty>No pude cargar la quiniela. Intenta otra vez en un momento.</Empty>;
  if (!d) return <Loading />;
  if (d.error) return <Empty>{d.error}</Empty>;
  const h = d.historial?.tam;
  const limpio = () => { setDias([]); setCuantos(0); setFijos({}); setSin([]); };
  const tocado = dias.length > 0 || cuantos > 0 || fx !== "" || sin.length > 0;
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
          <div className="flex flex-wrap items-center gap-2"><span className="w-20 text-xs font-semibold text-mute">Cómo</span>
            {MODOS.map((m) => <button key={m.v} className={chip(modo === m.v)} aria-pressed={modo === m.v} onClick={() => setModo(m.v)}>{m.t}</button>)}
          </div>
          <p className="mt-1.5 text-xs leading-relaxed text-ink2 sm:pl-[5.5rem]">{MODOS.find((m) => m.v === modo)?.d}</p>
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
            {d.quinielas.map((x) => <Tarjeta key={`${d.semana}|${q}|${x.clave}`} q={x} ancha={x.partidos > 8} />)}
          </div>}

      <Tablero d={d} modo={modo} fijos={fijos} sin={sin}
        onLinea={(g, t, l) => setFijos((v) => ({ ...v, [g]: l ? `${t}:${l}` : t }))}
        onFijo={(g, t) => setFijos((v) => { const c = { ...v }; if (c[g]?.split(":")[0] === t) delete c[g]; else c[g] = t; return c; })}
        onSin={(g) => { setSin((v) => v.includes(g) ? v.filter((x) => x !== g) : [...v, g]); setFijos((v) => { const c = { ...v }; delete c[g]; return c; }); }} />

      <div className="grid gap-4 lg:grid-cols-2">
        {h && (
          <div className="card p-4 text-sm">
            <div className="font-display text-base font-semibold text-ink">Qué tan seguido sale</div>
            <p className="mb-2 mt-0.5 text-xs text-mute">{modo === "gana" ? "Siempre con los favoritos de las casas" : `En modo «${MODOS.find((m) => m.v === modo)?.t}»`}, {h["0"].semanas} semanas ({d.historial?.temporadas}).</p>
            <table className="w-full text-xs">
              <thead><tr className="text-left text-mute"><th className="py-1 font-semibold">Partidos</th><th className="font-semibold">Un boleto</th><th className="font-semibold">Con 5 variantes</th><th className="font-semibold">Con 8</th></tr></thead>
              <tbody>{["3", "5", "8", "10", "0"].map((k) => (
                <tr key={k} className="border-t border-line text-ink2">
                  <td className="py-1.5 font-semibold text-ink">{k === "0" ? "Todos" : `${k} más firmes`}</td>
                  {[h[k].completa, h[k].con5, h[k].con8].map((x, i) => <td key={i} className="tnum">{x} {x === 1 ? "vez" : "veces"} ({pct(x / h[k].semanas, x / h[k].semanas < 0.1 ? 1 : 0)})</td>)}
                </tr>))}</tbody>
            </table>
            <p className="mt-2 text-xs leading-relaxed text-ink2">Con todos los partidos, lo normal es acertar {Math.round(h["0"].aciertos)} de {Math.round(h["0"].partidos)}. La bomba es para jugarle poquito.{modo !== "gana" && " Los pagos de líneas movidas son estimados: revisa el de tu casa."}</p>
          </div>
        )}
        {d.record.semanas.length > 0 && (
          <div className="card p-4 text-sm">
            <div className="font-display text-base font-semibold text-ink">Cómo le ha ido a Cinna este año</div>
            <p className="mb-3 mt-0.5 text-xs text-mute">Con lo que decía antes de cada partido: {d.record.aciertos} {modo === "gana" ? "ganadores" : "patas"} de {d.record.partidos} ({pct(d.record.aciertos / d.record.partidos)}).</p>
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
          <div className="text-xs text-mute">Sólo quién gana cada partido.</div>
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
                  <TeamLogo team={teams[p.equipo] ?? { abbr: p.equipo }} size={18} />{p.equipo}</span>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
