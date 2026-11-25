"""Reproducible bounded grid/random candidate generation; no market access."""
import itertools
import math
import random
from typing import Literal
from pydantic import Field
from .domain import StrictModel, StrategyConfig


class SearchSpace(StrictModel):
    base: StrategyConfig = Field(default_factory=StrategyConfig)
    parameters: dict[str,list[int | float]]
    method: Literal['grid','random'] = 'grid'
    limit: int = Field(default=64,ge=1,le=256)
    seed: int = 17


def generate(space):
    space=SearchSpace.model_validate(space)
    allowed=set(StrategyConfig.model_fields)-{'name','enabled'}
    if not space.parameters or set(space.parameters)-allowed or any(not values or len(values)>100 for values in space.parameters.values()):
        raise ValueError('Require numeric strategy parameters with 1 to 100 values each')
    keys=sorted(space.parameters)
    values=[list(dict.fromkeys(space.parameters[key])) for key in keys]
    size=math.prod(map(len,values))
    if size>100000: raise ValueError('Search space exceeds 100000 combinations')
    combinations=list(itertools.product(*values))
    if space.method=='random': random.Random(space.seed).shuffle(combinations)
    candidates=[]
    for combination in combinations:
        try: cfg=StrategyConfig(**{**space.base.model_dump(),**dict(zip(keys,combination))})
        except ValueError: continue
        candidates.append(cfg)
        if len(candidates)==space.limit: break
    if not candidates: raise ValueError('No valid parameter configurations')
    return candidates
