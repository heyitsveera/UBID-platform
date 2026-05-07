# synthetic_data.py
# TWO modes:
#   get_all_synthetic_data()        → FRESH random data (used by Seed & Pipeline — wipes everything)
#   get_additional_businesses(n)    → NEW businesses only (used by Add More — keeps old data)
# Both use truly random seeds so data is always different each call.

import random, string, datetime, uuid
from config import (DEPARTMENTS, SYNTHETIC_PINCODES, N_BASE_BUSINESSES,
    DUPLICATION_RATE, NOISE_RATE, MISSING_PAN_RATE, MISSING_GSTIN_RATE,
    N_EVENTS_PER_BIZ, ACTIVITY_WEIGHTS)

# Always truly random — different every time either button is clicked
import time as _time
rng = random.Random(_time.time_ns())

BIZ_CORES  = [
    "Precision","Metal","Textile","Chemical","Pharma","Food","Agro","Tech",
    "Auto","Steel","Plastic","Print","Garment","Hardware","Electric","Paper",
    "Glass","Packaging","Dye","Paint","Soap","Cement","Rubber","Leather",
    "Wood","Marble","Granite","Spice","Cotton","Yarn","Silk","Coir","Coffee",
    "Sugar","Rice","Bamboo","Coconut","Cardamom","Cashew","Turmeric","Pepper",
    "Sesame","Groundnut","Soybean","Sunflower","Mustard","Jute","Hemp","Flax"
]
BIZ_TYPES  = [
    "Enterprises","Industries","Traders","Works","Manufacturing","Exports",
    "Solutions","Services","Agencies","Trading Co","& Co","Pvt Ltd","LLP",
    "Corporation","International","Associates","Brothers","Group","Co-op"
]
BIZ_PREFIX = [
    "Sri","Shri","M/s","New","Bharat","Karnataka","Deccan","National",
    "Global","Modern","United","Pioneer","Supreme","Royal","Classic",
    "Premier","Indo","South","East","West","North"
]
SECTORS = [
    "Manufacturing","Trading","Services","Food Processing","Textile",
    "Chemical","Pharma","Auto Components","Electronics","Construction",
    "Agriculture","Handicrafts","Packaging","Logistics","Printing"
]
AREA_MAP = {
    "560001": ["MG Road","Brigade Road","Commercial Street","Residency Road","Infantry Road","Church Street","Vittal Mallya Road"],
    "560058": ["Peenya Industrial Area","Tumkur Road","Yeshwanthpur","Rajajinagar","Jalahalli","Hegganahalli","Dasarahalli"],
}
STREETS = [
    "Main Road","Cross","Layout","Nagar","Industrial Area",
    "KIADB Estate","Ring Road","Circle","Extension","Colony","Block"
]
FNAMES = ["Ramesh","Suresh","Mahesh","Ganesh","Rajesh","Dinesh","Venkatesh",
          "Prakash","Arun","Vijay","Ravi","Kumar","Mohan","Lokesh","Girish",
          "Manjunath","Nagaraj","Basavaraj","Srinivas","Anand","Kiran","Naveen"]
LNAMES = ["Kumar","Sharma","Reddy","Naidu","Gowda","Rao","Murthy","Shetty",
          "Patel","Jain","Shah","Agarwal","Nair","Hegde","Kamath","Bhat",
          "Kulkarni","Desai","Patil","Iyer","Pillai","Menon","Nair"]
EVT_TYPES = list(ACTIVITY_WEIGHTS.keys())
EVT_W     = [0.20, 0.25, 0.20, 0.15, 0.05, 0.14, 0.01]

# ── Generators ────────────────────────────────────────────────────────────

def _pan():
    L = string.ascii_uppercase
    return (
        ''.join(rng.choice(L) for _ in range(5))
        + str(rng.randint(1000, 9999))
        + rng.choice(L)
    )

def _gstin(pan):
    if not pan:
        return None
    return f"29{pan}{rng.randint(1,9)}{rng.choice(string.ascii_uppercase)}Z{rng.randint(1,9)}"

def _phone():
    return f"+91{rng.randint(7000000000, 9999999999)}"

def _owner():
    return f"{rng.choice(FNAMES)} {rng.choice(LNAMES)}"

def _biz_name():
    parts = []
    if rng.random() < 0.4:
        parts.append(rng.choice(BIZ_PREFIX))
    parts.append(rng.choice(BIZ_CORES))
    parts.append(rng.choice(BIZ_TYPES))
    return " ".join(parts)

def _address(pc):
    area = rng.choice(AREA_MAP.get(pc, ["Industrial Area"]))
    return f"No.{rng.randint(1,999)}, {area} {rng.choice(STREETS)}, Bengaluru - {pc}"

def _reg_date():
    d = datetime.date(2005, 1, 1) + datetime.timedelta(days=rng.randint(0, 6200))
    return d.isoformat()

def _scramble_name(n, lvl=0.3):
    subs = {
        "&": "and", "Pvt": "Private", "Ltd": "Limited",
        "Manufacturing": "Mfg", "Industries": "Ind", "Enterprises": "Entp"
    }
    out = []
    for w in n.split():
        if w in subs and rng.random() < 0.5:
            out.append(subs[w])
        elif rng.random() < lvl and len(w) > 3:
            i = rng.randint(0, len(w) - 2)
            out.append(w[:i] + w[i+1] + w[i] + w[i+2:])
        else:
            out.append(w)
    return " ".join(out)

def _scramble_addr(a):
    for old, new in [
        ("Road","Rd"), ("Nagar","Ngr"), ("Industrial","Indl"),
        ("Bengaluru","Bangalore"), ("No.","#"), ("Estate","Est")
    ]:
        if rng.random() < 0.4 and old in a:
            a = a.replace(old, new, 1)
    return a.strip()

def _uid():
    return str(uuid.uuid4())

# ── Core builders ─────────────────────────────────────────────────────────

def _make_businesses(n, id_prefix="BIZ"):
    """Generate n base businesses."""
    out = []
    for i in range(n):
        pc  = rng.choice(SYNTHETIC_PINCODES)
        pan = _pan() if rng.random() > MISSING_PAN_RATE else None
        out.append({
            "biz_id":  f"{id_prefix}{i:05d}",
            "name":    _biz_name(),
            "address": _address(pc),
            "pincode": pc,
            "phone":   _phone(),
            "pan":     pan,
            "gstin":   _gstin(pan) if pan and rng.random() > MISSING_GSTIN_RATE else None,
            "owner":   _owner(),
            "sector":  rng.choice(SECTORS),
            "reg_date":_reg_date(),
        })
    return out

def _make_dept_records(businesses):
    """Expand businesses into department records with noise + duplicates."""
    records   = []
    dept_keys = list(DEPARTMENTS.keys())
    for biz in businesses:
        nd    = rng.randint(2, 4) if rng.random() < DUPLICATION_RATE else 1
        depts = rng.sample(dept_keys, min(nd, len(dept_keys)))
        for dept in depts:
            noisy = rng.random() < NOISE_RATE
            records.append({
                "id":            _uid(),
                "dept_code":     dept,
                "source_rec_id": f"{dept}-{rng.randint(10000,99999)}",
                "biz_name":      _scramble_name(biz["name"]) if noisy else biz["name"],
                "address_raw":   _scramble_addr(biz["address"]) if noisy else biz["address"],
                "pincode":       biz["pincode"],
                "phone":         biz["phone"] if rng.random() > 0.3 else None,
                "pan":           biz["pan"]   if rng.random() > 0.2 else None,
                "gstin":         biz["gstin"] if rng.random() > 0.25 else None,
                "owner_name":    biz["owner"],
                "sector":        biz["sector"],
                "reg_date":      biz["reg_date"],
                "_gt":           biz["biz_id"],
            })
    # Intra-dept duplicates (10%)
    sample_n = max(1, int(len(businesses) * 0.10))
    for biz in rng.sample(businesses, sample_n):
        dept = rng.choice(dept_keys)
        records.append({
            "id":            _uid(),
            "dept_code":     dept,
            "source_rec_id": f"{dept}-DUP-{rng.randint(10000,99999)}",
            "biz_name":      _scramble_name(biz["name"], 0.4),
            "address_raw":   _scramble_addr(biz["address"]),
            "pincode":       biz["pincode"],
            "phone":         None,
            "pan":           biz["pan"] if rng.random() > 0.5 else None,
            "gstin":         None,
            "owner_name":    biz["owner"],
            "sector":        biz["sector"],
            "reg_date":      biz["reg_date"],
            "_gt":           biz["biz_id"],
        })
    return records

def _make_events(businesses, records):
    """Generate activity event stream for these businesses."""
    today  = datetime.date.today()
    events = []
    rm     = {}
    for r in records:
        rm.setdefault(r["_gt"], []).append(r)

    for biz in businesses:
        recs = rm.get(biz["biz_id"], [])
        if not recs:
            continue
        roll = rng.random()
        mx   = 90 if roll < 0.65 else (450 if roll < 0.85 else 700)
        n_ev = max(1, int(rng.gauss(N_EVENTS_PER_BIZ, 5)))
        for _ in range(n_ev):
            age = rng.randint(0, mx)
            src = rng.choice(recs)
            events.append({
                "id":            _uid(),
                "dept_code":     src["dept_code"],
                "source_rec_id": src["source_rec_id"],
                "event_type":    rng.choices(EVT_TYPES, weights=EVT_W)[0],
                "event_date":    (today - datetime.timedelta(days=age)).isoformat(),
                "event_detail":  f"Event processed by {src['dept_code']}",
                "_gt":           biz["biz_id"],
            })

    # Orphan events (~10%)
    dept_keys = list(DEPARTMENTS.keys())
    for _ in range(max(5, int(len(events) * 0.10))):
        dept = rng.choice(dept_keys)
        age  = rng.randint(0, 365)
        events.append({
            "id":            _uid(),
            "dept_code":     dept,
            "source_rec_id": f"{dept}-ORPHAN-{rng.randint(90000,99999)}",
            "event_type":    rng.choices(EVT_TYPES, weights=EVT_W)[0],
            "event_date":    (today - datetime.timedelta(days=age)).isoformat(),
            "event_detail":  "Orphan event - source record not in master",
            "_gt":           None,
        })
    return events

# ── PUBLIC API ─────────────────────────────────────────────────────────────

def get_all_synthetic_data():
    """
    SEED & PIPELINE — full fresh dataset.
    Called by /api/bootstrap (wipes DB first).
    Uses time-based seed so every click gives different data.
    """
    rng.seed(_time.time_ns())          # re-seed for true randomness
    businesses = _make_businesses(N_BASE_BUSINESSES, id_prefix="BIZ")
    records    = _make_dept_records(businesses)
    events     = _make_events(businesses, records)
    return businesses, records, events


def get_additional_businesses(n=40, existing_count=0):
    """
    ADD MORE BUSINESSES — generates n new businesses only.
    Never touches existing data. IDs start after existing_count
    so there are zero collisions.
    Called by /api/add-more endpoint.
    Uses time-based seed so these are always different from existing ones.
    """
    rng.seed(_time.time_ns())          # re-seed for true randomness
    prefix     = f"ADD{existing_count:05d}-"
    businesses = _make_businesses(n, id_prefix=prefix)
    records    = _make_dept_records(businesses)
    events     = _make_events(businesses, records)
    return businesses, records, events
