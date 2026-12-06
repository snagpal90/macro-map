-- CMBS loans from SEC ABS-EE asset data files: each trust's newest report, one row per property.
create table if not exists core.cmbs_loan (
    trust_cik     text not null,
    asset_number  text,
    report_end    date,
    property_name text,
    city          text,
    state         text,
    zip           text,
    county        text,
    ptype         text,
    balance       numeric,
    maturity      date,
    status        text,
    dscr          real,
    occupancy     real,
    modified      boolean
);
create index if not exists cmbs_loan_trust_idx on core.cmbs_loan (trust_cik);
create index if not exists cmbs_loan_state_idx on core.cmbs_loan (state, county);
alter table core.cmbs_loan enable row level security;

create table if not exists core.cmbs_filing (
    accession  text primary key,
    trust_cik  text not null,
    company    text,
    filed      date,
    report_end date,
    rows       integer,
    read_at    timestamptz not null default now()
);
alter table core.cmbs_filing enable row level security;
