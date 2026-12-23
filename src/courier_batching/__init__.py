"""Courier batching scenarios and the minute-by-minute dispatch loop."""

from courier_batching.greedy import greedy_dispatch
from courier_batching.hungarian import CostWeights, hungarian, make_hungarian_dispatcher
from courier_batching.scenario import (
    Order,
    Scenario,
    StreamSpec,
    distance_matrix_km,
    generate_scenario,
    make_scenario,
    travel_time_matrix_min,
)
from courier_batching.simulation import (
    Assignment,
    DispatchView,
    Delivery,
    DecisionTiming,
    SimulationError,
    SimulationResult,
    Stop,
    Trip,
    simulate,
)

__all__ = [
    "Assignment",
    "CostWeights",
    "hungarian",
    "make_hungarian_dispatcher",
    "DispatchView",
    "Delivery",
    "DecisionTiming",
    "Order",
    "Scenario",
    "SimulationError",
    "SimulationResult",
    "Stop",
    "StreamSpec",
    "Trip",
    "distance_matrix_km",
    "generate_scenario",
    "greedy_dispatch",
    "make_scenario",
    "simulate",
    "travel_time_matrix_min",
]
