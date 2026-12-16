"""Récord honesto de las Más/Menos Élite y Súper élite → data/models/elite_calib.json.

Junta dos fuentes que el modelo nunca vio al elegir:
  1. backtest deja-una-fuera (cada temporada con mezcla y selector entrenados SIN ella, líneas reales de cierre);
  2. picks calificados en vivo de la temporada en curso (se reconstruye la ventaja de Cinna y del selector).

Con eso ajusta la probabilidad mostrada de una Élite, en escala logit:
    logit(p) = logit(mercado del lado) + delta + beta · (logit(Cinna del lado) − logit(mercado del lado))
delta = lo que las Élite le ganan al mercado; beta = cuánto de la opinión propia de Cinna se sostiene (≈0.5).
Prueba semana a semana 2026 (sem 5-13, 2,373 Élite): la fórmula anterior decía 58.7% y acertaron 56.8%; ésta dice
57.1% con la misma capacidad de ordenar (logloss 0.6823 = 0.6823).

También deja el récord de las Élite donde el mercado le daba a nuestro lado menos de ME.MIN_MKT_SIDE: esas
dejan de ser Élite (2023-26: ~40% de acierto en 781 picks).

Uso:  python -m scripts.calibrar_elite
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
from scipy.optimize import minimize, minimize_scalar

from brain import backtest as BT
from brain import db
from brain import meta as ME
from brain.config import MODELS
from brain.models import props as PR
from brain.util import iso, now_utc
from scripts import validacion as V

OUT = MODELS / "elite_calib.json"
MIN_SEASON_FIT = 2024        # 2023 sólo trae "Consenso" y momios capturados en juego: se reporta, no se usa para ajustar


def _logit(p):
    p = np.clip(np.asarray(p, float), 0.05, 0.95)
    return np.log(p / (1 - p))


def _backtest() -> pd.DataFrame:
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
        rows.append(pd.DataFrame({"season": te["season"], "week": te["week"], "stat": te["stat"], "eh": eh, "eb": eb,
                                  "same": sh == sb, "win": wh, "side": sh,
                                  "ph": np.where(sh == "over", te["p_heur"], 1 - te["p_heur"]),
                                  "pm": np.where(sh == "over", te["p_mkt"], 1 - te["p_mkt"]), "src": "backtest"}))
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()


def _live(season: int) -> pd.DataFrame:
    g = pd.DataFrame(db.query(
        "SELECT market, side, mu, mu_model, market_line, prob_market, result, week FROM graded_unico "
        "WHERE season=:s AND result IN ('win','loss') AND pick_id LIKE '%|ou|%' "
        "AND prob_market IS NOT NULL AND market_line IS NOT NULL", s=season))
    if g.empty:
        return g
    _, dist = PR.load()
    shrink = float(ME.mix().get("prop_shrink", 0.95))
    out = []
    for r in g.itertuples():
        L = r.market_line
        p_ov = 0.5 + shrink * (PR.prob_over(dist, r.market, r.mu, L) - 0.5)
        mkt_ov = r.prob_market if r.side == "over" else 1 - r.prob_market
        sel = ME.selector_over(p_ov, mkt_ov, PR.prob_over(dist, r.market, r.mu_model, L), r.market)
        if sel is None:
            continue

        def ev(p, sd):
            return (p if sd == "over" else 1 - p) / ((mkt_ov if sd == "over" else 1 - mkt_ov) * 1.045) - 1
        eh = max((ev(p_ov, "over"), "over"), (ev(p_ov, "under"), "under"))
        eb = max((ev(sel, "over"), "over"), (ev(sel, "under"), "under"))
        out.append({"season": season, "week": r.week, "stat": r.market, "eh": eh[0], "eb": eb[0],
                    "ph": p_ov if r.side == "over" else 1 - p_ov,
                    "same": eh[1] == eb[1] == r.side, "win": r.result == "win", "pm": r.prob_market, "src": "vivo",
                    "side": r.side})
    return pd.DataFrame(out)


def _delta(d: pd.DataFrame) -> float:
    z, y = _logit(d["pm"].values), d["win"].values.astype(float)

    def nll(dl):
        p = 1 / (1 + np.exp(-(z + dl)))
        return -np.mean(y * np.log(p) + (1 - y) * np.log(1 - p))
    return float(minimize_scalar(nll, bounds=(-1, 1), method="bounded").x)


GRUPOS = ["acarreos", "recepciones", "yds_rec", "yds_tierra", "pase"]
K_GRUPO = 200.0      # encoge el ajuste de cada tipo de pata hacia 0 (como si hubiera 200 picks "neutrales")


def _fit(d: pd.DataFrame, grupos: bool = False) -> tuple[float, float] | tuple[float, float, dict]:
    """delta y beta de logit(p) = z + delta + beta·(logit(Cinna) − z) [+ ajuste por tipo de pata, encogido].
    Por tipo de pata, deja-una-temporada-fuera 2024-26: logloss igual o mejor en las 3 (mejora chica pero ordena
    mejor: acarreos ~61% real, yardas de recepción ~55%)."""
    z, y = _logit(d["pm"].values), d["win"].values.astype(float)
    g = _logit(d["ph"].values) - z
    gr = d["stat"].map(ME.grupo_elite).values
    G = [x for x in GRUPOS if (gr == x).any()] if grupos else []

    def nll(th):
        off = sum(th[2 + i] * (gr == x) for i, x in enumerate(G)) if G else 0.0
        p = np.clip(1 / (1 + np.exp(-(z + th[0] + th[1] * g + off))), 1e-6, 1 - 1e-6)
        return -np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)) + K_GRUPO * float(np.sum(np.asarray(th[2:]) ** 2)) / len(d)
    th = minimize(nll, np.r_[0.1, 0.5, np.zeros(len(G))], method="Powell").x
    if not grupos:
        return float(th[0]), float(np.clip(th[1], 0.0, 1.0))
    return float(th[0]), float(np.clip(th[1], 0.0, 1.0)), {x: round(float(th[2 + i]), 4) for i, x in enumerate(G)}


def _pred(d: pd.DataFrame, dl: float, be: float, gr: dict) -> np.ndarray:
    z = _logit(d["pm"].values)
    off = d["stat"].map(lambda s: gr.get(ME.grupo_elite(s), 0.0)).values
    return 1 / (1 + np.exp(-(z + dl + be * (_logit(d["ph"].values) - z) + off)))


def _rec(d: pd.DataFrame) -> dict:
    return {"n": int(len(d)), "hit": float(d["win"].mean()) if len(d) else None}


def main() -> dict:
    cur = int((db.kv_get("current") or {}).get("season") or pd.Timestamp.now().year)
    lv = _live(cur)
    bt = _backtest()
    if not lv.empty and not bt.empty:        # la temporada en curso: backtest sólo antes de la 1a semana en vivo
        bt = bt[(bt["season"] != cur) | (bt["week"] < lv["week"].min())]
    al = pd.concat([bt, lv], ignore_index=True)
    al = al[al["same"]].copy()
    al["mn"] = np.minimum(al["eh"], al["eb"])
    el = al[al["mn"] >= ME.ELITE_EV].copy()
    bloq = np.array([ME.elite_bloqueada(s, x) for s, x in zip(el["stat"], el["side"])], bool)
    ok = el[(el["pm"] >= ME.MIN_MKT_SIDE) & ~bloq].copy()
    fit = ok[ok["season"] >= MIN_SEASON_FIT]
    dl, be, gr = _fit(fit, grupos=True)
    # Súper élite = probabilidad ajustada ≥ SUPER_PROB; el récord de cada nivel sale de predecir cada temporada con
    # el ajuste hecho SIN ella (si no, la regla se mide con los mismos datos que la definen)
    ok["p_loso"] = np.nan
    for s in ok["season"].unique():
        tr = fit[fit["season"] != s]
        d_, b_, g_ = _fit(tr, grupos=True)
        m = ok["season"] == s
        ok.loc[m, "p_loso"] = _pred(ok[m], d_, b_, g_)
    sp = ME.SUPER_PROB
    ok["tier"] = np.where(ok["p_loso"] >= sp, "super", "elite_solo")
    fit = ok[ok["season"] >= MIN_SEASON_FIT]
    out = {"built": iso(now_utc()), "min_mkt_side": ME.MIN_MKT_SIDE, "temporadas_ajuste": f"{MIN_SEASON_FIT}-{cur}",
           "nota": "logit(p) = logit(mercado) + delta + beta·(logit(Cinna) − logit(mercado)) + ajuste por tipo de pata; "
                   "récord deja-una-fuera + en vivo, una versión por apuesta.",
           "ajuste": {"delta": round(dl, 4), "beta": round(be, 4), "grupos": gr, "n": int(len(fit))},
           "super_prob": sp,
           "niveles": {}, "por_temporada": {}, "quitadas_mercado_en_contra": _rec(el[el["pm"] < ME.MIN_MKT_SIDE]),
           "bloqueadas_menos_pase": _rec(el[bloq & (el["pm"] >= ME.MIN_MKT_SIDE)]),
           "por_tipo": {x: _rec(fit[fit["stat"].map(ME.grupo_elite) == x]) for x in GRUPOS},
           "elite_antes_del_filtro": _rec(el), "elite": _rec(ok)}
    for t in ("elite_solo", "super"):
        d = fit[fit["tier"] == t]
        if len(d) >= 200:
            out["niveles"][t] = {"delta": round(_delta(d), 4), **_rec(d), "pm_medio": float(d["pm"].mean()),
                                 "decia": float(d["p_loso"].mean())}
    d = fit
    out["niveles"]["elite"] = {"delta": round(_delta(d), 4), **_rec(d), "pm_medio": float(d["pm"].mean())}
    for s, g in ok.groupby("season"):
        out["por_temporada"][str(int(s))] = {"elite": _rec(g), "super": _rec(g[g["tier"] == "super"]),
                                             "fuente": "+".join(sorted(g["src"].unique()))}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    ME.reset()
    print(json.dumps({k: out[k] for k in ("ajuste", "niveles", "quitadas_mercado_en_contra", "bloqueadas_menos_pase",
                                          "por_tipo", "por_temporada", "elite")},
                     ensure_ascii=False, indent=1))
    return out


if __name__ == "__main__":
    main()
