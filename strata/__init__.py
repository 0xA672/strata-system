"""STRATA -- a symbolic, deterministic, incrementally maintained intelligence substrate."""
from .runtime import Strata
from .engine import Engine, Budget
from .knowledge import load_world, available_modules
from .lenses import Lens, Registry, fact, parse_body_atom, parse_constraint
from .oracles import build_bank
from .skills import OracleBank, Planner
from .terms import atom, pat, parse_atom
from .parser import Parser
from .learn import Learner

__version__ = "1.0.0"
