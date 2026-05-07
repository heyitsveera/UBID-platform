# api.py — Flask REST API for UBID Platform (with Auth)
import json, uuid, datetime
from collections import defaultdict
from flask import Flask, request, jsonify, send_file, g
import pathlib

from database import get_conn
from synthetic_data import get_all_synthetic_data, get_additional_businesses
from preprocessor import norm_name, norm_address
from entity_resolver import resolve, score_pair, _make_ubid
from activity_classifier import classify_all
from config import DEPARTMENTS, SYNTHETIC_PINCODES
from auth import (
    init_auth_db, require_auth, require_role,
    handle_login, handle_logout, handle_me,
    handle_list_users, handle_create_user,
    handle_update_user, handle_delete_user
)

STATIC = pathlib.Path(__file__).parent / "static"

# ── Auto-init DB when gunicorn imports this module ─────────────────────────
# This runs whether started via `python run.py` or `gunicorn api:app`
from database import init_db
from auth import init_auth_db
init_db()
init_auth_db()
app = Flask(__name__, static_folder=str(STATIC))

def now(): return datetime.datetime.utcnow().isoformat()
def uid(): return str(uuid.uuid4())

# ── Static / Login page ───────────────────────────────────────────────────
@app.route("/")
def root():
    return send_file(str(STATIC / "index.html"))

@app.route("/login")
def login_page():
    return send_file(str(STATIC / "login.html"))

@app.route("/static/<path:filename>")
def static_files(filename):
    return send_file(str(STATIC / filename))

# ── Auth endpoints ─────────────────────────────────────────────────────────
@app.route("/api/auth/login",  methods=["POST"])
def login():  return handle_login()

@app.route("/api/auth/logout", methods=["POST"])
@require_auth
def logout(): return handle_logout()

@app.route("/api/auth/me")
@require_auth
def me(): return handle_me()

# ── User management (admin only) ───────────────────────────────────────────
@app.route("/api/users", methods=["GET"])
@require_role("admin")
def list_users(): return handle_list_users()

@app.route("/api/users", methods=["POST"])
@require_role("admin")
def create_user(): return handle_create_user()

@app.route("/api/users/<user_id>", methods=["PUT"])
@require_role("admin")
def update_user(user_id): return handle_update_user(user_id)

@app.route("/api/users/<user_id>", methods=["DELETE"])
@require_role("admin")
def delete_user(user_id): return handle_delete_user(user_id)

# ── Bootstrap ─────────────────────────────────────────────────────────────
@app.route("/api/bootstrap", methods=["POST"])
@require_role("admin")
def bootstrap():
    c = get_conn()
    for tbl in ["reviewer_feedback","review_queue","activity_events","linkage_records","ubids","dept_records"]:
        c.execute(f"DELETE FROM {tbl}")
    c.commit()
    businesses, raw_records, raw_events = get_all_synthetic_data()
    for r in raw_records:
        c.execute("INSERT INTO dept_records VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(
            r["id"], r["dept_code"], r["source_rec_id"], r["biz_name"],
            norm_name(r["biz_name"]), r["address_raw"], norm_address(r.get("address_raw") or ""),
            r["pincode"], r.get("phone"), r.get("pan"), r.get("gstin"),
            r.get("owner_name"), r.get("sector"), r.get("reg_date"), now()))
    c.commit()
    result = resolve(raw_records)
    ua = result["ubid_assignments"]
    anchors = result["ubid_anchors"]
    for ubid, anchor in anchors.items():
        c.execute("INSERT INTO ubids VALUES(?,?,?,?,?,?,?,?,?,?,?)",(
            ubid, anchor.get("pan"), anchor.get("gstin"), anchor.get("canonical_name"),
            anchor.get("pincode"), "UNKNOWN", 0.0, "{}", None, now(), now()))
    for rec_id, ubid in ua.items():
        c.execute("INSERT INTO linkage_records VALUES(?,?,?,?,?,?,?)",(
            uid(), rec_id, ubid, 1.0, "AUTO_LINKED", "[]", now()))
    for pair in result["review_pairs"]:
        c.execute("INSERT INTO review_queue VALUES(?,?,?,?,?,?,?,?,?)",(
            uid(), pair["rec_id_a"], pair["rec_id_b"], pair["confidence"],
            json.dumps(pair["evidence"]), "PENDING", None, now(), None))
    c.commit()
    src_to_ubid = {}
    for r in raw_records:
        u = ua.get(r["id"])
        if u: src_to_ubid[r["source_rec_id"]] = u
    unmatched = 0
    for e in raw_events:
        u = src_to_ubid.get(e["source_rec_id"])
        js = "JOINED" if u else "UNMATCHED"
        if not u: unmatched += 1
        c.execute("INSERT INTO activity_events VALUES(?,?,?,?,?,?,?,?,?)",(
            e["id"], e["dept_code"], e["source_rec_id"], u,
            e["event_type"], e["event_date"], e["event_detail"], js, now()))
    c.commit()
    ubid_evts = defaultdict(list)
    for e in raw_events:
        u = src_to_ubid.get(e["source_rec_id"])
        if u: ubid_evts[u].append(e)
    cls_all = classify_all(dict(ubid_evts))
    for ubid, cls in cls_all.items():
        c.execute("UPDATE ubids SET activity_status=?,activity_score=?,activity_evidence=?,last_event_date=?,updated_at=? WHERE ubid=?",(
            cls["status"], cls["score"],
            json.dumps({"explanation": cls["explanation"], "evidence_timeline": cls["evidence_timeline"]}),
            cls["last_event_date"], now(), ubid))
    c.commit(); c.close()
    return jsonify({"message": "Bootstrap complete", "seeded_by": g.user_email, "stats": {
        **result["stats"],
        "events_ingested":  len(raw_events),
        "events_unmatched": unmatched,
        "ubids_classified": len(cls_all)
    }})

# ── Stats ─────────────────────────────────────────────────────────────────

# ── Add More Businesses ────────────────────────────────────────────────────
@app.route("/api/add-more", methods=["POST"])
@require_role("admin")
def add_more():
    """
    Adds NEW businesses on top of existing data.
    Old records, UBIDs, linkages and events are NEVER touched.
    Only new businesses + their dept records + events are inserted.
    """
    body = request.get_json() or {}
    n    = int(body.get("count", 40))
    n    = max(5, min(n, 200))   # clamp between 5 and 200

    c = get_conn()

    # Check DB has been seeded at all
    existing_ubids = c.execute("SELECT COUNT(*) FROM ubids").fetchone()[0]
    if existing_ubids == 0:
        c.close()
        return jsonify({"error": "No existing data found. Run Seed & Pipeline first."}), 400

    existing_records = c.execute("SELECT COUNT(*) FROM dept_records").fetchone()[0]

    # Generate new businesses (IDs start after existing count to avoid collisions)
    new_businesses, new_records, new_events = get_additional_businesses(
        n=n, existing_count=existing_records
    )

    # Insert new dept_records
    for r in new_records:
        c.execute(
            "INSERT INTO dept_records VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (r["id"], r["dept_code"], r["source_rec_id"], r["biz_name"],
             norm_name(r["biz_name"]), r["address_raw"],
             norm_address(r.get("address_raw") or ""),
             r["pincode"], r.get("phone"), r.get("pan"), r.get("gstin"),
             r.get("owner_name"), r.get("sector"), r.get("reg_date"), now())
        )
    c.commit()

    # Run entity resolution on ONLY the new records
    result   = resolve(new_records)
    ua       = result["ubid_assignments"]
    anchors  = result["ubid_anchors"]

    # Insert new UBIDs
    for ubid, anchor in anchors.items():
        c.execute(
            "INSERT INTO ubids VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (ubid, anchor.get("pan"), anchor.get("gstin"),
             anchor.get("canonical_name"), anchor.get("pincode"),
             "UNKNOWN", 0.0, "{}", None, now(), now())
        )

    # Insert linkage records for new businesses
    for rec_id, ubid in ua.items():
        c.execute(
            "INSERT INTO linkage_records VALUES(?,?,?,?,?,?,?)",
            (uid(), rec_id, ubid, 1.0, "AUTO_LINKED", "[]", now())
        )

    # Add review pairs from new records
    for pair in result["review_pairs"]:
        c.execute(
            "INSERT INTO review_queue VALUES(?,?,?,?,?,?,?,?,?)",
            (uid(), pair["rec_id_a"], pair["rec_id_b"], pair["confidence"],
             json.dumps(pair["evidence"]), "PENDING", None, now(), None)
        )
    c.commit()

    # Map new source_rec_id → new ubid for event joining
    src_to_ubid = {}
    for r in new_records:
        u = ua.get(r["id"])
        if u:
            src_to_ubid[r["source_rec_id"]] = u

    # Insert new events
    unmatched = 0
    for e in new_events:
        u  = src_to_ubid.get(e["source_rec_id"])
        js = "JOINED" if u else "UNMATCHED"
        if not u:
            unmatched += 1
        c.execute(
            "INSERT INTO activity_events VALUES(?,?,?,?,?,?,?,?,?)",
            (e["id"], e["dept_code"], e["source_rec_id"], u,
             e["event_type"], e["event_date"], e["event_detail"], js, now())
        )
    c.commit()

    # Run activity classification on new UBIDs only
    new_ubid_ids = list(anchors.keys())
    ubid_evts    = defaultdict(list)
    for e in new_events:
        u = src_to_ubid.get(e["source_rec_id"])
        if u:
            ubid_evts[u].append(e)

    cls_all = classify_all(dict(ubid_evts))
    for ubid, cls in cls_all.items():
        c.execute(
            "UPDATE ubids SET activity_status=?,activity_score=?,activity_evidence=?,last_event_date=?,updated_at=? WHERE ubid=?",
            (cls["status"], cls["score"],
             json.dumps({"explanation": cls["explanation"], "evidence_timeline": cls["evidence_timeline"]}),
             cls["last_event_date"], now(), ubid)
        )
    c.commit()
    c.close()

    # Final counts after insertion
    c2           = get_conn()
    total_ubids  = c2.execute("SELECT COUNT(*) FROM ubids").fetchone()[0]
    total_recs   = c2.execute("SELECT COUNT(*) FROM dept_records").fetchone()[0]
    total_events = c2.execute("SELECT COUNT(*) FROM activity_events").fetchone()[0]
    c2.close()

    return jsonify({
        "message":       f"Added {len(new_businesses)} new businesses successfully",
        "added_by":      g.user_email,
        "new_businesses": len(new_businesses),
        "new_dept_records": len(new_records),
        "new_ubids":     len(anchors),
        "new_events":    len(new_events),
        "new_review_pairs": len(result["review_pairs"]),
        "totals": {
            "total_ubids":        total_ubids,
            "total_dept_records": total_recs,
            "total_events":       total_events,
        },
        "stats": result["stats"],
    })

@app.route("/api/stats")
@require_auth
def stats():
    c = get_conn()
    def cnt(sql, *a): return c.execute(sql, a).fetchone()[0]
    total_ubids = cnt("SELECT COUNT(*) FROM ubids")
    total_recs  = cnt("SELECT COUNT(*) FROM dept_records")
    total_evts  = cnt("SELECT COUNT(*) FROM activity_events")
    unmatched   = cnt("SELECT COUNT(*) FROM activity_events WHERE join_status='UNMATCHED'")
    pending     = cnt("SELECT COUNT(*) FROM review_queue WHERE status='PENDING'")
    resolved    = cnt("SELECT COUNT(*) FROM review_queue WHERE status!='PENDING'")
    act = {}
    for s in ["ACTIVE","DORMANT","CLOSED","UNKNOWN"]:
        act[s] = cnt("SELECT COUNT(*) FROM ubids WHERE activity_status=?", s)
    by_dept = {}
    for code in DEPARTMENTS:
        by_dept[code] = cnt("SELECT COUNT(*) FROM dept_records WHERE dept_code=?", code)
    by_pin = {}
    for pc in SYNTHETIC_PINCODES:
        by_pin[pc] = cnt("SELECT COUNT(*) FROM ubids WHERE pincode=?", pc)
    c.close()
    return jsonify({
        "total_ubids": total_ubids, "total_dept_records": total_recs,
        "total_events": total_evts, "unmatched_events": unmatched,
        "pending_review": pending, "resolved_review": resolved,
        "activity_status": act, "by_department": by_dept, "by_pincode": by_pin
    })

# ── UBID list ─────────────────────────────────────────────────────────────
@app.route("/api/ubids")
@require_auth
def list_ubids():
    status  = request.args.get("status")
    pincode = request.args.get("pincode")
    pan     = request.args.get("pan")
    q       = request.args.get("q")
    limit   = int(request.args.get("limit", 50))
    offset  = int(request.args.get("offset", 0))
    c = get_conn()
    where = []; params = []
    if status:  where.append("activity_status=?");    params.append(status.upper())
    if pincode: where.append("pincode=?");            params.append(pincode)
    if pan:     where.append("anchor_pan=?");         params.append(pan.upper())
    if q:       where.append("canonical_name LIKE ?");params.append(f"%{q}%")
    wc = ("WHERE " + " AND ".join(where)) if where else ""
    total = c.execute(f"SELECT COUNT(*) FROM ubids {wc}", params).fetchone()[0]
    rows  = c.execute(f"SELECT * FROM ubids {wc} LIMIT ? OFFSET ?", params+[limit, offset]).fetchall()
    out = []
    for u in rows:
        depts   = c.execute("SELECT DISTINCT dr.dept_code FROM dept_records dr JOIN linkage_records lr ON lr.dept_record_id=dr.id WHERE lr.ubid=?", (u["ubid"],)).fetchall()
        sectors = c.execute("SELECT DISTINCT dr.sector FROM dept_records dr JOIN linkage_records lr ON lr.dept_record_id=dr.id WHERE lr.ubid=?", (u["ubid"],)).fetchall()
        dc      = c.execute("SELECT COUNT(*) FROM linkage_records WHERE ubid=?", (u["ubid"],)).fetchone()[0]
        out.append({
            "ubid": u["ubid"], "canonical_name": u["canonical_name"],
            "pincode": u["pincode"], "anchor_pan": u["anchor_pan"],
            "anchor_gstin": u["anchor_gstin"], "activity_status": u["activity_status"],
            "activity_score": u["activity_score"], "last_event_date": u["last_event_date"],
            "updated_at": u["updated_at"], "created_at": u["created_at"],
            "dept_count": dc, "depts": [d[0] for d in depts],
            "sectors": [s[0] for s in sectors if s[0]]
        })
    c.close()
    return jsonify({"total": total, "ubids": out})

# ── UBID detail ────────────────────────────────────────────────────────────
@app.route("/api/ubids/<ubid_id>")
@require_auth
def get_ubid(ubid_id):
    c = get_conn()
    u = c.execute("SELECT * FROM ubids WHERE ubid=?", (ubid_id,)).fetchone()
    if not u:
        return jsonify({"error": "Not found"}), 404
    drecs = c.execute("SELECT dr.* FROM dept_records dr JOIN linkage_records lr ON lr.dept_record_id=dr.id WHERE lr.ubid=?", (ubid_id,)).fetchall()
    evts  = c.execute("SELECT * FROM activity_events WHERE ubid=? ORDER BY event_date DESC LIMIT 30", (ubid_id,)).fetchall()
    try:    ev = json.loads(u["activity_evidence"] or "{}")
    except: ev = {}
    c.close()
    return jsonify({
        "ubid": u["ubid"], "canonical_name": u["canonical_name"],
        "pincode": u["pincode"], "anchor_pan": u["anchor_pan"],
        "anchor_gstin": u["anchor_gstin"], "activity_status": u["activity_status"],
        "activity_score": u["activity_score"], "last_event_date": u["last_event_date"],
        "created_at": u["created_at"], "updated_at": u["updated_at"],
        "activity_evidence": ev,
        "dept_records": [{
            "id": r["id"], "dept_code": r["dept_code"],
            "source_rec_id": r["source_rec_id"], "biz_name": r["biz_name"],
            "address_raw": r["address_raw"], "pincode": r["pincode"],
            "phone": r["phone"], "pan": r["pan"], "gstin": r["gstin"],
            "sector": r["sector"], "reg_date": r["reg_date"]
        } for r in drecs],
        "events": [{
            "event_type":   e["event_type"],
            "event_date":   e["event_date"],
            "dept_code":    e["dept_code"],
            "event_detail": e["event_detail"],
            "ingested_at":  e["ingested_at"],
            "join_status":  e["join_status"],
        } for e in evts]
    })

# ── Query: no inspection ───────────────────────────────────────────────────
@app.route("/api/query/no-inspection")
@require_auth
def no_inspection():
    pincode = request.args.get("pincode")
    months  = int(request.args.get("months", 18))
    cutoff  = (datetime.date.today() - datetime.timedelta(days=months*30)).isoformat()
    c = get_conn()
    inspected = {r[0] for r in c.execute(
        "SELECT DISTINCT ubid FROM activity_events WHERE event_type='inspection' AND event_date>=? AND ubid IS NOT NULL",
        (cutoff,)).fetchall()}
    where  = "WHERE activity_status='ACTIVE'"
    params = []
    if pincode: where += " AND pincode=?"; params.append(pincode)
    rows = c.execute(f"SELECT * FROM ubids {where}", params).fetchall()
    results = []
    for u in rows:
        if u["ubid"] in inspected: continue
        dc   = c.execute("SELECT COUNT(*) FROM linkage_records WHERE ubid=?", (u["ubid"],)).fetchone()[0]
        secs = c.execute("SELECT DISTINCT dr.sector FROM dept_records dr JOIN linkage_records lr ON lr.dept_record_id=dr.id WHERE lr.ubid=?", (u["ubid"],)).fetchall()
        results.append({
            "ubid": u["ubid"], "canonical_name": u["canonical_name"],
            "pincode": u["pincode"], "last_event_date": u["last_event_date"],
            "sectors": [s[0] for s in secs if s[0]], "dept_count": dc
        })
    c.close()
    return jsonify({
        "query":   f"Active businesses {'in '+pincode if pincode else 'all areas'} with no inspection in last {months} months",
        "count":   len(results),
        "results": results
    })

# ── Review queue ───────────────────────────────────────────────────────────
@app.route("/api/review-queue")
@require_auth
def review_queue():
    status = request.args.get("status", "PENDING")
    limit  = int(request.args.get("limit", 20))
    offset = int(request.args.get("offset", 0))
    c = get_conn()
    total = c.execute("SELECT COUNT(*) FROM review_queue WHERE status=?", (status,)).fetchone()[0]
    items = c.execute("SELECT * FROM review_queue WHERE status=? ORDER BY confidence DESC LIMIT ? OFFSET ?",
                      (status, limit, offset)).fetchall()
    out = []
    for it in items:
        def rec(rid):
            r = c.execute("SELECT * FROM dept_records WHERE id=?", (rid,)).fetchone()
            return {"id": r["id"], "dept_code": r["dept_code"], "source_rec_id": r["source_rec_id"],
                    "biz_name": r["biz_name"], "address_raw": r["address_raw"],
                    "pincode": r["pincode"], "pan": r["pan"], "gstin": r["gstin"]} if r else {}
        out.append({
            "id": it["id"], "confidence": it["confidence"], "status": it["status"],
            "evidence": json.loads(it["evidence"] or "[]"),
            "created_at": it["created_at"], "resolved_at": it["resolved_at"],
            "rec_a": rec(it["rec_id_a"]), "rec_b": rec(it["rec_id_b"])
        })
    c.close()
    return jsonify({"total": total, "items": out})

@app.route("/api/review-queue/<item_id>/decide", methods=["POST"])
@require_role("admin", "reviewer")
def decide(item_id):
    body     = request.get_json()
    decision = body.get("decision")
    note     = body.get("reviewer_note")
    c  = get_conn()
    it = c.execute("SELECT * FROM review_queue WHERE id=?", (item_id,)).fetchone()
    if not it: return jsonify({"error": "Not found"}), 404
    if it["status"] != "PENDING": return jsonify({"error": "Already resolved"}), 400
    c.execute("UPDATE review_queue SET status=?,reviewer_note=?,resolved_at=? WHERE id=?",
              (decision, note, now(), item_id))
    c.execute("INSERT INTO reviewer_feedback VALUES(?,?,?,?,?,?,?)",
              (uid(), item_id, decision, it["confidence"], it["evidence"], note, now()))
    if decision == "CONFIRMED_MATCH":
        lr_a = c.execute("SELECT * FROM linkage_records WHERE dept_record_id=?", (it["rec_id_a"],)).fetchone()
        lr_b = c.execute("SELECT * FROM linkage_records WHERE dept_record_id=?", (it["rec_id_b"],)).fetchone()
        if lr_a and lr_b and lr_a["ubid"] != lr_b["ubid"]:
            old, new = lr_b["ubid"], lr_a["ubid"]
            c.execute("UPDATE linkage_records SET ubid=?,status='CONFIRMED' WHERE ubid=?", (new, old))
            c.execute("UPDATE activity_events SET ubid=? WHERE ubid=?", (new, old))
            ou = c.execute("SELECT * FROM ubids WHERE ubid=?", (old,)).fetchone()
            nu = c.execute("SELECT * FROM ubids WHERE ubid=?", (new,)).fetchone()
            if ou and nu:
                if not nu["anchor_pan"]   and ou["anchor_pan"]:
                    c.execute("UPDATE ubids SET anchor_pan=? WHERE ubid=?",   (ou["anchor_pan"],   new))
                if not nu["anchor_gstin"] and ou["anchor_gstin"]:
                    c.execute("UPDATE ubids SET anchor_gstin=? WHERE ubid=?", (ou["anchor_gstin"], new))
                c.execute("DELETE FROM ubids WHERE ubid=?", (old,))
    c.commit(); c.close()
    return jsonify({"message": f"Decision recorded: {decision}", "item_id": item_id, "decided_by": g.user_email})

# ── Unmatched events ───────────────────────────────────────────────────────
@app.route("/api/unmatched-events")
@require_auth
def unmatched():
    limit = int(request.args.get("limit", 30))
    c     = get_conn()
    total = c.execute("SELECT COUNT(*) FROM activity_events WHERE join_status='UNMATCHED'").fetchone()[0]
    rows  = c.execute("SELECT * FROM activity_events WHERE join_status='UNMATCHED' ORDER BY event_date DESC LIMIT ?",
                      (limit,)).fetchall()
    c.close()
    return jsonify({"count": total, "events": [{
        "id": e["id"], "dept_code": e["dept_code"], "source_rec_id": e["source_rec_id"],
        "event_type": e["event_type"], "event_date": e["event_date"],
        "event_detail": e["event_detail"], "ingested_at": e["ingested_at"]
    } for e in rows]})

# ── Match new business ─────────────────────────────────────────────────────
@app.route("/api/match-new", methods=["POST"])
@require_auth
def match_new():
    body     = request.get_json()
    biz_name = body.get("biz_name", "")
    address  = body.get("address", "")
    pincode  = body.get("pincode", "")
    pan      = body.get("pan", "")
    gstin    = body.get("gstin", "")
    phone    = body.get("phone", "")
    new_rec  = {
        "id": "NEW", "dept_code": "NEW", "biz_name": biz_name,
        "biz_name_norm": norm_name(biz_name), "address_raw": address,
        "address_norm": norm_address(address), "pincode": pincode,
        "pan":   pan.upper()   if pan   else None,
        "gstin": gstin.upper() if gstin else None,
        "phone": phone
    }
    c = get_conn()
    where = "WHERE 1=1"; params = []
    if pincode: where += " AND pincode=?"; params.append(pincode)
    rows = c.execute(f"SELECT * FROM dept_records {where} LIMIT 300", params).fetchall()
    if not rows and pincode:
        rows = c.execute("SELECT * FROM dept_records LIMIT 300").fetchall()
    candidates = []
    for r in rows:
        existing = {
            "id": r["id"], "dept_code": r["dept_code"],
            "biz_name": r["biz_name"], "biz_name_norm": r["biz_name_norm"],
            "address_raw": r["address_raw"], "address_norm": r["address_norm"],
            "pincode": r["pincode"], "pan": r["pan"],
            "gstin": r["gstin"], "phone": r["phone"]
        }
        conf, ev = score_pair(new_rec, existing)
        if conf >= 0.35:
            lr   = c.execute("SELECT ubid FROM linkage_records WHERE dept_record_id=?", (r["id"],)).fetchone()
            ubid = lr["ubid"] if lr else None
            ubid_info = None
            if ubid:
                u = c.execute("SELECT activity_status,canonical_name FROM ubids WHERE ubid=?", (ubid,)).fetchone()
                if u: ubid_info = {"status": u["activity_status"], "name": u["canonical_name"]}
            candidates.append({
                "dept_record_id": r["id"], "dept_code": r["dept_code"],
                "biz_name": r["biz_name"], "address_raw": r["address_raw"],
                "pincode": r["pincode"], "pan": r["pan"], "gstin": r["gstin"],
                "confidence": conf, "evidence": ev,
                "ubid": ubid, "ubid_info": ubid_info
            })
    candidates.sort(key=lambda x: x["confidence"], reverse=True)
    c.close()
    return jsonify({"input": body, "candidates": candidates[:10], "total_compared": len(rows)})

# ── Add new business ───────────────────────────────────────────────────────
@app.route("/api/add-business", methods=["POST"])
@require_role("admin", "reviewer")
def add_business():
    body     = request.get_json()
    biz_name = body.get("biz_name", "").strip()
    if not biz_name:
        return jsonify({"error": "biz_name required"}), 400
    rec_id    = str(uuid.uuid4())
    dept_code = body.get("dept_code", "MANUAL")
    src_id    = f"{dept_code}-MANUAL-{str(uuid.uuid4())[:8].upper()}"
    pan       = (body.get("pan")   or "").upper() or None
    gstin     = (body.get("gstin") or "").upper() or None
    c = get_conn()
    c.execute("INSERT INTO dept_records VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(
        rec_id, dept_code, src_id, biz_name, norm_name(biz_name),
        body.get("address", ""), norm_address(body.get("address", "")),
        body.get("pincode", ""), body.get("phone", "") or None,
        pan, gstin, body.get("owner_name", "") or None,
        body.get("sector", "") or None, body.get("reg_date", "") or None, now()))
    merge_ubid = body.get("merge_with_ubid")
    if merge_ubid:
        u = c.execute("SELECT * FROM ubids WHERE ubid=?", (merge_ubid,)).fetchone()
        if u:
            c.execute("INSERT INTO linkage_records VALUES(?,?,?,?,?,?,?)",(
                str(uuid.uuid4()), rec_id, merge_ubid,
                body.get("merge_confidence", 1.0), "CONFIRMED", "[]", now()))
            if pan and not u["anchor_pan"]:
                c.execute("UPDATE ubids SET anchor_pan=? WHERE ubid=?", (pan, merge_ubid))
            c.commit(); c.close()
            return jsonify({"message": "Record added and merged", "rec_id": rec_id, "ubid": merge_ubid})
    new_ubid = _make_ubid()
    c.execute("INSERT INTO ubids VALUES(?,?,?,?,?,?,?,?,?,?,?)",(
        new_ubid, pan, gstin, biz_name, body.get("pincode", ""),
        "UNKNOWN", 0.0, "{}", None, now(), now()))
    c.execute("INSERT INTO linkage_records VALUES(?,?,?,?,?,?,?)",(
        str(uuid.uuid4()), rec_id, new_ubid, 1.0, "AUTO_LINKED", "[]", now()))
    c.commit(); c.close()
    return jsonify({"message": "Record added with new UBID", "rec_id": rec_id, "ubid": new_ubid})

# ── Data Quality ───────────────────────────────────────────────────────────
@app.route("/api/data-quality")
@require_auth
def data_quality():
    c = get_conn()
    rows = c.execute("SELECT * FROM dept_records").fetchall()
    dept_scores = {}
    for r in rows:
        score = 0
        if r["pan"]:         score += 20
        if r["gstin"]:       score += 20
        if r["phone"]:       score += 15
        if r["address_raw"]: score += 20
        if r["owner_name"]:  score += 10
        if r["reg_date"]:    score += 15
        d = r["dept_code"]
        if d not in dept_scores: dept_scores[d] = {"total":0,"count":0,"missing_pan":0,"missing_gstin":0,"missing_phone":0,"missing_address":0}
        dept_scores[d]["total"]  += score
        dept_scores[d]["count"]  += 1
        if not r["pan"]:         dept_scores[d]["missing_pan"]     += 1
        if not r["gstin"]:       dept_scores[d]["missing_gstin"]   += 1
        if not r["phone"]:       dept_scores[d]["missing_phone"]   += 1
        if not r["address_raw"]: dept_scores[d]["missing_address"] += 1
    result = {}
    for dept, s in dept_scores.items():
        result[dept] = {
            "avg_score": round(s["total"] / s["count"], 1) if s["count"] else 0,
            "total_records": s["count"],
            "missing_pan": s["missing_pan"], "missing_gstin": s["missing_gstin"],
            "missing_phone": s["missing_phone"], "missing_address": s["missing_address"],
            "completeness_pct": round((s["total"] / (s["count"] * 100)) * 100, 1) if s["count"] else 0
        }
    all_scores = [r2["avg_score"] for r2 in result.values()]
    overall = round(sum(all_scores)/len(all_scores), 1) if all_scores else 0
    c.close()
    return jsonify({"by_department": result, "overall_avg": overall, "total_records": len(rows)})

# ── Conflicts ──────────────────────────────────────────────────────────────
@app.route("/api/conflicts")
@require_auth
def conflicts():
    c = get_conn()
    ubids = c.execute("SELECT ubid FROM ubids").fetchall()
    conflicts_list = []
    for (ubid,) in ubids:
        recs = c.execute("""SELECT dr.pan, dr.gstin, dr.biz_name, dr.dept_code, dr.source_rec_id
            FROM dept_records dr JOIN linkage_records lr ON lr.dept_record_id=dr.id
            WHERE lr.ubid=? AND (dr.pan IS NOT NULL OR dr.gstin IS NOT NULL)""", (ubid,)).fetchall()
        pans   = list(set(r["pan"]   for r in recs if r["pan"]))
        gstins = list(set(r["gstin"] for r in recs if r["gstin"]))
        if len(pans) > 1 or len(gstins) > 1:
            u = c.execute("SELECT canonical_name,pincode FROM ubids WHERE ubid=?", (ubid,)).fetchone()
            conflicts_list.append({
                "ubid": ubid,
                "canonical_name": u["canonical_name"] if u else "",
                "pincode": u["pincode"] if u else "",
                "conflicting_pans": pans, "conflicting_gstins": gstins,
                "records": [{"dept_code":r["dept_code"],"pan":r["pan"],"gstin":r["gstin"],"source_rec_id":r["source_rec_id"]} for r in recs],
                "severity": "HIGH" if len(pans) > 1 else "MEDIUM"
            })
    c.close()
    return jsonify({"count": len(conflicts_list), "conflicts": conflicts_list})

# ── Sector Analytics ───────────────────────────────────────────────────────
@app.route("/api/analytics/sector")
@require_auth
def sector_analytics():
    months  = int(request.args.get("months", 12))
    cutoff  = (datetime.date.today() - datetime.timedelta(days=months*30)).isoformat()
    c = get_conn()
    sectors = c.execute("SELECT DISTINCT sector FROM dept_records WHERE sector IS NOT NULL").fetchall()
    result  = []
    for (sector,) in sectors:
        ubids_in_sector = c.execute("""SELECT DISTINCT lr.ubid FROM dept_records dr
            JOIN linkage_records lr ON lr.dept_record_id=dr.id WHERE dr.sector=?""", (sector,)).fetchall()
        uids = [r[0] for r in ubids_in_sector]
        if not uids: continue
        placeholders = ",".join("?" * len(uids))
        active  = c.execute(f"SELECT COUNT(*) FROM ubids WHERE ubid IN ({placeholders}) AND activity_status='ACTIVE'",   uids).fetchone()[0]
        dormant = c.execute(f"SELECT COUNT(*) FROM ubids WHERE ubid IN ({placeholders}) AND activity_status='DORMANT'",  uids).fetchone()[0]
        closed  = c.execute(f"SELECT COUNT(*) FROM ubids WHERE ubid IN ({placeholders}) AND activity_status='CLOSED'",   uids).fetchone()[0]
        inspected = c.execute(f"""SELECT COUNT(DISTINCT ubid) FROM activity_events
            WHERE ubid IN ({placeholders}) AND event_type='inspection' AND event_date>=?""",
            uids + [cutoff]).fetchone()[0]
        no_insp = active - inspected if active > inspected else 0
        result.append({
            "sector": sector, "total": len(uids),
            "active": active, "dormant": dormant, "closed": closed,
            "inspected_recently": inspected, "active_no_inspection": no_insp
        })
    result.sort(key=lambda x: x["total"], reverse=True)
    c.close()
    return jsonify({"sectors": result, "months": months})

# ── Reviewer Stats ─────────────────────────────────────────────────────────
@app.route("/api/reviewer-stats")
@require_auth
def reviewer_stats():
    c = get_conn()
    total    = c.execute("SELECT COUNT(*) FROM review_queue").fetchone()[0]
    pending  = c.execute("SELECT COUNT(*) FROM review_queue WHERE status='PENDING'").fetchone()[0]
    matched  = c.execute("SELECT COUNT(*) FROM review_queue WHERE status='CONFIRMED_MATCH'").fetchone()[0]
    nonmatch = c.execute("SELECT COUNT(*) FROM review_queue WHERE status='CONFIRMED_NONMATCH'").fetchone()[0]
    feedback = c.execute("SELECT COUNT(*) FROM reviewer_feedback").fetchone()[0]
    avg_conf_match    = c.execute("SELECT AVG(confidence) FROM review_queue WHERE status='CONFIRMED_MATCH'").fetchone()[0] or 0
    avg_conf_nonmatch = c.execute("SELECT AVG(confidence) FROM review_queue WHERE status='CONFIRMED_NONMATCH'").fetchone()[0] or 0
    recent = c.execute("SELECT * FROM reviewer_feedback ORDER BY created_at DESC LIMIT 10").fetchall()
    c.close()
    return jsonify({
        "total_pairs": total, "pending": pending,
        "confirmed_match": matched, "confirmed_nonmatch": nonmatch,
        "total_feedback": feedback,
        "resolution_rate": round((matched+nonmatch)/total*100, 1) if total else 0,
        "match_rate": round(matched/(matched+nonmatch)*100, 1) if (matched+nonmatch) else 0,
        "avg_confidence_match":    round(avg_conf_match, 3),
        "avg_confidence_nonmatch": round(avg_conf_nonmatch, 3),
        "recent_decisions": [{"decision":r["decision"],"confidence":r["confidence_at_review"],"created_at":r["created_at"]} for r in recent]
    })

# ── Duplicates ─────────────────────────────────────────────────────────────
@app.route("/api/duplicates")
@require_auth
def duplicates():
    c = get_conn()
    rows = c.execute("SELECT * FROM dept_records").fetchall()
    by_dept = defaultdict(list)
    for r in rows: by_dept[r["dept_code"]].append(r)
    dups = []
    for dept, recs in by_dept.items():
        seen = set()
        for i in range(len(recs)):
            for j in range(i+1, min(i+50, len(recs))):
                ra, rb = dict(recs[i]), dict(recs[j])
                key = tuple(sorted([ra["id"], rb["id"]]))
                if key in seen: continue
                seen.add(key)
                ra["biz_name_norm"] = norm_name(ra["biz_name"])
                rb["biz_name_norm"] = norm_name(rb["biz_name"])
                ra["address_norm"]  = norm_address(ra["address_raw"] or "")
                rb["address_norm"]  = norm_address(rb["address_raw"] or "")
                conf, ev = score_pair(ra, rb)
                if conf >= 0.60:
                    dups.append({"dept_code":dept,"rec_a":{"id":ra["id"],"biz_name":ra["biz_name"],"source_rec_id":ra["source_rec_id"],"pan":ra["pan"]},"rec_b":{"id":rb["id"],"biz_name":rb["biz_name"],"source_rec_id":rb["source_rec_id"],"pan":rb["pan"]},"confidence":conf,"evidence":ev})
    dups.sort(key=lambda x: x["confidence"], reverse=True)
    c.close()
    return jsonify({"count": len(dups), "duplicates": dups[:30]})

# ── Activity Trend ─────────────────────────────────────────────────────────
@app.route("/api/ubids/<ubid_id>/trend")
@require_auth
def activity_trend(ubid_id):
    c = get_conn()
    rows = c.execute("SELECT event_type, event_date FROM activity_events WHERE ubid=? ORDER BY event_date", (ubid_id,)).fetchall()
    monthly = defaultdict(lambda: defaultdict(int))
    for r in rows:
        try:
            d = datetime.date.fromisoformat(r["event_date"])
            key = f"{d.year}-{d.month:02d}"
            monthly[key][r["event_type"]] += 1
            monthly[key]["total"] += 1
        except: pass
    c.close()
    return jsonify({"ubid": ubid_id, "monthly": dict(sorted(monthly.items())[-12:])})

# ── Export CSVs ────────────────────────────────────────────────────────────
@app.route("/api/export/no-inspection-csv")
@require_auth
def export_csv():
    import csv, io
    pincode = request.args.get("pincode")
    months  = int(request.args.get("months", 18))
    cutoff  = (datetime.date.today() - datetime.timedelta(days=months*30)).isoformat()
    c = get_conn()
    inspected = {r[0] for r in c.execute(
        "SELECT DISTINCT ubid FROM activity_events WHERE event_type='inspection' AND event_date>=? AND ubid IS NOT NULL",
        (cutoff,)).fetchall()}
    where = "WHERE activity_status='ACTIVE'"; params = []
    if pincode: where += " AND pincode=?"; params.append(pincode)
    rows = c.execute(f"SELECT * FROM ubids {where}", params).fetchall()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["UBID","Business Name","Pincode","PAN","GSTIN","Last Event Date","Activity Score","Dept Count","Sectors","Exported At"])
    for u in rows:
        if u["ubid"] in inspected: continue
        dc   = c.execute("SELECT COUNT(*) FROM linkage_records WHERE ubid=?", (u["ubid"],)).fetchone()[0]
        secs = c.execute("SELECT DISTINCT dr.sector FROM dept_records dr JOIN linkage_records lr ON lr.dept_record_id=dr.id WHERE lr.ubid=?", (u["ubid"],)).fetchall()
        writer.writerow([u["ubid"], u["canonical_name"], u["pincode"], u["anchor_pan"] or "", u["anchor_gstin"] or "",
            u["last_event_date"] or "", u["activity_score"], dc,
            "|".join(s[0] for s in secs if s[0]), datetime.datetime.utcnow().isoformat()])
    c.close()
    from flask import Response
    return Response(output.getvalue(), mimetype="text/csv",
        headers={"Content-Disposition": f"attachment;filename=ubid_no_inspection_{datetime.date.today()}.csv"})

@app.route("/api/export/all-ubids-csv")
@require_auth
def export_all_csv():
    import csv, io
    c = get_conn()
    rows = c.execute("SELECT * FROM ubids ORDER BY activity_status, canonical_name").fetchall()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["UBID","Business Name","Pincode","PAN","GSTIN","Status","Score","Last Event","Created At","Updated At"])
    for u in rows:
        writer.writerow([u["ubid"], u["canonical_name"], u["pincode"],
            u["anchor_pan"] or "", u["anchor_gstin"] or "",
            u["activity_status"], u["activity_score"],
            u["last_event_date"] or "", u["created_at"], u["updated_at"]])
    c.close()
    from flask import Response
    return Response(output.getvalue(), mimetype="text/csv",
        headers={"Content-Disposition": f"attachment;filename=all_ubids_{datetime.date.today()}.csv"})

# ── Entry point ────────────────────────────────────────────────────────────
if __name__ == "__main__":
    init_db()
    init_auth_db()
    app.run(host="0.0.0.0", port=8000, debug=False)
