from .apartment_list import ApartmentListLoader
from .bea_regional import BeaRegionalLoader
from .bls_laus import BlsLausLoader
from .bls_qcew import BlsQcewLoader
from .census_acs import CensusAcsLoader
from .ntad_freight import NtadFreightLoader
from .census_trade import CensusTradeLoader
from .faa_cargo import FaaCargoLoader
from .fcc_asr import FccAsrLoader
from .sec_reit_sched3 import SecReitSched3Loader
from .fcc_bdc_mobile import FccBdcMobileLoader
from .cms_pos import CmsPosLoader
from .cms_ma import CmsMaLoader
from .cms_hcris import CmsHcrisLoader
from .cms_nursing_homes import CmsNursingHomesLoader
from .ahrq_systems import AhrqSystemsLoader
from .census_bps import CensusBpsLoader
from .census_cbp import CensusCbpLoader
from .eia_860m import Eia860mLoader
from .census_pep import CensusPepLoader
from .defense import DefenseJobsLoader, DodContractsLoader
from .fema_nri import FemaNriLoader
from .bls_ces import BlsCesLoader
from .fhfa_hpi import FhfaHpiLoader
from .indeed import IndeedLoader
from .iso_queues import IsoQueuesLoader
from .uscourts_bankruptcy import UsCourtsBankruptcyLoader
from .courtlistener_ch11 import CourtListenerCh11Loader
from .sec_cmbs import SecCmbsLoader
from .fdic_banks import FdicBanksLoader
from .realtor import RealtorLoader
from .hifld_grid import HifldGridLoader
from .lbnl_queues import LbnlQueuesLoader
from .fred import FredLoader
from .irs_migration import IrsMigrationLoader
from .zillow import ZillowLoader
from .lodes import LodesLoader
from .overture_places import OverturePlacesLoader

# source_id -> loader class. A source without an entry here has only "planned" metrics.
LOADERS = {
    "fred": FredLoader,
    "census_pep": CensusPepLoader,
    "bls_qcew": BlsQcewLoader,
    "bls_laus": BlsLausLoader,
    "bea_regional": BeaRegionalLoader,
    "zillow": ZillowLoader,
    "fhfa_hpi": FhfaHpiLoader,
    "census_bps": CensusBpsLoader,
    "apartment_list": ApartmentListLoader,
    "bls_qcew_defense": DefenseJobsLoader,
    "usaspending": DodContractsLoader,
    "eia_860m": Eia860mLoader,
    "census_cbp": CensusCbpLoader,
    "lbnl_queues": LbnlQueuesLoader,
    "census_acs5": CensusAcsLoader,
    "ntad_freight": NtadFreightLoader,
    "census_trade": CensusTradeLoader,
    "faa_cargo": FaaCargoLoader,
    "fcc_asr": FccAsrLoader,
    "sec_reit_sched3": SecReitSched3Loader,
    "fdic_banks": FdicBanksLoader,
    "fcc_bdc_mobile": FccBdcMobileLoader,
    "cms_pos": CmsPosLoader,
    "cms_ma": CmsMaLoader,
    "cms_hcris": CmsHcrisLoader,
    "cms_nursing_homes": CmsNursingHomesLoader,
    "ahrq_systems": AhrqSystemsLoader,
    "irs_migration": IrsMigrationLoader,
    "fema_nri": FemaNriLoader,
    "hifld_grid": HifldGridLoader,
    "bls_ces": BlsCesLoader,
    "realtor": RealtorLoader,
    "indeed": IndeedLoader,
    "iso_queues": IsoQueuesLoader,
    "uscourts_bankruptcy": UsCourtsBankruptcyLoader,
    "courtlistener": CourtListenerCh11Loader,
    "sec_cmbs": SecCmbsLoader,
    "lodes": LodesLoader,
    "overture_places": OverturePlacesLoader,
}
