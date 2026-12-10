"""Absorción de volumen (IA): cuando faltan compañeros, ¿quién se queda con sus pases y acarreos?

El reparto proporcional (cada quien sube según su cuota) es lo obvio y la casa ya lo mete en la línea. Este
modelo (LightGBM) aprende de 2016 en adelante el reparto REAL según:
  - qué posición y qué rol tenía el que falta (el WR1 no deja lo mismo que el RB2),
  - el rol del que se queda (posición, cuota, snaps, profundidad de sus rutas),
  - cómo reaccionó ESE jugador las veces anteriores que faltó alguien (memoria "con / sin").
Predice la cuota de targets y de acarreos del partido. Se entrena con temporadas pasadas y se mide en las que no vio.
"""
from __future__ import annotations

import json

import lightgbm as lgb
import numpy as np
import pandas as pd

from ..config import FEAT, MODELS
from ..util import get_logger

log = get_logger("absorcion")
SKILL = ("WR", "TE", "RB")
TARGETS = {"tgt": "tgt_share", "car": "car_share"}
_cache: dict = {}


def _absents(pg: pd.DataFrame) -> pd.DataFrame:
    """Por (partido, equipo): volumen habitual de los regulares que NO jugaron, por posición y rol."""
    d = pg[pg["position"].isin(SKILL + ("QB",))][["player_id", "team", "season", "week", "game_id", "gameday",
                                                   "position", "u_tgt_share", "u_car_share", "tgt_share", "car_share"]]
    d = d.sort_values("gameday")
    games = d.drop_duplicates(["team", "game_id"])[["team", "game_id", "season", "gameday"]].sort_values("gameday")
    out = []
    for (team, season), tgs in games.groupby(["team", "season"]):
        dt = d[(d["team"] == team) & (d["season"] == season)]
        by_game = {g: x for g, x in dt.groupby("game_id")}
        last: dict[str, dict] = {}         # último estado conocido de cada jugador del equipo
        seen: dict[str, int] = {}          # índice del último partido que jugó
        for i, g in enumerate(tgs["game_id"]):
            cur = by_game.get(g)
            if cur is None:
                continue
            present = set(cur["player_id"])
            row = {"game_id": g, "team": team}
            agg = {k: 0.0 for k in ("abs_tgt_WR", "abs_tgt_TE", "abs_tgt_RB", "abs_car_RB", "abs_car_QB",
                                    "abs_tgt_top", "abs_car_top", "n_abs")}
            # rango de rol con el estado previo (antes de este partido)
            ranks_t = sorted(((v["u_tgt_share"], p) for p, v in last.items()), reverse=True)
            ranks_c = sorted(((v["u_car_share"], p) for p, v in last.items()), reverse=True)
            top_t = {p for _, p in ranks_t[:1]}
            top_c = {p for _, p in ranks_c[:1]}
            for p, v in last.items():
                if p in present or i - seen.get(p, -99) > 3:
                    continue              # jugó, o lleva mucho fuera (ya no es "baja nueva": su hueco ya se repartió)
                if v["u_tgt_share"] < 0.06 and v["u_car_share"] < 0.12:
                    continue
                pos = v["position"]
                agg["n_abs"] += 1
                if pos in SKILL:
                    agg[f"abs_tgt_{pos}"] += v["u_tgt_share"]
                if pos in ("RB", "QB"):
                    agg[f"abs_car_{pos}"] += v["u_car_share"]
                if p in top_t:
                    agg["abs_tgt_top"] = v["u_tgt_share"]
                if p in top_c:
                    agg["abs_car_top"] = v["u_car_share"]
            row.update(agg)
            out.append(row)
            for r in cur.itertuples():
                # estado para el siguiente partido: cuota previa actualizada con lo que hizo hoy (aprox. del EWM)
                ut = 0.75 * r.u_tgt_share + 0.25 * (r.tgt_share if r.tgt_share == r.tgt_share else r.u_tgt_share)
                uc = 0.75 * r.u_car_share + 0.25 * (r.car_share if r.car_share == r.car_share else r.u_car_share)
                last[r.player_id] = {"u_tgt_share": ut, "u_car_share": uc, "position": r.position}
                seen[r.player_id] = i
    return pd.DataFrame(out)


def build_frame(pg: pd.DataFrame | None = None) -> pd.DataFrame:
    pg = pg if pg is not None else pd.read_parquet(FEAT / "player_games.parquet")
    pg = pg[pg["played"] == 1]
    ab = _absents(pg)
    d = pg[pg["position"].isin(SKILL)].merge(ab, on=["game_id", "team"], how="left")
    for c in ab.columns:
        if c not in ("game_id", "team"):
            d[c] = d[c].fillna(0.0)
    d = d.sort_values("gameday")
    # rol dentro del equipo (por cuota previa) y "memoria con/sin": cuánto se desvió de su cuota en partidos con bajas
    d["rank_tgt"] = d.groupby(["game_id", "team"])["u_tgt_share"].rank(ascending=False)
    d["rank_car"] = d.groupby(["game_id", "team"])["u_car_share"].rank(ascending=False)
    for c in ("tgt", "car"):
        vac = d[[f"abs_{c}_{p}" for p in (("WR", "TE", "RB") if c == "tgt" else ("RB", "QB"))]].sum(axis=1)
        d[f"abs_{c}_tot"] = vac
        res = (d[f"{c}_share"] - d[f"u_{c}_share"]).where(vac >= 0.08)
        g = res.groupby(d["player_id"])
        d[f"mem_{c}"] = g.transform(lambda s: s.shift(1).expanding().mean()).fillna(0.0)
        d[f"mem_{c}_n"] = g.transform(lambda s: s.shift(1).notna().cumsum()).fillna(0.0)
        d[f"prop_{c}"] = d[f"n_{c}_share"] - d[f"u_{c}_share"]
    d["pos_WR"] = (d["position"] == "WR").astype(float)
    d["pos_TE"] = (d["position"] == "TE").astype(float)
    d["pos_RB"] = (d["position"] == "RB").astype(float)
    return d


def features(c: str) -> list[str]:
    base = ["pos_WR", "pos_TE", "pos_RB", "u_tgt_share", "u_car_share", "s_tgt_share", "s_car_share", "u_snap_pct",
            "s_snap_pct", "u_air_share", "rank_tgt", "rank_car", "abs_tgt_WR", "abs_tgt_TE", "abs_tgt_RB",
            "abs_car_RB", "abs_car_QB", "abs_tgt_top", "abs_car_top", "n_abs", f"abs_{c}_tot", f"mem_{c}",
            f"mem_{c}_n", f"prop_{c}", "t_spread", "t_implied_pts"]
    return base


PARAMS = {"objective": "regression_l1", "learning_rate": 0.03, "num_leaves": 31, "min_data_in_leaf": 200,
          "feature_fraction": 0.8, "bagging_fraction": 0.8, "bagging_freq": 1, "lambda_l2": 5.0, "verbose": -1}


def _fit(tr: pd.DataFrame, c: str, rounds: int = 600):
    X = tr[features(c)].astype(float)
    y = tr[f"{c}_share"] - tr[f"u_{c}_share"]
    return lgb.train(PARAMS, lgb.Dataset(X, y), num_boost_round=rounds)


def evaluate(d: pd.DataFrame, test_from: int = 2023) -> dict:
    """Entrena con temporadas < test_from y mide en las demás (MAE de la cuota, todo y con bajas ≥ 10%)."""
    rep = {}
    tr, te = d[d["season"] < test_from], d[(d["season"] >= test_from)]
    for c in TARGETS:
        m = _fit(tr, c)
        pred = te[f"u_{c}_share"] + m.predict(te[features(c)].astype(float))
        act = te[f"{c}_share"]
        hi = te[f"abs_{c}_tot"] >= 0.10
        rep[c] = {k: {"n": int(msk.sum()),
                      "mae_usual": float((act - te[f"u_{c}_share"])[msk].abs().mean()),
                      "mae_proporcional": float((act - te[f"n_{c}_share"])[msk].abs().mean()),
                      "mae_ia": float((act - pred)[msk].abs().mean())}
                  for k, msk in (("todos", np.ones(len(te), bool)), ("con_bajas", hi.values))}
    return rep


def train(save: bool = True) -> dict:
    d = build_frame()
    d = d[d["season"] <= d["season"].max()]
    rep = evaluate(d)
    log.info("absorción: %s", rep)
    if save:
        for c in TARGETS:
            _fit(d, c).save_model(str(MODELS / f"absorcion_{c}.txt"))
        (MODELS / "absorcion_report.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
        _cache.clear()
    return rep


def _models() -> dict:
    if "m" not in _cache:
        _cache["m"] = {c: lgb.Booster(model_file=str(MODELS / f"absorcion_{c}.txt"))
                       for c in TARGETS if (MODELS / f"absorcion_{c}.txt").exists()}
    return _cache["m"]


def predict(d: pd.DataFrame) -> pd.DataFrame:
    """Cuota esperada de targets/acarreos (ia_tgt, ia_car) y su cambio contra lo habitual (d_ia_*)."""
    out = pd.DataFrame(index=d.index)
    for c, m in _models().items():
        delta = m.predict(d[features(c)].astype(float))
        out[f"ia_{c}"] = (d[f"u_{c}_share"] + delta).clip(lower=0.0)
        out[f"d_ia_{c}"] = delta
    return out
