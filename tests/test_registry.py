from pipeline import registry
from pipeline.loaders import LOADERS


def test_registry_loads_and_live_metrics_have_loaders():
    reg = registry.load()
    live_sources = {m.source for m in reg.metrics.values() if m.status == "live"}
    assert live_sources - {"overlay"} <= set(LOADERS)
    assert reg.metrics["pop_total"].levels == ("nation", "state", "cbsa", "county")
