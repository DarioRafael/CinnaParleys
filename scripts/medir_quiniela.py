"""¿Qué tan seguido sale una quiniela? Mide 2016-2025 con la probabilidad del mercado al cierre, en cada modo.

Para cada semana arma lo mismo que brain/quiniela.py: los N partidos más firmes (y todos) y sus mejores variantes, y cuenta
cuántas semanas salió completa. Ganador: moneyline sin margen. Con puntos: cómo terminaron los partidos con un hándicap
parecido (±1.5). Guarda data/models/quiniela.json, que la app enseña como «historial»."""
from __future__ import annotations

import functools
import json

import numpy as np

from brain.config import DATA
from brain.ingest import nflverse as NV
from brain.quiniela import LINEAS, MAX_MOVER, MODOS, escoger, mejores


def _p(o: float) -> float:
    return -o / (-o + 100) if o < 0 else 100 / (o + 100)


def main() -> dict:
    s = NV.schedules(24 * 7).to_pandas()
    s = s[(s.season.between(2016, 2025)) & (s.game_type == "REG")].dropna(subset=["home_moneyline", "away_moneyline", "home_score", "spread_line"])
    a, b = s.home_moneyline.map(_p), s.away_moneyline.map(_p)
    fh = a >= b
    s = s.assign(pf=np.where(fh, a, b) / (a + b), sp=np.where(fh, s.spread_line, -s.spread_line),
                 m=np.where(fh, 1, -1) * (s.home_score - s.away_score))
    SP, M = s.sp.to_numpy(), s.m.to_numpy()

    @functools.lru_cache(None)
    def pc(sp: float, lado: str, L: float) -> float:
        x = M[np.abs(SP - sp) <= (1.5 if sp < 10 else 3)]
        return float(np.mean(x * (1 if lado == "fav" else -1) + L > 0))

    out = {"temporadas": "2016-2025", "modos": {}}
    for modo in MODOS:
        cuenta: dict[int, list] = {}
        for _, g in s.groupby(["season", "week"]):
            J = []
            for r in g.itertuples():
                def prob(lado, L, r=r):
                    return (r.pf if lado == "fav" else 1 - r.pf) if L is None else pc(r.sp, lado, L)
                ls = [x for x in LINEAS if abs(x - r.sp) <= MAX_MOVER or abs(x + r.sp) <= MAX_MOVER]
                lado, L = escoger(prob, modo, ls)
                m = r.m * (1 if lado == "fav" else -1) + (L or 0)
                J.append((prob(lado, L), m > 0, m == 0))
            J.sort(key=lambda x: -x[0])
            for n in (3, 5, 8, 10, 0):
                sub = J if n == 0 else J[:n]
                gana = [all((ok != (i in v)) and not emp for i, (_, ok, emp) in enumerate(sub))
                        for v, _pr in mejores([x[0] for x in sub], 8)]
                cuenta.setdefault(n, []).append((len(sub), sum(x[1] for x in sub), gana[0], any(gana[:5]), any(gana), sum(x[0] for x in sub)))
        out["modos"][modo] = {}
        for n, f in cuenta.items():
            c = np.array(f, float)
            out["modos"][modo][str(n)] = {"semanas": len(f), "partidos": round(float(c[:, 0].mean()), 1), "aciertos": round(float(c[:, 1].mean()), 1),
                                          "completa": int(c[:, 2].sum()), "con5": int(c[:, 3].sum()), "con8": int(c[:, 4].sum())}
            print(modo, n, out["modos"][modo][str(n)], "esperados", round(float(c[:, 5].mean()), 1))
    (DATA / "models" / "quiniela.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


if __name__ == "__main__":
    main()
