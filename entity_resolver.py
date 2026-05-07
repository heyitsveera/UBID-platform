# entity_resolver.py — Record linkage engine using stdlib only
import re, math, json, uuid, unicodedata
from collections import defaultdict
from config import (AUTO_LINK_THRESHOLD, REVIEW_THRESHOLD, W_NAME, W_ADDRESS,
    W_PHONE, W_PINCODE, PAN_MATCH_SCORE, GSTIN_MATCH_SCORE, ID_CONFLICT_PENALTY)

# ── Text normalisation ────────────────────────────────────────────────────
_LEGAL = [("private limited","pvt ltd"),("pvt. ltd.","pvt ltd"),("pvt ltd.","pvt ltd"),
    ("limited","ltd"),(" & ","and"),("m/s",""),("m/s.",""),("the ",""),("sri ",""),
    ("shri ",""),("entp","enterprises"),("ind ","industries "),("mfg","manufacturing")]
_ADDR  = [("road","rd"),("street","st"),("nagar","ngr"),("industrial","indl"),
    ("bengaluru","bengaluru"),("bangalore","bengaluru"),("no.",""),("#","")]
_WS    = re.compile(r'\s+')
_NONW  = re.compile(r'[^\w\s]')

def _asc(s):
    return unicodedata.normalize("NFKD",s).encode("ascii","ignore").decode()

def norm_name(s):
    if not s: return ""
    s=_asc(s.lower())
    for old,new in _LEGAL: s=s.replace(old,new)
    s=_NONW.sub(" ",s); s=_WS.sub(" ",s).strip()
    return s

def norm_address(s):
    if not s: return ""
    s=_asc(s.lower())
    for old,new in _ADDR: s=s.replace(old,new)
    s=re.sub(r'\b\d{6}\b',"",s); s=_NONW.sub(" ",s); s=_WS.sub(" ",s).strip()
    return s

# ── Similarity functions (stdlib only) ───────────────────────────────────
def _ngrams(s,n=2):
    return set(s[i:i+n] for i in range(max(0,len(s)-n+1)))

def _jaccard(a,b,n=2):
    if not a or not b: return 0.0
    sa,sb=_ngrams(a,n),_ngrams(b,n)
    u=sa|sb
    return len(sa&sb)/len(u) if u else 0.0

def _token_sort(a,b):
    if not a or not b: return 0.0
    ta=sorted(a.split()); tb=sorted(b.split())
    return _jaccard(" ".join(ta)," ".join(tb))

def _token_set(a,b):
    if not a or not b: return 0.0
    ta=set(a.split()); tb=set(b.split())
    common=ta&tb
    ra=sorted(ta-common); rb=sorted(tb-common)
    s1=" ".join(sorted(common))
    s2=s1+" "+" ".join(ra); s3=s1+" "+" ".join(rb)
    return max(_jaccard(s1.strip(),s2.strip()),_jaccard(s1.strip(),s3.strip()),_jaccard(s2.strip(),s3.strip()))

def name_sim(a,b):
    if not a or not b: return 0.0
    return max(_token_sort(a,b),_token_set(a,b),_jaccard(a,b,2))

def addr_sim(a,b): return _token_set(a,b) if (a and b) else 0.0

def phone_match(a,b):
    if not a or not b: return 0.0
    da="".join(c for c in str(a) if c.isdigit())[-10:]
    db="".join(c for c in str(b) if c.isdigit())[-10:]
    return 1.0 if da==db else 0.0

# ── Pair scorer ────────────────────────────────────────────────────────────
def score_pair(ra,rb):
    ev=[]
    pa,pb=ra.get("pan"),rb.get("pan")
    ga,gb=ra.get("gstin"),rb.get("gstin")
    if pa and pb:
        if pa==pb:
            ev.append({"feature":"PAN_EXACT","value":1.0,"contribution":PAN_MATCH_SCORE})
            return PAN_MATCH_SCORE,ev
        ev.append({"feature":"PAN_CONFLICT","value":0.0,"contribution":-ID_CONFLICT_PENALTY})
        return 0.0,ev
    if ga and gb:
        if ga==gb:
            ev.append({"feature":"GSTIN_EXACT","value":1.0,"contribution":GSTIN_MATCH_SCORE})
            return GSTIN_MATCH_SCORE,ev
        ev.append({"feature":"GSTIN_CONFLICT","value":0.0,"contribution":-ID_CONFLICT_PENALTY})
        return 0.0,ev
    pid_bonus=0.05 if (pa and not pb) or (not pa and pb) else 0.0
    if pid_bonus: ev.append({"feature":"PAN_PARTIAL","value":0.5,"contribution":0.05})
    na=ra.get("biz_name_norm") or norm_name(ra.get("biz_name",""))
    nb=rb.get("biz_name_norm") or norm_name(rb.get("biz_name",""))
    aa=ra.get("address_norm") or norm_address(ra.get("address_raw",""))
    ab=rb.get("address_norm") or norm_address(rb.get("address_raw",""))
    ns=name_sim(na,nb); as_=addr_sim(aa,ab)
    ps=phone_match(ra.get("phone"),rb.get("phone"))
    pcs=1.0 if ra.get("pincode")==rb.get("pincode") else 0.0
    if not ra.get("phone") and not rb.get("phone"):
        wn=W_NAME+W_PHONE*0.6; wa=W_ADDRESS+W_PHONE*0.4; wp=0.0
    else:
        wn,wa,wp=W_NAME,W_ADDRESS,W_PHONE
    nc=ns*wn; ac=as_*wa; pc=ps*wp; pcc=pcs*W_PINCODE
    ev+=[{"feature":"NAME_SIM","value":round(ns,3),"contribution":round(nc,3)},
         {"feature":"ADDR_SIM","value":round(as_,3),"contribution":round(ac,3)},
         {"feature":"PHONE","value":round(ps,3),"contribution":round(pc,3)},
         {"feature":"PINCODE","value":round(pcs,3),"contribution":round(pcc,3)}]
    total=min(1.0,max(0.0,nc+ac+pc+pcc+pid_bonus))
    return round(total,4),ev

# ── Blocking ───────────────────────────────────────────────────────────────
def build_blocks(records):
    blocks=defaultdict(list)
    for r in records:
        nn=r.get("biz_name_norm") or norm_name(r.get("biz_name",""))
        an=r.get("address_norm") or norm_address(r.get("address_raw",""))
        r["biz_name_norm"]=nn; r["address_norm"]=an
        alpha=re.sub(r'[^a-z]',"",nn)
        for ln in (3,4):
            pfx=alpha[:ln].ljust(ln,"_")
            blocks[f"{r.get('pincode','X')}|{pfx}"].append(r)
        if r.get("pan"):   blocks[f"PAN|{r['pan']}"].append(r)
        if r.get("gstin"): blocks[f"GSTIN|{r['gstin']}"].append(r)
    return blocks

# ── Union-Find ─────────────────────────────────────────────────────────────
class UF:
    def __init__(self): self._p={}; self._rk={}
    def find(self,x):
        self._p.setdefault(x,x); self._rk.setdefault(x,0)
        if self._p[x]!=x: self._p[x]=self.find(self._p[x])
        return self._p[x]
    def union(self,x,y):
        rx,ry=self.find(x),self.find(y)
        if rx==ry: return
        if self._rk[rx]<self._rk[ry]: rx,ry=ry,rx
        self._p[ry]=rx
        if self._rk[rx]==self._rk[ry]: self._rk[rx]+=1
    def components(self,nodes):
        out=defaultdict(list)
        for n in nodes: out[self.find(n)].append(n)
        return dict(out)

def _make_ubid(): raw=uuid.uuid4().hex[:12].upper(); return f"KA-{raw[:4]}-{raw[4:8]}-{raw[8:12]}"

# ── Main resolve ───────────────────────────────────────────────────────────
def resolve(records):
    blocks=build_blocks(records); rec_by_id={r["id"]:r for r in records}
    uf=UF(); [uf.find(r["id"]) for r in records]
    auto=[]; review=[]; seen=set(); n_cmp=0
    for bk,brecs in blocks.items():
        uniq={r["id"]:r for r in brecs}
        ulist=list(uniq.values())
        for i in range(len(ulist)):
            for j in range(i+1,len(ulist)):
                ra,rb=ulist[i],ulist[j]
                key=tuple(sorted([ra["id"],rb["id"]]))
                if key in seen: continue
                seen.add(key); n_cmp+=1
                conf,ev=score_pair(ra,rb)
                info={"rec_id_a":ra["id"],"rec_id_b":rb["id"],
                    "dept_a":ra["dept_code"],"dept_b":rb["dept_code"],
                    "name_a":ra["biz_name"],"name_b":rb["biz_name"],
                    "confidence":conf,"evidence":ev}
                if conf>=AUTO_LINK_THRESHOLD: auto.append(info); uf.union(ra["id"],rb["id"])
                elif conf>=REVIEW_THRESHOLD:  review.append(info)
    comps=uf.components([r["id"] for r in records])
    ua={}; anchors={}
    for root,mids in comps.items():
        ubid=_make_ubid(); members=[rec_by_id[m] for m in mids]
        pan=next((m["pan"] for m in members if m.get("pan")),None)
        gstin=next((m["gstin"] for m in members if m.get("gstin")),None)
        nc=defaultdict(int)
        for m in members: nc[m["biz_name"]]+=1
        canonical=max(nc,key=nc.get) if nc else ""
        anchors[ubid]={"pan":pan,"gstin":gstin,"canonical_name":canonical,"pincode":members[0].get("pincode")}
        for mid in mids: ua[mid]=ubid
    return {"ubid_assignments":ua,"ubid_anchors":anchors,"auto_linked_pairs":auto,"review_pairs":review,
        "stats":{"input_records":len(records),"output_ubids":len(anchors),"pairs_compared":n_cmp,
            "auto_linked":len(auto),"sent_to_review":len(review),"kept_separate":n_cmp-len(auto)-len(review)}}
