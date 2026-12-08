"""Holdings against holdings: what another library (or a scan) has that you don't.

"Yours" is the holdings statement given with a title in an uploaded list ("v.1-10;
1920-1935", Hebrew years too), or else your library's own catalog statement. Both sides
are read by coverage.years_held / volumes_held, so the same caveat applies: a range
listed by a library can hide gaps, and statements with no years or volumes ("4 items")
can't be compared -- those give None, never "adds nothing".
"""

from .coverage import volumes_held, years_held


def spans(nums, sep="–"):
    """{1892, 1893, 1894, 1900} -> '1892–1894, 1900'."""
    out, run = [], []
    for n in sorted(nums):
        if run and n == run[-1] + 1:
            run.append(n)
        else:
            if run:
                out.append(str(run[0]) if len(run) == 1 else f"{run[0]}{sep}{run[-1]}")
            run = [n]
    if run:
        out.append(str(run[0]) if len(run) == 1 else f"{run[0]}{sep}{run[-1]}")
    return ", ".join(out)


def adds(mine, theirs, run=None):
    """What `theirs` lists beyond `mine`: {"years": set, "vols": set, "text": "+ 1892–1919; v.11–14"},
    {"text": ""} when it adds nothing you lack, or None when the two can't be compared."""
    my_y, my_v = years_held(mine), volumes_held(mine)
    th_y, th_v = years_held(theirs), volumes_held(theirs)
    out, comparable = {"years": set(), "vols": set()}, False
    if my_y is not None and th_y is not None:
        comparable = True
        extra = th_y - my_y
        if run:
            extra &= set(run)
        out["years"] = extra
    if my_v is not None and th_v is not None:
        comparable = True
        out["vols"] = th_v - my_v
    if not comparable:
        return None
    parts = ([spans(out["years"])] if out["years"] else []) + ([f"v.{spans(out['vols'])}"] if out["vols"] else [])
    out["text"] = ("+ " + "; ".join(parts)) if parts else ""
    return out


def run_years(start, end):
    return set(range(start, end + 1)) if start and end and 0 <= end - start < 300 else None
