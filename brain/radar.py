"""RADAR DE OPORTUNIDADES: a quién apostarle esta semana y POR QUÉ (bajas, noticias, plan de juego).

Lo obvio ("sale el WR1 → Más del WR2") ya viene en la línea: contra el cierre 2024-26 ese Más acertó 42-49%.
El radar busca dónde la casa se equivoca, con señales que se probaron contra líneas reales:

  ia_bajas   IA de absorción (brain/models/absorcion.py, LightGBM 2016+): en un equipo con bajas, el "beneficiado"
             va a recibir MENOS volumen del que cree Cinna, y Cinna ya va al Menos → Menos.
             Deja-una-fuera 2023-25: ~58% (1,409; 56/63/56% por temporada).
  elite_ia   Más/Menos Élite al Menos + bajas en su equipo + la IA coincide. ~57% (693) vs 54.6% de las Élite al Menos.
  tocado     receptor o corredor con noticia de lesión / práctica limitada / en duda / conmoción en los 6 días previos
             que SÍ juega, y Cinna al Menos. EN PRUEBA: el ~64% salió de los mismos datos de 2026 con los que se
             descubrió; en su primera semana real (sem 14) acertó 35% (8/23). Ahora sólo es contexto: no da estrellas
             ni sube la probabilidad hasta que acierte TOCADO_MIN_HIT con TOCADO_MIN_N casos nuevos (radar_log).
  elite      Élite / Súper élite (récord honesto en elite_calib.json).

Cada señal muestra su récord; la probabilidad del radar es el mejor récord (encogido hacia 50%) de las señales que
aplican. Lo que no se probó (o no ganó) sale como CONTEXTO: quién absorbe el volumen, noticias de "más rol",
rival, guion del partido. El radar guarda sus picks antes de cada partido y se califica solo (kv "radar_log").
"""
from __future__ import annotations

import json
import re
from datetime import timedelta

import numpy as np
import pandas as pd

from . import db
from . import meta as ME
from .config import MODELS
from .util import get_logger, iso, now_utc, parse_dt

log = get_logger("radar")
VAL = MODELS / "radar_validacion.json"
REC_STATS = {"receptions", "rec_yds", "targets", "rush_rec_yds"}
RUSH_STATS = {"rush_yds", "rush_att"}
VOL_SKILL = REC_STATS | RUSH_STATS
ABS_MIN = 0.08            # cuota de volumen de su equipo que falta (≥8%) para hablar de "bajas"
DIF_THR_DEFAULT = -0.10   # IA vs Cinna (log): p20 de los casos con bajas en 2023-25
SHRINK_K = 60             # encoge los récords hacia 50% (pocos casos → menos confianza)
NEWS_DAYS = 6
# noticias validadas (2026): lesión / práctica → el Más acertó ~40% cuando el mercado esperaba 49%
LESION_RX = re.compile(r"limited in practice|limited participant|was limited|\bdnp\b|did not practice|not practic|"
                       r"questionable|game.?time decision|nursing|playing through|out of practice|missed (\w+ )?practice|"
                       r"concussion|in the protocol", re.I)
MAS_RX = re.compile(r"expanded role|bigger role|increased role|larger role|more snaps|more touches|more work|"
                    r"more playing time|lead back|lead role|featured|workhorse|bell.?cow|every.?down|heavy workload|"
                    r"starting role|first.?team|promoted|elevated to|top target|step(s|ped)? (up|into)|more involved|"
                    r"see more|uptick|in line for more|primary (back|ball.?carrier|receiver)|full practice|"
                    r"fully participat|no limitations|ready to go|cleared", re.I)
SENAL_TXT = {
    "ia_bajas": "IA de bajas: el «beneficiado» va a recibir menos de lo que se cree",
    "elite_ia": "Élite + la IA de bajas coinciden",
    "tocado": "Llega tocado (lesión o práctica limitada) y la casa no lo descuenta",
    "elite": "Élite / Súper élite",
}


def _lg(p):
    p = np.clip(np.asarray(p, float), 0.02, 0.98)
    return np.log(p / (1 - p))


def _share_key(stat: str) -> str | None:
    return "tgt" if stat in REC_STATS else "car" if stat in RUSH_STATS else None


def _dif(mu_model: float, d_ia: float, u_sh: float) -> float:
    rel = float(np.clip(d_ia / max(u_sh, 0.03), -0.6, 1.5))
    return float(np.log((mu_model * (1 + rel) + 1) / (mu_model + 1)))


# ====================================================================== absorción en vivo
def guardar_absorcion(feats: pd.DataFrame, season: int) -> int:
    """Corre la IA de absorción sobre los partidos que vienen (roster esperado = jugadores con ≥50% de jugar)."""
    from .models import absorcion as AB
    if not AB._models():
        return 0
    f = feats[feats["season"] >= season - 4].copy()
    fut = f["is_future"] == 1
    f = f[(~fut & (f["played"] == 1)) | (fut & (f["played"] >= 0.5))].copy()
    f.loc[f["is_future"] == 1, "played"] = 1.0
    d = AB.build_frame(f)
    d = d[d["is_future"] == 1]
    if d.empty:
        return 0
    pr = AB.predict(d)
    out = {}
    for i, r in d.iterrows():
        out[f"{r['game_id']}|{r['player_id']}"] = {
            "team": r["team"], "u_tgt": round(float(r["u_tgt_share"]), 4), "u_car": round(float(r["u_car_share"]), 4),
            "d_ia_tgt": round(float(pr.at[i, "d_ia_tgt"]), 4), "d_ia_car": round(float(pr.at[i, "d_ia_car"]), 4),
            "prop_tgt": round(float(r["prop_tgt"]), 4), "prop_car": round(float(r["prop_car"]), 4),
            "abs_tgt": round(float(r["abs_tgt_tot"]), 4), "abs_car": round(float(r["abs_car_tot"]), 4)}
    db.kv_set("absorcion", out)
    return len(out)


# ====================================================================== noticias
def _news_flags(pids: set[str], since) -> dict[str, dict]:
    out: dict[str, dict] = {}
    rows = db.query("SELECT published_at, title, summary, players, source, url FROM news WHERE published_at >= :t",
                    t=iso(since))
    for r in rows:
        try:
            pl = json.loads(r["players"] or "[]")
        except Exception:  # noqa: BLE001
            continue
        if not pl or len(pl) > 2:
            continue                       # listas de varios jugadores no dicen nada de cada uno
        txt = f"{r['title'] or ''} {r['summary'] or ''}"
        les, mas = bool(LESION_RX.search(txt)), bool(MAS_RX.search(txt))
        if not (les or mas):
            continue
        for p in pl:
            pid = p.get("player_id")
            if pid not in pids:
                continue
            o = out.setdefault(pid, {"lesion": [], "mas": []})
            item = {"t": r["published_at"], "titulo": r["title"], "fuente": r["source"], "url": r["url"]}
            if mas:
                o["mas"].append(item)
            elif les:
                o["lesion"].append(item)
    return out


# ====================================================================== validación (se corre cada semana)
def _loso_ou() -> pd.DataFrame:
    """Más/Menos con líneas reales 2023+: mezcla y selector entrenados SIN la temporada que se mide."""
    from . import backtest as BT
    from scripts import validacion as V
    opp = V._opportunities()
    rows = []
    for s in sorted(opp["season"].unique()):
        mix = BT.tune_mix(opp[opp["season"] != s])
        d = opp[opp["kind"] == "ou"].reset_index(drop=True).copy()
        d["p_heur"] = BT.heur_prob(d, mix)
        tr, te = d[d["season"] != s], d[d["season"] == s].reset_index(drop=True)
        if len(te) < 100:
            continue
        sel = BT.fit_selector(tr, tr["p_heur"].values)
        pb = sel.predict_proba(BT.selector_features(te, te["p_heur"].values))[:, 1]
        eh, wh, sh, _ = BT._side_ev(te, te["p_heur"].values)
        eb, _, sb, _ = BT._side_ev(te, pb)
        te = te.assign(eh=eh, eb=eb, side=sh, same=(sh == sb), win=wh)
        rows.append(te)
    return pd.concat(rows, ignore_index=True)


def _loso_absorcion(seasons) -> pd.DataFrame:
    from .models import absorcion as AB
    fr = AB.build_frame()
    parts = []
    for s in seasons:
        tr, te = fr[fr["season"] < s], fr[fr["season"] == s].copy()
        if te.empty or tr.empty:
            continue
        for c in ("tgt", "car"):
            te[f"d_ia_{c}"] = AB._fit(tr, c).predict(te[AB.features(c)].astype(float))
        parts.append(te[["game_id", "player_id", "d_ia_tgt", "d_ia_car", "u_tgt_share", "u_car_share",
                         "abs_tgt_tot", "abs_car_tot"]])
    return pd.concat(parts, ignore_index=True)


def _rec(win: pd.Series, season: pd.Series | None = None) -> dict:
    out = {"n": int(len(win)), "hit": float(win.mean()) if len(win) else None}
    if season is not None and len(win):
        out["por_temporada"] = {str(int(s)): {"n": int(len(w)), "hit": round(float(w.mean()), 3)}
                                for s, w in win.groupby(season)}
    return out


def validar() -> dict:
    d = _loso_ou()
    ab = _loso_absorcion(sorted(d["season"].unique()))
    d = d.merge(ab, on=["game_id", "player_id"], how="left")
    k = d["stat"].map(_share_key)
    d = d[k.notna() & d["d_ia_tgt"].notna() & d["mu_mkt"].notna()].copy()
    k = d["stat"].map(_share_key)
    d["d_ia"] = np.where(k == "tgt", d["d_ia_tgt"], d["d_ia_car"])
    d["u_sh"] = np.where(k == "tgt", d["u_tgt_share"], d["u_car_share"])
    d["abs_tot"] = np.where(k == "tgt", d["abs_tgt_tot"], d["abs_car_tot"])
    d["dif"] = [_dif(m, a, u) for m, a, u in zip(d["mu_model"], d["d_ia"], d["u_sh"])]
    pm = np.where(d["side"] == "over", d["p_mkt"], 1 - d["p_mkt"])
    el = d["same"] & (np.minimum(d["eh"], d["eb"]) >= ME.ELITE_EV) & (pm >= ME.MIN_MKT_SIDE) & \
        ~np.array([ME.elite_bloqueada(s, x) for s, x in zip(d["stat"], d["side"])], bool)
    bajas = d["abs_tot"] >= ABS_MIN
    thr = float(d.loc[bajas, "dif"].quantile(0.2))
    under = d["p_heur"] < 0.5
    s1 = (~el) & bajas & (d["dif"] <= thr) & under
    s2 = el & (d["side"] == "under") & bajas & (d["dif"] < 0)
    out = {"built": iso(now_utc()), "dif_thr": round(thr, 4), "abs_min": ABS_MIN,
           "ia_bajas": _rec(d.loc[s1, "y"] == 0, d.loc[s1, "season"]),
           "elite_ia": _rec(d.loc[s2, "win"], d.loc[s2, "season"]),
           "referencia_elite_menos": _rec(d.loc[el & (d["side"] == "under"), "win"]),
           "obvio_mas": _rec(d.loc[bajas & (d["dif"] > 0) & (d["d_ia"] > 0.02), "y"] == 1)}
    out["tocado"] = _validar_tocado()
    try:
        out["absorcion"] = json.loads((MODELS / "absorcion_report.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        pass
    VAL.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    _cache.clear()
    log.info("radar validado: ia_bajas %s · elite_ia %s · tocado %s", out["ia_bajas"].get("hit"),
             out["elite_ia"].get("hit"), out["tocado"].get("hit"))
    return out


def _validar_tocado() -> dict:
    """Noticias de lesión/práctica (6 días antes) de receptores y corredores, Cinna al Menos: Más/Menos en vivo."""
    g = pd.DataFrame(db.query(
        "SELECT g.game_id, g.player_id, g.market, g.side, g.market_line, g.actual, gm.kickoff, gm.season FROM graded_unico g "
        "JOIN games gm USING(game_id) WHERE g.pick_id LIKE '%|ou|%' AND g.result IN ('win','loss') "
        "AND g.market_line IS NOT NULL"))
    if g.empty:
        return {"n": 0, "hit": None}
    g = g[g["market"].isin(VOL_SKILL) & (g["side"] == "under") & (g["actual"] != g["market_line"])]
    g = g.drop_duplicates(["game_id", "player_id", "market"])
    since = pd.to_datetime(g["kickoff"], utc=True).min() - timedelta(days=NEWS_DAYS)
    fl = {}
    for r in db.query("SELECT published_at, title, summary, players FROM news WHERE published_at >= :t", t=iso(since)):
        try:
            pl = json.loads(r["players"] or "[]")
        except Exception:  # noqa: BLE001
            continue
        if not pl or len(pl) > 2:
            continue
        txt = f"{r['title'] or ''} {r['summary'] or ''}"
        m = "mas" if MAS_RX.search(txt) else "lesion" if LESION_RX.search(txt) else None
        if m:
            for p in pl:
                fl.setdefault(p.get("player_id"), []).append((parse_dt(r["published_at"]), m))
    hits, seas = [], []
    for r in g.itertuples():
        ko = parse_dt(r.kickoff)
        ev = [m for t, m in fl.get(r.player_id, []) if t and ko - timedelta(days=NEWS_DAYS) <= t < ko]
        if "lesion" in ev and "mas" not in ev:
            hits.append(r.actual < r.market_line)
            seas.append(r.season)
    return _rec(pd.Series(hits, dtype=bool), pd.Series(seas))


_cache: dict = {}


def validacion() -> dict:
    if "v" not in _cache:
        try:
            _cache["v"] = json.loads(VAL.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            _cache["v"] = {}
    return _cache["v"]


TOCADO_MIN_N, TOCADO_MIN_HIT = 60, 0.55


def tocado_activa() -> bool:
    """«Llega tocado» vuelve a contar como señal sólo si acierta en semanas nuevas (récord propio del radar)."""
    r = (record() or {}).get("tocado") or {}
    return bool(r.get("n", 0) >= TOCADO_MIN_N and (r.get("acierto") or 0) >= TOCADO_MIN_HIT)


def _shrunk(rec: dict | None) -> float | None:
    if not rec or not rec.get("n") or rec.get("hit") is None:
        return None
    return (rec["hit"] * rec["n"] + 0.5 * SHRINK_K) / (rec["n"] + SHRINK_K)


def _rec_txt(rec: dict | None, extra: str = "") -> str:
    if not rec or not rec.get("n"):
        return "sin récord todavía"
    pt = rec.get("por_temporada") or {}
    tt = " · ".join(f"{s}: {v['hit']:.0%}" for s, v in pt.items() if v.get("n", 0) >= 20) if len(pt) > 1 else ""
    return f"acertó {rec['hit']:.0%} en {rec['n']:,} casos{extra}" + (f" ({tt})" if tt else "")


# ====================================================================== radar de la semana
def build() -> dict:
    val = validacion()
    thr = float(val.get("dif_thr", DIF_THR_DEFAULT))
    ab = db.kv_get("absorcion") or {}
    bajas = db.kv_get("bajas_volumen") or {}
    rows = [db.loads(r["data"], {}) for r in db.query(
        "SELECT p.data FROM picks p JOIN games g USING(game_id) WHERE g.status='pre' AND p.player_id != ''")]
    rows = [p for p in rows if p.get("kind") == "ou" and p.get("type") == "player"]
    if not rows:
        return {"oportunidades": [], "beneficiados": [], "nota": "Todavía no hay líneas de esta semana."}
    weeks = sorted({int(p["game_id"][5:7]) for p in rows})
    wk = weeks[0]
    rows = [p for p in rows if int(p["game_id"][5:7]) == wk]
    # equipos que ya no se juegan nada (última semana): los suplentes pueden jugar mucho más de lo normal → sin señales
    desc = {t for t, v in (db.kv_get("descanso") or {}).items() if v.get("veredicto") != "juegan"}
    rows = [p for p in rows if p.get("team") not in desc]
    now = now_utc()
    flags = _news_flags({p["player_id"] for p in rows}, now - timedelta(days=NEWS_DAYS))
    t_activa = tocado_activa()
    t_rec = (record() or {}).get("tocado") or {}
    cands, en_prueba = [], []
    for p in rows:
        stat, side = p["market"], p["side"]
        a = ab.get(f"{p['game_id']}|{p['player_id']}") or {}
        k = _share_key(stat)
        senales, contexto = [], []
        p_play = float((p.get("availability") or {}).get("p_play") or 1.0)
        if p_play < 0.85:
            continue                       # si no juega, se anula; si está muy en duda, no es oportunidad
        abs_tot = a.get(f"abs_{k}") if k else None
        dif = None
        if k and a and p.get("mu_model") is not None:
            dif = _dif(float(p["mu_model"]), a[f"d_ia_{k}"], a[f"u_{k}"])
        elite = bool(p.get("elite") or p.get("super_elite"))
        if k and abs_tot is not None and abs_tot >= ABS_MIN and dif is not None and side == "under":
            if not elite and dif <= thr:
                senales.append("ia_bajas")
            if elite and dif < 0:
                senales.append("elite_ia")
        fl = flags.get(p["player_id"]) or {}
        if stat in VOL_SKILL and p.get("position") in ("WR", "TE", "RB") and fl.get("lesion") and not fl.get("mas") \
                and side == "under":
            senales.append("tocado")
        if elite:
            senales.append("elite")
        # ---- contexto (no sube la probabilidad)
        if k and a and abs_tot is not None and abs_tot >= ABS_MIN:
            ia_pts, prop_pts = a[f"d_ia_{k}"] * 100, a[f"prop_{k}"] * 100
            vol = "targets" if k == "tgt" else "acarreos"
            contexto.append(f"Faltan compañeros ({abs_tot:.0%} de los {vol} del equipo). Reparto parejo: "
                            f"{prop_pts:+.1f} pts de cuota; la IA dice {ia_pts:+.1f} pts (de {a[f'u_{k}']:.0%} habitual)")
        if fl.get("mas"):
            contexto.append(f"Noticia de más rol: «{fl['mas'][-1]['titulo']}» (en 2026 apenas +3 pts sobre la casa: sólo contexto)")
        if fl.get("lesion"):
            contexto.append(f"Noticia: «{fl['lesion'][-1]['titulo']}» ({fl['lesion'][-1]['fuente']})")
        if "tocado" in senales and not t_activa:
            senales.remove("tocado")
            contexto.insert(0, "Llega tocado (señal en prueba: en semanas reales va "
                               + (f"{t_rec['acierto']:.0%} en {t_rec['n']} casos" if t_rec.get("n") else "sin récord")
                               + "; no sube la probabilidad)")
            if not senales:            # sólo «tocado»: se guarda aparte para medirla, no se recomienda
                en_prueba.append({"pick_id": p["pick_id"], "log_id": p.get("log_id"), "game_id": p["game_id"],
                                  "player_id": p["player_id"], "stat": stat, "lado": side, "titulo": p["title"],
                                  "prob": float(p["prob"]), "senales": ["tocado"]})
                continue
        if not senales:
            continue
        recs = {s: (val.get(s) if s != "elite" else (ME.elite_calib().get("niveles") or {}).get(
            "super" if p.get("super_elite") else "elite_solo")) for s in senales}
        probs = [x for x in (_shrunk(r) for r in recs.values()) if x is not None]
        if elite:
            probs.append(float(p["prob"]))
        if not probs:
            continue
        prob = max(probs)
        why = []
        for s in senales:
            r_ = recs.get(s)
            if s == "elite":
                why.append(f"{'Súper élite' if p.get('super_elite') else 'Élite'}: Cinna y el meta-modelo coinciden "
                           f"({ME.elite_record_text(bool(p.get('super_elite'))) or ''})")
            elif s == "ia_bajas":
                why.append(f"{SENAL_TXT[s]}: {_rec_txt(r_, ' contra la línea real')}")
            elif s == "elite_ia":
                why.append(f"{SENAL_TXT[s]}: {_rec_txt(r_)}")
            elif s == "tocado":
                why.append(f"{SENAL_TXT[s]}: {_rec_txt(r_)}, medido en 2026 en vivo")
        for f_ in (p.get("reasons") or {}).get("facts", [])[1:3]:
            contexto.append(f_)
        dep = (bajas.get(f"{p['game_id']}|{p.get('team')}") or {})
        cands.append({
            "pick_id": p["pick_id"], "log_id": p.get("log_id"), "game_id": p["game_id"], "player_id": p["player_id"],
            "titulo": p["title"], "nombre": p.get("name"), "equipo": p.get("team"), "rival": p.get("opp"),
            "posicion": p.get("position"), "headshot": p.get("headshot"), "partido": p.get("game_label"),
            "kickoff": p.get("kickoff"), "stat": stat, "lado": side, "linea": p.get("line"), "momio": p.get("odds"),
            "casa": p.get("book"), "prob": round(prob, 4), "prob_mercado": p.get("prob_market"),
            "proyeccion": p.get("med"), "senales": senales, "estrellas": len([s for s in senales if s != "elite"]) + (1 if elite else 0),
            "por_que": why, "contexto": contexto[:5], "elite": bool(p.get("elite")), "super_elite": bool(p.get("super_elite")),
            "bajas_equipo": dep, "dif_ia": round(dif, 3) if dif is not None else None,
            "pick": {k_: p.get(k_) for k_ in ("pick_id", "game_id", "player_id", "type", "market", "kind", "market_label",
                                              "side", "line", "prob", "prob_market", "book", "odds", "dec", "title", "name",
                                              "team", "opp", "position", "headshot", "kickoff", "game_label", "elite",
                                              "super_elite", "tier", "confidence", "log_id")}})
    # una por jugador (la de más probabilidad) y orden: más señales, luego probabilidad
    best: dict = {}
    for c in cands:
        kk = c["player_id"]
        if kk not in best or (c["estrellas"], c["prob"]) > (best[kk]["estrellas"], best[kk]["prob"]):
            best[kk] = c
    ops = sorted(best.values(), key=lambda c: (-c["estrellas"], -c["prob"]))
    out = {"semana": wk, "actualizado": iso(now), "oportunidades": ops[:40], "en_prueba": en_prueba,
           "tocado": {"activa": t_activa, "record": t_rec, "min_n": TOCADO_MIN_N, "min_hit": TOCADO_MIN_HIT}, "beneficiados": _beneficiados(ab, rows, bajas),
           "senales": {s: {"texto": SENAL_TXT[s], "record": val.get(s) if s != "elite" else None} for s in SENAL_TXT},
           "obvio": val.get("obvio_mas"), "record": record(),
           "nota": ("Probabilidad = el mejor récord real (encogido hacia 50%) de las señales que aplican. Lo «obvio» "
                    "(Más del que hereda el volumen) ya viene en la línea: por eso sale como contexto, no como apuesta.")}
    db.kv_set("radar", out)
    return out


def _beneficiados(ab: dict, rows: list[dict], bajas: dict) -> list[dict]:
    """Quién se queda con el volumen según la IA (contexto: la casa ya ajusta lo obvio)."""
    info = {p["player_id"]: p for p in rows}
    gids = {p["game_id"] for p in rows}
    by: dict = {}
    for key, a in ab.items():
        gid, pid = key.split("|")
        p = info.get(pid)
        if not p or gid not in gids:
            continue
        for k, vol in (("tgt", "targets"), ("car", "acarreos")):
            if a.get(f"abs_{k}", 0) < ABS_MIN or a.get(f"d_ia_{k}", 0) < 0.015:
                continue
            by.setdefault((gid, a["team"], vol), []).append({
                "nombre": p.get("name"), "posicion": p.get("position"), "headshot": p.get("headshot"),
                "ia_pts": round(a[f"d_ia_{k}"] * 100, 1), "parejo_pts": round(a[f"prop_{k}"] * 100, 1),
                "habitual": round(a[f"u_{k}"] * 100, 1)})
    out = []
    for (gid, team, vol), lst in by.items():
        lst.sort(key=lambda x: -x["ia_pts"])
        b = (bajas.get(f"{gid}|{team}") or {}).get(vol) or {}
        out.append({"game_id": gid, "equipo": team, "volumen": vol, "faltan": b.get("quienes") or [],
                    "total_libre": b.get("total"), "absorben": lst[:4]})
    out.sort(key=lambda x: -(x["total_libre"] or 0))
    return out[:16]


# ====================================================================== récord real
def snapshot() -> int:
    try:
        r = build()
    except Exception as e:  # noqa: BLE001
        log.warning("radar: %s", e)
        return 0
    log_ = _unico(db.kv_get("radar_log") or {})
    pre = {x["game_id"] for x in db.query("SELECT game_id FROM games WHERE status='pre'")}
    n = 0
    for o in (r.get("oportunidades") or []) + (r.get("en_prueba") or []):
        if o["game_id"] not in pre or not o.get("log_id"):
            continue
        # una entrada por jugador × mercado × lado: si la línea se mueve se sobrescribe (no se cuenta dos veces)
        log_[_llave(o["log_id"], o["lado"])] = {"log_id": o["log_id"], "lado": o["lado"], "titulo": o["titulo"],
                                                "prob": o["prob"], "senales": o["senales"], "semana": r.get("semana"),
                                                "game_id": o["game_id"], "at": iso(now_utc())}
        n += 1
    db.kv_set("radar_log", log_)
    return n


def _llave(log_id: str, lado: str) -> str:
    gid, pid, stat = log_id.split("|")[:3]
    return f"{gid}|{pid}|{stat}|{lado}"


def _unico(log_: dict) -> dict:
    """Junta las entradas viejas (una por línea) en una por jugador × mercado × lado: se queda la más reciente."""
    out: dict = {}
    for e in log_.values():
        k = _llave(e["log_id"], e["lado"])
        if k not in out or (e.get("at") or "") > (out[k].get("at") or ""):
            out[k] = e
    return out


def grade() -> int:
    log_ = db.kv_get("radar_log") or {}
    n = 0
    for e in log_.values():
        if e.get("resultado"):
            continue
        g = db.query("SELECT result, actual FROM graded WHERE pick_id=:p AND side=:s", p=e["log_id"], s=e["lado"])
        if g and g[0]["result"] in ("win", "loss", "push", "void"):
            e["resultado"], e["real"] = g[0]["result"], g[0]["actual"]
            n += 1
    if n:
        db.kv_set("radar_log", log_)
    return n


def record() -> dict:
    out: dict = {}
    for e in _unico(db.kv_get("radar_log") or {}).values():
        if e.get("resultado") not in ("win", "loss"):
            continue
        sen = list(e.get("senales") or [])
        for k in (["todas"] if sen != ["tocado"] else []) + sen:     # «tocado» sola está en prueba: no cuenta en «todas»
            d = out.setdefault(k, {"n": 0, "salieron": 0, "decia": 0.0})
            d["n"] += 1
            d["salieron"] += e["resultado"] == "win"
            d["decia"] += float(e.get("prob") or 0)
    return {k: {"n": v["n"], "salieron": v["salieron"], "acierto": round(v["salieron"] / v["n"], 3),
                "decia": round(v["decia"] / v["n"], 3)} for k, v in out.items()}
