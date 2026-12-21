# Deal packets

Finished underwritings go to Overlay's private Deals list through this folder. Everything in `inbox/` is sealed to
`inbox.pub` (libsodium sealed box), so anyone with repo access sees only ciphertext.

1. `python -m pipeline submit-deal deal.json --file model.xlsx [--file memo.pdf] [--dry-run]`
2. Commit the new `deals/inbox/<slug>-<time>/` folder and get it onto `main`.
3. The **Deals inbox** workflow loads it (upsert by `slug`, history kept), moves the files to R2 and deletes the folder.

`inbox.pub` appears after the workflow's first run. Field list: `pipeline/deals.py` (FIELDS, STATUS, DECISION).
