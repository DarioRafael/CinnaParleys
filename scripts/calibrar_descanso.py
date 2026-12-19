"""Cuánto baja el juego de los titulares cuando su equipo ya no se juega nada en la última semana (2016 en adelante).

    .venv/Scripts/python.exe -m scripts.calibrar_descanso

1. Reconstruye las posiciones antes de la última semana de cada temporada (brain/descanso.py) → equipos «fijo».
2. Mide, contra una semana normal: probabilidad de jugar y volumen si juega, para titulares y rotación.
3. Valida dejando una temporada fuera (error del volumen y Brier de «llega al 60% de su volumen»).
4. Escribe data/models/descanso.json. Correr una vez al año, al terminar la temporada.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from brain import descanso as D
from brain.config import FEAT

K = 10.0             # encoge hacia una semana normal, como si hubiera 10 casos neutrales


def situaciones() -> dict[int, dict]:
    t = pd.read_parquet(FEAT / "team_games.parquet")
    t = t[t["game_type"] == "REG"].sort_values(["game_id", "is_home", "team"]).drop_duplicates("game_id", keep="last")
    out = {}
    for s, g in t.groupby("season"):
        u = D.ultima_semana(int(s))
        g = g[(g["week"] == u) | g["points_for"].notna()]              # fuera el partido cancelado de 2022
        if g.loc[g["week"] == u, "points_for"].isna().any():
            continue                                                  # temporada en curso
        out[int(s)] = D.situacion([{"home": r.team, "away": r.opp,
                                    "home_score": None if r.week == u else r.points_for,
                                    "away_score": None if r.week == u else r.points_against} for r in g.itertuples()], int(s))
    return out


def casos(sit: dict[int, dict]) -> pd.DataFrame:
    r = pd.read_parquet(FEAT / "player_realized.parquet", columns=["player_id", "team", "position", "season", "week", "game_type",
                                                                   "snap_pct", "targets", "carries", "att"])
    r = r[(r["game_type"] == "REG") & r["position"].isin(["QB", "RB", "WR", "TE"]) & (r["snap_pct"].fillna(0) > 0)].copy()
    r["vol"] = r[["targets", "carries", "att"]].fillna(0).sum(axis=1)
    semanas = {k: sorted(v) for k, v in r.groupby(["season", "team"])["week"].unique().items()}
    rows = []
    for (_, s), g in r.sort_values("week").groupby(["player_id", "season"]):
        if len(g) < 4 or s not in sit:
            continue
        by = {w: (sn, v, t) for w, sn, v, t in zip(g["week"], g["snap_pct"], g["vol"], g["team"])}
        u = D.ultima_semana(int(s))
        for w in [*range(10, u - 1), u]:
            pr = [x for x in by if x < w][-5:]
            if len(pr) < 4:
                continue
            t = by[pr[-1]][2]
            tw = semanas[(s, t)]
            if w not in tw or pr[-1] != max(x for x in tw if x < w):     # sólo quien jugó el partido anterior de su equipo
                continue
            sm, vm = np.mean([by[x][0] for x in pr]), np.mean([by[x][1] for x in pr])
            if sm < D.ROL_MIN or vm < D.VOL_MIN:
                continue
            e = by.get(w)
            rows.append({"season": int(s), "team": t, "rol": "titular" if sm >= D.ROL_TITULAR else "rotacion", "vm": vm,
                         "juega": e is not None, "vol": e[1] if e else 0.0, "completo": bool(e and e[0] >= 0.6 * sm),
                         "g": "normal" if w < u else (sit[int(s)].get(t) or {}).get("estado")})
    return pd.DataFrame(rows)


def _ajusta(q: pd.DataFrame, n: pd.DataFrame) -> dict:
    """p_juega y volumen (si juega) relativos a una semana normal, encogidos con K."""
    j, nj = q[q["juega"]], n[n["juega"]]
    p = (q["juega"].sum() / n["juega"].mean() + K) / (len(q) + K)
    v = (j["vol"].sum() / (nj["vol"].sum() / nj["vm"].sum()) + K * q["vm"].mean()) / (j["vm"].sum() + K * q["vm"].mean())
    return {"p_juega": round(float(min(p, 1)), 3), "volumen": round(float(min(v, 1)), 3)}


def main() -> None:
    sit = situaciones()
    d = casos(sit)
    n, f = d[d["g"] == "normal"], d[d["g"] == "fijo"]
    roles, loso = {}, []
    for rol in ("titular", "rotacion"):
        q, nr = f[f["rol"] == rol], n[n["rol"] == rol]
        roles[rol] = {**_ajusta(q, nr), "n": len(q), "no_jugo": round(1 - float(q["juega"].mean()), 3),
                      "completo": round(float(q["completo"].mean()), 3), "completo_normal": round(float(nr["completo"].mean()), 3)}
        m0, c0 = nr["vol"].sum() / nr["vm"].sum(), nr["completo"].mean()
        for s in sorted(q["season"].unique()):
            tr, te = q[q["season"] != s], q[q["season"] == s]
            a = _ajusta(tr, nr)
            c = (tr["completo"].sum() + K * c0) / (len(tr) + K)
            loso.append({"season": s, "n": len(te), "e0": (te["vol"] - m0 * te["vm"]).abs().sum(),
                         "e1": (te["vol"] - m0 * a["p_juega"] * a["volumen"] * te["vm"]).abs().sum(),
                         "b0": ((te["completo"] - c0) ** 2).sum(), "b1": ((te["completo"] - c) ** 2).sum()})
    t = pd.DataFrame(loso).groupby("season").sum()
    N = t["n"].sum()
    res = {"roles": roles, "temporadas": [min(sit), max(sit)],
           "equipos": {str(s): sorted(k for k, v in x.items() if v["estado"] == "fijo") for s, x in sit.items()},
           "validacion": {"n": int(N), "error_volumen": [round(t["e0"].sum() / N, 2), round(t["e1"].sum() / N, 2)],
                          "brier_completo": [round(t["b0"].sum() / N, 3), round(t["b1"].sum() / N, 3)],
                          "temporadas_mejor": [int((t["e1"] < t["e0"]).sum()), int((t["b1"] < t["b0"]).sum()), len(t)]}}
    D.PARAM.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
