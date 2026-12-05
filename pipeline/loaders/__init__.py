from .bea_regional import BeaRegionalLoader
from .bls_laus import BlsLausLoader
from .bls_qcew import BlsQcewLoader
from .census_pep import CensusPepLoader
from .fred import FredLoader
from .zillow import ZillowLoader

# source_id -> loader class. A source without an entry here has only "planned" metrics.
LOADERS = {
    "fred": FredLoader,
    "census_pep": CensusPepLoader,
    "bls_qcew": BlsQcewLoader,
    "bls_laus": BlsLausLoader,
    "bea_regional": BeaRegionalLoader,
    "zillow": ZillowLoader,
}
