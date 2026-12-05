import json


def fred_json(values):
    return json.dumps({"observations": [{"date": d, "value": v} for d, v in values]}).encode()


def pep_state_csv(pops: dict[str, dict[int, int]]):
    """pops: {'US': {2020: ..}, '06': {...}} -> minimal NST-EST-style CSV bytes."""
    years = sorted(next(iter(pops.values())))
    head = ["SUMLEV", "REGION", "DIVISION", "STATE", "NAME"] + [f"POPESTIMATE{y}" for y in years] \
        + [f"BIRTHS{y}" for y in years] + [f"DOMESTICMIG{y}" for y in years]
    lines = [",".join(head)]
    for code, series in pops.items():
        if code == "US":
            pre = ["010", "0", "0", "00", "United States"]
        else:
            pre = ["040", "1", "1", code, f"State {code}"]
        vals = [str(series[y]) for y in years] + [str(series[y] // 100) for y in years] + ["-5" for _ in years]
        lines.append(",".join(pre + vals))
    return ("\n".join(lines) + "\n").encode("latin-1")
