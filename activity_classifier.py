import math, datetime
from collections import defaultdict
from config import ACTIVE_WINDOW_DAYS, DORMANT_WINDOW_DAYS, ACTIVITY_WEIGHTS

TODAY=datetime.date.today()
HALF_LIFE=120.0

def _age(d):
    try: return (TODAY-datetime.date.fromisoformat(d)).days
    except: return 9999

def classify_ubid(events):
    if not events:
        return {"status":"UNKNOWN","score":0.0,"last_event_date":None,
            "explanation":"No events found.","evidence_timeline":[]}
    evs=sorted(events,key=lambda e:e["event_date"],reverse=True)
    last=evs[0]["event_date"]; last_age=_age(last)
    score=0.0; closure=False; timeline=[]
    for e in evs:
        bw=ACTIVITY_WEIGHTS.get(e["event_type"],0.3)
        age=_age(e["event_date"]); decay=math.exp(-age/HALF_LIFE)
        contrib=bw*decay
        if e["event_type"]=="closure": closure=True
        score+=contrib
        timeline.append({"date":e["event_date"],"event_type":e["event_type"],
            "dept_code":e.get("dept_code","?"),"age_days":age,
            "base_weight":bw,"decay":round(decay,4),"contribution":round(contrib,4)})
    score=round(min(10.0,max(0.0,score)),4)
    if closure:
        st="CLOSED"; exp=f"Explicit closure event. Last event {last_age}d ago. Score:{score}"
    elif last_age<=ACTIVE_WINDOW_DAYS:
        st="ACTIVE"; exp=f"Last event {last_age}d ago (within {ACTIVE_WINDOW_DAYS}d window). {len(events)} events. Score:{score}"
    elif last_age<=DORMANT_WINDOW_DAYS:
        st="DORMANT"; exp=f"Last event {last_age}d ago (dormant window). Score:{score}"
    else:
        st="CLOSED"; exp=f"No events in {DORMANT_WINDOW_DAYS}d. Last: {last_age}d ago. Score:{score}"
    return {"status":st,"score":score,"last_event_date":last,
        "explanation":exp,"evidence_timeline":timeline[:20]}

def classify_all(ubid_events):
    results={}; sc=defaultdict(int)
    for ubid,evs in ubid_events.items():
        r=classify_ubid(evs); results[ubid]=r; sc[r["status"]]+=1
    return results
