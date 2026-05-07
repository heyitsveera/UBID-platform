import re, unicodedata
_WS=re.compile(r'\s+'); _NW=re.compile(r'[^\w\s]')
_LEGAL=[("private limited","pvt ltd"),("pvt. ltd.","pvt ltd"),("pvt ltd.","pvt ltd"),("limited","ltd"),
    (" & ","and"),("m/s.",""),("m/s",""),("the ",""),("sri ",""),("shri ",""),
    ("entp","enterprises"),("mfg","manufacturing")]
_ADDR=[("road","rd"),("street","st"),("nagar","ngr"),("industrial","indl"),
    ("bangalore","bengaluru"),("no.",""),("#","")]
def _asc(s): return unicodedata.normalize("NFKD",s).encode("ascii","ignore").decode()
def norm_name(s):
    if not s: return ""
    s=_asc(s.lower())
    for o,n in _LEGAL: s=s.replace(o,n)
    return _WS.sub(" ",_NW.sub(" ",s)).strip()
def norm_address(s):
    if not s: return ""
    s=_asc(s.lower())
    for o,n in _ADDR: s=s.replace(o,n)
    s=re.sub(r'\b\d{6}\b',"",s)
    return _WS.sub(" ",_NW.sub(" ",s)).strip()
