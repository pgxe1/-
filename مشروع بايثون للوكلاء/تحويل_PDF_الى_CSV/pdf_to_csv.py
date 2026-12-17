# -*- coding: utf-8 -*-
"""
تحويل ملف PDF (قطع السلة الغذائية – نصي) إلى CSV بترميز UTF-8
جاهز للرفع مباشرة في أداة توليد كشف المتغيرات وقائمة التوزيع.

التشغيل على ويندوز:
    pip install -r requirements.txt
    python pdf_to_csv.py          ← يفتح الواجهة على http://127.0.0.1:5000

الواجهة: استخراج ← تحرير مباشر في الجدول (تعديل/إضافة/حذف صفوف) ← «تصدير وحفظ كـ CSV» (UTF-8 with BOM).

بدون واجهة:
    python pdf_to_csv.py ملف.pdf  ← يكتب ملف.csv بجانبه
"""
import re, statistics

AR = re.compile(r"[\u0600-\u06FF]")
_AR_DIG = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")

def norm(s):
    s = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", s)
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ى", "ي"), ("ئ", "ي"), ("ة", "ه"), ("ؤ", "و")):
        s = s.replace(a, b)
    return s

def isdig(t):
    return len(t) == 1 and t.translate(_AR_DIG).isdigit()

def cy(c):
    return (c["top"] + c["bottom"]) / 2

def lines_of(chars, tol=3.0):
    out = []
    for c in sorted(chars, key=cy):
        if out and abs(cy(c) - out[-1]["y"]) <= tol:
            out[-1]["cs"].append(c)
            out[-1]["y"] = statistics.mean(cy(x) for x in out[-1]["cs"])
        else:
            out.append({"y": cy(c), "cs": [c]})
    return out

def words_of(cs, gap=2.2):
    """يجمع المحارف المتجاورة أفقياً في كلمات (من اليسار لليمين بصرياً)."""
    cs = sorted(cs, key=lambda c: c["x0"])
    ws = []
    for c in cs:
        if c["text"] == " ":
            ws.append(None); continue
        if ws and ws[-1] is not None and c["x0"] - ws[-1]["x1"] <= gap:
            ws[-1]["cs"].append(c); ws[-1]["x1"] = max(ws[-1]["x1"], c["x1"])
        else:
            ws.append({"x0": c["x0"], "x1": c["x1"], "cs": [c]})
    return [w for w in ws if w]

def logical(cs):
    """يحوّل محارف سطر بصري (RTL) إلى نص منطقي: عكس الترتيب مع إبقاء الأرقام واللاتيني بترتيبها."""
    zero = [c for c in cs if c["x1"] - c["x0"] < 0.6 and AR.search(c["text"])]
    if zero:
        solid = [c for c in cs if c not in zero]
        ws = words_of(solid, gap=1.8)
        fixed = []
        for z in zero:
            w = next((w for w in ws if w["x0"] - 1 <= z["x0"] <= w["x1"] + 1), None)
            if w:
                z = dict(z); z["x0"] = z["x1"] = w["x0"] - 0.01
            fixed.append(z)
        cs = solid + fixed
    cs = sorted(cs, key=lambda c: -c["x0"])
    out, run = [], []
    prev_x0 = None
    for c in cs:
        t = c["text"]
        if prev_x0 is not None and prev_x0 - c["x1"] > 1.8 and (not out or out[-1] != " "):
            if run:
                out.extend(reversed(run)); run = []
            out.append(" ")
        prev_x0 = c["x0"]
        if re.fullmatch(r"[0-9A-Za-z٠-٩.,/:%-]", t):
            run.append(t)
        else:
            if run:
                out.extend(reversed(run)); run = []
            out.append(t)
    out.extend(reversed(run))
    return re.sub(r"\s+", " ", "".join(out)).strip()

# الأعمدة: المفتاح ← كلمات العنوان
KEYS = ["seq", "new", "old", "name", "tot", "ent", "blk"]

def find_header(chars):
    for ln in lines_of(chars):
        txt = norm(logical(ln["cs"]))
        if "مستحق" in txt and ("محجوب" in txt or "محجوبن" in txt) and ("اسم" in txt or "بطاق" in txt):
            ws = [(w, norm(logical(w["cs"]))) for w in words_of(ln["cs"])]
            anc = {}
            cx = lambda w: (w["x0"] + w["x1"]) / 2
            for w, t in ws:
                if "محجوب" in t: anc["blk"] = cx(w)
                elif "مستحق" in t: anc["ent"] = cx(w)
                elif "كلي" in t and "tot" not in anc: anc["tot"] = cx(w)
                elif t == "ت" or t == "ت." or t == "تسلسل": anc["seq"] = cx(w)
                elif "قديم" in t: anc["old"] = cx(w)
            bt = [w for w, t in ws if "بطاق" in t]
            jd = [w for w, t in ws if "جديد" in t]
            near = lambda a, b: abs((a["x0"] + a["x1"]) / 2 - (b["x0"] + b["x1"]) / 2) < 60
            if jd:
                anc["new"] = statistics.mean([cx(jd[0])] + [cx(w) for w in bt if near(w, jd[0])])
                others = [w for w in bt if not near(w, jd[0])]
                if others and "old" not in anc:
                    anc["old"] = cx(others[0])
            else:
                cand = [w for w in bt if not ("old" in anc and 0 < w["x0"] - anc["old"] < 40)]
                if cand:
                    anc["new"] = cx(max(cand, key=lambda w: w["x0"]))
            nm = [w for w, t in ws if t in ("اسم", "رب", "الاسره", "الاسرة", "االسره", "االرسه", "الارسه", "العائله", "الاسم") or "اسر" in t or "ارس" in t or "عائل" in t]
            if nm:
                anc["name"] = (min(w["x0"] for w in nm) + max(w["x1"] for w in nm)) / 2
            if "seq" not in anc:
                anc["seq"] = max(w["x1"] for w, _ in ws) - 3
            if {"ent", "new", "name"} <= set(anc):
                return ln["y"], anc
    return None, None

def extract(pdf_path, progress=None):
    import pdfplumber
    recs, meta, printed, warns = [], {}, {}, []
    anc_last, hy_last = None, None
    with pdfplumber.open(pdf_path) as pdf:
        npages = len(pdf.pages)
        for pn, p in enumerate(pdf.pages, 1):
            chars = [c for c in p.chars if c["text"] != "" or c.get("width", 0) > 0]
            hy, anc = find_header(chars)
            if anc:
                anc_last, hy_last = anc, hy
            elif anc_last:
                anc, hy = anc_last, 0
            else:
                continue
            if pn == 1:
                for ln in lines_of([c for c in chars if cy(c) < hy - 4]):
                    t = logical(ln["cs"])
                    meta.setdefault("lines", []).append(t)
            numeric = [k for k in ("seq", "new", "old", "tot", "ent", "blk") if k in anc]
            body = [c for c in chars if cy(c) > hy + 4]
            seqd = [c for c in body if isdig(c["text"]) and abs((c["x0"] + c["x1"]) / 2 - anc["seq"]) < 22]
            centers = [ln["y"] for ln in lines_of(seqd, tol=2.5)]
            sp = statistics.median([b - a for a, b in zip(centers, centers[1:])]) if len(centers) > 1 else 18
            lim = max(6.0, min(12.0, sp * 0.48))
            groups = [[] for _ in centers]
            rest = []
            for c in body:
                if not centers:
                    rest.append(c); continue
                j = min(range(len(centers)), key=lambda i: abs(centers[i] - cy(c)))
                (groups[j] if abs(centers[j] - cy(c)) <= lim else rest).append(c)
            # أسطر خارج الجدول (المجاميع المطبوعة)
            pend = []
            for ln in lines_of(rest, tol=3.5):
                t = norm(logical(ln["cs"]))
                dws = [w for w in words_of(ln["cs"]) if all(isdig(c["text"]) for c in w["cs"])]
                nums = ["".join(c["text"] for c in sorted(w["cs"], key=lambda c: c["x0"])).translate(_AR_DIG) for w in dws]
                hit = False
                for key, kw in (("tot", "كلي"), ("ent", "مستحق"), ("blk", "محجوب")):
                    if kw in t and key not in printed:
                        v = nums[-1] if nums else (pend[-1] if pend else None)
                        if v is not None:
                            printed[key] = int(v); hit = True
                if nums and not AR.search(t):
                    pend.append(nums[0])
                elif hit:
                    pend = []
            for g_cs in groups:
                ws = words_of(g_cs)
                dws = [w for w in ws if all(isdig(c["text"]) for c in w["cs"])]
                tws = [w for w in ws if w not in dws]
                vals = {}
                for w in dws:
                    x = (w["x0"] + w["x1"]) / 2
                    k = min(numeric, key=lambda k: abs(anc[k] - x))
                    vals.setdefault(k, []).append(w)
                if not vals.get("new"):
                    continue
                g = lambda k: "".join(c["text"] for w in sorted(vals.get(k, []), key=lambda w: w["x0"]) for c in sorted(w["cs"], key=lambda c: c["x0"])).translate(_AR_DIG)
                name_cs = [c for w in tws for c in w["cs"]]
                empties = sum(1 for c in name_cs if c["text"] == "")
                name = logical([c for c in name_cs if c["text"] != ""])
                recs.append({"page": pn, "seq": g("seq"), "new": g("new"), "old": g("old"), "name": name,
                             "tot": g("tot"), "ent": g("ent"), "blk": g("blk"), "empties": empties})
            if progress:
                progress(pn, npages)
    return recs, meta, printed

def checks(recs, printed):
    out = []
    seqs = [int(r["seq"]) for r in recs if r["seq"].isdigit()]
    ok = seqs == list(range(1, len(recs) + 1))
    out.append(("ok" if ok else "w", f"التسلسل {'متصل' if ok else 'غير متصل'} من 1 إلى {len(recs)}" +
                ("" if ok else f" (أول خلل عند السجل {next((i + 1 for i, s in enumerate(seqs) if s != i + 1), '?')})")))
    toi = lambda s: int(s) if s.isdigit() else 0
    S = {k: sum(toi(r[k]) for r in recs) for k in ("tot", "ent", "blk")}
    lab = {"tot": "الكلي", "ent": "المستحق", "blk": "المحجوب"}
    for k in ("tot", "ent", "blk"):
        if k in printed:
            out.append(("ok" if printed[k] == S[k] else "e", f"مجموع {lab[k]} المستخرج {S[k]:,} مقابل المطبوع في الملف {printed[k]:,}"))
        else:
            out.append(("w", f"مجموع {lab[k]} المستخرج {S[k]:,} (لم يُعثر على مجموع مطبوع للمقارنة)"))
    bad = [r for r in recs if r["tot"].isdigit() and toi(r["ent"]) + toi(r["blk"]) != toi(r["tot"])]
    if bad:
        out.append(("w", f"{len(bad)} سجل الكلي فيه ≠ مستحق + محجوب (كما في المصدر، لم يُعدَّل): " + "، ".join(r["new"] for r in bad[:8])))
    emp = [r for r in recs if r["empties"]]
    if emp:
        out.append(("w", f"{len(emp)} اسم فيه حروف غير قابلة للقراءة في الـPDF (خط بلا خريطة يونيكود) – راجعها يدوياً: " + "، ".join(f'{r["seq"]}' for r in emp[:12])))
    dup = len(recs) - len({r["new"] for r in recs})
    if dup:
        out.append(("w", f"{dup} رقم بطاقة مكرر"))
    miss = [r for r in recs if not r["new"] or not r["name"] or not r["ent"]]
    if miss:
        out.append(("w", f"{len(miss)} سجل فيه حقل فارغ (بطاقة/اسم/مستحق): تسلسل " + "، ".join(r["seq"] for r in miss[:10])))
    return out, S

# ============================================================
#  البيانات الوصفية + كتابة CSV
# ============================================================
import csv, io, os, sys, uuid, tempfile, threading, webbrowser, socket

def parse_meta(meta):
    info = {}
    for t in meta.get("lines", []):
        m = re.search(r"اسم الوكيل\s+(.+?)(?:\s+نوع الوكالة|\s+رقم المركز|$)", t)
        if m and "agent" not in info:
            info["agent"] = m.group(1).strip()
        m = re.search(r"(?:لشهر|لشر|الشهر)\s+(.+?)(?:\s+\d{4}|\s*$)", t)
        if m and "month" not in info:
            info["month"] = m.group(1).strip()
        m = re.search(r"\b(\d{5,6})\s+(\d{1,4})\s*FOOD", t)
        if m:
            info["agency"], info["center"] = m.group(1), m.group(2)
    return info

COLS = ["ت", "البطاقة الجديدة", "البطاقة القديمة", "الاسم", "الكلي", "مستحق", "محجوب", "ملاحظة الاستخراج"]

def to_csv(recs):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(COLS)
    for r in recs:
        note = []
        if r["empties"]:
            note.append(f"حروف غير مقروءة في الاسم ({r['empties']}) – راجع الاسم")
        if r["tot"].isdigit() and r["ent"].isdigit() and int(r["tot"]) != int(r["ent"]) + int(r["blk"] or 0):
            note.append("الكلي ≠ مستحق + محجوب (كما في المصدر)")
        w.writerow([r["seq"], r["new"], r["old"], r["name"], r["tot"], r["ent"], r["blk"] or "0", "؛ ".join(note)])
    return buf.getvalue().encode("utf-8-sig")   # UTF-8 مع BOM ليفتحه Excel عربياً بشكل صحيح

# ============================================================
#  واجهة الويب (Flask)
# ============================================================
from flask import Flask, request, jsonify, Response

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 80 * 1024 * 1024

UI = r"""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>تحويل PDF إلى CSV</title>
<style>
*{box-sizing:border-box;letter-spacing:0}
body{margin:0;background:#EEF1F6;color:#1A2233;font-family:'Cairo','Tahoma','Segoe UI',Arial,sans-serif}
.w{max-width:1200px;margin:22px auto;padding:0 16px 40px}h1{margin:0 0 4px;color:#16305C;font-size:24px}.s{color:#5B6576;margin-bottom:14px}
.c{background:#fff;border:1px solid #D6DCE6;border-radius:12px;padding:16px;margin-bottom:14px}
.drop{display:block;border:2px dashed #9DB4E8;border-radius:12px;padding:24px;text-align:center;cursor:pointer;background:#F6F9FF}
.drop.ok{border-color:#1B7A3E;background:#EEF9F1}.drop b{display:block;font-size:18px;color:#1F3A6E;margin-bottom:6px}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:12px}
.btn{border:1px solid #D6DCE6;background:#fff;color:#1F3A6E;border-radius:10px;padding:9px 16px;font:inherit;font-weight:700;cursor:pointer}
.btn:hover{background:#F2F5FA}.p{background:#1F3A6E;color:#fff;border-color:#1F3A6E}.p:hover{background:#16305C}.p:disabled{opacity:.5;cursor:wait}
.g{background:#1B7A3E;color:#fff;border-color:#1B7A3E;font-size:17px;padding:14px 30px}.g:hover{background:#156332}
.r{color:#B02A2A}
.m{padding:9px 12px;border-radius:8px;margin:6px 0;font-size:14px}.ok{background:#E8F6EC;color:#1B7A3E}.e{background:#FBE4E1;color:#B02A2A}.wn{background:#FFF1DE;color:#7A4300}.in{background:#EEF3FF;color:#16305C}
.st{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin:10px 0}.st div{background:#F3F4F6;border-radius:8px;padding:8px;text-align:center}
.st b{display:block;font-size:20px;color:#16305C}.st span{font-size:12px;color:#5B6576}
.tools input[type=search],.tools select{padding:8px 10px;border:1px solid #D6DCE6;border-radius:8px;font:inherit}
.tw{max-height:62vh;overflow:auto;border:1px solid #D6DCE6;border-radius:8px;margin-top:10px}
table{border-collapse:collapse;width:100%;font-size:14px}
th{background:#1F3A6E;color:#fff;padding:7px 4px;position:sticky;top:0;z-index:2;white-space:nowrap}
td{border-bottom:1px solid #E5E8EE;padding:2px 3px;text-align:center}
td input{width:100%;border:1px solid transparent;background:transparent;padding:6px 5px;border-radius:6px;font:inherit;text-align:center}
td input:hover{border-color:#D6DCE6;background:#fff}td input:focus{outline:2px solid #9DB4E8;background:#fff;border-color:#7E9BDB}
td.nm input{text-align:right;font-weight:700;min-width:230px}
td.cd input{background:#FFF7D6;color:#8A4B00;direction:ltr;min-width:95px}
td.en input{background:#E8F6EC;color:#1B7A3E;font-weight:700}
td.num input{direction:ltr;min-width:46px}
td.nt input{text-align:right;color:#7A4300;min-width:180px}
td input.bad{background:#FBE4E1 !important;border-color:#E99}
tr.f td{background:#FFF6E8}tr.ed td:first-child{box-shadow:inset -4px 0 #2F5DD0}
td.k{color:#8A94A6;font-size:12px;white-space:nowrap}
.del{border:0;background:transparent;color:#B02A2A;cursor:pointer;font-size:16px;padding:4px 8px;border-radius:6px}.del:hover{background:#FBE4E1}
.ins{border:0;background:transparent;color:#1B7A3E;cursor:pointer;font-size:16px;padding:4px 6px;border-radius:6px}.ins:hover{background:#E8F6EC}
.pager{display:flex;gap:8px;align-items:center;justify-content:center;margin-top:10px;font-size:14px}
.final{display:flex;gap:12px;align-items:center;justify-content:space-between;flex-wrap:wrap;border-top:1px solid #E5E8EE;margin-top:14px;padding-top:14px}
.fn{padding:9px 10px;border:1px solid #D6DCE6;border-radius:8px;font:inherit;min-width:300px;direction:rtl}
.spin{display:inline-block;width:18px;height:18px;border:3px solid #ccd;border-top-color:#1F3A6E;border-radius:50%;animation:rt 1s linear infinite;vertical-align:middle}
@keyframes rt{to{transform:rotate(360deg)}}
.hide{display:none}
</style></head><body><div class="w">
<h1>تحويل ملف PDF (قطع السلة الغذائية) إلى CSV</h1>
<div class="s">ارفع ملف PDF، اضغط «استخراج البيانات»، صحّح ما تريد مباشرة في الجدول، ثم اضغط «تصدير وحفظ كـ CSV».</div>

<div class="c">
 <label class="drop" id="drop"><b>📄 اختر ملف PDF أو اسحبه هنا</b><span id="fn">ملف نصي صادر من النظام (غير ممسوح ضوئياً)</span>
 <input type="file" id="f" accept="application/pdf,.pdf" hidden></label>
 <div class="row"><button class="btn p" id="go">⚙ استخراج البيانات</button><span id="busy"></span></div>
</div>

<div id="err"></div>

<div class="c hide" id="ed">
 <div id="meta"></div>
 <div class="st" id="stats"></div>
 <div id="checks"></div>
 <div class="row tools">
  <input type="search" id="q" placeholder="🔍 بحث بالاسم أو رقم البطاقة…" style="min-width:240px">
  <select id="flt"><option value="">كل الصفوف</option><option value="f">التي تحتاج مراجعة فقط</option><option value="e">التي عدّلتها فقط</option></select>
  <button class="btn" id="addTop">＋ إضافة صف جديد في النهاية</button>
  <button class="btn" id="renum" title="يعيد ترقيم عمود «ت» من 1 حسب ترتيب الصفوف الحالي">↻ إعادة ترقيم التسلسل</button>
  <button class="btn" id="undo" disabled>↶ تراجع</button>
  <button class="btn r" id="reset">استعادة البيانات المستخرجة</button>
 </div>
 <div class="tw"><table><thead><tr id="th"></tr></thead><tbody id="tb"></tbody></table></div>
 <div class="pager" id="pager"></div>
 <div class="final">
  <div>اسم الملف: <input class="fn" id="outname"></div>
  <button class="btn g" id="export">💾 تصدير وحفظ كـ CSV</button>
 </div>
</div>
</div>

<script>
const $=i=>document.getElementById(i);
const E=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const COLS=["ت","البطاقة الجديدة","البطاقة القديمة","الاسم","الكلي","مستحق","محجوب","ملاحظة الاستخراج"];
const CLS=['num','cd','cd','nm','num','en','num','nt'];
const NUMC=new Set([0,1,2,4,5,6]);
let file=null, ROWS=[], ORIG=[], PRINTED={}, HIST=[], page=0; const PER=100;
let uid=0;

/* ---------- رفع واستخراج ---------- */
function setFile(f){if(!f)return;file=f;$('fn').textContent='✔ '+f.name+' ('+(f.size/1024).toFixed(0)+' KB)';$('drop').classList.add('ok')}
$('f').onchange=e=>setFile(e.target.files[0]);
['dragover','dragenter'].forEach(ev=>$('drop').addEventListener(ev,e=>e.preventDefault()));
$('drop').addEventListener('drop',e=>{e.preventDefault();setFile(e.dataTransfer.files[0])});
$('go').onclick=async()=>{
 if(!file){alert('اختر ملف PDF أولاً');return}
 if(ROWS.length&&dirty()&&!confirm('توجد تعديلات لم تُصدَّر. هل تريد استخراج ملف جديد وتجاهلها؟'))return;
 const fd=new FormData();fd.append('pdf',file);
 $('go').disabled=true;$('busy').innerHTML='<span class="spin"></span> جارٍ الاستخراج…';$('err').innerHTML='';
 try{
  const r=await fetch('/convert',{method:'POST',body:fd});const j=await r.json();if(!j.ok)throw new Error(j.error);
  ORIG=j.rows.map(r=>({id:++uid,v:r.slice(),o:r.slice()}));
  ROWS=ORIG.map(x=>({id:x.id,v:x.v.slice(),o:x.o}));
  PRINTED=j.printed||{}; HIST=[]; page=0; SAVED=JSON.stringify(ROWS.map(r=>r.v));
  $('outname').value=j.filename;
  const m=j.meta||{};
  $('meta').innerHTML=(m.agent||m.agency)?`<div class="m in">${m.agent?'الوكيل: <b>'+E(m.agent)+'</b>':''}${m.agency?' | الوكالة: <b>'+E(m.agency)+'</b>':''}${m.center?' | المركز: <b>'+E(m.center)+'</b>':''}${m.month?' | الشهر: <b>'+E(m.month)+'</b>':''}</div>`:'';
  $('ed').classList.remove('hide'); $('q').value=''; $('flt').value='';
  render();
  $('ed').scrollIntoView({behavior:'smooth'});
 }catch(e){$('err').innerHTML=`<div class="m e">✖ ${E(e.message||e)}</div>`}
 $('go').disabled=false;$('busy').innerHTML='';
};

/* ---------- أدوات ---------- */
const toLat=s=>String(s??'').replace(/[٠-٩]/g,d=>'٠١٢٣٤٥٦٧٨٩'.indexOf(d)).replace(/[۰-۹]/g,d=>'۰۱۲۳۴۵۶۷۸۹'.indexOf(d));
const isInt=s=>/^\d+$/.test(toLat(String(s).trim()));
const toInt=s=>isInt(s)?parseInt(toLat(s).trim(),10):0;
const akey=s=>String(s||'').replace(/[ً-ٰٟـ]/g,'').replace(/[أإآ]/g,'ا').replace(/ى/g,'ي').replace(/ة/g,'ه');
function cleanCell(j,val){
 let s=String(val??'').normalize('NFC').replace(/[​-‏‪-‮⁦-⁩﻿]/g,'');
 if(NUMC.has(j)) s=toLat(s).replace(/\s+/g,'');
 else s=s.replace(/\s+/g,' ').trim();
 return s;
}
function cellBad(j,s){
 if(j===0||j===4||j===5||j===6) return s!==''&&!isInt(s) || (j===5&&s==='');
 if(j===1) return !/^\d+$/.test(s);
 if(j===2) return s!==''&&!/^\d+$/.test(s);
 if(j===3) return s==='';
 return false;
}
function rowFlag(r){
 const v=r.v; const f=[];
 if(v[7]) f.push('n');
 if(isInt(v[4])&&isInt(v[5])&&toInt(v[4])!==toInt(v[5])+toInt(v[6])) f.push('sum');
 for(let j=0;j<7;j++) if(cellBad(j,v[j])) {f.push('bad');break}
 return f.length>0;
}
let SAVED='';
const dirty=()=>JSON.stringify(ROWS.map(r=>r.v))!==SAVED;
const edited=r=>!r.o||r.v.some((x,j)=>j>0&&x!==r.o[j]);  // تغيّر الترقيم وحده لا يُعد تعديلاً
function snap(){HIST.push(JSON.stringify(ROWS));if(HIST.length>80)HIST.shift();$('undo').disabled=false}
$('undo').onclick=()=>{if(!HIST.length)return;ROWS=JSON.parse(HIST.pop());ROWS.forEach(r=>{const o=ORIG.find(x=>x.id===r.id);r.o=o?o.o:null});$('undo').disabled=!HIST.length;render()};

/* ---------- العرض ---------- */
function visible(){
 const q=akey($('q').value.trim()), qd=toLat($('q').value.trim()), fl=$('flt').value;
 return ROWS.map((r,i)=>i).filter(i=>{const r=ROWS[i];
  if(fl==='f'&&!rowFlag(r))return false; if(fl==='e'&&!edited(r))return false;
  if(!q)return true; return akey(r.v[3]).includes(q)||(qd&&(r.v[1].includes(qd)||r.v[2].includes(qd)||r.v[0]===qd));});
}
function render(){
 $('th').innerHTML='<th>#</th>'+COLS.map(c=>`<th>${E(c)}</th>`).join('')+'<th>إجراء</th>';
 const vis=visible(); const pages=Math.max(1,Math.ceil(vis.length/PER)); page=Math.min(page,pages-1);
 const part=vis.slice(page*PER,(page+1)*PER);
 $('tb').innerHTML=part.map(i=>{const r=ROWS[i];
  return `<tr data-i="${i}" class="${rowFlag(r)?'f':''} ${edited(r)?'ed':''}"><td class="k">${i+1}</td>`+
   r.v.map((x,j)=>`<td class="${CLS[j]}"><input data-j="${j}" value="${E(x)}" class="${cellBad(j,x)?'bad':''}"${NUMC.has(j)?' inputmode="numeric"':''}></td>`).join('')+
   `<td style="white-space:nowrap"><button class="ins" title="إدراج صف فارغ بعد هذا الصف" data-a="ins">＋</button><button class="del" title="حذف الصف" data-a="del">✕</button></td></tr>`}).join('')
   || `<tr><td colspan="${COLS.length+2}" style="padding:20px;color:#8A94A6">لا توجد صفوف مطابقة</td></tr>`;
 $('pager').innerHTML=pages>1?`<button class="btn" data-p="-1">◀ السابق</button><span>صفحة ${page+1} من ${pages} — ${vis.length} صف</span><button class="btn" data-p="1">التالي ▶</button>`:`<span>${vis.length} صف</span>`;
 stats();
}
function stats(){
 const S={tot:0,ent:0,blk:0}; ROWS.forEach(r=>{S.tot+=toInt(r.v[4]);S.ent+=toInt(r.v[5]);S.blk+=toInt(r.v[6])});
 const nFl=ROWS.filter(rowFlag).length;
 $('stats').innerHTML=`<div><b>${ROWS.length.toLocaleString('en')}</b><span>عدد الصفوف</span></div><div><b>${S.tot.toLocaleString('en')}</b><span>الكلي</span></div><div><b>${S.ent.toLocaleString('en')}</b><span>مستحق</span></div><div><b>${S.blk.toLocaleString('en')}</b><span>محجوب</span></div>`;
 const ch=[];
 const seq=ROWS.map(r=>r.v[0]); const seqOK=seq.every((s,i)=>toInt(s)===i+1&&isInt(s));
 ch.push(seqOK?['ok',`التسلسل متصل من 1 إلى ${ROWS.length}`]:['wn','التسلسل غير متصل بعد التعديل – اضغط «إعادة ترقيم التسلسل» إن أردت ترقيماً متصلاً']);
 const lab={tot:'الكلي',ent:'المستحق',blk:'المحجوب'};
 for(const k of ['tot','ent','blk']) if(PRINTED[k]!=null) ch.push([PRINTED[k]===S[k]?'ok':'e',`مجموع ${lab[k]} ${S[k].toLocaleString('en')} مقابل المطبوع في ملف الـPDF ${PRINTED[k].toLocaleString('en')}`]);
 const cards=ROWS.map(r=>r.v[1]).filter(Boolean); const dup=cards.length-new Set(cards).size;
 if(dup) ch.push(['e',`${dup} رقم بطاقة مكرر`]);
 if(nFl) ch.push(['wn',`${nFl} صف يحتاج مراجعة (ملوّن). بعد تصحيح الاسم امسح نص «ملاحظة الاستخراج» ليختفي التنبيه.`]);
 const d=ROWS.filter(edited).length, del=ORIG.filter(o=>!ROWS.some(r=>r.id===o.id)).length;
 if(d||del) ch.push(['in',`تعديلاتك: ${d} صف معدّل/مضاف، ${del} صف محذوف.`]);
 $('checks').innerHTML=ch.map(c=>`<div class="m ${c[0]}">${c[0]=='ok'?'✔':c[0]=='e'?'✖':c[0]=='in'?'✎':'⚠'} ${E(c[1])}</div>`).join('');
}

/* ---------- التحرير ---------- */
let typing=null;
$('tb').addEventListener('focusin',e=>{if(e.target.tagName==='INPUT')typing=JSON.stringify(ROWS)});
$('tb').addEventListener('input',e=>{const t=e.target; if(t.tagName!=='INPUT')return;
 const tr=t.closest('tr'), r=ROWS[+tr.dataset.i], j=+t.dataset.j;
 r.v[j]=cleanCell(j,t.value); t.classList.toggle('bad',cellBad(j,r.v[j]));
 tr.classList.toggle('f',rowFlag(r)); tr.classList.toggle('ed',edited(r)); stats();});
$('tb').addEventListener('change',e=>{const t=e.target; if(t.tagName!=='INPUT')return;
 const r=ROWS[+t.closest('tr').dataset.i]; t.value=r.v[+t.dataset.j];
 if(typing&&typing!==JSON.stringify(ROWS)){HIST.push(typing);if(HIST.length>80)HIST.shift();$('undo').disabled=false} typing=null;});
$('tb').addEventListener('keydown',e=>{ if(e.key==='Enter'&&e.target.tagName==='INPUT'){e.preventDefault();
 const td=e.target.closest('td'), j=[...td.parentNode.children].indexOf(td), nx=td.parentNode[e.shiftKey?'previousElementSibling':'nextElementSibling'];
 if(nx&&nx.children[j]){const i=nx.children[j].querySelector('input'); if(i){i.focus();i.select()}} }});
$('tb').addEventListener('click',e=>{const b=e.target.closest('button'); if(!b)return; const i=+b.closest('tr').dataset.i;
 if(b.dataset.a==='del'){ if(!confirm(`حذف الصف: ${ROWS[i].v[3]||'(فارغ)'} – ${ROWS[i].v[1]||''}؟`))return; snap(); ROWS.splice(i,1); render(); }
 if(b.dataset.a==='ins'){ snap(); ROWS.splice(i+1,0,{id:++uid,v:['','','','','','','0',''],o:null}); render(); focusRow(i+1); }});
$('pager').addEventListener('click',e=>{const b=e.target.closest('button'); if(!b)return; page+= +b.dataset.p; render(); $('ed').querySelector('.tw').scrollTop=0;});
$('q').addEventListener('input',()=>{page=0;render()});
$('flt').addEventListener('change',()=>{page=0;render()});
$('addTop').onclick=()=>{snap(); ROWS.push({id:++uid,v:[String(ROWS.length+1),'','','','','','0',''],o:null}); $('q').value='';$('flt').value=''; page=Math.ceil(ROWS.length/PER)-1; render(); focusRow(ROWS.length-1);};
function focusRow(i){ const tr=$('tb').querySelector(`tr[data-i="${i}"]`); if(!tr){page=Math.floor(i/PER);render();return focusRow(i)} const inp=tr.querySelector('input[data-j="1"]'); tr.scrollIntoView({block:'center'}); inp&&inp.focus(); }
$('renum').onclick=()=>{snap(); ROWS.forEach((r,i)=>r.v[0]=String(i+1)); render();};
$('reset').onclick=()=>{ if(!confirm('استعادة البيانات كما استُخرجت من الـPDF؟ ستُفقد كل التعديلات.'))return; snap(); ROWS=ORIG.map(x=>({id:x.id,v:x.o.slice(),o:x.o})); page=0; render(); };

/* ---------- التصدير (UTF-8 with BOM) ---------- */
$('export').onclick=()=>{
 if(document.activeElement&&document.activeElement.tagName==='INPUT') document.activeElement.blur();
 const bad=ROWS.filter(r=>r.v.slice(0,7).some((x,j)=>cellBad(j,x)));
 const dups=(()=>{const s=new Set(),d=new Set();ROWS.forEach(r=>{if(s.has(r.v[1]))d.add(r.v[1]);s.add(r.v[1])});return [...d]})();
 if((bad.length||dups.length)&&!confirm(`تنبيه قبل التصدير:\n${bad.length?`• ${bad.length} صف فيه خلية فارغة أو غير رقمية (مظللة بالأحمر)\n`:''}${dups.length?`• أرقام بطاقات مكررة: ${dups.slice(0,5).join('، ')}\n`:''}\nهل تريد التصدير رغم ذلك؟`))return;
 const q=s=>{s=String(s??''); return /[",\r\n]/.test(s)?'"'+s.replace(/"/g,'""')+'"':s};
 const lines=[COLS.map(q).join(',')].concat(ROWS.map(r=>r.v.map(q).join(',')));
 const blob=new Blob(['﻿'+lines.join('\r\n')+'\r\n'],{type:'text/csv;charset=utf-8'});
 let name=($('outname').value||'بيانات').trim().replace(/[\\/:*?"<>|]/g,''); if(!/\.csv$/i.test(name)) name+='.csv';
 const a=document.createElement('a'); a.href=URL.createObjectURL(blob); a.download=name; document.body.appendChild(a); a.click();
 setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove()},1000);
 SAVED=JSON.stringify(ROWS.map(r=>r.v));
 const m=document.createElement('div'); m.className='m ok'; m.textContent=`✔ تم حفظ ${name} (${ROWS.length} صف) بترميز UTF-8 with BOM`; $('checks').prepend(m);
};
window.addEventListener('beforeunload',e=>{ if(ROWS.length&&dirty()){e.preventDefault();e.returnValue=''} });
</script></body></html>"""

@app.get("/")
def index():
    return Response(UI, mimetype="text/html; charset=utf-8")

@app.post("/convert")
def convert():
    f = request.files.get("pdf")
    if not f or not f.filename:
        return jsonify(ok=False, error="لم يُرفع أي ملف.")
    data = f.read()
    if not data.startswith(b"%PDF"):
        return jsonify(ok=False, error="الملف ليس PDF صالحاً.")
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
    try:
        tmp.write(data); tmp.close()
        recs, meta, printed = extract(tmp.name)
    except Exception as ex:
        return jsonify(ok=False, error=f"تعذّرت قراءة الملف: {ex}")
    finally:
        try: os.unlink(tmp.name)
        except OSError: pass
    if not recs:
        return jsonify(ok=False, error="لم يُعثر على جدول بيانات. تأكد أن الملف نصي (غير ممسوح ضوئياً) وأن فيه عناوين الأعمدة: ت، رقم البطاقة، اسم رب الأسرة، الكلية، المستحقة، المحجوبين.")
    rows = list(csv.reader(io.StringIO(to_csv(recs).decode("utf-8-sig"))))[1:]
    stem = os.path.splitext(os.path.basename(f.filename))[0]
    stem = re.sub(r'[\\/:*?"<>|]', "", stem) or "بيانات"
    # لا تنزيل تلقائي: تُعاد البيانات للواجهة للتحرير، والتصدير يتم من زر «تصدير وحفظ كـ CSV»
    return jsonify(ok=True, filename=stem + ".csv", rows=rows, printed=printed, meta=parse_meta(meta))

def cli(paths):
    """بدون واجهة: python pdf_to_csv.py ملف1.pdf ملف2.pdf ..."""
    for p in paths:
        recs, meta, printed = extract(p)
        out = os.path.splitext(p)[0] + ".csv"
        with open(out, "wb") as fh:
            fh.write(to_csv(recs))
        chk, _ = checks(recs, printed)
        print(f"{p} → {out}  ({len(recs)} صف)")
        for c in chk:
            print("   ", "✔" if c[0] == "ok" else "✖" if c[0] == "e" else "⚠", c[1])

def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]; s.close(); return ip
    except OSError:
        return "127.0.0.1"

if __name__ == "__main__":
    if len(sys.argv) > 1:
        cli(sys.argv[1:])
    else:
        port = int(os.environ.get("PORT", "5000"))
        print(f"الواجهة تعمل الآن:\n  على هذا الحاسوب: http://127.0.0.1:{port}\n  من جهاز آخر على نفس الشبكة: http://{lan_ip()}:{port}\n(اضغط Ctrl+C للإيقاف)")
        threading.Timer(1.2, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
        app.run(host="0.0.0.0", port=port, debug=False, threaded=True)
