from types import SimpleNamespace

from courier_batching.network import Store, StoreNetwork
from courier_batching.relocation import MinCostFlowRelocation
from courier_batching.rolling_horizon import Projection


def test_coverage_excess_and_delayed_supply():
    network = StoreNetwork(
        stores=(Store(store_id=1, x_km=0, y_km=0), Store(store_id=2, x_km=1, y_km=0)),
        couriers=(),
        speed_km_per_min=1,
    )
    policy = MinCostFlowRelocation(network, coverage_reward=2, minimum_benefit=0.1)

    def run(target, supply=((1, (2, 2)), (2, (0, 0)))):
        return policy(
            Projection(
                0, 1, supply, ((1, 1), (2, 1)), None, SimpleNamespace(target=target)
            )
        )

    assert len(run(((1, (1, 1)), (2, (1, 1))))) == 1
    assert run(((1, (0, 0)), (2, (0, 0)))) == ()
    assert run(((1, (1, 1)), (2, (1, 1))), ((1, (2, 2)), (2, (1, 1)))) == ()


def test_competing_destinations_match_exhaustive_single_bucket():
    import itertools

    network = StoreNetwork(
        stores=tuple(
            Store(store_id=i, x_km=x, y_km=0) for i, x in ((1, 0), (2, 1), (3, 2))
        ),
        couriers=(),
        speed_km_per_min=2,
    )
    policy = MinCostFlowRelocation(network, coverage_reward=3, minimum_benefit=0)
    idle = ((10, 1), (20, 1))
    targets = ((1, (0,)), (2, (1,)), (3, (1,)))
    projection = Projection(
        0,
        1,
        ((1, (2,)), (2, (0,)), (3, (0,))),
        idle,
        None,
        SimpleNamespace(target=targets),
    )
    actions = policy(projection)
    destinations = [a.destination_store_id for _, a in actions]
    actual = destinations + [1] * (len(idle) - len(destinations))

    def cost(choices):
        return sum(abs(destination - 1) for destination in choices) - 3 * len(
            set(choices) & {2, 3}
        )

    best = min(cost(choices) for choices in itertools.product((1, 2, 3), repeat=2))
    assert cost(actual) == best
    assert set(destinations) == {2, 3}
    assert len({a.courier_id for _, a in actions}) == len(actions)
