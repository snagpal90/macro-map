from .census_pep import CensusPepLoader
from .fred import FredLoader

# source_id -> loader class. A source without an entry here has only "planned" metrics.
LOADERS = {
    "fred": FredLoader,
    "census_pep": CensusPepLoader,
}
