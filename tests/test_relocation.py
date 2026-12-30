from types import SimpleNamespace

from courier_batching.network import Store, StoreNetwork
from courier_batching.relocation import MinCostFlowRelocation
from courier_batching.rolling_horizon import Projection


def test_coverage_excess_and_delayed_supply():
    network = StoreNetwork(stores=(Store(store_id=1, x_km=0, y_km=0), Store(store_id=2, x_km=1, y_km=0)), couriers=(), speed_km_per_min=1)
    policy = MinCostFlowRelocation(network, coverage_reward=2, minimum_benefit=0.1)
    def run(target, supply=((1, (2, 2)), (2, (0, 0)))):
        return policy(Projection(0, 1, supply, ((1, 1), (2, 1)), None, SimpleNamespace(target=target)))
    assert len(run(((1, (1, 1)), (2, (1, 1))))) == 1
    assert run(((1, (0, 0)), (2, (0, 0)))) == ()
    assert run(((1, (1, 1)), (2, (1, 1))), ((1, (2, 2)), (2, (1, 1)))) == ()
