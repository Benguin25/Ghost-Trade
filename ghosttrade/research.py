"""Bounded synthetic experiment comparison, not historical parameter validation."""
from itertools import product
from .domain import StrategyConfig


def parameter_grid(base, grid, limit=16):
    if not grid:
        return [StrategyConfig(**base)]
    if any(not values for values in grid.values()):
        raise ValueError('Grid values cannot be empty')
    size = 1
    for values in grid.values(): size *= len(values)
    if size > limit:
        raise ValueError(f'Grid exceeds {limit} configurations')
    return [StrategyConfig(**{**base, **dict(zip(grid, values))})
            for values in product(*grid.values())]


def rank_results(results, metric='expectancy', min_trades=10, max_drawdown=.1):
    if metric not in ('expectancy', 'profit_factor', 'net_return', 'max_drawdown'):
        raise ValueError('Unsupported ranking metric')
    rows = []
    for experiment in results:
        r = experiment['result']
        warnings = ['Synthetic in-sample fixture only; no validation or held-out test evidence']
        if r['trade_count'] < min_trades: warnings.append('Too few trades')
        if r['max_drawdown'] > max_drawdown: warnings.append('Drawdown constraint exceeded')
        if r.get(metric) is None: warnings.append('Ranking metric undefined')
        rows.append({**experiment, 'eligible':len(warnings)==1, 'warnings':warnings})
    rows.sort(key=lambda x:(not x['eligible'],
        (x['result'].get(metric) if metric=='max_drawdown' else -(x['result'].get(metric) or 0))
        if x['result'].get(metric) is not None else float('inf')))
    return rows
