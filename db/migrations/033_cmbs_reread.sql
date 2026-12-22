-- Which version of the CMBS reader parsed each filing. When the reader learns new fields its version goes up, and
-- filings read by an older one count as unread. Rows from before this column never had DSCR, NOI or debt yield.
alter table core.cmbs_filing add column if not exists parser int not null default 1;
