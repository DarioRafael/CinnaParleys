"""MIS APUESTAS: lo que el usuario de verdad apostó, revisado por el cerebro al registrarlo y calificado solo.

El usuario dice lo que puso ("Young 220 yds de pase, Young 20 completos, Stafford 262 yds — 100 pesos, paga 9.5x").
Al registrarlo: cada pata con la probabilidad del cerebro y el semáforo del súper parlay (rival, Kalshi, salud, clima,
trampas), y la probabilidad conjunta real (simulación del partido). Cuando terminan los partidos se califica con el
marcador de ESPN y se lleva el récord: cuánto apostó, cuánto cobró, qué tipo de patas lo tumban y si el cerebro
estaba bien calibrado con SUS apuestas (lo que el cerebro decía vs lo que salió).
"""
from __future__ import annotations

import re

import numpy as np
from unidecode import unidecode

from . import db
from . import escaleras as ES
from .models import joint as JT
from .models import props as PR
from .util import get_logger, iso, now_utc, norm_name

log = get_logger("apuestas")
KEY = "mis_apuestas"
LABEL = {"pass_yds": "yds de pase", "pass_cmp": "pases completos", "pass_tds": "TD de pase", "rush_yds": "yds por tierra",
         "rush_att": "acarreos", "receptions": "recepciones", "rec_yds": "yds de recepción", "qb_rush_yds": "yds por tierra"}


def _stat_de(t: str) -> str | None:
    if "complet" in t:
        return "pass_cmp"
    if "td" in t.split() or "touchdown" in t:
        return "pass_tds" if "pase" in t or "pass" in t else None
    if "pase" in t or "pass" in t:
        return "pass_yds"
    if "acarre" in t:
        return "rush_att"
    if "tierra" in t or "terrestr" in t or "carrera" in t or "rush" in t:
        return "rush_yds"
    if "recepcion" in t and "yd" not in t and "yard" not in t:
        return "receptions"
    if "recep" in t or "recib" in t:
        return "rec_yds"
    return None


# ============================================================================ patas de equipo
# Ganador, hándicap y puntos (del partido o de un equipo). Se leen de capturas («Ganador · SF 49ers») o de texto
# («SF gana», «SF -3.5», «Puntos del partido SF LAC más de 44.5», «Puntos de SF más de 22.5»).
_MK_GANA = ("ganador", "gana", "moneyline", "linea de dinero", "a ganar", "1x2", "resultado final")
_MK_HANDI = ("handicap", "ventaja", "spread", "diferencia")
_MK_PUNTOS = ("puntos", "total de", "points", "anotaciones totales")


def tiene(t: str, claves) -> bool:
    """¿El texto trae alguna de las claves como palabra completa? («gana» sí; «ganancia» no)."""
    return any(re.search(rf"(?<![a-z]){re.escape(k)}(?![a-z])", t) for k in claves)


def es_mercado_equipo(t: str) -> bool:
    return tiene(t, _MK_GANA + _MK_HANDI + _MK_PUNTOS)


def _juegos() -> dict[str, dict]:
    from . import guiones as GU
    gs = sorted((g for g in GU._week_games(days=10) if g.get("status") == "pre"), key=lambda g: g.get("kickoff") or "")
    return {g["game_id"]: g for g in gs}


def equipos_en(linea: str, juegos: dict[str, dict]) -> list[tuple[str, str]]:
    """[(equipo, game_id)] mencionados en el renglón: por abreviatura (SF, LAC) o por nombre (49ers, Chargers)."""
    from .teams import TEAM_NAMES_ES_HINTS
    t = " " + re.sub(r"[^a-z0-9 ]", " ", norm_name(linea)) + " "
    caps = set(re.findall(r"\b[A-Z]{2,3}\b", linea))
    por_nombre, por_abrev, vistos = [], [], set()
    for gid, g in juegos.items():                     # en orden de kickoff: cada equipo, su partido más próximo
        for T in (g["away"], g["home"]):
            if T in vistos:
                continue
            vistos.add(T)
            if any(f" {h} " in t for h in TEAM_NAMES_ES_HINTS.get(T, [])):
                por_nombre.append((T, gid))
            elif T in caps:
                por_abrev.append((T, gid))
    # «LA Chargers»: manda el nombre (Chargers), no la abreviatura suelta (LA = Rams)
    return por_nombre or por_abrev


def _linea_num(t: str, con_signo: bool) -> float | None:
    pat = r"(?<![\d.])([+-]\s?\d{1,2}(?:[.,]\d)?)(?![\d])" if con_signo else r"(?<![\d.])(\d{1,3}(?:[.,]\d)?)(?![\d:])"
    m = re.search(pat, t)
    return float(m.group(1).replace(" ", "").replace(",", ".")) if m else None


def pata_equipo(linea: str, juegos: dict[str, dict], mercado: str | None = None) -> dict | None:
    """Renglón (o etiqueta de mercado + renglón) → pata de equipo, o None si no lo es."""
    t = norm_name(linea)
    raw = unidecode(linea).lower()
    eq = equipos_en(linea, juegos)
    ctx = " ".join(filter(None, [norm_name(mercado or ""), t]))
    menos = "menos" in ctx or "under" in ctx
    if tiene(ctx, _MK_PUNTOS):
        L = _linea_num(raw, False)
        if L is None or not eq:
            return None
        gids = {g for _, g in eq}
        if len(gids) != 1:
            return None
        gid = gids.pop()
        equipos = {T for T, _ in eq}
        partido = "partido" in ctx or "juego" in ctx or len(equipos) == 2 or "total" in ctx and len(equipos) != 1
        if partido:
            return {"tipo": "equipo", "market": "total", "game_id": gid, "team": None, "side": "under" if menos else "over",
                    "line": L}
        return {"tipo": "equipo", "market": "team_total", "game_id": gid, "team": next(iter(equipos)),
                "side": "under" if menos else "over", "line": L}
    if len({T for T, _ in eq}) != 1 or "@" in raw or " vs" in raw:
        return None                                   # encabezado del partido («SF 49ers @ LA Chargers»), no una pata
    T, gid = eq[0]
    L = _linea_num(raw, True)
    if tiene(ctx, _MK_HANDI) or L is not None and abs(L) % 1 == 0.5:
        if L is None:
            return None
        return {"tipo": "equipo", "market": "spread", "game_id": gid, "team": T, "side": T, "line": L}
    if tiene(ctx, _MK_GANA):
        return {"tipo": "equipo", "market": "ml", "game_id": gid, "team": T, "side": T, "line": None}
    return None


def titulo_equipo(l: dict, juegos: dict[str, dict] | None = None) -> str:
    T, L, mk = l.get("team"), l.get("line"), l["market"]
    lado = "menos" if l.get("side") == "under" else "más"
    if mk == "ml":
        return f"{T} gana el partido"
    if mk == "spread":
        n = int(abs(L) + 0.5)
        return f"{T} {L:+g} (gana, o pierde por {n - 1} o menos)" if L > 0 else f"{T} {L:g} (gana por {n} o más)"
    if mk == "total":
        g = (juegos or {}).get(l["game_id"]) or {}
        par = f" {g['away']}-{g['home']}" if g else ""
        return f"Puntos del partido{par}: {lado} de {L:g}"
    return f"Puntos de {T}: {lado} de {L:g}"


def texto_equipo(l: dict, juegos: dict[str, dict]) -> str:
    """La pata de equipo como texto que parse_patas vuelve a entender."""
    g = juegos.get(l["game_id"]) or {}
    lado = "menos" if l.get("side") == "under" else "mas"
    if l["market"] == "ml":
        return f"{l['team']} gana"
    if l["market"] == "spread":
        return f"{l['team']} {l['line']:+g}"
    if l["market"] == "total":
        return f"Puntos del partido {g.get('away', '')} {g.get('home', '')} {lado} de {l['line']:g}"
    return f"Puntos de {l['team']} {lado} de {l['line']:g}"


def prob_equipo(l: dict, g: dict) -> float | None:
    """Probabilidad de Cinna para la pata de equipo (la misma de Armados y del pick de ganador)."""
    from . import anotaciones as AN
    s = g.get("pred") or {}
    try:
        if l["market"] == "ml":
            ph = AN.p_gana_local(g, s)
            return ph if l["team"] == g["home"] else 1 - ph
        if l["market"] == "spread":
            mp = np.asarray(s["margin_pmf"]["p"], float)
            mx = np.arange(len(mp)) + s["margin_pmf"]["min"]
            sign = 1 if l["team"] == g["home"] else -1
            return float(mp[sign * mx + l["line"] > 0].sum())
        mk = g.get("market") or {}
        if isinstance(mk, str):
            mk = db.loads(mk, {})
        lado = "menos" if l["side"] == "under" else "mas"
        if l["market"] == "total":
            return AN.p_puntos(s["total_pmf"], l["line"], lado, "puntos_total", mk.get("total"))
        local = l["team"] == g["home"]
        tot, sp = mk.get("total"), mk.get("spread_home")
        imp = (tot / 2 + (sp / 2 if local else -sp / 2)) if tot is not None and sp is not None else None
        cierre = mk.get("home_total" if local else "away_total") or imp
        return AN.p_puntos(s["home_pmf" if local else "away_pmf"], l["line"], lado, "puntos_equipo", cierre)
    except (KeyError, TypeError, ValueError) as e:
        log.warning("prob de pata de equipo %s: %s", l, e)
        return None


def _con_titulo(l: dict, juegos: dict[str, dict]) -> dict:
    g = juegos.get(l["game_id"]) or {}
    return {**l, "player_id": None, "name": l.get("team") or f"{g.get('away', '')} @ {g.get('home', '')}",
            "kickoff": g.get("kickoff"), "titulo": titulo_equipo(l, juegos)}


def jugadores_proximos() -> list[dict]:
    """Proyección de cada jugador para SU partido más próximo (puede haber dos semanas cargadas)."""
    rows = db.query("SELECT p.data FROM player_proj p JOIN games g USING(game_id) WHERE g.status='pre' ORDER BY g.kickoff")
    out, vistos = [], set()
    for r in rows:
        p = db.loads(r["data"], {})
        if p.get("player_id") and p["player_id"] not in vistos:
            vistos.add(p["player_id"])
            out.append(p)
    return out


def parse_patas(texto: str) -> tuple[list[dict], list[str]]:
    """Patas escritas a mano → [{player_id, game_id, name, stat, x}] entre los jugadores de la jornada, más patas de
    equipo (ganador, hándicap, puntos)."""
    rows = jugadores_proximos()
    toks = [(p, set(norm_name(p["name"]).split())) for p in rows]
    juegos = None
    patas, dudas = [], []
    for linea in re.split(r"\n+|;|(?<!\d),|,(?!\d)|\s+y\s+", texto):
        if not linea.strip():
            continue
        t = norm_name(linea)
        m = re.search(r"(\d{1,3})", t)
        stat = _stat_de(t)
        cand = {}
        if m:
            words = {w for w in t.replace(m.group(1), " ").split() if len(w) > 2}
            score = [(len(words & tk), p) for p, tk in toks]
            top = max((s for s, _ in score), default=0)
            cand = {p["player_id"]: p for s, p in score if s == top and top > 0}
        if stat is None or len(cand) != 1:
            juegos = juegos if juegos is not None else _juegos()
            pe = pata_equipo(linea, juegos)
            if pe:
                patas.append(_con_titulo(pe, juegos))
            elif m or len(t) > 3:
                dudas.append(linea.strip())
            continue
        p = next(iter(cand.values()))
        if p["position"] == "QB" and stat == "rush_yds":
            stat = "qb_rush_yds"
        patas.append({"player_id": p["player_id"], "game_id": p["game_id"], "name": p["name"], "team": p["team"],
                      "stat": stat, "x": _escalon(unidecode(linea).lower()), "kickoff": p.get("kickoff")})
    return patas, dudas


def _escalon(u: str) -> int:
    """'más de 29.5' / '29,5' → 30; '30+' / '30' → 30."""
    m = re.search(r"(?<![\d.,])(\d{1,3})(?:[.,](\d))?(?!\d)", u)
    return int(m.group(1)) + (1 if m.group(2) and int(m.group(2)) > 0 else 0)


def _probs(patas: list[dict]) -> tuple[list[dict], list[tuple[str, np.ndarray | None]]]:
    """Probabilidad de cada pata y sus aciertos en la simulación del partido (para la conjunta con correlaciones)."""
    _, dist = PR.load()
    out, hits = [], []
    juegos = None
    for l in patas:
        if l.get("tipo") == "equipo":
            juegos = juegos if juegos is not None else _juegos()
            g = juegos.get(l["game_id"])
            pr = prob_equipo(l, g) if g else None
            out.append({**_con_titulo(l, juegos), "prob": round(pr, 3) if pr is not None else None})
            h = None
            if pr is not None:
                J = JT.load(l["game_id"])
                leg = {"game_id": l["game_id"], "market": l["market"], "kind": l["market"], "side": l["side"],
                       "team": l.get("team"), "line": l.get("line"), "pick_id": out[-1]["titulo"]}
                h = JT.hits(J, dist, leg, pr) if J is not None else None
            hits.append((l["game_id"], h))
            continue
        r = db.query("SELECT data FROM player_proj WHERE game_id=:g AND player_id=:p", g=l["game_id"], p=l["player_id"])
        e = (db.loads(r[0]["data"], {}).get("stats") or {}).get(l["stat"]) if r else None
        pr = float(ES.p_step(e, l["stat"], dist, l["x"])) if e and e.get("mu") else None
        out.append({**l, "prob": round(pr, 3) if pr is not None else None, "titulo": f"{l['name']}: {l['x']}+ {LABEL.get(l['stat'], l['stat'])}"})
        h = None
        if pr is not None:
            J = JT.load(l["game_id"])
            leg = {"game_id": l["game_id"], "player_id": l["player_id"], "market": l["stat"], "kind": "alt", "side": "over",
                   "line": l["x"] - 0.5, "pick_id": out[-1]["titulo"]}
            h = JT.hits(J, dist, leg, pr) if J is not None else None
        hits.append((l["game_id"], h))
    return out, hits


def _conjunta(out: list[dict], hits: list[tuple[str, np.ndarray | None]], skip: int | None = None) -> float | None:
    """Probabilidad de que salgan todas (menos la pata `skip`): mismas simulaciones por partido = correlaciones reales."""
    by_game: dict[str, np.ndarray] = {}
    indep, n = 1.0, 0
    for i, (x, (g, h)) in enumerate(zip(out, hits)):
        if i == skip:
            continue
        if x["prob"] is None:
            return None
        n += 1
        if h is None:                     # sin simulación del partido: se toma como independiente
            indep *= x["prob"]
            continue
        by_game[g] = h if g not in by_game else (by_game[g] & h)
    if not n:
        return None
    return float(np.prod([h.mean() for h in by_game.values()]) * indep) if by_game else indep


def _evaluar(patas: list[dict]) -> tuple[list[dict], float | None]:
    out, hits = _probs(patas)
    pj = _conjunta(out, hits)
    # semáforo del súper parlay para cada pata (rival, Kalshi, salud, clima, trampas)
    try:
        from . import super_parlay as SP
        rev = SP.revisar(out)
    except Exception as e:  # noqa: BLE001
        log.warning("revisión de patas: %s", e)
        rev = [None] * len(out)
    for x, v in zip(out, rev):
        if v:
            x.update({"semaforo": v["semaforo"], "a_favor": v["a_favor"], "en_contra": v["en_contra"], "racha": v.get("racha")})
    return out, pj


def registrar(texto: str, monto: float | None = None, pago: float | None = None) -> dict:
    patas, dudas = parse_patas(texto)
    if not patas:
        return {"error": "No encontré patas en el texto (ej.: 'Young 220 yds de pase, Stafford 23 completos').", "no_entendi": dudas}
    ev, pj = _evaluar(patas)
    ap = db.kv_get(KEY) or []
    item = {"id": f"a{len(ap) + 1}", "at": iso(now_utc()), "monto": monto, "pago": pago, "patas": ev,
            "prob_conjunta": round(pj, 4) if pj is not None else None, "estado": "pendiente"}
    ap.append(item)
    db.kv_set(KEY, ap)
    res = {"registrada": item["id"], "patas": ev, "prob_conjunta": item["prob_conjunta"], "no_entendi": dudas}
    if pj and pago:
        res["valor_esperado"] = round(pj * pago - 1, 3)
        res["pago_justo"] = round(1 / pj, 2)
    return res


def _actual(l: dict, box_cache: dict) -> float | None:
    rows = db.query("SELECT actual FROM graded WHERE game_id=:g AND player_id=:p AND market=:m AND actual IS NOT NULL LIMIT 1",
                    g=l["game_id"], p=l["player_id"], m=l["stat"].replace("qb_", "") if l["stat"] == "qb_rush_yds" else l["stat"])
    if rows:
        return float(rows[0]["actual"])
    g = db.query("SELECT espn_id, status FROM games WHERE game_id=:g", g=l["game_id"])
    if not g or g[0]["status"] != "post":
        return None
    if l["game_id"] not in box_cache:
        from .ingest import espn
        from .learning import _box_values, _espn_to_gsis
        e2g = box_cache.setdefault("_e2g", _espn_to_gsis())
        vals = {}
        for eid, v in _box_values(espn.summary(g[0]["espn_id"]).get("boxscore") or []).items():
            if e2g.get(eid):
                vals[e2g[eid]] = v
        box_cache[l["game_id"]] = vals
    v = (box_cache[l["game_id"]].get(l["player_id"]) or {})
    st = "rush_yds" if l["stat"] == "qb_rush_yds" else l["stat"]
    st = {"receptions": "rec"}.get(st, st)
    for k in (st, l["stat"], "receptions" if st == "rec" else st):
        if k in v:
            return float(v[k])
    return 0.0 if v else None


def _resultado_equipo(l: dict) -> str | None:
    g = db.query("SELECT home, away, status, home_score, away_score FROM games WHERE game_id=:g", g=l["game_id"])
    if not g or g[0]["status"] != "post" or g[0]["home_score"] is None:
        return None
    g = g[0]
    h, a = float(g["home_score"]), float(g["away_score"])
    if l["market"] in ("ml", "spread"):
        d = (h - a) if l["team"] == g["home"] else (a - h)
        v, L = d, -(l.get("line") or 0) if l["market"] == "spread" else 0.0
        l["real"] = f"{g['away']} {a:g} - {g['home']} {h:g}"
        return "win" if v > L else "push" if v == L else "loss"
    v = h + a if l["market"] == "total" else (h if l["team"] == g["home"] else a)
    l["real"] = v
    if v == l["line"]:
        return "push"
    return "win" if (v > l["line"]) == (l["side"] == "over") else "loss"


def calificar() -> int:
    ap = db.kv_get(KEY) or []
    cache: dict = {}
    n = 0
    for a in ap:
        if a.get("estado") != "pendiente":
            continue
        res = []
        for l in a["patas"]:
            if l.get("tipo") == "equipo":
                r_ = _resultado_equipo(l)
                if r_ is None:
                    res = None
                    break
                l["resultado"] = r_
                res.append(r_)
                continue
            act = _actual(l, cache)
            if act is None:
                res = None
                break
            l["real"] = act
            l["resultado"] = "win" if act >= l["x"] else "loss"
            res.append(l["resultado"])
        if res is None:
            continue
        a["estado"] = "ganada" if all(r in ("win", "push") for r in res) else "perdida"
        a["cobro"] = round((a.get("monto") or 0) * (a.get("pago") or 0), 2) if a["estado"] == "ganada" else 0.0
        n += 1
    if n:
        db.kv_set(KEY, ap)
    return n


def resumen() -> dict:
    ap = db.kv_get(KEY) or []
    hechas = [a for a in ap if a.get("estado") in ("ganada", "perdida")]
    pend = [a for a in ap if a.get("estado") == "pendiente"]
    patas = [l for a in hechas for l in a["patas"] if l.get("resultado")]
    by_stat: dict = {}
    for l in patas:
        tipo = (LABEL.get(l["stat"], l["stat"]) if l.get("stat") else
                {"ml": "ganador", "spread": "hándicap", "total": "puntos del partido"}.get(l.get("market"), "puntos de equipo"))
        d = by_stat.setdefault(tipo, [0, 0, 0.0])
        d[0] += 1
        d[1] += l["resultado"] == "win"
        d[2] += l.get("prob") or 0
    apost = sum(a.get("monto") or 0 for a in hechas)
    cobro = sum(a.get("cobro") or 0 for a in hechas)
    con_prob = [l for l in patas if l.get("prob") is not None]
    return {
        "apuestas": len(hechas), "ganadas": sum(a["estado"] == "ganada" for a in hechas), "pendientes": len(pend),
        "apostado": round(apost, 2), "cobrado": round(cobro, 2), "balance": round(cobro - apost, 2),
        "patas": {"total": len(patas), "ganadas": sum(l["resultado"] == "win" for l in patas),
                  "el_cerebro_decia": round(float(np.mean([l["prob"] for l in con_prob])), 3) if con_prob else None},
        "por_tipo": {k: {"patas": v[0], "ganadas": v[1], "acierto": round(v[1] / v[0], 3), "cerebro_decia": round(v[2] / v[0], 3)}
                     for k, v in sorted(by_stat.items(), key=lambda kv: -kv[1][0])},
        "parlays_cerebro_decia": round(float(np.mean([a["prob_conjunta"] for a in hechas if a.get("prob_conjunta")])), 3)
        if any(a.get("prob_conjunta") for a in hechas) else None,
        "las_que_mas_tumban": sorted({l["titulo"] for l in patas if l["resultado"] == "loss"})[:12],
        "pendientes_detalle": [{"id": a["id"], "patas": [l["titulo"] for l in a["patas"]], "prob_conjunta": a.get("prob_conjunta"),
                                "monto": a.get("monto"), "pago": a.get("pago")} for a in pend],
        "ultimas": [{"id": a["id"], "estado": a["estado"], "patas": [f"{l['titulo']} → {l.get('real')}" for l in a["patas"]],
                     "prob_conjunta": a.get("prob_conjunta"), "monto": a.get("monto"), "cobro": a.get("cobro")} for a in hechas[-8:]],
    }
