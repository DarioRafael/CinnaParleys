"""QUINIELA: sólo quién gana cada partido. Cortas, por día o la semana entera («la bomba»), cada una con sus variantes.

- La probabilidad de cada ganador es la del partido (modelo + mercado). Los partidos son independientes → se multiplican.
- Variantes: las combinaciones que siguen en probabilidad (voltear los partidos más parejos). Respetan
  lo que el usuario permite; la probabilidad de que salga ALGUNA se calcula exacta (`_alguna`).
- Historial honesto en data/models/quiniela.json (scripts/medir_quiniela.py, 2016-2025): ir con los 15 favoritos no salió
  en ninguna de 175 semanas; con 8 variantes, en 4.

Una pata = equipo + línea (None = sólo gana). `tipos` dice qué se permite, en cualquier combinación:
- gana: que gane.   - mas: con puntos de ventaja («PHI +14.5»).   - menos: el favorito da puntos («SEA -3.5»).
Cinna escoge en cada partido, entre lo permitido, la línea que deja la pata arriba de su piso (~70% si se mezclan). Las líneas
son las de Playdoit: las que mandó la extensión (con su momio) o, si no hay, las que suele publicar (principal ±11).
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
TIPOS = ("gana", "mas", "menos")
BASE = ("gana", "mas")
MAX_MOVER = 11          # la casa abre el hándicap alterno hasta ±11 puntos de la línea principal


def normaliza(tipos) -> tuple[str, ...]:
    return tuple(t for t in TIPOS if t in set(tipos or ())) or BASE


def piso(tipos: tuple[str, ...]) -> float:
    """Probabilidad que Cinna le pide a cada pata."""
    if tipos == ("gana",):
        return P_FIRME
    if "mas" not in tipos:
        return 0.55                      # dando puntos se busca pago: más de la mitad, no 70%
    return 0.70


def escoger(prob, tipos: tuple[str, ...], lineas: dict[str, list[float]], de: str | None = None) -> tuple[str, float | None]:
    """Qué jugar en un partido → («fav»|«dog», línea). prob(lado, línea) da la probabilidad (None = sólo gana); lineas:
    las que hay para cada lado. `de`: obliga el lado (el equipo que escogió el usuario)."""
    minimo = piso(tipos)

    def con_mas(lado):
        ls = sorted(x for x in lineas.get(lado, []) if x > 0)
        return next((x for x in ls if prob(lado, x) >= minimo), ls[-1] if ls else None)

    def con_menos(lado, forzar=False):
        ls = sorted(x for x in lineas.get(lado, []) if x < 0)        # de la que más paga a la que menos
        return next((x for x in ls if prob(lado, x) >= minimo), ls[-1] if ls and forzar else None)
    if tipos == ("mas",) and not de:     # parejo: el favorito con colchón; si el favorito ya es claro, los puntos van al otro
        de = "fav" if prob("fav", None) < minimo else "dog"
    de = de or "fav"
    if "menos" in tipos:
        x = con_menos(de, tipos == ("menos",))
        if x is not None:
            return de, x
    if "gana" in tipos and ("mas" not in tipos or prob(de, None) >= minimo):
        return de, None
    return de, con_mas(de) if "mas" in tipos else None


def voltear(prob, tipos: tuple[str, ...], lineas: dict[str, list[float]], lado: str, L: float | None) -> tuple[str, float | None] | None:
    """La pata del otro equipo («¿y si no?»), sólo con lo que el usuario permite. None: la casa no tiene una línea así."""
    otro = "dog" if lado == "fav" else "fav"
    if L and (L > 0 and "menos" in tipos or L < 0 and "mas" in tipos):
        return otro, -L                      # el otro lado de la misma línea
    if "gana" in tipos:
        return otro, None
    o = escoger(prob, tipos, lineas, otro)
    return o if o[1] else None


def mejores(p: list[float], k: int = 8, q: list[float] | None = None) -> list[tuple[frozenset, float]]:
    """Las k combinaciones más probables. p[i] = prob. del resultado principal del partido i; q[i] = la del otro (<= p[i]).
    Devuelve [(índices volteados, probabilidad)] de mayor a menor."""
    q = q or [1 - x for x in p]
    base = math.prod(p)
    costo = sorted((max(math.log(max(a, 1e-9) / max(b, 1e-9)), 0.02), i) for i, (a, b) in enumerate(zip(p, q)))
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


def _prob(j: dict, team: str, L: float | None) -> float:
    """Probabilidad de la pata. En línea entera el empate se devuelve: cuenta sólo lo que se decide."""
    if not L:
        return j["p"][team]
    s = 1 if team == j["home"] else -1
    gana = igual = 0.0
    for i, x in enumerate(j["_pm"]["p"]):
        d = (j["_pm"]["min"] + i) * s + L
        gana += x if d > 0 else 0.0
        igual += x if d == 0 else 0.0
    return gana / max(1 - igual, 1e-9)


def _opcion(j: dict, team: str, L: float | None, dec: float | None = None) -> dict:
    """Una pata: probabilidad de Cinna y pago. El pago es el tuyo (dec), el de Playdoit, el de las casas en la línea principal
    o, si no hay, el que suele cobrar la casa en esa línea."""
    L = L or None
    pr = _prob(j, team, L)
    fuente = "tuyo"
    if not dec:
        am = j["_casa"].get((team, L))
        fuente = "Playdoit"
        if not am and L:
            am, fuente = j["_principal"].get((team, L)), "8 casas"
        if am:
            dec = _dec(am, pr)[0]
        elif not L:
            dec, fuente = j["dec"][team], "8 casas" if j["precio_real"] else "estimado"
        else:
            dec, ml, fuente = AN.dec_casa(pr, "spread"), j["dec"][team], "estimado"
            dec = min(dec, 1 + (ml - 1) * 0.97) if L > 0 else max(dec, 1 + (ml - 1) * 1.03)     # con puntos a favor nunca paga más que ganar
    return {"equipo": team, "linea": L, "prob": round(pr, 4), "dec": round(dec, 3), "real": fuente != "estimado", "fuente": fuente,
            "texto": f"{team} {L:+g}" if L else f"{team} gana"}


def _menu(j: dict, team: str) -> list[float]:
    """Líneas que publica la casa para ese equipo (positivas = le dan puntos)."""
    return j["_menu"].get(team, []) if j.get("_pm") else []


def _escoge(j: dict, tipos: tuple[str, ...], team: str | None = None) -> dict:
    lado = {"fav": j["fav"], "dog": j["dog"]}
    de = None if not team else "fav" if team == j["fav"] else "dog"
    ls = {k: _menu(j, t) for k, t in lado.items()}
    if not any(ls.values()):
        return _opcion(j, team or j["fav"], None)
    l, L = escoger(lambda a, x: _prob(j, lado[a], x), tipos, ls, de)
    return _opcion(j, lado[l], L)


def _otro(j: dict, o: dict, tipos: tuple[str, ...]) -> dict | None:
    lado = {"fav": j["fav"], "dog": j["dog"]}
    v = voltear(lambda a, x: _prob(j, lado[a], x), tipos, {k: _menu(j, t) for k, t in lado.items()},
                "fav" if o["equipo"] == j["fav"] else "dog", o["linea"])
    return _opcion(j, lado[v[0]], v[1]) if v else None


def _alguna(juegos: list[dict], boletos: list[dict]) -> float:
    """Probabilidad de que salga completo AL MENOS uno. Dos patas del mismo partido pueden acertar a la vez (BUF +4.5 y CHI
    gana), así que no se suman: se recorre cada partido por su margen y se lleva qué boletos siguen vivos."""
    vivos = {(1 << len(boletos)) - 1: 1.0}
    for j in juegos:
        patas = [next(p for p in b["patas"] if p["game_id"] == j["game_id"]) for b in boletos]
        caso: dict[int, float] = {}
        if j.get("_pm"):
            for i, x in enumerate(j["_pm"]["p"]):
                if x:
                    m = j["_pm"]["min"] + i
                    k = sum(1 << n for n, p in enumerate(patas) if (m if p["equipo"] == j["home"] else -m) + (p["linea"] or 0) > 0)
                    caso[k] = caso.get(k, 0.0) + x
        else:
            for t in (j["home"], j["away"]):
                k = sum(1 << n for n, p in enumerate(patas) if p["equipo"] == t)
                caso[k] = caso.get(k, 0.0) + j["p"][t]
        sig: dict[int, float] = {}
        for a, x in vivos.items():
            for b, y in caso.items():
                if a & b:
                    sig[a & b] = sig.get(a & b, 0.0) + x * y
        vivos = sig
    return max([sum(vivos.values())] + [b["prob"] for b in boletos])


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
    principal = {(H, -sp): mk.get("spread_home_odds"), (A, sp): mk.get("spread_away_odds")} if sp and sp % 1 and abs(sp) > 1 else {}
    g = {**g, "market": mk}
    casa = AN.casa_de(g, pd.get("anotaciones") or {})
    alts, _reales = AN.lineas_casa(g, casa, "spread_alts")
    momios: dict = {(t, None): (casa.get("ml") or {}).get(x) for t, x in ((H, "home"), (A, "away"))}
    menu: dict[str, set] = {H: set(), A: set()}
    for a in alts:
        x = a.get("spread_home")
        if x is None or abs(abs(x) % 1 - 0.5) > 1e-6 or abs(x) < 1:
            continue                     # sólo líneas .5 (sin empates); ±0.5 es lo mismo que ganar
        for t, ln, am in ((H, -float(x), a.get("home")), (A, float(x), a.get("away"))):
            menu[t].add(ln)
            momios[(t, ln)] = am
    for t, ln in principal:
        menu[t].add(ln)
    fac = pd.get("factors") or []
    return {"game_id": g["game_id"], "home": H, "away": A, "kickoff": g["kickoff"], "dia": DIAS[k.astimezone(TZ_MX).weekday()],
            "_pm": pd.get("margin_pmf"), "_principal": {a: b for a, b in principal.items() if b},
            "_casa": {a: b for a, b in momios.items() if b}, "_menu": {t: sorted(v) for t, v in menu.items()},
            "playdoit": any(b for a, b in momios.items() if a[1] is not None),
            "principal": {} if sp is None else {H: -sp, A: sp}, "fav": fav, "dog": dog, "p": {H: round(ph, 4), A: round(pa, 4)}, "dec": {H: round(dh, 3), A: round(da, 3)},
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
        patas.append({"game_id": j["game_id"], "equipo": o["equipo"], "linea": o["linea"], "texto": o["texto"], "dec": o["dec"], "fuente": o["fuente"],
                      "rival": j["away"] if o["equipo"] == j["home"] else j["home"], "prob": o["prob"],
                      "sorpresa": o["equipo"] == j["dog"] and not o["linea"]})
    return {"prob": prob, "pago": round(pago, 2), "pago_justo": round(1 / prob, 2) if prob > 0 else None,
            "precios_reales": all(lado[j["game_id"]]["real"] for j in juegos), "patas": patas}


def _cuantas(n: int) -> int:
    return 3 if n <= 3 else 5 if n <= 5 else 6 if n <= 8 else 10


def _quiniela(clave: str, titulo: str, desc: str, juegos: list[dict], base: dict[str, dict], fijos: set[str],
              tipos: tuple[str, ...]) -> dict:
    """Boleto principal + variantes. base: la pata de cada partido. Los partidos en `fijos` no se voltean."""
    juegos = sorted(juegos, key=lambda j: (j["kickoff"], j["game_id"]))
    base = {j["game_id"]: base[j["game_id"]] for j in juegos}
    # lo que el usuario fijó no se voltea; tampoco donde la casa no tiene del otro equipo una línea de las permitidas
    par = [(j, o) for j in juegos if j["game_id"] not in fijos and (o := _otro(j, base[j["game_id"]], tipos))]
    libres, otros = [j for j, _ in par], [o for _, o in par]
    boletos = []
    for volteo, _pr in mejores([base[j["game_id"]]["prob"] for j in libres], _cuantas(len(juegos)),
                             [o["prob"] for o in otros]):
        lado = dict(base)
        cambios = []
        for x in sorted(volteo):
            g = libres[x]["game_id"]
            lado[g] = otros[x]
            cambios.append({"game_id": g, "entra": otros[x]["texto"], "sale": base[g]["texto"], "prob": otros[x]["prob"]})
        boletos.append({"cambios": cambios, **_boleto(juegos, lado, math.prod(o["prob"] for o in lado.values()))})
    boletos = [{"n": i + 1, **b} for i, b in enumerate(boletos)]
    # ¿hasta cuántas variantes tiene caso jugar? si pega la que menos paga, debe dar más de lo que costaron todas
    alcanza = 1
    for m in range(2, len(boletos) + 1):
        if min(b["pago"] for b in boletos[:m]) > m:
            alcanza = m
    ps = [o["prob"] for o in base.values()]
    return {"clave": clave, "titulo": titulo, "desc": desc, "partidos": len(juegos), "boletos": boletos,
            "prob_alguna": _alguna(juegos, boletos), "alcanza": alcanza, "aciertos_esperados": round(sum(ps), 1)}


def _sorpresas(juegos: list[dict], base: dict[str, dict], fijos: set[str], tipos: tuple[str, ...]) -> dict | None:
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
                  firmes + cand, b, fijos | usados, tipos)
    q["boletos"] = q["boletos"][:3]
    q["prob_alguna"] = _alguna(firmes + cand, q["boletos"])
    q["alcanza"] = min(q["alcanza"], 3)
    return q


def build(semana: int | None = None, dias: list[str] | None = None, n: int | None = None,
          fijos: dict[str, str] | None = None, sin: list[str] | None = None, tipos=None) -> dict:
    """dias: sólo esos días. n: cuántos partidos (None = Cinna decide). sin: partidos fuera. tipos: qué se permite (TIPOS).
    fijos: {game_id: "SF"} (tu equipo, la línea la pone Cinna), "SF:3.5", "SF:-3.5", "SF:0" (sólo gana) o "SF:15.5:1.45" (línea
    y pago que viste en tu casa)."""
    tipos = normaliza(tipos)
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
        eq, ln, mo = (t.split(":") + ["", ""])[:3]
        if g not in en or eq not in ids[g]["p"]:
            continue
        L, pago = linea_valida(ln), momio_decimal(mo)
        tuyas[g] = _escoge(ids[g], tipos, eq) if L is None else _opcion(ids[g], eq, L if ids[g].get("_pm") else None, pago)
    base = {j["game_id"]: tuyas.get(j["game_id"]) or _escoge(j, tipos) for j in todos}
    fijos, minimo = set(tuyas), piso(tipos)
    orden = sorted(J, key=lambda j: (j["game_id"] not in fijos, -base[j["game_id"]]["prob"]))   # lo tuyo siempre entra
    Q = []

    def pon(clave, titulo, desc, sub):
        firma = {j["game_id"] for j in sub}
        if len(sub) >= 2 and not any({p["game_id"] for p in q["boletos"][0]["patas"]} == firma for q in Q):
            Q.append(_quiniela(clave, titulo, desc, sub, base, fijos, tipos))

    if n:
        pon("tuya", f"A tu medida · {min(n, len(J))} partidos", "Los más firmes del tamaño que pediste.", orden[:max(2, n, len(fijos))])
    firmes = [j for j in orden if j["game_id"] in fijos or base[j["game_id"]]["prob"] >= minimo]
    k = max(min(len(firmes), 6), 3, len(fijos))
    pon("cinna", "La de Cinna", f"Yo escogí cuántos: sólo los que veo con {minimo:.0%} o más, de 3 a 6 partidos.", orden[:k])
    pon("corta", "Corta", "Lo tuyo más los partidos más firmes." if fijos else "Los tres más firmes. La que más seguido sale y la que menos paga.", orden[:max(3, len(fijos))])
    if len(J) >= 10:
        pon("grande", "Grande", "Ocho partidos: lo tuyo y los más firmes." if fijos else "Los ocho más firmes.", orden[:max(8, len(fijos))])
    s = _sorpresas(J, base, fijos, tipos) if tipos != ("menos",) else None
    if s:
        Q.append(s)
    if len(J) >= 4:
        que = "la semana completa" if not dias or len(J) == len(todos) else " y ".join(DIA_TXT.get(d, d) for d in DIAS if d in dias)
        pon("bomba", "La bomba", f"Todos los partidos: {que}.", J)
    Q.sort(key=lambda q: ["tuya", "cinna", "corta", "bomba", "grande", "sorpresas"].index(q["clave"]))
    for j in todos:
        j["pata"] = base[j["game_id"]]
        j["opciones"] = {t: [{"linea": o["linea"] or 0, "prob": o["prob"], "dec": o["dec"], "fuente": o["fuente"]} for o in
                             [_opcion(j, t, None)] + [_opcion(j, t, x) for x in _menu(j, t)] if 0.03 <= o["prob"] <= 0.97] for t in (j["away"], j["home"])}
    todos = [{k: v for k, v in j.items() if not k.startswith("_")} for j in todos]
    return {"semana": wk, "tipos": list(tipos), "con_playdoit": sum(j["playdoit"] for j in todos), "semanas": semanas, "dias": [{"dia": d, "texto": DIA_TXT.get(d, d), "n": por_dia[d]} for d in
                                                       sorted(por_dia, key=lambda d: min(j["kickoff"] for j in todos if j["dia"] == d))],
            "juegos": todos, "quinielas": Q, "historial": _historial(tipos), "record": record(season, tipos)}


# ------------------------------------------------------------------ tu línea contra la de la casa
def linea_valida(t) -> float | None:
    """«+15.5», «-3», «0» (gana) → número en pasos de medio punto; None si no es una línea."""
    try:
        x = float(str(t).replace("−", "-").replace(",", ".").strip())
    except ValueError:
        return None
    return x if math.isfinite(x) and abs(x) <= 40 and (x * 2) % 1 == 0 else None


def momio_decimal(t) -> float | None:
    """Momio americano (-135, +150) o pago decimal (1.74) → decimal; None si no se entiende."""
    try:
        x = float(str(t).lower().replace("−", "-").replace(",", ".").replace("x", "").strip())
    except ValueError:
        return None
    if not math.isfinite(x):
        return None
    if abs(x) >= 100:
        return round(1 + (x / 100 if x > 0 else 100 / -x), 4)
    return round(x, 4) if 1.01 <= x <= 60 else None


def _nivel(p: float) -> str:
    return "firme" if p >= 0.70 else "aceptable" if p >= 0.58 else "volado" if p >= 0.45 else "difícil"


def comparar(game_id: str, equipo: str, linea: float = 0, pago: float | None = None, tuya: float | None = None,
             tu_pago: float | None = None) -> dict:
    """¿Qué ventaja conviene más? La línea que traes (linea) contra la que viste en otra casa (tuya), y la que pondría Cinna.

    Con los dos pagos gana la que regresa más en promedio (probabilidad × pago). Sin el pago de la tuya, dice desde cuánto
    conviene: cualquier ventaja más grande sale más, pero sólo vale si no te bajan demasiado el pago."""
    r = db.query("SELECT g.*, p.data AS pd FROM games g JOIN game_preds p USING(game_id) WHERE g.game_id=:g", g=game_id)
    if not r:
        return {"error": "No encuentro ese partido."}
    j = _partido(r[0], db.loads(r[0]["pd"], {}))
    if equipo not in j["p"] or not j.get("_pm"):
        return {"error": "No tengo con qué calcular ese equipo."}

    def ver(o):
        return {**o, "nivel": _nivel(o["prob"]), "pago_justo": round(1 / max(o["prob"], 1e-6), 2), "regresa": round(o["prob"] * o["dec"] * 100)}
    a = ver(_opcion(j, equipo, linea, pago))
    out = {"equipo": equipo, "rival": j["away"] if equipo == j["home"] else j["home"], "actual": a}
    # la que pondría Cinna: la línea más barata de la casa que ya sale 70%
    L = escoger(lambda _l, x: _prob(j, equipo, x), TIPOS, {"fav": _menu(j, equipo)}, "fav")[1]
    c = ver(_opcion(j, equipo, L))
    out["cinna"] = c
    if a["prob"] >= 0.68:
        out["opinion"] = f"{a['texto']} está bien: sale {a['prob']:.0%}."
    elif c["prob"] > a["prob"] + 0.02:
        out["opinion"] = (f"{a['texto']} sale {a['prob']:.0%}" + (", es un volado" if a["nivel"] == "volado" else "") +
                          f". Estaría mejor {c['texto']}: sale {c['prob']:.0%}, aunque paga menos ({c['dec']:.2f}x contra {a['dec']:.2f}x).")
    else:
        out["opinion"] = f"{a['texto']} sale {a['prob']:.0%}. Con este equipo no hay en la casa una línea mucho más firme."
    if tuya is None:
        return out
    b = ver(_opcion(j, equipo, tuya, tu_pago))
    justo = round(a["prob"] * a["dec"] / max(b["prob"], 1e-6), 2)          # con este pago las dos regresan lo mismo
    out.update(tuya=b, desde=justo, con_pago=bool(tu_pago))
    sube = b["prob"] - a["prob"]
    cambio = f"{b['texto']} sale {b['prob']:.0%} y {a['texto']} sale {a['prob']:.0%}"
    if not tu_pago:
        if abs(sube) < 0.005:
            txt, gana = f"{cambio}: da igual. Vete con la que pague más.", "igual"
        elif sube > 0:
            txt, gana = f"Tu línea es mejor si no te bajan mucho el pago. {cambio}. Conviene si te paga {justo:.2f}x o más.", "depende"
        else:
            txt, gana = f"Tu línea sale menos. {cambio}. Sólo conviene si te paga {justo:.2f}x o más.", "depende"
    else:
        dif = b["regresa"] - a["regresa"]
        gana = "igual" if abs(dif) <= 1 else "tuya" if dif > 0 else "actual"
        cual = {"tuya": f"Conviene más {b['texto']}", "actual": f"Conviene más {a['texto']}", "igual": "Están casi iguales"}[gana]
        txt = f"{cual}. {cambio}. De cada 100 pesos, la tuya regresa {b['regresa']} en promedio y la otra {a['regresa']}."
        if gana == "igual" and abs(sube) >= 0.01:
            txt += f" Si quieres que salga más seguido, vete con {(b if sube > 0 else a)['texto']}."
        if b["regresa"] >= 112:
            out["ojo"] = "Ese pago es demasiado bueno para esa línea. Revisa que sea del partido completo y no de una mitad o de otro equipo."
    out.update(veredicto=txt, gana=gana)
    return out


# ------------------------------------------------------------------ qué tan bien le ha ido
def _historial(tipos: tuple[str, ...]) -> dict | None:
    try:
        h = json.loads((DATA / "models" / "quiniela.json").read_text(encoding="utf-8"))
        return {"temporadas": h["temporadas"], "tam": h["tipos"]["+".join(tipos)]}
    except (OSError, ValueError, KeyError):
        return None


def record(season: int, tipos: tuple[str, ...]) -> dict:
    """Aciertos por semana esta temporada con lo que decía Cinna ANTES de cada kickoff."""
    ult: dict[str, tuple] = {}
    if tipos == ("gana",):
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
                o = _escoge(j, tipos)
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
        k = max(min(sum(p >= piso(tipos) for p, _ in x), 6), 3)
        filas.append({"semana": w, "partidos": len(x), "aciertos": sum(o for _, o in x), "completa": all(o for _, o in x),
                      "cinna": all(o for _, o in x[:k]), "cinna_n": k, "corta": all(o for _, o in x[:3])})
    return {"semanas": filas, "partidos": sum(f["partidos"] for f in filas), "aciertos": sum(f["aciertos"] for f in filas),
            "cinna": sum(f["cinna"] for f in filas), "corta": sum(f["corta"] for f in filas), "completas": sum(f["completa"] for f in filas)}
