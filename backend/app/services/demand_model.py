"""StockSense demand model: pure maths, no database access.

How it works, per shop:

1. Build a daily demand series per product. Days the item was out of stock are treated as
   "unknown", not as zero demand. On a sell-out day real demand was at least what sold, so
   the model estimates how much more would have sold (a Tobit-style correction). Without
   this, forecasts drift low: the days that didn't sell out are the quiet ones.
2. Learn repeating patterns, sharing strength across the shop because each small shop has
   little data: weekday pattern (shop level, then product level), weather effect (per
   category) and, once there is over a year of data, time-of-year effect (per category).
3. Forecast with several simple methods at once (fast and slow averages, damped trend).
   Every method is back-tested on this shop's own past and weighted by how well it did.
4. Turn the forecast into a full probability distribution whose width is corrected using
   the model's own past errors.
5. Choose the purchase quantity that maximises expected profit: margin earned on what
   sells, minus the cost of what would spoil, minus the cost of money tied up.

Pure Python on purpose: it runs on a free host with no heavy libraries. See
backend/evaluation/ for how it is measured against the previous model.
"""

from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass, field, replace
from datetime import date, timedelta
from statistics import NormalDist
from typing import Callable, Sequence

_N = NormalDist()

GRID = 40  # points used to represent a demand distribution
_GRID_P = [(i + 0.5) / GRID for i in range(GRID)]
MAX_FIT_DAYS = 270
BACKTEST_HORIZON = 7
LOST_WINDOW = 90
LOST_GAP_DAYS = 7

# Forecasting methods: averages with different memory, plus one damped trend.
ALPHAS = (0.02, 0.06, 0.15, 0.30)
N_METHODS = len(ALPHAS) + 1
TREND_DAMP = 0.9


@dataclass
class ProductSeries:
    """Daily history of one product. Index 0 is `start`; the last index is yesterday."""

    product_id: int
    category: str
    start: date
    qty: list[float]
    # False = demand not observable that day (out of stock, or shop not recording)
    observed: list[bool]
    # True = sold out during the day, so real demand was at least `qty`
    censored: list[bool]
    # True = nothing left to sell that day (a reason for observed = False)
    empty: list[bool] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not (len(self.qty) == len(self.observed) == len(self.censored)):
            raise ValueError("series lengths differ")

    @property
    def n_observed(self) -> int:
        return sum(self.observed)

    @property
    def units_sold(self) -> float:
        return sum(q for q, o in zip(self.qty, self.observed) if o)


@dataclass
class ProductForecast:
    product_id: int
    level: float                       # typical units per day, all patterns removed
    daily: list[float]                 # expected units for each coming day
    phi: float                         # day-to-day noise (variance / mean)
    level_cv: float                    # uncertainty of the level itself
    spread: float                      # correction from the model's own past errors
    n_observed: int
    units_sold: float
    trend_pct: float | None            # last 14 days vs the 14 before, if measurable
    weekday: list[float]               # Mon..Sun factors
    weather_factor: float = 1.0        # average effect over the coming week
    integer: bool = True
    # Units customers likely wanted but couldn't get, per day; the last entry is yesterday
    lost_recent: list[float] = field(default_factory=list)

    def mean(self, days: float) -> float:
        whole = int(days)
        total = sum(self.day(i) for i in range(whole))
        return total + (days - whole) * self.day(whole)

    def day(self, i: int) -> float:
        if i < len(self.daily):
            return self.daily[i]
        # Beyond the forecast window use the weekly average
        tail = self.daily[-7:] or [self.level]
        return sum(tail) / len(tail)

    def variance(self, days: float) -> float:
        m = self.mean(days)
        return max((self.phi * m + (self.level_cv * m) ** 2) * self.spread, 1e-9)

    def grid(self, days: float) -> list[float]:
        """Equally likely demand outcomes over the next `days` days."""
        m = self.mean(days)
        return distribution_grid(m, self.variance(days), self.integer)

    def quantile(self, days: float, p: float) -> float:
        m = self.mean(days)
        return quantiles(m, self.variance(days), [p], self.integer)[0]


@dataclass
class ShopModel:
    forecasts: dict[int, ProductForecast]
    shop_weekday: list[float]
    weather_effects: dict[tuple[str, str], tuple[float, float]] = field(default_factory=dict)
    season_effects: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "forecasts": [asdict(f) for f in self.forecasts.values()],
            "shop_weekday": self.shop_weekday,
            "weather_effects": [[*k, *v] for k, v in self.weather_effects.items()],
            "season_effects": self.season_effects,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "ShopModel":
        return cls(
            {f["product_id"]: ProductForecast(**f) for f in d["forecasts"]},
            d["shop_weekday"],
            {(a, b): (x, y) for a, b, x, y in d["weather_effects"]},
            d["season_effects"],
        )


# ---- Distributions ---------------------------------------------------------------------


def quantiles(mean: float, var: float, probs: Sequence[float], integer: bool) -> list[float]:
    """Quantiles of a demand total. `probs` must be ascending."""
    if mean <= 1e-9:
        return [0.0] * len(probs)
    if integer and mean < 60:
        return _count_quantiles(mean, max(var, mean * 1.0001), probs)
    # Gamma via Wilson-Hilferty: skewed to the right, never negative.
    k = mean * mean / var
    if k < 0.3:  # approximation breaks down for extreme skew; fall back to counts
        return _count_quantiles(mean, max(var, mean * 1.0001), probs)
    out = []
    for p in probs:
        z = _N.inv_cdf(min(max(p, 1e-6), 1 - 1e-6))
        base = 1 - 1 / (9 * k) + z / (3 * math.sqrt(k))
        x = mean * max(base, 0.0) ** 3
        out.append(float(round(x)) if integer else x)
    return out


def _count_quantiles(mean: float, var: float, probs: Sequence[float]) -> list[float]:
    """Negative-binomial quantiles (whole units, more variable than Poisson)."""
    r = mean * mean / max(var - mean, 1e-9)
    p_success = r / (r + mean)
    pmf = math.exp(r * math.log(p_success)) if r < 1e8 else math.exp(-mean)
    cdf, k, out = pmf, 0, []
    limit = int(mean + 60 * math.sqrt(var) + 100)
    for p in probs:
        while cdf < p and k < limit:
            k += 1
            pmf *= (k - 1 + r) / k * (1 - p_success)
            cdf += pmf
        out.append(float(k))
    return out


def distribution_grid(mean: float, var: float, integer: bool) -> list[float]:
    grid = quantiles(mean, var, _GRID_P, integer)
    # Cutting the distribution into equal slices clips its long tail; rescale so the
    # average is exactly the forecast.
    avg = sum(grid) / len(grid)
    if avg > 0 and not integer:
        grid = [g * mean / avg for g in grid]
    return grid


# ---- Patterns --------------------------------------------------------------------------


def _mean_level(s: ProductSeries) -> float:
    n = s.n_observed
    return s.units_sold / n if n else 0.0


def shop_weekday_factors(series: Sequence[ProductSeries]) -> list[float]:
    """Weekday pattern of the whole shop. Each product counts by share, not by units, so
    kilos and strips can be combined. Shrunk towards "no pattern" when data is short."""
    num, den = [0.0] * 7, [0.0] * 7
    for s in series:
        level = _mean_level(s)
        if level <= 0 or s.n_observed < 7:
            continue
        weight = min(math.sqrt(s.units_sold), 15.0)
        first = s.start.weekday()
        for i, (q, o) in enumerate(zip(s.qty, s.observed)):
            if o:
                d = (first + i) % 7
                num[d] += weight * min(q / level, 6.0)
                den[d] += weight
    total_w = sum(den)
    if total_w <= 0:
        return [1.0] * 7
    overall = sum(num) / total_w
    prior = total_w * 0.02 + 40.0
    f = [((num[d] / overall if overall else 0.0) + prior) / (den[d] + prior) for d in range(7)]
    avg = sum(f) / 7
    return [x / avg for x in f]


def product_weekday_factors(s: ProductSeries, shop: list[float], prior_units: float = 40.0) -> list[float]:
    """Product's own weekday pattern, starting from the shop's and moving away from it only
    as evidence builds up."""
    level = _mean_level(s)
    if level <= 0:
        return list(shop)
    num, days = [0.0] * 7, [0] * 7
    first = s.start.weekday()
    for i, (q, o) in enumerate(zip(s.qty, s.observed)):
        if o:
            d = (first + i) % 7
            num[d] += q
            days[d] += 1
    f = [(num[d] + prior_units * shop[d]) / (days[d] * level + prior_units) for d in range(7)]
    avg = sum(f) / 7
    return [x / avg for x in f] if avg > 0 else list(shop)


def _local_expected(s: ProductSeries, weekday: list[float], half_window: int = 14) -> list[float]:
    """Expected sales per day from the surrounding month, so a slow trend isn't mistaken for
    a weather or season effect."""
    n = len(s.qty)
    cq, co = [0.0], [0]
    for q, o in zip(s.qty, s.observed):
        cq.append(cq[-1] + (q if o else 0.0))
        co.append(co[-1] + (1 if o else 0))
    first = s.start.weekday()
    out = []
    for i in range(n):
        a, b = max(0, i - half_window), min(n, i + half_window + 1)
        cnt = co[b] - co[a]
        lvl = (cq[b] - cq[a]) / cnt if cnt else 0.0
        out.append(lvl * weekday[(first + i) % 7])
    return out


# A weather condition is (name, categories it applies to, prior effect, days it was active)
@dataclass
class WeatherCondition:
    name: str
    categories: frozenset[str]
    prior: float          # assumed effect before this shop has data, e.g. 1.10 = +10%
    active: Callable[[date], bool]


def learn_weather_effects(
    series: Sequence[ProductSeries],
    weekdays: dict[int, list[float]],
    conditions: Sequence[WeatherCondition],
    prior_units: float = 60.0,
) -> dict[tuple[str, str], tuple[float, float]]:
    """Effect of each condition on each category: (factor, share learned from own data)."""
    effects: dict[tuple[str, str], tuple[float, float]] = {}
    for cond in conditions:
        for cat in cond.categories:
            on_q = on_e = off_q = off_e = 0.0
            for s in series:
                if s.category != cat or s.units_sold <= 0:
                    continue
                exp = _local_expected(s, weekdays[s.product_id])
                for i, e in enumerate(exp):
                    if not s.observed[i]:
                        continue
                    if cond.active(s.start + timedelta(days=i)):
                        on_q += s.qty[i]
                        on_e += e
                    else:
                        off_q += s.qty[i]
                        off_e += e
            if on_e <= 0 or off_e <= 0:
                effects[(cond.name, cat)] = (cond.prior, 0.0)
                continue
            base = off_q / off_e
            raw_expected = on_e * base
            factor = (on_q + prior_units * cond.prior) / (raw_expected + prior_units)
            learned = raw_expected / (raw_expected + prior_units)
            effects[(cond.name, cat)] = (min(max(factor, 0.4), 2.5), learned)
    return effects


def season_effects(series: Sequence[ProductSeries], today: date, horizon: int = 14) -> dict[str, float]:
    """Time-of-year effect per category: how sales moved from this point onwards last year.

    Compares each item only with itself, on days it could be sold, and only items that were
    already in the shop then. Otherwise a holiday closure or a newly added item would look
    like a season. Without last year's data there is no effect."""
    last_year = today - timedelta(days=364)  # same weekday
    before: dict[str, float] = {}
    after: dict[str, float] = {}
    units: dict[str, float] = {}
    for s in series:
        at = (last_year - s.start).days
        if at < 28 or at + horizon > len(s.qty):
            continue
        b = [s.qty[i] for i in range(at - 28, at) if s.observed[i]]
        a = [s.qty[i] for i in range(at, at + horizon) if s.observed[i]]
        if len(b) < 20 or len(a) < 0.7 * horizon:
            continue
        before[s.category] = before.get(s.category, 0.0) + sum(b) / len(b)
        after[s.category] = after.get(s.category, 0.0) + sum(a) / len(a)
        units[s.category] = units.get(s.category, 0.0) + sum(a)
    out = {}
    for cat, b_mean in before.items():
        if b_mean > 0 and units[cat] >= 20:
            ratio = min(max(after[cat] / b_mean, 0.4), 2.5)
            trust = 0.65 * units[cat] / (units[cat] + 60.0)
            out[cat] = math.exp(trust * math.log(ratio))
    return out


# ---- Fitting ---------------------------------------------------------------------------


@dataclass
class _Run:
    """Levels of every method after each day, on pattern-free data."""

    levels: list[list[float]]          # [day][method], state *after* that day
    trends: list[float]


def _expected_if_at_least(floor: float, mean: float, sd: float) -> float:
    """Average demand given that it was at least `floor`."""
    sd = max(sd, 1e-6)
    z = (floor - mean) / sd
    if z < -6:
        return mean
    if z > 6:  # sold far more than expected; assume only a little more was wanted
        return floor + sd / z
    return max(mean + sd * _N.pdf(z) / max(1 - _N.cdf(z), 1e-9), floor)


def _run_methods(
    y: list[float], f: list[float], observed: list[bool], censored: list[bool], prior_level: float, noise: float
) -> _Run:
    """`y` is sales with patterns removed, `f` the pattern factor of each day. A day counts in
    proportion to `f`: a quiet Sunday says little about the level, a closed one nothing."""
    lv = [prior_level] * N_METHODS
    trend = 0.0
    n, seen = 0, 0.0
    var_est = max(prior_level, 0.05)
    levels, trends = [], []
    for v, w, obs, cen in zip(y, f, observed, censored):
        if obs:
            n += 1
            # The first weeks behave like a plain average (with a small prior of 2 days)
            seen += w
            start_a = w / (seen + 2.0)
            w = min(w, 2.0)
            ref = lv[1]
            # One freak bulk order must not double the forecast for weeks
            cap = ref + 5.0 * math.sqrt(var_est / max(w, 0.1)) + 1.0 / max(w, 0.1) if n > 10 else float("inf")
            x = min(v, cap)
            for k, a in enumerate(ALPHAS):
                target = _expected_if_at_least(x, lv[k], math.sqrt(noise * max(lv[k], 0.05) / max(w, 0.1))) if cen else x
                lv[k] += min(max(a * w, start_a), 1.0) * (target - lv[k])
            t = N_METHODS - 1
            pred = lv[t] + trend
            target = _expected_if_at_least(x, max(pred, 0.0), math.sqrt(noise * max(pred, 0.05) / max(w, 0.1))) if cen else x
            a = min(max(0.12 * w, start_a), 1.0)
            new = max(pred + a * (target - pred), 0.0)
            if n > 14:
                trend = TREND_DAMP * trend + 0.02 * w * (target - pred)
            lv[t] = new
            if not cen:
                var_est += min(max(0.05, start_a), 1.0) * ((x - ref) ** 2 * w - var_est)
        levels.append(list(lv))
        trends.append(trend)
    return _Run(levels, trends)


def _method_mean(run: _Run, t: int, horizon: int) -> list[float]:
    """Average pattern-free level over the next `horizon` days, for each method."""
    lv = list(run.levels[t])
    tr, total, step = run.trends[t], 0.0, 0.0
    for _ in range(horizon):
        step = step * TREND_DAMP + tr
        total += max(lv[-1] + step, 0.0)
        tr *= TREND_DAMP
    lv[-1] = total / horizon
    return lv


def _is_integer(s: ProductSeries) -> bool:
    return all(abs(q - round(q)) < 1e-6 for q in s.qty)


@dataclass
class _Patterns:
    shop_weekday: list[float]
    weekdays: dict[int, list[float]]
    weather: dict[tuple[str, str], tuple[float, float]]
    conditions: Sequence[WeatherCondition]

    def weather_mult(self, category: str, day: date) -> float:
        m = 1.0
        for c in self.conditions:
            if category in c.categories and c.active(day):
                m *= self.weather[(c.name, category)][0]
        return m

    def day_factors(self, s: ProductSeries) -> list[float]:
        wd, first = self.weekdays[s.product_id], s.start.weekday()
        return [
            max(wd[(first + i) % 7] * self.weather_mult(s.category, s.start + timedelta(days=i)), 0.05)
            for i in range(len(s.qty))
        ]


def _patterns(series: Sequence[ProductSeries], conditions: Sequence[WeatherCondition]) -> _Patterns:
    shop_wd = shop_weekday_factors(series)
    weekdays = {s.product_id: product_weekday_factors(s, shop_wd) for s in series}
    return _Patterns(shop_wd, weekdays, learn_weather_effects(series, weekdays, conditions), conditions)


def _noise(
    series: Sequence[ProductSeries], runs: dict[int, _Run], factors: dict[int, list[float]], noise: dict[int, float]
) -> tuple[dict[int, tuple[float, int]], float]:
    """Day-to-day noise (variance / mean) per product, and shared across the shop."""
    own, num_all, cnt_all = {}, 0.0, 0
    for s in series:
        run, f = runs[s.product_id], factors[s.product_id]
        num, cnt = 0.0, 0
        for i in range(10, len(s.qty)):
            if not s.observed[i]:
                continue
            exp = run.levels[i - 1][1] * f[i]
            if exp <= 0.02:
                continue
            if s.censored[i]:
                # Expected squared deviation given that demand was at least what sold
                sd = math.sqrt(noise[s.product_id] * exp)
                z = min(max((s.qty[i] - exp) / sd, -6.0), 6.0)
                num += min(sd * sd * (1 + z * _N.pdf(z) / max(1 - _N.cdf(z), 1e-9)) / exp, 60.0)
            else:
                num += min((s.qty[i] - exp) ** 2 / exp, 60.0)
            cnt += 1
        own[s.product_id] = (num, cnt)
        num_all += num
        cnt_all += cnt
    return own, (num_all + 1.3 * 30) / (cnt_all + 30)


def _fill_sold_out(s: ProductSeries, run: _Run, f: list[float], noise: float) -> ProductSeries:
    """Copy of the series where sell-out days hold estimated full demand."""
    if not any(s.censored):
        return s
    qty = list(s.qty)
    for i, cen in enumerate(s.censored):
        if cen and s.observed[i]:
            mean = run.levels[i][1] * f[i]
            qty[i] = _expected_if_at_least(s.qty[i], mean, math.sqrt(noise * max(mean, 0.05)))
    return ProductSeries(s.product_id, s.category, s.start, qty, s.observed, s.censored)


def fit_shop(
    series: Sequence[ProductSeries],
    today: date,
    conditions: Sequence[WeatherCondition] = (),
    window: int = 45,
) -> ShopModel:
    """Fit every product of one shop together and forecast the next `window` days."""
    raw = [_cap_freak_days(_tail(s)) for s in series]
    seasons = season_effects(series, today)  # needs the full history, not just recent months

    # First pass on what was sold; then fill in the estimated full demand of sell-out days
    # and learn the patterns again from that.
    filled, noise = raw, {s.product_id: 1.5 for s in raw}
    passes = 6 if any(any(s.censored) for s in raw) else 1
    for _ in range(passes):
        fit_ = _patterns(filled, conditions)
        levels = sorted(_mean_level(s) for s in filled if s.units_sold > 0)
        prior_level = levels[len(levels) // 2] if levels else 0.0
        runs, factors = {}, {}
        for s, full in zip(raw, filled):
            f = fit_.day_factors(s)
            own = _mean_level(full)
            if s.n_observed < 14:
                own = (own * s.n_observed + prior_level * 2) / (s.n_observed + 2)
            y = [q / fi for q, fi in zip(s.qty, f)]
            runs[s.product_id] = _run_methods(y, f, s.observed, s.censored, own, noise[s.product_id])
            factors[s.product_id] = f
        own_phi, shop_phi = _noise(raw, runs, factors, noise)
        for s in raw:
            num, c = own_phi[s.product_id]
            noise[s.product_id] = max((num + shop_phi * 20) / (c + 20), 0.02)
        filled = [_fill_sold_out(s, runs[s.product_id], factors[s.product_id], noise[s.product_id]) for s in raw]
    series = raw
    shop_wd, weekdays, wx, weather_mult = fit_.shop_weekday, fit_.weekdays, fit_.weather, fit_.weather_mult

    # Score every method on this shop's own past
    scores = {}
    shop_err = [0.0] * N_METHODS
    shop_cnt = 0
    for s, full in zip(series, filled):
        run, f, own = runs[s.product_id], factors[s.product_id], _mean_level(full)
        err, cnt = [0.0] * N_METHODS, 0
        T = len(s.qty)
        for t in range(max(20, T - 90), T - BACKTEST_HORIZON, 3):
            days = [i for i in range(t + 1, t + 1 + BACKTEST_HORIZON) if s.observed[i]]
            if len(days) < 5:
                continue
            fsum = sum(f[i] for i in days)
            actual = sum(full.qty[i] for i in days)
            scale = max(own * len(days), 0.5)
            for k, m in enumerate(_method_mean(run, t, BACKTEST_HORIZON)):
                # Normalised by the noise you'd expect anyway, so big and small sellers count alike
                err[k] += (m * fsum - actual) ** 2 / scale
            cnt += 1
        scores[s.product_id] = (err, cnt)
        for k in range(N_METHODS):
            shop_err[k] += err[k]
        shop_cnt += cnt

    # Combine methods, and check how wide past errors really were
    forecasts: dict[int, ProductForecast] = {}
    ratio_num, ratio_den = 0.0, 0.0
    prelim = {}
    for s, full in zip(series, filled):
        err, cnt = scores[s.product_id]
        m0 = 10.0
        mse = [
            (err[k] + m0 * (shop_err[k] / shop_cnt if shop_cnt else 1.0)) / (cnt + m0)
            for k in range(N_METHODS)
        ]
        best = min(mse)
        w = [(best / max(e, 1e-9)) ** 3 if best > 0 else 1.0 for e in mse]
        tot = sum(w)
        w = [x / tot for x in w]
        integer = _is_integer(s)
        phi = max(noise[s.product_id], 1.0 if integer else 0.02)
        eff_alpha = sum(wk * a for wk, a in zip(w, (*ALPHAS, 0.15)))
        n_eff = min(float(max(s.n_observed, 1)), 2.0 / eff_alpha)
        prelim[s.product_id] = (w, phi, n_eff, integer)

        run, f = runs[s.product_id], factors[s.product_id]
        T = len(s.qty)
        for t in range(max(28, T - 90), T - BACKTEST_HORIZON, 7):
            days = [i for i in range(t + 1, t + 1 + BACKTEST_HORIZON) if s.observed[i]]
            if len(days) < 5 or sum(s.censored[i] for i in days) > 2:
                continue
            lvl = sum(wk * m for wk, m in zip(w, _method_mean(run, t, BACKTEST_HORIZON)))
            mean = lvl * sum(f[i] for i in days)
            if mean < 0.5:
                continue
            cv = _level_cv(phi, lvl, min(t + 1.0, n_eff))
            var = phi * mean + (cv * mean) ** 2
            actual = sum(full.qty[i] for i in days)
            ratio_num += min((actual - mean) ** 2 / var, 16.0)
            ratio_den += 1
    spread = min(max((ratio_num + 10.0) / (ratio_den + 10.0), 0.7), 3.0)

    for s, full in zip(series, filled):
        w, phi, n_eff, integer = prelim[s.product_id]
        run = runs[s.product_id]
        T = len(s.qty)
        if T == 0 or s.units_sold <= 0:
            lvl = 0.0
        else:
            lvl = sum(wk * m for wk, m in zip(w, _method_mean(run, T - 1, BACKTEST_HORIZON)))
        season = seasons.get(s.category, 1.0)
        wd = weekdays[s.product_id]
        mults = [weather_mult(s.category, today + timedelta(days=i)) for i in range(window)]
        daily = [
            max(lvl * wd[(today + timedelta(days=i)).weekday()] * mults[i] * season, 0.0)
            for i in range(window)
        ]
        forecasts[s.product_id] = ProductForecast(
            product_id=s.product_id,
            level=lvl,
            daily=daily,
            phi=phi,
            level_cv=_level_cv(phi, lvl, n_eff),
            spread=spread,
            n_observed=s.n_observed,
            units_sold=s.units_sold,
            trend_pct=_trend_pct(full, factors[s.product_id], phi),
            weekday=wd,
            weather_factor=sum(mults[:7]) / 7,
            integer=integer,
            lost_recent=_lost_units(s, full, run, factors[s.product_id]),
        )
    return ShopModel(forecasts, shop_wd, wx, seasons)


def _lost_units(s: ProductSeries, full: ProductSeries, run: _Run, f: list[float]) -> list[float]:
    # Never claim missed sales for an item without real sales of its own
    if s.n_observed < 7 or s.units_sold < 3:
        return []
    out, gap = [], 0
    for i in range(len(s.qty)):
        gap = gap + 1 if s.empty and s.empty[i] else 0
        if i < len(s.qty) - LOST_WINDOW:
            continue
        if gap:
            # After about a week without stock the owner has probably stopped keeping it (or
            # the season is over), and customers have stopped asking
            lost = run.levels[i][1] * f[i] if gap <= LOST_GAP_DAYS else 0.0
        elif s.censored[i]:
            lost = full.qty[i] - s.qty[i]
        else:
            lost = 0.0
        out.append(round(max(lost, 0.0), 3))
    return out


def _tail(s: ProductSeries) -> ProductSeries:
    if len(s.qty) <= MAX_FIT_DAYS:
        return s
    cut = len(s.qty) - MAX_FIT_DAYS
    return ProductSeries(
        s.product_id, s.category, s.start + timedelta(days=cut),
        s.qty[cut:], s.observed[cut:], s.censored[cut:], s.empty[cut:],
    )


def _cap_freak_days(s: ProductSeries) -> ProductSeries:
    """Limit one-off bulk orders (a clinic buying 200 strips) to a very good day. Otherwise a
    single one teaches the model that every Tuesday is huge."""
    seen = sorted(q for q, o in zip(s.qty, s.observed) if o)
    if len(seen) < 14:
        return s
    usual = seen[: len(seen) - max(2, len(seen) // 20)]
    mean = sum(usual) / len(usual)
    var = sum((q - mean) ** 2 for q in usual) / len(usual)
    cap = mean + 6 * math.sqrt(max(var, mean)) + 1.0
    if seen[-1] <= cap:
        return s
    return replace(s, qty=[min(q, cap) for q in s.qty])


def _level_cv(phi: float, level: float, n_eff: float) -> float:
    if level <= 0:
        return 1.0
    return min(math.sqrt(phi / (level * max(n_eff, 1.0)) + 0.06 ** 2), 1.5)


def _trend_pct(s: ProductSeries, f: list[float], phi: float) -> float | None:
    """Change of the last 14 days vs the 14 before, only when it is clearly not just noise."""
    T = len(s.qty)
    if T < 28:
        return None

    def part(a: int, b: int) -> tuple[float, float]:
        q = e = 0.0
        for i in range(a, b):
            if s.observed[i]:
                q += s.qty[i]
                e += f[i]
        return q, e

    q2, e2 = part(T - 14, T)
    q1, e1 = part(T - 28, T - 14)
    if q1 < 10 or q2 < 3 or e1 < 7 or e2 < 7:
        return None
    r = (q2 / e2) / (q1 / e1)
    noise = 2.6 * math.sqrt(max(phi, 0.5) * (1 / q1 + 1 / q2))
    if abs(math.log(r)) < max(noise, 0.15):
        return None
    return round((r - 1) * 100, 0)


# ---- Buying decision -------------------------------------------------------------------


@dataclass
class BuyDecision:
    qty: float
    usable_stock: float
    expected_profit: float             # of buying `qty`, at the real margin (can be negative)
    expected_waste: float              # units expected to be thrown away
    typical_purchase: float            # what this means per trip, bought at this level every time
    chance_of_running_out: float


def usable_stock(batches: Sequence[tuple[float, float]], fc: ProductForecast, cover: float) -> float:
    """Units already in stock that can really serve the cover period.

    `batches` is [(qty, days until expiry)]; earliest expiry sells first, and a batch only
    counts for what can be sold before it expires.
    """
    used = 0.0
    for qty, days_left in sorted(batches, key=lambda b: b[1]):
        if qty <= 0 or days_left < 0:
            continue
        if days_left + 1 >= cover:
            used += qty
        else:
            # Can be sold up to and including its last day
            used += min(qty, max(fc.mean(days_left + 1) - used, 0.0))
    return used


def profit_of(
    total: float, stock: float, d_cover: list[float], d_sell: list[float], d_life: list[float],
    margin: float, cost: float, holding: float,
) -> float:
    """Expected profit when `total` units (stock + new) are available."""
    n = len(d_cover)
    sold = sum(min(d, total) for d in d_sell) / n
    left = sum(max(total - d, 0.0) for d in d_cover) / n
    # Old stock sells first, so only newly bought units can be the ones that spoil
    spoiled = sum(min(max(total - d, 0.0), max(total - stock, 0.0)) for d in d_life) / n
    return margin * sold - cost * spoiled - holding * cost * left


def best_purchase(
    fc: ProductForecast,
    batches: Sequence[tuple[float, float]],
    price: float,
    cost: float,
    shelf_life: float,
    cover: float,
    pack: int = 1,
    holding_per_month: float = 0.02,
    most: float | None = None,
) -> BuyDecision:
    """Quantity to buy now that maximises expected profit until the next purchase arrives."""
    stock = usable_stock(batches, fc, cover)
    # Thin-margin items like milk bring customers in, so running out costs more than the few
    # paise earned on them. Never plan as if an item earned less than 15% over cost.
    # Only for choosing the quantity: the profit reported below uses the real margin.
    cost = max(cost, 0.01)
    margin = max(price - cost, 0.15 * cost)
    d_cover = fc.grid(cover)
    # Nothing sells after it has spoiled, even if the next purchase is further away
    d_sell = fc.grid(min(cover, shelf_life + 1.0))
    # Sellable on the day it arrives and up to and including its last day
    d_life = fc.grid(shelf_life + 1.0) if shelf_life <= 180 else [float("inf")]
    holding = holding_per_month * cover / 30.0
    pack = max(int(pack), 1)

    def value(q: float, at_margin: float = margin) -> float:
        return profit_of(stock + q, stock, d_cover, d_sell, d_life, at_margin, cost, holding)

    base = value(0.0)
    best_q, best_v = 0.0, base
    top = max(d_sell[-1] - stock, 0.0)
    if most is not None:
        top = min(top, most)
    if top > 0:
        if fc.integer or pack > 1:
            step = float(pack) * max(1, int(top / pack / 60))
        else:
            step = _nice_step(top / 40)
        q = step
        while q <= (top + step if most is None else max(top, step)):
            v = value(q)
            if v > best_v + 1e-9:
                best_q, best_v = q, v
            q += step
    total = stock + best_q
    n = len(d_cover)
    waste = sum(min(max(total - d, 0.0), best_q) for d in d_life) / len(d_life)
    return BuyDecision(
        qty=round(best_q, 2),
        usable_stock=round(stock, 2),
        expected_profit=value(best_q, price - cost) - value(0.0, price - cost),
        expected_waste=waste,
        # Leftovers that keep are used next time, so only what sells or spoils is rebought
        typical_purchase=sum(min(d, total) for d in d_sell) / n + waste,
        chance_of_running_out=sum(1 for d in d_cover if d > total) / n,
    )


def _nice_step(x: float) -> float:
    """Quantities people can actually buy: 0.25, 0.5, 1, 2, 5 kg..."""
    for s in (0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 50.0):
        if x <= s:
            return s
    return 100.0


# ---- What a change of habit is really worth ---------------------------------------------

_RUNS, _RUN_DAYS = 80, 42


def monthly_profit_of_habit(
    fc: ProductForecast, quantities: Sequence[float], every: int, price: float, cost: float,
    shelf_life: float, sold_out_share: float = 0.0, seed: int = 11,
) -> list[list[float]]:
    """Profit per month of buying the same quantity every `every` days, for each quantity.

    Plays out the days one by one, so leftovers that pile up, spoil or sell later are all
    counted. Every quantity faces the same customers. Returns one list per quantity with a
    result for each run, so a claim can be checked for how often it holds.

    `sold_out_share`: when an item nearly always sells out, true demand was never seen. The
    estimate is then lowered and widened rather than trusted.
    """
    rng = random.Random(seed)
    cv = math.sqrt(fc.level_cv ** 2 * fc.spread + (0.18 * sold_out_share) ** 2)
    shift = 1.0 - 0.12 * sold_out_share
    means = [fc.day(t % 28) for t in range(_RUN_DAYS)]
    average = sum(means) / _RUN_DAYS
    results: list[list[float]] = [[] for _ in quantities]
    for _ in range(_RUNS):
        level = shift * math.exp(rng.gauss(0.0, cv) - cv * cv / 2)
        demand = []
        for mean in means:
            m = mean * level
            if m <= 0:
                demand.append(0.0)
                continue
            k = max(m / max(fc.phi, 0.05), 0.05)
            d = rng.gammavariate(k, m / k)
            demand.append(float(math.floor(d + rng.random())) if fc.integer else d)
        for n, q in enumerate(quantities):
            results[n].append(play_out(demand, q, every, price, cost, shelf_life, average * level))
    return results


def play_out(
    demand: Sequence[float], q: float, every: int, price: float, cost: float, shelf_life: float, later: float
) -> float:
    """Profit per month of buying `q` every `every` days against these exact customers.
    `later` is the daily demand assumed for whatever is still on the shelf at the end."""
    life = int(min(shelf_life, 60))  # beyond two months it makes no difference here
    shelf: list[list[float]] = []    # [quantity, last day it can be sold]
    profit = on_shelf = 0.0
    for t, want in enumerate(demand):
        while shelf and shelf[0][1] < t:
            spoiled = shelf.pop(0)[0]
            profit -= spoiled * cost
            on_shelf -= spoiled
        if t % every == 0 and q > 0:
            shelf.append([q, t + life])
            on_shelf += q
        while want > 1e-9 and shelf:
            take = min(want, shelf[0][0])
            shelf[0][0] -= take
            want -= take
            on_shelf -= take
            profit += take * (price - cost)
            if shelf[0][0] <= 1e-9:
                shelf.pop(0)
        profit -= on_shelf * cost * 0.02 / 30
    # What is left is worth its cost only if it could still sell in time
    sold_later = 0.0
    for qty, last_day in shelf:
        can = max(later * max(last_day - len(demand) + 1, 0) - sold_later, 0.0)
        profit -= max(qty - can, 0.0) * cost
        sold_later += min(qty, can)
    return profit * 30.0 / len(demand)
