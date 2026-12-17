# -*- coding: utf-8 -*-
"""
مولّد كشف المتغيرات الشهرية وقائمة توزيع المواد الغذائية
---------------------------------------------------------
تطبيق محلي يعمل على الحاسوب ويُفتح من المتصفح:
  1) ارفع ملف CSV للشهر السابق وملف CSV للشهر الحالي.
  2) تتم المطابقة برقم البطاقة الجديدة والتصنيف تلقائياً.
  3) يولَّد ملفا PDF (كشف المتغيرات + قائمة التوزيع) A4 عمودي RTL.

التشغيل:
  pip install playwright
  python -m playwright install chromium
  python app.py            ← يفتح المتصفح تلقائياً على http://127.0.0.1:8765

أعمدة CSV المطلوبة (الصف الأول عناوين، الترتيب غير مهم):
  البطاقة الجديدة | البطاقة القديمة (اختياري) | الاسم | الكلي (اختياري) | مستحق | محجوب (اختياري)
"""
import base64, csv, io, json, os, re, sys, threading, time, unicodedata, webbrowser, html as H
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, quote

PORT = int(os.environ.get("PORT", "8765"))
BASE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(BASE, "المخرجات")
os.makedirs(OUT, exist_ok=True)

# ============================================================
#  أدوات النص العربي
# ============================================================
_AR_DIG = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_HIDDEN = re.compile(r"[​-‏‪-‮⁦-⁩﻿]")

def clean_ar(s):
    """تنظيف آمن: لا يغيّر الحروف؛ يزيل المحارف الخفية والتطويل ويوحّد المسافات."""
    s = unicodedata.normalize("NFC", str(s or ""))
    s = _HIDDEN.sub("", s).replace("ـ", "")
    return re.sub(r"\s+", " ", s).strip()

def clean_card(s):
    return re.sub(r"\D", "", str(s or "").translate(_AR_DIG))

def to_num(s):
    s = str(s or "").translate(_AR_DIG).strip().replace(",", "")
    if s == "":
        return None
    try:
        v = float(s)
        return int(v) if v == int(v) else v
    except ValueError:
        return "ERR"

def ar_key(s):
    s = clean_ar(s)
    s = re.sub(r"[ً-ٰٟ]", "", s)
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ٱ", "ا"), ("ء", "ا"), ("ى", "ي"), ("ئ", "ي"), ("ة", "ه"), ("ؤ", "و")):
        s = s.replace(a, b)
    return s

def E(s):
    return H.escape(str(s if s is not None else ""), quote=True)

def fmt(x):
    return f"{x:,}" if isinstance(x, (int, float)) else str(x)

def sg(x):
    return f"+{fmt(x)}" if x > 0 else (f"−{fmt(-x)}" if x < 0 else "0")

def N(x):
    """رقم معزول الاتجاه، لا يلتف ولا تنقلب إشارته."""
    return f'<span class="n">{E(x)}</span>'

# ============================================================
#  قراءة CSV
# ============================================================
def decode_bytes(b):
    for enc in ("utf-8-sig", "cp1256", "utf-16"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", errors="replace")

def parse_csv(raw: bytes, label: str):
    text = decode_bytes(raw)
    lines = [l for l in text.splitlines() if l.strip()]
    if not lines:
        raise ValueError(f"ملف {label} فارغ.")
    first = lines[0]
    delim = max(("\t", ";", ","), key=lambda d: first.count(d))
    rows = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=delim))
    hdr = [ar_key(h).replace(" ", "").lower() for h in rows[0]]

    def find(pred):
        for i, h in enumerate(hdr):
            if pred(h):
                return i
        return -1
    ix = {
        "old": find(lambda h: "قديم" in h or h == "old"),
        "card": find(lambda h: "جديد" in h or ("بطاقه" in h and "قديم" not in h) or h in ("card", "new")),
        "name": find(lambda h: "اسم" in h or h == "name"),
        "tot": find(lambda h: "كلي" in h or h == "total"),
        "ent": find(lambda h: "مستحق" in h or h == "ent"),
        "blk": find(lambda h: "محجوب" in h or h == "blk"),
    }
    missing = [n for k, n in (("card", "البطاقة الجديدة"), ("name", "الاسم"), ("ent", "مستحق")) if ix[k] < 0]
    if missing:
        raise ValueError(f"ملف {label}: لم أجد الأعمدة: {'، '.join(missing)}. العناوين الموجودة: {' | '.join(rows[0])}")
    out = []
    get = lambda r, k: (r[ix[k]] if 0 <= ix[k] < len(r) else "")
    for r in rows[1:]:
        card = clean_card(get(r, "card"))
        if not card:
            continue
        ent = to_num(get(r, "ent"))
        blk = to_num(get(r, "blk")) if ix["blk"] >= 0 else 0
        tot = to_num(get(r, "tot")) if ix["tot"] >= 0 else None
        ent = 0 if ent is None else ent
        blk = 0 if blk is None else blk
        if tot is None and "ERR" not in (ent, blk):
            tot = ent + blk
        out.append({"card": card, "old": clean_card(get(r, "old")), "name": clean_ar(get(r, "name")),
                    "v": [tot, ent, blk]})
    return out

# ============================================================
#  المقارنة والتصنيف (القواعد المتفق عليها)
# ============================================================
CATS = {"new": "جديدة", "rem": "محذوفة", "inc": "زيادة", "dec": "نقصان", "chg": "تغيير بيانات", "same": "بدون تغيير"}

def analyze(prev, cur):
    review_extra = []
    def index(lst, label):
        m = {}
        for r in lst:
            if r["card"] in m:
                review_extra.append((r["card"], f"رقم بطاقة مكرر في ملف {label}"))
            else:
                m[r["card"]] = r
        return m
    P, C = index(prev, "السابق"), index(cur, "الحالي")
    recs = []
    for card in set(P) | set(C):
        p, c = P.get(card), C.get(card)
        o = {"card": card, "p": p["v"] if p else None, "c": c["v"] if c else None,
             "name": (c or p)["name"], "nameP": "", "old": (c or p)["old"], "oldP": "", "review": [], "d": None}
        if p and c:
            if clean_ar(p["name"]) != clean_ar(c["name"]):
                o["nameP"] = p["name"]
            if p["old"] and c["old"] and p["old"] != c["old"]:
                o["oldP"] = p["old"]
        for lab, v in (("السابق", o["p"]), ("الحالي", o["c"])):
            if not v:
                continue
            if "ERR" in v:
                o["review"].append(f"قيمة غير رقمية في {lab}")
            elif v[0] != v[1] + v[2]:
                o["review"].append(f"في {lab}: الكلي {v[0]} ≠ مستحق {v[1]} + محجوب {v[2]}")
        if not o["name"]:
            o["review"].append("الاسم فارغ")
        ok = lambda v: v and "ERR" not in v
        if not p:
            o["cat"] = "new"
        elif not c:
            o["cat"] = "rem"
        elif ok(o["p"]) and ok(o["c"]):
            o["d"] = [o["c"][i] - o["p"][i] for i in range(3)]
            de = o["d"][1]
            o["cat"] = "inc" if de > 0 else "dec" if de < 0 else (
                "chg" if (o["nameP"] or o["oldP"] or o["d"][0] or o["d"][2]) else "same")
        else:
            o["cat"] = "same"
        o["blk"] = None
        if ok(o["c"]) and o["c"][2] > 0:
            o["blk"] = "كلي" if o["c"][1] == 0 else "جزئي"
        recs.append(o)
    for card, msg in review_extra:
        for o in recs:
            if o["card"] == card:
                o["review"].append(msg)
    recs.sort(key=lambda o: (ar_key(o["name"]), o["card"].zfill(12)))
    prv = [o for o in recs if o["p"]]
    cr = [o for o in recs if o["c"]]
    s = lambda lst, k, i: sum(o[k][i] for o in lst if o[k] and isinstance(o[k][i], (int, float)))
    T = dict(pt=s(prv, "p", 0), pe=s(prv, "p", 1), pb=s(prv, "p", 2), ct=s(cr, "c", 0), ce=s(cr, "c", 1), cb=s(cr, "c", 2))
    by = lambda k: [o for o in recs if o["cat"] == k]
    return dict(recs=recs, prev=prv, cur=cr, T=T, new=by("new"), rem=by("rem"), inc=by("inc"), dec=by("dec"),
                chg=by("chg"), blocked=[o for o in cr if o["blk"]], review=[o for o in recs if o["review"]])

# ============================================================
#  التصميم (A4 عمودي – RTL) — نفس تصميم الملفين المعتمدين
# ============================================================
PAGE_CSS = r"""/* ============ صفحات A4 (معاينة = طباعة) ============ */
.pages{display:flex;flex-direction:column;align-items:center;gap:16px;transform-origin:top center}
.page{width:210mm;height:297mm;background:#fff;box-shadow:0 2px 10px rgba(20,30,60,.18);position:relative;overflow:hidden;
  padding:7mm 9mm 0 9mm;display:flex;flex-direction:column;color:#111;font-family:'Cairo','Tahoma','Arial',sans-serif}
.page.over{outline:3px solid #E0453A}
.pbody{flex:1;min-height:0}
.pfoot{height:9mm;flex:none;display:flex;justify-content:space-between;align-items:center;border-top:0.6pt solid #9AA6BF;font-size:calc(8.5pt + var(--fs)*.4);color:#334;margin-top:1mm}
.pfoot .a{color:var(--navy);font-weight:700}
.phead{display:flex;justify-content:space-between;align-items:center;border-bottom:1pt solid var(--navy);padding-bottom:1.5mm;margin-bottom:3mm;font-size:calc(9pt + var(--fs)*.4)}
.phead b{color:var(--navy)}

/* كشف المتغيرات – الصفحة الأولى */
.vhdr{display:grid;grid-template-columns:1fr auto 1fr;align-items:center;gap:4mm;border-bottom:1.2pt solid var(--navy);padding-bottom:2.5mm}
.vhdr .r{font-size:calc(9.5pt + var(--fs)*.4);line-height:1.7}
.vhdr .r b{color:var(--navy)}
.vhdr .t{text-align:center;font-weight:800;font-size:calc(19pt + var(--fs)*.6);color:var(--navy2);line-height:1.3}
.vhdr .l{font-size:calc(9.5pt + var(--fs)*.4);line-height:1.7;text-align:left}
.pill{display:inline-block;border-radius:20px;padding:0 3mm;font-weight:700;font-size:calc(9pt + var(--fs)*.4)}
.abar{display:grid;grid-template-columns:repeat(5,auto);justify-content:space-between;gap:3mm;background:var(--bluebg);border:0.6pt solid #B8C8EE;border-radius:3mm;padding:2.2mm 4mm;margin:3mm 0;font-size:calc(10pt + var(--fs)*.4)}
.abar span{color:var(--ui-muted)}.abar b{color:var(--navy2)}
.sec{display:inline-block;background:var(--navy2);color:#fff;font-weight:700;padding:1.2mm 5mm;border-radius:2.5mm 2.5mm 0 0;font-size:calc(11pt + var(--fs)*.5);margin-top:2.5mm}
table.st{width:100%;border-collapse:collapse;font-size:calc(10.5pt + var(--fs)*.5)}
table.st th{color:#fff;padding:1.6mm;font-weight:700}
table.st td{padding:1.4mm 2mm;border-bottom:0.6pt solid #E3E7EF;text-align:center}
table.st td.lb{text-align:right;font-weight:700}
.vc{display:inline-block;min-width:15mm;border-radius:2mm;padding:.5mm 2mm;font-weight:700;border:0.6pt solid}
.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:2.5mm;margin-top:2mm}
.card{border:0.8pt solid;border-radius:3mm;padding:2mm;text-align:center}
.card .cl{font-size:calc(9pt + var(--fs)*.4);font-weight:700}
.card .cn{font-size:calc(19pt + var(--fs)*.6);font-weight:800;line-height:1.25}
.card .cs{font-size:calc(8.5pt + var(--fs)*.4);color:#444}
table.ra{width:100%;border-collapse:collapse;font-size:calc(10pt + var(--fs)*.5);margin-top:0}
table.ra th{background:var(--green);color:#fff;padding:1.4mm;font-weight:700}
table.ra td{padding:1.3mm 2mm;border-bottom:0.6pt solid #DDE8E0;text-align:center}
table.ra td:first-child{text-align:right;font-weight:700}
.note{border:0.8pt solid #E6A79F;background:#FFF5F3;border-radius:3mm;padding:2mm 3mm;margin-top:3mm;font-size:calc(9.5pt + var(--fs)*.4);line-height:1.7;color:#5A1D17}

/* جداول الأقسام */
.shead{display:flex;justify-content:space-between;align-items:center;border:0.6pt solid #C9D3E6;background:#F5F8FD;border-radius:3mm;padding:2mm 3mm;margin-bottom:2.5mm}
.shead .h{font-weight:800;color:var(--navy2);font-size:calc(12pt + var(--fs)*.5)}
.shead .c{border:0.6pt solid #AAB;border-radius:10mm;padding:0 3mm;font-size:calc(9pt + var(--fs)*.4);background:#fff}
table.sx{width:100%;border-collapse:collapse;table-layout:fixed}
table.sx th{background:var(--navy);color:#fff;font-weight:700;padding:1.3mm .5mm;font-size:calc(9.5pt + var(--fs)*.5);border:0.5pt solid #fff;line-height:1.25}
table.sx td{border:0.5pt solid #D3D9E5;padding:1.2mm 1mm;text-align:center;font-size:calc(10.5pt + var(--fs)*.6);line-height:1.3;word-break:keep-all;overflow-wrap:normal}
table.sx td.nm{text-align:right;font-weight:700;font-size:calc(11pt + var(--fs)*.6)}
table.sx td.mn{font-family:'DejaVu Sans Mono','Consolas',monospace;font-weight:700;font-size:calc(10pt + var(--fs)*.5)}
table.sx tr:nth-child(even) td{background:#F8FAFD}
table.sx td.nt{font-size:calc(9pt + var(--fs)*.4);text-align:right;color:#333}
.dl{display:inline-block;border-radius:2mm;padding:0 1.5mm;font-weight:700}
.dl.up{background:var(--greenbg);color:var(--green)}.dl.dn{background:var(--redbg);color:var(--red)}.dl.z{background:var(--graybg);color:var(--gray)}

/* قائمة التوزيع */
.tbar{background:var(--khaki2);text-align:center;font-weight:800;font-size:calc(14pt + var(--fs)*.5);padding:1.2mm;border:0.6pt solid var(--navy)}
.info{text-align:center;font-weight:700;font-size:calc(10pt + var(--fs)*.4);padding:1.2mm 0}
.sum{display:grid;grid-template-columns:repeat(4,1fr);margin-bottom:1.6mm;border:0.6pt solid var(--navy)}
.sum .l{color:#fff;text-align:center;font-weight:700;font-size:calc(9pt + var(--fs)*.4);padding:.6mm}
.sum .v{text-align:center;font-weight:800;font-size:calc(13pt + var(--fs)*.5)}
table.d{width:100%;border-collapse:collapse;table-layout:fixed}
table.d th{background:var(--khaki);border:0.6pt solid var(--navy);font-size:calc(10pt + var(--fs)*.4);font-weight:800;padding:.8mm .3mm;text-align:center;height:9mm;line-height:1.2}
table.d td{border:0.6pt solid var(--navy);padding:0 1.2mm;text-align:center;vertical-align:middle}
table.d td.t{font-weight:700;font-size:calc(12.5pt + var(--fs)*.6)}
table.d td.c{background:var(--cream);color:var(--brown);font-size:calc(13pt + var(--fs)*.6);font-weight:600}
table.d td.nm{text-align:right;font-weight:800;font-size:calc(13pt + var(--fs)*.6);line-height:1.15;word-break:keep-all;overflow-wrap:normal}
table.d td.e{background:var(--greenbg);color:var(--green);font-weight:800;font-size:calc(16pt + var(--fs)*.6)}
table.d tr.bk td.e{background:var(--redbg);color:var(--red)}
/* أسرة محجوبة بالكامل (مستحق = 0 والمحجوب > 0): تظليل كل خانات السطر بلون المحجوب */
tr.fb td{background:var(--redbg) !important;color:var(--red) !important}
tr.fb td .dl,tr.fb td b,tr.fb td div{color:var(--red) !important;background:transparent !important}

table.d td.x{color:#888}
table.d td.nt{font-weight:700;color:var(--red);font-size:calc(10pt + var(--fs)*.4)}
table.d tr.tot td{background:#F1EFE2;font-weight:800;font-size:calc(10.5pt + var(--fs)*.4)}

"""

EXTRA_CSS = r"""
:root{--navy:#1F3A6E;--navy2:#16305C;--khaki:#CFC8A0;--khaki2:#C4BC92;--cream:#FFF7D6;--brown:#8A4B00;
--green:#1B7A3E;--greenbg:#E8F6EC;--red:#B02A2A;--redbg:#FBE4E1;--blue:#2F5DD0;--bluebg:#E9F0FF;
--orange:#C26A00;--orangebg:#FFF1DE;--gray:#6B7280;--graybg:#F3F4F6;--ui-muted:#5B6576;--fs:__FS__pt}
*{box-sizing:border-box;letter-spacing:0 !important}
html,body{margin:0;background:#E9ECF2}
body{font-family:'Cairo','Tahoma','Segoe UI','Arial',sans-serif}
.n{direction:ltr;unicode-bidi:isolate;display:inline-block;white-space:nowrap}
.pages{display:flex;flex-direction:column;align-items:center;gap:14px;padding:14px 0}
/* حماية عمود التسلسل: عرض ثابت، بلا التفاف، بلا تداخل */
table.d,table.sx{table-layout:fixed}
table.d td,table.sx td,table.d th,table.sx th{overflow:hidden}
td.seq{white-space:nowrap !important;padding:0 .4mm !important;font-variant-numeric:tabular-nums;text-overflow:clip}
td.seq .n{font-size:inherit}
table.d td.nm,table.sx td.nm{overflow-wrap:normal;word-break:keep-all;hyphens:none}
@page{size:A4 portrait;margin:0}
@media print{html,body{background:#fff}.pages{display:block;padding:0}
 .page{box-shadow:none;margin:0;break-after:page;page-break-after:always}.page:last-child{break-after:auto}
 *{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""

FIT_CSS = r"""
/* ضبط A4: ارتفاع أقل بقليل من 297 ملم لتفادي صفحة فارغة بسبب التقريب، وتذييل محجوز لا يُلمس */
.page{height:296.6mm !important}
.pbody{position:relative;flex:1;min-height:0;overflow:hidden;padding-bottom:1.5mm}
.pfoot{flex:none;position:relative;z-index:2;background:#fff}
table.fit tr,table.fit td{break-inside:avoid;page-break-inside:avoid}
table.fit thead,table.fit tr:first-child{break-after:avoid}
table.fit tr.r{height:6mm}
"""
FIT_JS = r"""<script>
/* يوزّع ارتفاع الصفوف ليملأ مساحة كل صفحة A4 حتى التذييل تماماً: بلا تداخل وبلا فراغ كبير.
   ويصغّر خط الاسم الطويل ليبقى في سطر واحد بدلاً من أن يلتف ويدفع الصفوف نحو التذييل. */
function fitPages(){
  const MM=96/25.4, SAFE=1.2*MM; let typical=null;
  document.querySelectorAll('.page').forEach(pg=>{
    const body=pg.querySelector('.pbody'), t=body&&body.querySelector('table.fit'); if(!t) return;
    const rows=[...t.querySelectorAll('tr.r')]; if(!rows.length) return;
    t.querySelectorAll('tr.r td.nm').forEach(td=>{ if(td.querySelector('div')) return;
      td.style.fontSize=''; td.style.whiteSpace='nowrap';
      let fs=parseFloat(getComputedStyle(td).fontSize), i=0;
      while(td.scrollWidth>td.clientWidth+1 && i<16){ fs*=0.95; td.style.fontSize=fs+'px'; i++; } });
    rows.forEach(r=>r.style.height='');
    const bottom=()=>[...body.children].reduce((m,c)=>Math.max(m,c.offsetTop+c.offsetHeight),0);
    const avail=body.clientHeight-parseFloat(getComputedStyle(body).paddingBottom)-SAFE;
    const extra=(avail-bottom())/rows.length;
    const full=rows.length>=(+t.dataset.per||0), maxH=(+t.dataset.max||14)*MM;
    rows.forEach(r=>{ const nat=r.getBoundingClientRect().height;
      let h=Math.min(nat+extra,maxH); if(!full&&typical) h=Math.min(h,typical);
      r.style.height=Math.max(nat,Math.floor(h*100)/100)+'px'; });
    if(full) typical=rows[rows.length-1].getBoundingClientRect().height;
    let guard=0; while(bottom()>avail+0.5 && guard++<40)   // أمان إضافي: لا يتجاوز الجدول حدّه أبداً
      rows.forEach(r=>r.style.height=Math.max(0,r.getBoundingClientRect().height-0.5)+'px');
  });
  document.documentElement.dataset.fitted='1';
}
window.addEventListener('load',fitPages);
window.addEventListener('beforeprint',fitPages);
if(document.fonts) document.fonts.ready.then(fitPages);
</script>"""

FONT_LINK = '<link href="https://fonts.googleapis.com/css2?family=Cairo:wght@400;600;700;800&display=swap" rel="stylesheet">'

def html_doc(title, body, cfg):
    css = PAGE_CSS + FIT_CSS + EXTRA_CSS.replace("__FS__", str(float(cfg.get("fs", 0) or 0)))
    return (f'<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><title>{E(title)}</title>'
            f'{FONT_LINK if cfg.get("webfont", True) else ""}<style>{css}</style></head>'
            f'<body><div class="pages">{body}</div>{FIT_JS}</body></html>')

def chunk(a, n):
    n = max(1, int(n))
    r = [a[i:i + n] for i in range(0, len(a), n)]
    return r or [[]]

def seq_font(total):
    """حجم خط التسلسل حسب عدد الخانات حتى لا يلتف الرقم أبداً."""
    d = len(str(max(1, total)))
    return {1: 12.5, 2: 12.5, 3: 12, 4: 10}.get(d, 8.5)

def wrap_pages(bodies, cfg):
    n = len(bodies)
    out = []
    for i, b in enumerate(bodies, 1):
        out.append(f'<section class="page"><div class="pbody">{b}</div>'
                   f'<div class="pfoot"><span class="a">{E(cfg["footer"])}</span>'
                   f'<span>الوكيل: {E(cfg["agent"])} ({N(cfg["agency"])})</span>'
                   f'<span>صفحة {N(i)} من {N(n)}</span></div></section>')
    return "".join(out)

def pack(q, size, unit, rem):
    a, b = divmod(q, size)
    return f"{fmt(int(a))} {unit}" + (f" + {fmt(b)} {rem}" if b else "")

def pct(a, b):
    return f"{a / b * 100:.1f}%" if b else "0%"

def full_blocked(o):
    """' fb' إذا كانت كل أفراد الأسرة محجوبين (مستحق = 0 والمحجوب > 0) حسب الشهر الحالي، أو السابق للمحذوفة."""
    v = o["c"] or o["p"]
    ok = v and all(isinstance(x, (int, float)) for x in v)
    return " fb" if ok and v[1] == 0 and v[2] > 0 else ""

def build_var(A, cfg):
    T = A["T"]
    sumE = lambda l: sum(o["c"][1] for o in l if o["c"])
    sumP = lambda l: sum(o["p"][1] for o in l if o["p"])
    dE = lambda l: sum(o["d"][1] for o in l if o["d"])

    def stat_row(lb, p, c, tot, cls):
        d = c - p
        bc = "#9FD8B2" if d > 0 else "#EDB1AA" if d < 0 else "#ccc"
        bg = "var(--greenbg)" if d > 0 else "var(--redbg)" if d < 0 else "#f4f4f4"
        fc = "var(--green)" if d > 0 else "var(--red)" if d < 0 else "#555"
        ar = "▲ " if d > 0 else "▼ " if d < 0 else ""
        return (f'<tr><td class="lb">{lb}</td>'
                f'<td><span class="vc" style="border-color:#C9CED8;background:#F4F5F7">{N(fmt(p))}</span></td>'
                f'<td><span class="vc" style="border-color:#9DB4E8;background:#EEF3FF;color:var(--navy2)">{N(fmt(c))}</span></td>'
                f'<td><span class="vc" style="border-color:{bc};background:{bg};color:{fc}">{ar}{N(sg(d))}</span></td>'
                f'<td><span class="pill" style="background:{cls[0]};color:{cls[1]}">{tot}</span></td></tr>')

    def card(lab, val, s, c1, c2):
        return (f'<div class="card" style="border-color:{c1};background:{c2}"><div class="cl" style="color:{c1}">{lab}</div>'
                f'<div class="cn" style="color:{c1}">{val}</div><div class="cs">{s}</div></div>')

    ce = T["ce"]
    R = {k: float(cfg[k]) for k in ("r_rice", "r_sugar", "r_oil", "r_paste", "r_pulses", "r_flour")}
    q = lambda k: (lambda v: int(v) if v == int(v) else round(v, 2))(ce * R[k])
    r_ = lambda k: (lambda v: int(v) if v == int(v) else v)(R[k])
    ration = [
        ("الرز التمويني المخصص", f"{r_('r_rice')} كغم / فرد", f"{fmt(q('r_rice'))} كغم", pack(q("r_rice"), 50, "كيس (50 كغم)", "كغم")),
        ("السكر الأبيض النقي", f"{r_('r_sugar')} كغم / فرد", f"{fmt(q('r_sugar'))} كغم", pack(q("r_sugar"), 50, "كيس (50 كغم)", "كغم")),
        ("زيت طعام نباتي نقي", f"{r_('r_oil')} لتر / فرد", f"{fmt(q('r_oil'))} لتر", pack(q("r_oil"), 12, "كارتون (12 لتر)", "قنينة")),
        ("معجون طماطم معلب", f"{r_('r_paste')} علبة / فرد", f"{fmt(q('r_paste'))} علبة", pack(q("r_paste"), 36, "كارتون (36 علبة)", "علبة")),
        ("البقوليات (حمص / عدس)", f"{r_('r_pulses')} كغم / فرد", f"{fmt(q('r_pulses'))} كغم", pack(q("r_pulses"), 25, "كيس (25 كغم)", "كغم")),
        ("طحين الحصة التموينية", f"{r_('r_flour')} كغم / فرد", f"{fmt(q('r_flour'))} كغم", pack(q("r_flour"), 50, "كيس زنة (50 كغم)", "كغم كسر")),
    ]
    if A["review"]:
        rev = "تحتاج إلى مراجعة: " + " • ".join(
            f'البطاقة {N(o["card"])} ({E(o["name"])}) – {E("؛ ".join(o["review"]))}' for o in A["review"][:6])
        if len(A["review"]) > 6:
            rev += f" … (المجموع {len(A['review'])} – انظر جدول المراجعة)"
        rev += ". لم تُعدَّل أي أرقام من المصدر."
    else:
        rev = "لا توجد سجلات تحتاج إلى مراجعة؛ جميع المجاميع مطابقة (الكلي = مستحق + محجوب)."
    name_ch = sum(1 for o in A["recs"] if o["nameP"])
    bodies = [f"""
   <div class="vhdr">
     <div class="r"><b>تقرير عمل داخلي</b><br><b>كشف المتغيرات الشهرية</b><br>غير بديل عن المستندات الرسمية</div>
     <div class="t">تقرير كشف المتغيرات<br>الشهرية</div>
     <div class="l">تاريخ الإعداد: <b>{E(cfg['prepDate'])}</b><br>المركز: <b>{N(cfg['center'])}</b><br>الحالة: <span class="pill" style="background:var(--greenbg);color:var(--green)">تقرير عمل داخلي</span></div>
   </div>
   <div class="abar"><div><span>الوكيل: </span><b>{E(cfg['agent'])}</b></div><div><span># الوكالة: </span><b>{N(cfg['agency'])}</b></div><div><span>المركز: </span><b>{N(cfg['center'])}</b></div><div><span>نوع الوكالة: </span><b>{E(cfg['type'])}</b></div><div><span>الفترة: </span><b>{E(cfg['curMonth'])}</b></div></div>
   <div class="sec">إحصائيات أفراد الوكيل والمطابقة</div>
   <table class="st"><tr><th style="background:var(--navy2);text-align:right">البيان التمويني</th><th style="background:#2F8F4E">الشهر السابق</th><th style="background:#3B6FD8">الشهر الحالي</th><th style="background:#6366F1">فارق الحركة</th><th style="background:var(--navy2)">النسبة</th></tr>
     {stat_row('إجمالي الأفراد الكلية للوكيل', T['pt'], T['ct'], '100% القيد الكلي', ('#F1F2F4', '#444'))}
     {stat_row('إجمالي الأفراد المستحقة', T['pe'], T['ce'], pct(T['ce'], T['ct']) + ' استحقاق', ('var(--greenbg)', 'var(--green)'))}
     {stat_row('إجمالي المحجوبين من الأفراد', T['pb'], T['cb'], pct(T['cb'], T['ct']) + ' محجوبون', ('var(--redbg)', 'var(--red)'))}
   </table>
   <div class="sec">إحصائيات حركة العوائل والبطاقات التموينية</div>
   <div class="cards">
     {card('بطاقات الشهر السابق', N(fmt(len(A['prev']))), 'عائلة', '#4B5563', '#F6F7F9')}
     {card('بطاقات الشهر الحالي', N(fmt(len(A['cur']))), 'عائلة', '#2F5DD0', '#F0F4FF')}
     {card('صافي التغير', N(sg(len(A['cur']) - len(A['prev']))), f"جديدة {len(A['new'])} − محذوفة {len(A['rem'])}", '#6366F1', '#F3F3FF')}
     {card('عوائل جديدة', N(fmt(len(A['new']))), f"{N(sg(sumE(A['new'])))} مستحق", '#1B7A3E', '#EEF9F1')}
     {card('عوائل محذوفة', N(fmt(len(A['rem']))), f"{N(sg(-sumP(A['rem'])))} مستحق مستقطع", '#B02A2A', '#FDF1EF')}
     {card('زيادة أفراد', N(fmt(len(A['inc']))), f"{N(sg(dE(A['inc'])))} فرداً", '#C26A00', '#FFF6EA')}
     {card('نقصان أفراد', N(fmt(len(A['dec']))), f"{N(sg(dE(A['dec'])))} فرداً", '#7C3AED', '#F6F1FF')}
     {card('الأفراد المحجوبون', N(fmt(T['cb'])), f"{len(A['blocked'])} عائلة | فارق {N(sg(T['cb'] - T['pb']))}", '#991B1B', '#FBEDEC')}
   </div>
   <div class="sec" style="background:var(--green)">الحصة التموينية المطلوبة للشهر الحالي ({N(fmt(ce))} فرداً مستحقاً)</div>
   <table class="ra"><tr><th style="text-align:right">المادة</th><th>المعدل</th><th>الكمية الكلية</th><th>التعبئة التقريبية</th></tr>
     {''.join(f'<tr style="background:{"#F7FBF8" if i % 2 else "#fff"}"><td>{r[0]}</td><td>{r[1]}</td><td><b>{r[2]}</b></td><td>{r[3]}</td></tr>' for i, r in enumerate(ration))}
   </table>
   <div class="note"><b>ملاحظات التدقيق:</b> {rev}{f' • تغيّر اسم ربّ الأسرة في {name_ch} بطاقة (مبيّنة في الجداول).' if name_ch else ''}<br><span style="color:#555">{E(cfg['source'])}</span></div>"""]

    per = int(cfg.get("perVar", 18))
    def nm(o):
        x = f'<td class="nm">{E(o["name"])}'
        if o["nameP"]:
            x += f'<div style="font-weight:400;font-size:.8em;color:#2F5DD0">سابقاً: {E(o["nameP"])}</div>'
        return x + "</td>"
    def dl(x):
        c = "up" if x > 0 else "dn" if x < 0 else "z"
        return f'<span class="dl {c}">{N(sg(x))}</span>'
    # عرض الأعمدة بالمليمتر (المجموع 192 ملم) — عمود التسلسل ثابت 12 ملم
    S7 = [("ت", 12), ("رقم البطاقة", 28), ("القديم", 26), ("اسم رب الأسرة", 72), ("الكلي", 18), ("مستحق", 18), ("محجوب", 18)]
    S8 = [("ت", 12), ("رقم البطاقة", 26), ("القديم", 24), ("اسم رب الأسرة", 60), ("الكلي", 16), ("سابقاً", 16), ("حالياً", 16), ("الفرق", 22)]
    sections = [
        (A["new"], "كشف العوائل الجديدة", "#1B7A3E", f"إجمالي {N(sg(sumE(A['new'])))} فرداً مستحقاً", S7,
         lambda o: f'<td class="mn">{N(o["card"])}</td><td class="mn">{N(o["old"])}</td>{nm(o)}<td>{N(o["c"][0])}</td><td><b style="color:var(--green)">{N(o["c"][1])}</b></td><td>{N(o["c"][2])}</td>'),
        (A["rem"], "كشف العوائل المحذوفة", "#B02A2A", f"إجمالي {N(sg(-sumP(A['rem'])))} فرداً مستحقاً", S7,
         lambda o: f'<td class="mn">{N(o["card"])}</td><td class="mn">{N(o["old"])}</td>{nm(o)}<td>{N(o["p"][0])}</td><td><b style="color:var(--red)">{N(o["p"][1])}</b></td><td>{N(o["p"][2])}</td>'),
        (A["inc"], "كشف الزيادة في أفراد العوائل المستحقة", "#C26A00", f"إجمالي زيادة {N(sg(dE(A['inc'])))} فرداً", S8,
         lambda o: f'<td class="mn">{N(o["card"])}</td><td class="mn">{N(o["old"])}</td>{nm(o)}<td>{N(o["c"][0])}</td><td>{N(o["p"][1])}</td><td><b>{N(o["c"][1])}</b></td><td>{dl(o["d"][1])}</td>'),
        (A["dec"], "كشف النقصان في أفراد العوائل المستحقة", "#7C3AED", f"إجمالي نقصان {N(sg(dE(A['dec'])))} فرداً", S8,
         lambda o: f'<td class="mn">{N(o["card"])}</td><td class="mn">{N(o["old"])}</td>{nm(o)}<td>{N(o["c"][0])}</td><td>{N(o["p"][1])}</td><td><b>{N(o["c"][1])}</b></td><td>{dl(o["d"][1])}</td>'),
        (A["chg"], "كشف تغيير البيانات (المستحق ثابت)", "#2F5DD0", "", [("ت", 12), ("رقم البطاقة", 26), ("اسم رب الأسرة", 64), ("الكلي", 24), ("محجوب", 24), ("التغيير", 42)],
         lambda o: f'<td class="mn">{N(o["card"])}</td>{nm(o)}<td>{N(o["p"][0])} ← {N(o["c"][0])}</td><td>{N(o["p"][2])} ← {N(o["c"][2])}</td><td class="nt">' +
                   "، ".join(x for x in ["تغيير اسم" if o["nameP"] else "", f'القديم: {N(o["oldP"])} ← {N(o["old"])}' if o["oldP"] else "",
                                          "تغيير الكلي" if o["d"][0] else "", "تغيير المحجوب" if o["d"][2] else ""] if x) + "</td>"),
        (A["review"], "سجلات تحتاج إلى مراجعة", "#C26A00", "لم يُعدَّل أي رقم من المصدر", [("ت", 12), ("رقم البطاقة", 26), ("اسم رب الأسرة", 64), ("السبب", 90)],
         lambda o: f'<td class="mn">{N(o["card"])}</td>{nm(o)}<td class="nt">{E("؛ ".join(o["review"]))}</td>'),
    ]
    if str(cfg.get("incBlocked", "0")) == "1":
        sections.append((A["blocked"], "كشف العوائل المحجوبة (الشهر الحالي)", "#991B1B", f"{N(fmt(T['cb']))} فرداً محجوباً",
                         [("ت", 12), ("رقم البطاقة", 26), ("اسم رب الأسرة", 70), ("الكلي", 18), ("مستحق", 18), ("محجوب", 18), ("النوع", 30)],
                         lambda o: f'<td class="mn">{N(o["card"])}</td>{nm(o)}<td>{N(o["c"][0])}</td><td>{N(o["c"][1])}</td><td><b style="color:var(--red)">{N(o["c"][2])}</b></td><td>{"<b style=color:#B02A2A>حجب كلي</b>" if o["blk"] == "كلي" else "حجب جزئي"}</td>'))
    phead = (f'<div class="phead"><b>كشف المتغيرات الشهري</b><span>الوكيل: {E(cfg["agent"])} ({N(cfg["agency"])})</span>'
             f'<span>المركز: {N(cfg["center"])} | {E(cfg["curMonth"])}</span></div>')
    for lst, title, color, extra, cols, row in sections:
        if not lst:
            continue
        parts = chunk(lst, per)
        sf = seq_font(len(lst))
        for pi, part in enumerate(parts):
            th = "<colgroup>" + "".join(f'<col style="width:{w}mm">' for _, w in cols) + "</colgroup><tr>" + "".join(f"<th>{h}</th>" for h, _ in cols) + "</tr>"
            rows = "".join(f'<tr class="r{full_blocked(o)}"><td class="seq" style="font-size:{sf}pt">{N(pi * per + k + 1)}</td>{row(o)}</tr>' for k, o in enumerate(part))
            cont = f" – تابع {pi + 1}/{len(parts)}" if len(parts) > 1 else ""
            bodies.append(f'{phead}<div class="shead" style="border-right:4pt solid {color}"><span class="h">{title} ({N(len(lst))} عائلة){cont}</span>'
                          f'<span class="c">{extra or "&nbsp;"}</span></div><table class="sx fit" data-per="{per}" data-max="14" style="width:192mm">{th}{rows}</table>')
    return wrap_pages(bodies, cfg)

def build_dist(A, cfg):
    rows, T = A["cur"], A["T"]
    per = int(cfg.get("perDist", 21))
    fs = float(cfg.get("fs", 0) or 0)
    sf = seq_font(len(rows))
    # عرض الأعمدة بالمليمتر (المجموع 192 ملم) — عمود التسلسل ثابت 12 ملم يتسع حتى 4 خانات
    W = [("ت", 12), ("البطاقة الجديدة", 24), ("اسم العائلة", 62), ("مستحق", 14), ("سكر", 11), ("رز", 10),
         ("زيت", 10), ("معجون", 14), ("بقوليات", 16), ("ملاحظات", 19)]
    head = f"""<div class="tbar">قائمة توزيع المواد الغذائية</div>
   <div class="info">الوكيل: {E(cfg['agent'])} ({N(cfg['agency'])}) &nbsp;|&nbsp; المركز: {N(cfg['center'])} &nbsp;|&nbsp; الفترة: حسب كشف شهر {E(cfg['curMonth'])}</div>
   <div class="sum">
     <div><div class="l" style="background:var(--blue)">العوائل الكلية</div><div class="v" style="color:var(--blue)">{N(fmt(len(rows)))}</div></div>
     <div><div class="l" style="background:var(--blue)">الأفراد الكلية</div><div class="v" style="color:var(--blue)">{N(fmt(T['ct']))}</div></div>
     <div><div class="l" style="background:#1E8E4E">الأفراد المستحقة</div><div class="v" style="color:#1E8E4E">{N(fmt(T['ce']))}</div></div>
     <div><div class="l" style="background:#C0392B">عدد المحجوبين</div><div class="v" style="color:#C0392B">{N(fmt(T['cb']))}</div></div>
   </div>"""
    thead = "<colgroup>" + "".join(f'<col style="width:{w}mm">' for _, w in W) + "</colgroup><tr>" + "".join(f"<th>{h}</th>" for h, _ in W) + "</tr>"
    dash = str(cfg.get("dashBlocked", "1")) == "1"
    bodies = []
    parts = chunk(rows, per)
    for pi, part in enumerate(parts):
        b = ""
        for k, o in enumerate(part):
            ent = o["c"][1]
            bk = ent == 0
            full_blk = ent == 0 and isinstance(o["c"][2], (int, float)) and o["c"][2] > 0   # محجوبة بالكامل
            x = "—" if (bk and dash) else ""
            b += (f'<tr class="r {"bk" if bk else ""}{" fb" if full_blk else ""}"><td class="t seq" style="font-size:{sf}pt">{N(pi * per + k + 1)}</td>'
                  f'<td class="c">{N(o["card"])}</td><td class="nm">{E(o["name"])}</td><td class="e">{N(ent)}</td>'
                  + "".join(f'<td class="x">{x}</td>' for _ in range(5)) + f'<td class="nt">{"محجوب" if bk else ""}</td></tr>')
        if pi == len(parts) - 1:
            b += (f'<tr class="tot" style="height:9mm"><td></td><td></td><td class="nm">المجموع الكلي ({N(fmt(len(rows)))} عائلة)</td>'
                  f'<td class="e" style="font-size:13pt">{N(fmt(T["ce"]))}</td>' + "<td></td>" * 6 + "</tr>")
        bodies.append(f'{head if pi == 0 else ""}<table class="d fit" data-per="{per}" data-max="14" style="width:192mm">{thead}{b}</table>')
    return wrap_pages(bodies, cfg)

# ============================================================
#  توليد PDF عبر Chromium (يحافظ على اتصال الحروف العربية 100%)
# ============================================================
CHECK_JS = """() => {
  const bad=[];
  document.querySelectorAll('.page').forEach((pg,i)=>{const b=pg.querySelector('.pbody');
    if(b.scrollHeight>b.clientHeight+1) bad.push('تجاوز حدود الصفحة '+(i+1));});
  document.querySelectorAll('td.seq').forEach(td=>{const s=td.querySelector('.n');
    if(s && (s.getBoundingClientRect().width>td.clientWidth || s.getClientRects().length>1)) bad.push('رقم تسلسل لا يتسع: '+td.textContent);});
  document.querySelectorAll('.page').forEach((pg,i)=>{const t=pg.querySelector('table.fit'),f=pg.querySelector('.pfoot');
    if(t&&f&&t.getBoundingClientRect().bottom>f.getBoundingClientRect().top) bad.push('الجدول يلامس التذييل في الصفحة '+(i+1));});
  const seq=[...document.querySelectorAll('table.d td.seq')].map(t=>+t.textContent);
  return {bad:bad.slice(0,20), seq};
}"""

def render_pdfs(jobs):
    """jobs: [(html_path, pdf_path)] → returns list of warnings"""
    from playwright.sync_api import sync_playwright
    warns = []
    with sync_playwright() as p:
        b = p.chromium.launch()
        for hp, pp in jobs:
            pg = b.new_page()
            pg.goto("file:///" + hp.replace("\\", "/"), wait_until="load", timeout=30000)
            try:
                pg.wait_for_load_state("networkidle", timeout=5000)
            except Exception:
                pass
            pg.evaluate("document.fonts.ready")
            pg.evaluate("fitPages()")
            r = pg.evaluate(CHECK_JS)
            if r["seq"] and r["seq"] != list(range(1, len(r["seq"]) + 1)):
                warns.append(f"{os.path.basename(pp)}: خلل في التسلسل")
            warns += [f"{os.path.basename(pp)}: {x}" for x in r["bad"]]
            pg.pdf(path=pp, prefer_css_page_size=True, print_background=True)
            pg.close()
        b.close()
    return warns

# ============================================================
#  المعالجة الكاملة
# ============================================================
DEFAULT_CFG = dict(agent="", agency="", center="", type="غذائية (FOOD)", prevMonth="", curMonth="",
                   prepDate=time.strftime("%Y-%m-%d"), footer="تقرير عمل داخلي – غير بديل عن المستندات الرسمية",
                   fs=0, perDist=21, perVar=18, incBlocked="0", dashBlocked="1",
                   r_rice=3, r_sugar=1, r_oil=1, r_paste=1, r_pulses=1, r_flour=9, webfont=True)
LAST = {}

def safe_name(s):
    s = re.sub(r'[\\/:*?"<>|]', "", str(s).strip())
    return re.sub(r"\s+", "_", s) or "الوكيل"

def process(prev_raw, cur_raw, cfg_in):
    cfg = dict(DEFAULT_CFG)
    cfg.update({k: v for k, v in (cfg_in or {}).items() if v not in (None, "")})
    for k in ("agent", "agency", "center", "type", "prevMonth", "curMonth", "prepDate", "footer"):
        cfg[k] = clean_ar(cfg[k])
    # «حررت بواسطة» وأي اسم/هاتف بعدها لا يظهر أبداً
    cfg["footer"] = re.sub(r"حرر[ت]? بواسطة.*$", "", cfg["footer"]).strip(" -–|") or DEFAULT_CFG["footer"]
    cfg["source"] = f"أُعدّ من ملفي: {cfg['prevMonth'] or 'الشهر السابق'} (الشهر السابق) و{cfg['curMonth'] or 'الشهر الحالي'} (الشهر الحالي)"
    prev = parse_csv(prev_raw, "السابق")
    cur = parse_csv(cur_raw, "الحالي")
    A = analyze(prev, cur)
    # تحققات المطابقة
    checks = []
    distE = sum(o["c"][1] for o in A["cur"] if isinstance(o["c"][1], (int, float)))
    checks.append(("ok" if distE == A["T"]["ce"] else "e", f"مجموع المستحق في قائمة التوزيع = {fmt(distE)}"))
    net_ok = len(A["cur"]) - len(A["prev"]) == len(A["new"]) - len(A["rem"])
    checks.append(("ok" if net_ok else "e", f"صافي البطاقات {sg(len(A['cur']) - len(A['prev']))} = جديدة {len(A['new'])} − محذوفة {len(A['rem'])}"))
    agent = safe_name(cfg["agent"])
    files = {"var": f"كشف_المتغيرات_الشهرية_{agent}", "dist": f"قائمة_توزيع_المواد_الغذائية_{agent}"}
    docs = {"var": html_doc("كشف المتغيرات الشهرية", build_var(A, cfg), cfg),
            "dist": html_doc("قائمة توزيع المواد الغذائية", build_dist(A, cfg), cfg)}
    jobs = []
    for k, html_text in docs.items():
        hp = os.path.join(OUT, files[k] + ".html")
        with open(hp, "w", encoding="utf-8") as f:
            f.write(html_text)
        jobs.append((hp, os.path.join(OUT, files[k] + ".pdf")))
    pdf_ok, warns = True, []
    try:
        warns = render_pdfs(jobs)
    except Exception as ex:
        pdf_ok = False
        warns = [f"تعذّر توليد PDF تلقائياً ({ex.__class__.__name__}: {ex}). شغّل: pip install playwright ثم python -m playwright install chromium — أو افتح المعاينة واطبعها PDF من المتصفح."]
    LAST.update(files=files, docs=docs)
    T = A["T"]
    return dict(ok=True, pdf=pdf_ok, files={k: v + ".pdf" for k, v in files.items()}, out_dir=OUT, checks=checks, warns=warns,
                stats=dict(prev=len(A["prev"]), cur=len(A["cur"]), new=len(A["new"]), rem=len(A["rem"]), inc=len(A["inc"]),
                           dec=len(A["dec"]), chg=len(A["chg"]), blocked=len(A["blocked"]), review=len(A["review"]), **T),
                review=[f'{o["card"]} – {o["name"]}: {"؛ ".join(o["review"])}' for o in A["review"][:30]])

# ============================================================
#  واجهة المتصفح
# ============================================================
UI = r"""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><title>مولّد كشف المتغيرات وقائمة التوزيع</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
*{box-sizing:border-box;letter-spacing:0}body{margin:0;background:#EEF1F6;font-family:'Cairo','Tahoma','Segoe UI',Arial,sans-serif;color:#1A2233}
.w{max-width:980px;margin:24px auto;padding:0 16px}h1{color:#16305C;font-size:24px;margin:0 0 4px}.s{color:#5B6576;margin-bottom:16px}
.c{background:#fff;border:1px solid #D6DCE6;border-radius:12px;padding:16px;margin-bottom:14px}
.c h2{font-size:16px;margin:0 0 10px;color:#1F3A6E}
.g{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}.g label{display:block;font-size:12.5px;color:#5B6576;margin-bottom:3px}
.g input,.g select{width:100%;padding:8px;border:1px solid #D6DCE6;border-radius:8px;font:inherit}
.up{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.drop{border:2px dashed #9DB4E8;border-radius:12px;padding:18px;text-align:center;cursor:pointer;background:#F6F9FF}
.drop.ok{border-color:#1B7A3E;background:#EEF9F1}.drop b{display:block;font-size:16px;color:#1F3A6E;margin-bottom:4px}
.btn{border:0;border-radius:10px;padding:12px 20px;font:inherit;font-weight:700;cursor:pointer}
.p{background:#1F3A6E;color:#fff}.p:disabled{opacity:.5;cursor:wait}.gr{background:#1B7A3E;color:#fff;text-decoration:none;display:inline-block}
.o{background:#fff;border:1px solid #D6DCE6;color:#1F3A6E;text-decoration:none;display:inline-block}
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
.m{padding:9px 12px;border-radius:8px;margin:6px 0;font-size:13.5px}.ok{background:#E8F6EC;color:#1B7A3E}.e{background:#FBE4E1;color:#B02A2A}.wn{background:#FFF1DE;color:#7A4300}
.st{display:grid;grid-template-columns:repeat(5,1fr);gap:8px}.st div{background:#F3F4F6;border-radius:8px;padding:8px;text-align:center}.st b{display:block;font-size:20px;color:#16305C}.st span{font-size:12px;color:#5B6576}
</style></head><body><div class="w">
<h1>مولّد كشف المتغيرات وقائمة التوزيع</h1><div class="s">ارفع ملف الشهر السابق وملف الشهر الحالي (CSV)، ثم اضغط «معالجة وتوليد PDF».</div>
<div class="c"><h2>١. بيانات الوكيل</h2><div class="g">
<div><label>اسم الوكيل</label><input id="agent"></div><div><label>رقم الوكالة</label><input id="agency"></div><div><label>رقم المركز</label><input id="center"></div>
<div><label>الشهر السابق</label><input id="prevMonth" placeholder="مثال: أيلول 2026"></div><div><label>الشهر الحالي</label><input id="curMonth" placeholder="مثال: تشرين الأول 2026"></div><div><label>تاريخ الإعداد</label><input id="prepDate"></div>
<div><label>نوع الوكالة</label><input id="type" value="غذائية (FOOD)"></div><div><label>أسماء في صفحة التوزيع</label><input id="perDist" type="number" value="21"></div><div><label>تكبير الخط (pt)</label><input id="fs" type="number" step="0.5" value="0"></div>
<div><label>إرفاق قسم المحجوبين في الكشف</label><select id="incBlocked"><option value="0">لا</option><option value="1">نعم</option></select></div>
<div><label>صفوف في صفحة الكشف</label><input id="perVar" type="number" value="18"></div><div><label>حصة الطحين/الرز لكل فرد (كغم)</label><div class="row"><input id="r_flour" type="number" value="9" style="width:48%"><input id="r_rice" type="number" value="3" style="width:48%"></div></div>
</div></div>
<div class="c"><h2>٢. رفع الملفين</h2><div class="up">
<label class="drop" id="dp"><b>📂 ملف الشهر السابق</b><span id="np">اضغط للاختيار (CSV)</span><input type="file" id="fp" accept=".csv,.txt,.tsv" hidden></label>
<label class="drop" id="dc"><b>📂 ملف الشهر الحالي</b><span id="nc">اضغط للاختيار (CSV)</span><input type="file" id="fc" accept=".csv,.txt,.tsv" hidden></label>
</div><div style="font-size:12.5px;color:#5B6576;margin-top:8px">الأعمدة: <b>البطاقة الجديدة، البطاقة القديمة، الاسم، الكلي، مستحق، محجوب</b> — الترميز UTF-8 أو Windows-1256، والفاصل , أو ; أو Tab.</div></div>
<div class="c"><h2>٣. المعالجة والتوليد</h2><div class="row"><button class="btn p" id="go">⚙ معالجة وتوليد PDF</button><span id="busy" style="color:#5B6576"></span></div>
<div id="res"></div></div>
</div>
<script>
const $=id=>document.getElementById(id);
const pr=new Date();const MO=['كانون الثاني','شباط','آذار','نيسان','أيار','حزيران','تموز','آب','أيلول','تشرين الأول','تشرين الثاني','كانون الأول'];
$('prepDate').value=pr.getDate()+' '+MO[pr.getMonth()]+'، '+pr.getFullYear();
const F={};
for(const [inp,box,lab,key] of [['fp','dp','np','prev'],['fc','dc','nc','cur']]){
  $(inp).addEventListener('change',e=>{const f=e.target.files[0];if(!f)return;const r=new FileReader();
    r.onload=()=>{F[key]=btoa(new Uint8Array(r.result).reduce((s,b)=>s+String.fromCharCode(b),''));$(lab).textContent='✔ '+f.name;$(box).classList.add('ok')};r.readAsArrayBuffer(f)});
}
$('go').onclick=async()=>{
  if(!F.prev||!F.cur){alert('ارفع الملفين أولاً.');return}
  const cfg={};['agent','agency','center','prevMonth','curMonth','prepDate','type','perDist','fs','incBlocked','perVar','r_flour','r_rice'].forEach(k=>cfg[k]=$(k).value);
  $('go').disabled=true;$('busy').textContent='جارٍ المعالجة والتوليد…';$('res').innerHTML='';
  try{const r=await fetch('/api/process',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({prev:F.prev,cur:F.cur,cfg})});
    const j=await r.json(); if(!j.ok) throw new Error(j.error);
    const s=j.stats,E=x=>String(x).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
    let h=`<div class="st" style="margin:12px 0">
      <div><b>${s.prev}</b><span>بطاقات السابق</span></div><div><b>${s.cur}</b><span>بطاقات الحالي</span></div><div><b>${s.new}</b><span>جديدة</span></div><div><b>${s.rem}</b><span>محذوفة</span></div><div><b>${s.review}</b><span>للمراجعة</span></div>
      <div><b>${s.inc}</b><span>زيادة</span></div><div><b>${s.dec}</b><span>نقصان</span></div><div><b>${s.chg}</b><span>تغيير بيانات</span></div><div><b>${s.ce.toLocaleString('en')}</b><span>مستحق حالي</span></div><div><b>${s.cb.toLocaleString('en')}</b><span>محجوب حالي</span></div></div>`;
    h+=j.checks.map(c=>`<div class="m ${c[0]}">${c[0]=='ok'?'✔':'✖'} ${E(c[1])}</div>`).join('');
    h+=j.warns.map(w=>`<div class="m wn">⚠ ${E(w)}</div>`).join('');
    if(j.review.length) h+=`<div class="m wn"><b>تحتاج مراجعة (لم تُعدَّل أرقامها):</b><br>${j.review.map(E).join('<br>')}</div>`;
    h+='<div class="row" style="margin-top:10px">';
    if(j.pdf) h+=`<a class="btn gr" href="/file/var">⬇ كشف المتغيرات PDF</a><a class="btn gr" href="/file/dist">⬇ قائمة التوزيع PDF</a>`;
    h+=`<a class="btn o" target="_blank" href="/preview/var">👁 معاينة الكشف</a><a class="btn o" target="_blank" href="/preview/dist">👁 معاينة القائمة</a></div>`;
    h+=`<div style="font-size:12.5px;color:#5B6576;margin-top:8px">حُفظت الملفات أيضاً في: ${E(j.out_dir)}</div>`;
    $('res').innerHTML=h;
  }catch(e){$('res').innerHTML=`<div class="m e">✖ ${String(e.message||e)}</div>`}
  $('go').disabled=false;$('busy').textContent='';
};
</script></body></html>"""

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype, extra=None):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/":
            return self.send(200, UI, "text/html; charset=utf-8")
        m = re.fullmatch(r"/(preview|file)/(var|dist)", path)
        if m and LAST:
            kind, k = m.groups()
            if kind == "preview":
                return self.send(200, LAST["docs"][k], "text/html; charset=utf-8")
            fp = os.path.join(OUT, LAST["files"][k] + ".pdf")
            if os.path.exists(fp):
                with open(fp, "rb") as f:
                    data = f.read()
                name = LAST["files"][k] + ".pdf"
                return self.send(200, data, "application/pdf",
                                 {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})
        self.send(404, "غير موجود", "text/plain; charset=utf-8")

    def do_POST(self):
        if urlparse(self.path).path != "/api/process":
            return self.send(404, "{}", "application/json")
        try:
            n = int(self.headers.get("Content-Length", 0))
            j = json.loads(self.rfile.read(n).decode("utf-8"))
            res = process(base64.b64decode(j["prev"]), base64.b64decode(j["cur"]), j.get("cfg", {}))
        except Exception as ex:
            res = {"ok": False, "error": str(ex)}
        self.send(200, json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8")

def cli(prev_path, cur_path, cfg_json=None):
    """تشغيل بدون واجهة: python app.py السابق.csv الحالي.csv [إعدادات.json]"""
    cfg = json.load(open(cfg_json, encoding="utf-8")) if cfg_json else {}
    r = process(open(prev_path, "rb").read(), open(cur_path, "rb").read(), cfg)
    print(json.dumps({k: r[k] for k in ("files", "out_dir", "checks", "warns", "stats", "review")}, ensure_ascii=False, indent=1))

if __name__ == "__main__":
    if len(sys.argv) >= 3:
        cli(*sys.argv[1:4])
    else:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
        url = f"http://127.0.0.1:{PORT}"
        print(f"الواجهة تعمل على: {url}   (أغلق هذه النافذة أو اضغط Ctrl+C للإيقاف)")
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
