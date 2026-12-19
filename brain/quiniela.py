"""QUINIELA: sólo quién gana cada partido. Cortas, por día o la semana entera («la bomba»), cada una con sus variantes.

- La probabilidad de cada ganador es la del partido (modelo + mercado). Los partidos son independientes → se multiplican.
- Variantes: las combinaciones que siguen en probabilidad (voltear los partidos más parejos). Como sólo puede pasar una,
  la suma de sus probabilidades es la de que ALGUNA salga completa.
- Historial honesto en data/models/quiniela.json (scripts/medir_quiniela.py, 2016-2025): ir con los 15 favoritos no salió
  en ninguna de 175 semanas; con 8 variantes, en 4.

Modos (una pata = equipo + línea; línea None = sólo gana):
- gana: el favorito gana.       - mas: alguien con puntos de ventaja («PHI +14.5»).
- menos: el favorito da puntos («SEA -3.5»), paga más.    - mixta: en cada partido, la línea del favorito que lo deja en ~70%.
"""
from __future__ import annotations

import heapq
import json
import math
from datetime import timedelta, timezone

from . import anotaciones as AN
from . import db
from .config import DATA
from .util import get_logger, now_utc, parse_dt

log = get_logger("quiniela")
TZ_MX = timezone(timedelta(hours=-6))
DIAS = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]
DIA_TXT = {"miercoles": "miércoles", "sabado": "sábado"}
P_FIRME = 0.65          # 2026: los que Cinna dio con 65% o más ganaron 81%
CERCA = 7               # diferencia de «partido cerrado»
P_SORPRESA = 0.35
MODOS = ("gana", "mas", "menos", "mixta")
P_MODO = {"gana": P_FIRME, "mas": 0.68, "menos": 0.55, "mixta": 0.70}
LINEAS = (2.5, 3.5, 6.5, 7.5, 10.5, 13.5, 14.5, 17.5, 20.5)      # siempre con medio punto: no hay empates
MAX_MOVER = 11          # la casa abre el hándicap alterno hasta ±11 puntos de la línea principal


def escoger(prob, modo: str, lineas: list[float], de: str | None = None) -> tuple[str, float | None]:
    """Qué jugar en un partido → («fav»|«dog», línea). prob(lado, línea) da la probabilidad (None = sólo gana).
    `de`: obliga el lado (el equipo que escogió el usuario)."""
    piso = P_MODO[modo]
    if modo == "gana":
        return de or "fav", None
    mas = sorted(x for x in lineas if x > 0)

    def con_mas(lado):
        return next((x for x in mas if prob(lado, x) >= piso), mas[-1] if mas else None)
    if modo == "mas":
        if not de:                       # parejo: el favorito con colchón; si el favorito ya es claro, los puntos van al otro
            de = "fav" if prob("fav", None) < piso else "dog"
        return de, con_mas(de)
    de = de or "fav"
    menos = [-x for x in reversed(mas) if prob(de, -x) >= piso]      # de la que más paga a la que menos
    if menos:
        return de, menos[0]
    if modo == "menos" or prob(de, None) >= piso:
        return de, None                  # dar puntos aquí ya no conviene: sólo que gane
    return de, con_mas(de)


def mejores(p: list[float], k: int = 8, q: list[float] | None = None) -> list[tuple[frozenset, float]]:
    """Las k combinaciones más probables. p[i] = prob. del resultado principal del partido i; q[i] = la del otro (<= p[i]).
    Devuelve [(índices volteados, probabilidad)] de mayor a menor."""
    q = q or [1 - x for x in p]
    base = math.prod(p)
    costo = sorted((max(math.log(max(a, 1e-9) / max(b, 1e-9)), 0.0), i) for i, (a, b) in enumerate(zip(p, q)))
    out, heap = [(frozenset(), base)], [(costo[0][0], (0,))] if costo else []
    while heap and len(out) < k:
        c, pos = heapq.heappop(heap)
        out.append((frozenset(costo[j][1] for j in pos), base * math.exp(-c)))
        u = pos[-1]
        if u + 1 < len(costo):
            heapq.heappush(heap, (c + costo[u + 1][0], (*pos, u + 1)))
            heapq.heappush(heap, (c - costo[u][0] + costo[u + 1][0], (*pos[:-1], u + 1)))
    return out


# ------------------------------------------------------------------ partidos
def _dec(am: float | None, p: float) -> tuple[float, bool]:
    """Momio decimal y si es de verdad. Sin precio: el justo menos ~5% de comisión."""
    if am:
        return 1 + (100 / -am if am < 0 else am / 100), True
    return max(1.01, 1 / max(p * 1.05, 1e-6)), False


def _resultados(pd: dict, fav: str, dog: str, fav_local: bool) -> list[dict]:
    """Primer, segundo y tercer resultado más probables del partido."""
    pm = pd.get("margin_pmf") or {}
    if not pm.get("p"):
        return []
    amplio = cerrado = otro = 0.0
    for i, pr in enumerate(pm["p"]):
        m = (pm["min"] + i) * (1 if fav_local else -1)
        if m > CERCA:
            amplio += pr
        elif m > 0:
            cerrado += pr
        elif m < 0:
            otro += pr
    r = [{"texto": f"{fav} gana por {CERCA + 1} o más", "prob": amplio, "gana": fav},
         {"texto": f"{fav} gana cerrado (1 a {CERCA} puntos)", "prob": cerrado, "gana": fav},
         {"texto": f"{dog} da la sorpresa", "prob": otro, "gana": dog}]
    return sorted(({**x, "prob": round(x["prob"], 4)} for x in r), key=lambda x: -x["prob"])


def _opcion(j: dict, team: str, L: float | None) -> dict:
    """Una pata: probabilidad de Cinna y pago (el real si es la línea principal; si no, el que cobra la casa en esa línea)."""
    if not L:
        return {"equipo": team, "linea": None, "prob": j["p"][team], "dec": j["dec"][team], "real": j["precio_real"], "texto": f"{team} gana"}
    s = 1 if team == j["home"] else -1
    pr = float(sum(x for i, x in enumerate(j["_pm"]["p"]) if (j["_pm"]["min"] + i) * s + L > 0))
    real = j["_principal"].get((team, L))
    if real:
        dec = _dec(real, pr)[0]
    else:
        dec, ml = AN.dec_casa(pr, "spread"), j["dec"][team]
        dec = min(dec, 1 + (ml - 1) * 0.97) if L > 0 else max(dec, 1 + (ml - 1) * 1.03)     # con puntos a favor nunca paga más que ganar
    return {"equipo": team, "linea": L, "prob": round(pr, 4), "dec": round(dec, 3), "real": bool(real), "texto": f"{team} {L:+g}"}


def _menu(j: dict, team: str) -> list[float]:
    """Líneas que la casa abriría para ese equipo (positivas = le dan puntos)."""
    if not j.get("_pm"):
        return []
    base = j["_sp"].get(team)
    L = {x * s for x in LINEAS for s in (1, -1)} | {x for (t, x) in j["_principal"] if t == team}
    return sorted(x for x in L if base is None or abs(x - base) <= MAX_MOVER)


def _escoge(j: dict, modo: str, team: str | None = None) -> dict:
    lado = {"fav": j["fav"], "dog": j["dog"]}
    de = None if not team else "fav" if team == j["fav"] else "dog"
    ls = {abs(x) for t in lado.values() for x in _menu(j, t)}
    if not ls:
        return _opcion(j, team or j["fav"], None)
    l, L = escoger(lambda a, x: _opcion(j, lado[a], x)["prob"], modo, sorted(ls), de)
    return _opcion(j, lado[l], L)


def _otro(j: dict, o: dict) -> dict:
    """El otro lado de la misma línea."""
    return _opcion(j, j["dog"] if o["equipo"] == j["fav"] else j["fav"], -o["linea"] if o["linea"] else None)


def _partido(g: dict, pd: dict) -> dict:
    mk = db.loads(g.get("market"), {}) or {}
    H, A = g["home"], g["away"]
    ph, pa = float(pd["p_home"]), float(pd["p_away"])
    dh, rh = _dec(mk.get("ml_home"), ph)
    da, ra = _dec(mk.get("ml_away"), pa)
    fav_local = ph >= pa
    fav, dog = (H, A) if fav_local else (A, H)
    k = parse_dt(g["kickoff"])
    sp = mk.get("spread_home")           # >0 = local favorito → la línea del local es -sp
    principal = {(H, -sp): mk.get("spread_home_odds"), (A, sp): mk.get("spread_away_odds")} if sp and sp % 1 else {}
    fac = pd.get("factors") or []
    return {"game_id": g["game_id"], "home": H, "away": A, "kickoff": g["kickoff"], "dia": DIAS[k.astimezone(TZ_MX).weekday()],
            "_pm": pd.get("margin_pmf"), "_principal": {a: b for a, b in principal.items() if b},
            "_sp": {} if sp is None else {H: -sp, A: sp}, "fav": fav, "dog": dog, "p": {H: round(ph, 4), A: round(pa, 4)}, "dec": {H: round(dh, 3), A: round(da, 3)},
            "precio_real": rh and ra, "marcador": [round(pd.get("away_mu") or 0), round(pd.get("home_mu") or 0)],
            "resultados": _resultados(pd, fav, dog, fav_local),
            "razones": {t: [f["text"] for f in fac if f.get("team") == t][:3] for t in (H, A)},
            "avisos": [f["text"] for f in fac if "puede descansar" in f["text"] or f["text"].startswith("Duda con el QB")]}


def _semanas(season: int) -> list[dict]:
    ahora = now_utc()
    s: dict[int, int] = {}
    for r in db.query("SELECT g.week, g.kickoff FROM games g JOIN game_preds p USING(game_id) WHERE g.season=:s AND g.status='pre'", s=season):
        if (parse_dt(r["kickoff"]) or ahora) > ahora:
            s[r["week"]] = s.get(r["week"], 0) + 1
    return [{"semana": w, "partidos": n} for w, n in sorted(s.items())]


# ------------------------------------------------------------------ boletos
def _boleto(juegos: list[dict], lado: dict[str, dict], prob: float) -> dict:
    pago = math.prod(lado[j["game_id"]]["dec"] for j in juegos)
    patas = []
    for j in juegos:
        o = lado[j["game_id"]]
        patas.append({"game_id": j["game_id"], "equipo": o["equipo"], "linea": o["linea"], "texto": o["texto"],
                      "rival": j["away"] if o["equipo"] == j["home"] else j["home"], "prob": o["prob"],
                      "sorpresa": o["equipo"] == j["dog"] and not o["linea"]})
    return {"prob": prob, "pago": round(pago, 2), "pago_justo": round(1 / prob, 2) if prob > 0 else None,
            "precios_reales": all(lado[j["game_id"]]["real"] for j in juegos), "patas": patas}


def _cuantas(n: int) -> int:
    return 3 if n <= 3 else 5 if n <= 5 else 6 if n <= 8 else 10


def _quiniela(clave: str, titulo: str, desc: str, juegos: list[dict], base: dict[str, dict], fijos: set[str]) -> dict:
    """Boleto principal + variantes. base: la pata de cada partido. Los partidos en `fijos` no se voltean."""
    juegos = sorted(juegos, key=lambda j: (j["kickoff"], j["game_id"]))
    base = {j["game_id"]: base[j["game_id"]] for j in juegos}
    libres = [j for j in juegos if j["game_id"] not in fijos]
    otros = [_otro(j, base[j["game_id"]]) for j in libres]
    p_fijos = math.prod(base[j["game_id"]]["prob"] for j in juegos if j["game_id"] in fijos)
    boletos = []
    for i, (volteo, pr) in enumerate(mejores([base[j["game_id"]]["prob"] for j in libres], _cuantas(len(juegos)),
                                             [o["prob"] for o in otros])):
        lado = dict(base)
        cambios = []
        for x in sorted(volteo):
            g = libres[x]["game_id"]
            lado[g] = otros[x]
            cambios.append({"game_id": g, "entra": otros[x]["texto"], "sale": base[g]["texto"], "prob": otros[x]["prob"]})
        boletos.append({"n": i + 1, "cambios": cambios, **_boleto(juegos, lado, pr * p_fijos)})
    # ¿hasta cuántas variantes tiene caso jugar? si pega la que menos paga, debe dar más de lo que costaron todas
    alcanza = 1
    for m in range(2, len(boletos) + 1):
        if min(b["pago"] for b in boletos[:m]) > m:
            alcanza = m
    ps = [o["prob"] for o in base.values()]
    return {"clave": clave, "titulo": titulo, "desc": desc, "partidos": len(juegos), "boletos": boletos,
            "prob_alguna": sum(b["prob"] for b in boletos), "alcanza": alcanza, "aciertos_esperados": round(sum(ps), 1)}


def _sorpresas(juegos: list[dict], base: dict[str, dict], fijos: set[str]) -> dict | None:
    """Dos sorpresas con buena relación pago/probabilidad + los tres más firmes."""
    libres = [j for j in juegos if j["game_id"] not in fijos]
    cand = sorted((j for j in libres if j["p"][j["dog"]] >= P_SORPRESA), key=lambda j: -j["p"][j["dog"]] * j["dec"][j["dog"]])[:2]
    if len(cand) < 2:
        return None
    usados = {j["game_id"] for j in cand}
    firmes = sorted((j for j in juegos if j["game_id"] not in usados), key=lambda j: -base[j["game_id"]]["prob"])[:3]
    if len(firmes) < 3:
        return None
    b = {**base, **{j["game_id"]: _opcion(j, j["dog"], None) for j in cand}}
    q = _quiniela("sorpresas", "Con sorpresas", f"{cand[0]['dog']} y {cand[1]['dog']} dan la campanada, con los tres más firmes.",
                  firmes + cand, b, fijos | usados)
    q["boletos"] = q["boletos"][:3]
    q["prob_alguna"] = sum(b["prob"] for b in q["boletos"])
    q["alcanza"] = min(q["alcanza"], 3)
    return q


def build(semana: int | None = None, dias: list[str] | None = None, n: int | None = None,
          fijos: dict[str, str] | None = None, sin: list[str] | None = None, modo: str = "gana") -> dict:
    """dias: sólo esos días. n: cuántos partidos (None = Cinna decide). sin: partidos fuera. modo: ver MODOS.
    fijos: {game_id: "SF"} (tu equipo, la línea la pone el modo), "SF:3.5", "SF:-3.5" o "SF:0" (sólo gana)."""
    modo = modo if modo in MODOS else "gana"
    season = (db.kv_get("current") or {}).get("season")
    semanas = _semanas(season)
    if not semanas:
        return {"error": "No hay partidos por jugarse con pronóstico.", "semanas": [], "quinielas": [], "juegos": []}
    # con 1 o 2 partidos pendientes ya no hay quiniela: pasa a la siguiente semana (se puede regresar)
    validas = {s["semana"] for s in semanas}
    wk = semana if semana in validas else next((s["semana"] for s in semanas if s["partidos"] >= 3), semanas[0]["semana"])
    ahora = now_utc()
    todos = []
    for r in db.query("SELECT g.*, p.data AS pd FROM games g JOIN game_preds p USING(game_id) WHERE g.season=:s AND g.week=:w "
                      "AND g.status='pre' ORDER BY g.kickoff, g.game_id", s=season, w=wk):
        if (parse_dt(r["kickoff"]) or ahora) > ahora:
            todos.append(_partido(r, db.loads(r["pd"], {})))
    por_dia: dict[str, int] = {}
    for j in todos:
        por_dia[j["dia"]] = por_dia.get(j["dia"], 0) + 1
    ids = {j["game_id"]: j for j in todos}
    sin = [x for x in (sin or []) if x in ids]
    J = [j for j in todos if (not dias or j["dia"] in dias) and j["game_id"] not in sin]
    en = {j["game_id"] for j in J}
    tuyas: dict[str, dict] = {}
    for g, t in (fijos or {}).items():
        eq, _, ln = t.partition(":")
        if g not in en or eq not in ids[g]["p"]:
            continue
        try:
            L = float(ln) if ln else None
        except ValueError:
            L = None
        tuyas[g] = _escoge(ids[g], modo, eq) if L is None else _opcion(ids[g], eq, L if L in _menu(ids[g], eq) else None)
    base = {j["game_id"]: tuyas.get(j["game_id"]) or _escoge(j, modo) for j in todos}
    fijos, piso = set(tuyas), P_MODO[modo]
    orden = sorted(J, key=lambda j: (j["game_id"] not in fijos, -base[j["game_id"]]["prob"]))   # lo tuyo siempre entra
    Q = []

    def pon(clave, titulo, desc, sub):
        firma = {j["game_id"] for j in sub}
        if len(sub) >= 2 and not any({p["game_id"] for p in q["boletos"][0]["patas"]} == firma for q in Q):
            Q.append(_quiniela(clave, titulo, desc, sub, base, fijos))

    if n:
        pon("tuya", f"A tu medida · {min(n, len(J))} partidos", "Los más firmes del tamaño que pediste.", orden[:max(2, n, len(fijos))])
    firmes = [j for j in orden if j["game_id"] in fijos or base[j["game_id"]]["prob"] >= piso]
    k = max(min(len(firmes), 6), 3, len(fijos))
    pon("cinna", "La de Cinna", f"Yo escogí cuántos: sólo los que veo con {piso:.0%} o más, de 3 a 6 partidos.", orden[:k])
    pon("corta", "Corta", "Lo tuyo más los partidos más firmes." if fijos else "Los tres más firmes. La que más seguido sale y la que menos paga.", orden[:max(3, len(fijos))])
    if len(J) >= 10:
        pon("grande", "Grande", "Ocho partidos: lo tuyo y los más firmes." if fijos else "Los ocho más firmes.", orden[:max(8, len(fijos))])
    s = _sorpresas(J, base, fijos) if modo == "gana" else None
    if s:
        Q.append(s)
    if len(J) >= 4:
        que = "la semana completa" if not dias or len(J) == len(todos) else " y ".join(DIA_TXT.get(d, d) for d in DIAS if d in dias)
        pon("bomba", "La bomba", f"Todos los partidos: {que}.", J)
    Q.sort(key=lambda q: ["tuya", "cinna", "corta", "bomba", "grande", "sorpresas"].index(q["clave"]))
    for j in todos:
        j["pata"] = base[j["game_id"]]
        j["opciones"] = {t: [{"linea": o["linea"] or 0, "prob": o["prob"], "dec": o["dec"]} for o in
                             [_opcion(j, t, None)] + [_opcion(j, t, x) for x in _menu(j, t)] if 0.05 <= o["prob"] <= 0.96] for t in (j["away"], j["home"])}
    todos = [{k: v for k, v in j.items() if not k.startswith("_")} for j in todos]
    return {"semana": wk, "modo": modo, "semanas": semanas, "dias": [{"dia": d, "texto": DIA_TXT.get(d, d), "n": por_dia[d]} for d in
                                                       sorted(por_dia, key=lambda d: min(j["kickoff"] for j in todos if j["dia"] == d))],
            "juegos": todos, "quinielas": Q, "historial": _historial(modo), "record": record(season, modo)}


# ------------------------------------------------------------------ qué tan bien le ha ido
def _historial(modo: str = "gana") -> dict | None:
    try:
        h = json.loads((DATA / "models" / "quiniela.json").read_text(encoding="utf-8"))
        return {"temporadas": h["temporadas"], "tam": h["modos"][modo]}
    except (OSError, ValueError, KeyError):
        return None


def record(season: int, modo: str = "gana") -> dict:
    """Aciertos por semana esta temporada con lo que decía Cinna ANTES de cada kickoff."""
    ult: dict[str, tuple] = {}
    if modo == "gana":
        q = ("SELECT l.game_id, l.data, l.run_at, g.kickoff, g.week, g.home_score AS hs, g.away_score AS vs FROM game_pred_log l "
             "JOIN games g USING(game_id) WHERE g.season=:s AND g.status='post' ORDER BY l.run_at")
        for r in db.query(q, s=season):
            a, k, d = parse_dt(r["run_at"]), parse_dt(r["kickoff"]), db.loads(r["data"], {})
            if a and k and a < k and d.get("p_home") is not None and d.get("p_away") is not None:
                m, local = r["hs"] - r["vs"], d["p_home"] >= d["p_away"]
                ult[r["game_id"]] = (r["week"], max(d["p_home"], d["p_away"]), (m > 0) if local else (m < 0))
    else:                                # el margen completo sólo se guarda en la última predicción
        q = ("SELECT g.*, p.data AS pd, p.run_at FROM games g JOIN game_preds p USING(game_id) WHERE g.season=:s AND g.status='post'")
        for r in db.query(q, s=season):
            a, k = parse_dt(r["run_at"]), parse_dt(r["kickoff"])
            if a and k and a < k:
                j = _partido(r, db.loads(r["pd"], {}))
                o = _escoge(j, modo)
                m = (r["home_score"] - r["away_score"]) * (1 if o["equipo"] == r["home"] else -1)
                ult[r["game_id"]] = (r["week"], o["prob"], m + (o["linea"] or 0) > 0)
    sem: dict[int, list] = {}
    for w, p, ok in ult.values():
        sem.setdefault(w, []).append((p, ok))
    filas = []
    for w, x in sorted(sem.items()):
        x.sort(key=lambda t: -t[0])
        if len(x) < 10:                                # semana incompleta (o empezada a media temporada): no se cuenta
            continue
        k = max(min(sum(p >= P_MODO[modo] for p, _ in x), 6), 3)
        filas.append({"semana": w, "partidos": len(x), "aciertos": sum(o for _, o in x), "completa": all(o for _, o in x),
                      "cinna": all(o for _, o in x[:k]), "cinna_n": k, "corta": all(o for _, o in x[:3])})
    return {"semanas": filas, "partidos": sum(f["partidos"] for f in filas), "aciertos": sum(f["aciertos"] for f in filas),
            "cinna": sum(f["cinna"] for f in filas), "corta": sum(f["corta"] for f in filas), "completas": sum(f["completa"] for f in filas)}
