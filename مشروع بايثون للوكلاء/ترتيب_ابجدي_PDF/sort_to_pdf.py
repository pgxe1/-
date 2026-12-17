# -*- coding: utf-8 -*-
"""
ترتيب الأسماء أبجدياً من ملف CSV وتصديرها PDF (A4 عمودي – RTL)
------------------------------------------------------------------
الأعمدة في الـ PDF من اليمين إلى اليسار:
    ت | رقم البطاقة | اسم رب الأسرة | الأفراد المستحقة | المحجوبون

التشغيل على ويندوز:
    pip install -r requirements.txt
    python -m playwright install chromium
    python sort_to_pdf.py          ← يفتح الواجهة على http://127.0.0.1:5050

بدون واجهة:
    python sort_to_pdf.py ملف.csv  ← يكتب ملف_مرتب.pdf بجانبه
"""
import csv, html as H, io, os, re, socket, sys, tempfile, threading, time, unicodedata, uuid, webbrowser
from urllib.parse import quote
from flask import Flask, Response, jsonify, request

# ============================================================
#  أدوات النص العربي
# ============================================================
_AR_DIG = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_HIDDEN = re.compile(r"[\u200B-\u200F\u202A-\u202E\u2066-\u2069\uFEFF]")

def clean_ar(s):
    """لا يغيّر الحروف: يزيل المحارف الخفية والتطويل ويوحّد المسافات فقط."""
    s = unicodedata.normalize("NFC", str(s or ""))
    s = _HIDDEN.sub("", s).replace("\u0640", "")
    return re.sub(r"\s+", " ", s).strip()

def clean_num(s):
    return re.sub(r"\D", "", str(s or "").translate(_AR_DIG))

def ar_key(s):
    """مفتاح الترتيب الأبجدي العربي (أ إ آ ء ← ا، ى ئ ← ي، ة ← ه، ؤ ← و، بدون تشكيل)."""
    s = re.sub(r"[\u064B-\u065F\u0670]", "", clean_ar(s))
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ٱ", "ا"), ("ء", "ا"),
                 ("ى", "ي"), ("ئ", "ي"), ("ة", "ه"), ("ؤ", "و")):
        s = s.replace(a, b)
    return s

def E(s):
    return H.escape(str(s if s is not None else ""), quote=True)

def N(x):
    """رقم معزول الاتجاه لا يلتف ولا ينقلب."""
    return f'<span class="n">{E(x)}</span>'

def fmt(x):
    return f"{x:,}"

# ============================================================
#  قراءة CSV
# ============================================================
def decode_bytes(b):
    for enc in ("utf-8-sig", "cp1256", "utf-16"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            pass
    return b.decode("utf-8", errors="replace")

def parse_csv(raw):
    text = decode_bytes(raw)
    lines = [l for l in text.splitlines() if l.strip()]
    if len(lines) < 2:
        raise ValueError("الملف فارغ أو لا يحتوي إلا على صف العناوين.")
    delim = max(("\t", ";", ","), key=lambda d: lines[0].count(d))
    rows = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=delim))
    hdr = [ar_key(h).replace(" ", "").lower() for h in rows[0]]

    def find(*preds):
        for pred in preds:
            for i, h in enumerate(hdr):
                if pred(h):
                    return i
        return -1
    ix = {
        # البطاقة: «الجديدة» أولاً، ثم أي عمود بطاقة ليس «القديمة»
        "card": find(lambda h: "جديد" in h, lambda h: "بطاقه" in h and "قديم" not in h, lambda h: h in ("card", "new")),
        "name": find(lambda h: "اسم" in h, lambda h: h == "name"),
        "ent": find(lambda h: "مستحق" in h, lambda h: h == "ent"),
        "blk": find(lambda h: "محجوب" in h, lambda h: h == "blk"),
        "tot": find(lambda h: "كلي" in h, lambda h: h == "total"),
    }
    miss = [n for k, n in (("card", "رقم البطاقة"), ("name", "الاسم"), ("ent", "مستحق")) if ix[k] < 0]
    if miss:
        raise ValueError(f"لم أجد الأعمدة: {'، '.join(miss)}. العناوين الموجودة: {' | '.join(rows[0])}")
    get = lambda r, k: r[ix[k]] if 0 <= ix[k] < len(r) else ""
    out, skipped = [], 0
    for r in rows[1:]:
        card, name = clean_num(get(r, "card")), clean_ar(get(r, "name"))
        if not card and not name:
            skipped += 1
            continue
        ent = clean_num(get(r, "ent"))
        blk = clean_num(get(r, "blk")) if ix["blk"] >= 0 else ""
        if blk == "" and ix["tot"] >= 0 and clean_num(get(r, "tot")) and ent:
            blk = str(int(clean_num(get(r, "tot"))) - int(ent))
        out.append({"card": card, "name": name, "ent": ent or "0", "blk": blk or "0"})
    return out, skipped

def sort_rows(rows):
    # ترتيب أبجدي حسب اسم رب الأسرة فقط؛ عند تطابق الاسم يُرتّب برقم البطاقة لثبات النتيجة
    return sorted(rows, key=lambda r: (ar_key(r["name"]), r["card"].zfill(15)))

# ============================================================
#  التصميم (نفس طابع قائمة التوزيع)
# ============================================================
CSS = r"""
:root{--navy:#1F3A6E;--khaki:#CFC8A0;--khaki2:#C4BC92;--cream:#FFF7D6;--brown:#8A4B00;
--green:#1B7A3E;--greenbg:#E8F6EC;--red:#B02A2A;--redbg:#FBE4E1;--blue:#2F5DD0}
*{box-sizing:border-box;letter-spacing:0 !important}
html,body{margin:0;background:#E9ECF2}
body{font-family:'Cairo','Tahoma','Segoe UI','Arial',sans-serif;color:#111}
.n{direction:ltr;unicode-bidi:isolate;display:inline-block;white-space:nowrap}
.pages{display:flex;flex-direction:column;align-items:center;gap:14px;padding:14px 0}
.page{width:210mm;height:297mm;background:#fff;box-shadow:0 2px 10px rgba(20,30,60,.18);overflow:hidden;
  padding:8mm 9mm 0 9mm;display:flex;flex-direction:column}
.pbody{flex:1;min-height:0}
.pfoot{height:9mm;flex:none;display:flex;justify-content:space-between;align-items:center;
  border-top:.6pt solid #9AA6BF;font-size:9pt;color:#334;margin-top:1mm}
.pfoot .a{color:var(--navy);font-weight:700}
.tbar{background:var(--khaki2);text-align:center;font-weight:800;font-size:16pt;padding:1.4mm;border:.6pt solid var(--navy)}
.info{text-align:center;font-weight:700;font-size:10.5pt;padding:1.6mm 0}
.sum{display:grid;grid-template-columns:repeat(3,1fr);margin-bottom:2mm;border:.6pt solid var(--navy)}
.sum .l{color:#fff;text-align:center;font-weight:700;font-size:9.5pt;padding:.7mm}
.sum .v{text-align:center;font-weight:800;font-size:14pt}
table.d{width:192mm;border-collapse:collapse;table-layout:fixed}
table.d th{background:var(--khaki);border:.6pt solid var(--navy);font-size:11pt;font-weight:800;
  padding:.8mm .5mm;text-align:center;height:10mm;line-height:1.2}
table.d td{border:.6pt solid var(--navy);padding:0 1.5mm;text-align:center;vertical-align:middle;overflow:hidden}
/* عمود التسلسل: عرض ثابت، بلا التفاف، بلا تداخل مع العمود المجاور */
table.d td.seq{white-space:nowrap;padding:0 .5mm;font-weight:700;font-variant-numeric:tabular-nums;text-overflow:clip}
table.d td.c{background:var(--cream);color:var(--brown);font-size:13pt;font-weight:600;white-space:nowrap}
table.d td.nm{text-align:right;font-weight:800;font-size:13.5pt;line-height:1.15;word-break:keep-all;overflow-wrap:normal;hyphens:none}
table.d td.e{background:var(--greenbg);color:var(--green);font-weight:800;font-size:16pt;white-space:nowrap}
table.d td.b{font-weight:700;font-size:14pt;white-space:nowrap}
table.d td.b.on{background:var(--redbg);color:var(--red)}
/* أسرة محجوبة بالكامل (مستحق = 0 والمحجوب > 0): تظليل كل خانات السطر بلون المحجوب */
tr.fb td{background:var(--redbg) !important;color:var(--red) !important}
tr.fb td .dl,tr.fb td b,tr.fb td div{color:var(--red) !important;background:transparent !important}

table.d tr.tot td{background:#F1EFE2;font-weight:800;font-size:11.5pt}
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
FOOTER = "تقرير عمل داخلي – غير بديل عن المستندات الرسمية"
COLS_MM = [("ت", 14), ("رقم البطاقة", 32), ("اسم رب الأسرة", 100), ("الأفراد المستحقة", 23), ("المحجوبون", 23)]  # المجموع 192 ملم

def seq_font(total):
    """حجم خط التسلسل حسب عدد الخانات حتى لا يلتف الرقم أبداً (عمود 14 ملم)."""
    return {1: 13, 2: 13, 3: 13, 4: 11}.get(len(str(max(1, total))), 9)

def build_html(rows, cfg):
    per = max(5, min(40, int(cfg.get("per") or 21)))
    title = clean_ar(cfg.get("title")) or "قائمة الأسماء مرتبة أبجدياً"
    info = [f"الوكيل: {E(clean_ar(cfg['agent']))}" if cfg.get("agent") else "",
            f"الوكالة: {N(clean_ar(cfg['agency']))}" if cfg.get("agency") else "",
            f"المركز: {N(clean_ar(cfg['center']))}" if cfg.get("center") else "",
            f"الفترة: {E(clean_ar(cfg['month']))}" if cfg.get("month") else ""]
    info = " &nbsp;|&nbsp; ".join(x for x in info if x)
    toi = lambda s: int(s) if s.isdigit() else 0
    S_ent, S_blk = sum(toi(r["ent"]) for r in rows), sum(toi(r["blk"]) for r in rows)
    head = (f'<div class="tbar">{E(title)}</div>' + (f'<div class="info">{info}</div>' if info else '<div style="height:2mm"></div>') +
            f'<div class="sum"><div><div class="l" style="background:var(--blue)">عدد العوائل</div><div class="v" style="color:var(--blue)">{N(fmt(len(rows)))}</div></div>'
            f'<div><div class="l" style="background:#1E8E4E">الأفراد المستحقة</div><div class="v" style="color:#1E8E4E">{N(fmt(S_ent))}</div></div>'
            f'<div><div class="l" style="background:#C0392B">المحجوبون</div><div class="v" style="color:#C0392B">{N(fmt(S_blk))}</div></div></div>')
    # ارتفاع الصفوف يُضبط آلياً في كل صفحة (fitPages) ليملأ الورقة حتى التذييل دون تداخل
    sf = seq_font(len(rows))
    thead = "<colgroup>" + "".join(f'<col style="width:{w}mm">' for _, w in COLS_MM) + "</colgroup><tr>" + \
            "".join(f"<th>{h}</th>" for h, _ in COLS_MM) + "</tr>"
    chunks = [rows[i:i + per] for i in range(0, len(rows), per)] or [[]]
    pages = []
    for pi, part in enumerate(chunks):
        body = ""
        for k, r in enumerate(part):
            seq = pi * per + k + 1          # إعادة الترقيم بعد الترتيب: 1، 2، 3 ...
            blk_on = " on" if toi(r["blk"]) > 0 else ""
            # محجوبة بالكامل: لا أفراد مستحقون وكل الأفراد محجوبون
            fb = " fb" if toi(r["ent"]) == 0 and toi(r["blk"]) > 0 else ""
            body += (f'<tr class="r{fb}"><td class="seq" style="font-size:{sf}pt">{N(seq)}</td>'
                     f'<td class="c">{N(r["card"])}</td><td class="nm">{E(r["name"])}</td>'
                     f'<td class="e">{N(r["ent"])}</td><td class="b{blk_on}">{N(r["blk"])}</td></tr>')
        if pi == len(chunks) - 1:
            body += (f'<tr class="tot" style="height:9mm"><td></td><td></td><td class="nm" style="font-size:11.5pt">المجموع الكلي ({N(fmt(len(rows)))} عائلة)</td>'
                     f'<td class="e" style="font-size:13pt">{N(fmt(S_ent))}</td><td class="b" style="font-size:12pt">{N(fmt(S_blk))}</td></tr>')
        pages.append(f'{head if pi == 0 else ""}<table class="d fit" data-per="{per}" data-max="14">{thead}{body}</table>')
    n = len(pages)
    agent = clean_ar(cfg.get("agent"))
    foot_mid = f"<span>الوكيل: {E(agent)}</span>" if agent else "<span></span>"
    secs = "".join(f'<section class="page"><div class="pbody">{b}</div><div class="pfoot"><span class="a">{FOOTER}</span>'
                   f'{foot_mid}<span>صفحة {N(i)} من {N(n)}</span></div></section>' for i, b in enumerate(pages, 1))
    return (f'<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><title>{E(title)}</title>'
            f'{FONT_LINK}<style>{CSS}{FIT_CSS}</style></head><body><div class="pages">{secs}</div>{FIT_JS}</body></html>')

# ============================================================
#  PDF عبر Chromium (يحافظ على اتصال الحروف العربية)
# ============================================================
CHECK_JS = """() => {
  const bad=[];
  document.querySelectorAll('.page').forEach((pg,i)=>{const b=pg.querySelector('.pbody');
    if(b.scrollHeight>b.clientHeight+1) bad.push('محتوى يتجاوز حدود الصفحة '+(i+1)+' (اسم طويل جداً؟ قلّل عدد الأسماء في الصفحة)');});
  document.querySelectorAll('td.seq').forEach(td=>{const s=td.querySelector('.n');
    if(s && (s.getBoundingClientRect().width>td.clientWidth || s.getClientRects().length>1)) bad.push('رقم تسلسل لا يتسع: '+td.textContent);});
  document.querySelectorAll('.page').forEach((pg,i)=>{const t=pg.querySelector('table.fit'),f=pg.querySelector('.pfoot');
    if(t&&f&&t.getBoundingClientRect().bottom>f.getBoundingClientRect().top) bad.push('الجدول يلامس التذييل في الصفحة '+(i+1));});
  const seq=[...document.querySelectorAll('td.seq')].map(t=>+t.textContent);
  return {bad:bad.slice(0,15), seqOK: seq.every((v,i)=>v===i+1), n: seq.length};
}"""

def html_to_pdf(html_text, pdf_path):
    from playwright.sync_api import sync_playwright
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
        f.write(html_text)
        hp = f.name
    try:
        with sync_playwright() as p:
            b = p.chromium.launch()
            pg = b.new_page()
            pg.goto("file:///" + hp.replace("\\", "/"), wait_until="load", timeout=30000)
            try:
                pg.wait_for_load_state("networkidle", timeout=5000)
            except Exception:
                pass
            pg.evaluate("document.fonts.ready")
            pg.evaluate("fitPages()")
            chk = pg.evaluate(CHECK_JS)
            pg.pdf(path=pdf_path, prefer_css_page_size=True, print_background=True)
            b.close()
    finally:
        os.unlink(hp)
    return chk

# ============================================================
#  المعالجة
# ============================================================
BASE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(BASE, "المخرجات")
RESULTS = {}

def safe(s):
    return re.sub(r"\s+", "_", re.sub(r'[\\/:*?"<>|]', "", str(s).strip())) or "قائمة"

def process(raw, cfg, stem):
    rows, skipped = parse_csv(raw)
    if not rows:
        raise ValueError("لا توجد سجلات في الملف.")
    rows = sort_rows(rows)
    html_text = build_html(rows, cfg)
    os.makedirs(OUT, exist_ok=True)
    name = f"{safe(cfg.get('agent') or stem)}_مرتب_أبجدياً"
    pdf_path = os.path.join(OUT, name + ".pdf")
    warns = []
    if skipped:
        warns.append(f"تم تجاهل {skipped} صف فارغ.")
    cards = [r["card"] for r in rows if r["card"]]
    if len(cards) != len(set(cards)):
        warns.append(f"{len(cards) - len(set(cards))} رقم بطاقة مكرر في الملف (أُبقيت كما هي).")
    empty = [r for r in rows if not r["name"] or not r["card"]]
    if empty:
        warns.append(f"{len(empty)} سجل بدون اسم أو رقم بطاقة.")
    pdf_ok, checks = True, None
    try:
        checks = html_to_pdf(html_text, pdf_path)
        warns += checks["bad"]
        if not checks["seqOK"]:
            warns.append("خلل في التسلسل!")
    except Exception as ex:
        pdf_ok = False
        warns.append(f"تعذّر توليد PDF تلقائياً ({ex.__class__.__name__}). شغّل: python -m playwright install chromium — أو افتح «المعاينة» واطبعها PDF من المتصفح.")
    return dict(rows=rows, html=html_text, pdf=pdf_path if pdf_ok else None, name=name, warns=warns,
                pages=html_text.count('class="page"'))

# ============================================================
#  واجهة المتصفح
# ============================================================
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 30 * 1024 * 1024

UI = r"""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>ترتيب الأسماء أبجدياً</title>
<style>
*{box-sizing:border-box;letter-spacing:0}body{margin:0;background:#EEF1F6;color:#1A2233;font-family:'Cairo','Tahoma','Segoe UI',Arial,sans-serif}
.w{max-width:960px;margin:22px auto;padding:0 16px 40px}h1{margin:0 0 4px;color:#16305C;font-size:24px}.s{color:#5B6576;margin-bottom:14px}
.c{background:#fff;border:1px solid #D6DCE6;border-radius:12px;padding:16px;margin-bottom:14px}.c h2{font-size:16px;margin:0 0 10px;color:#1F3A6E}
.g{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}.g label{display:block;font-size:12.5px;color:#5B6576;margin-bottom:3px}
.g input{width:100%;padding:8px;border:1px solid #D6DCE6;border-radius:8px;font:inherit}
.drop{display:block;border:2px dashed #9DB4E8;border-radius:12px;padding:24px;text-align:center;cursor:pointer;background:#F6F9FF}
.drop.ok{border-color:#1B7A3E;background:#EEF9F1}.drop b{display:block;font-size:18px;color:#1F3A6E;margin-bottom:6px}
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-top:12px}
.btn{border:1px solid #D6DCE6;background:#fff;color:#1F3A6E;border-radius:10px;padding:11px 20px;font:inherit;font-weight:700;cursor:pointer;text-decoration:none;display:inline-block}
.p{background:#1F3A6E;color:#fff;border-color:#1F3A6E}.p:disabled{opacity:.5;cursor:wait}.gr{background:#1B7A3E;color:#fff;border-color:#1B7A3E}
.m{padding:9px 12px;border-radius:8px;margin:6px 0;font-size:14px}.ok{background:#E8F6EC;color:#1B7A3E}.e{background:#FBE4E1;color:#B02A2A}.wn{background:#FFF1DE;color:#7A4300}
table{border-collapse:collapse;width:100%;font-size:14px;margin-top:10px}th{background:#CFC8A0;border:1px solid #1F3A6E;padding:6px}
td{border:1px solid #1F3A6E;padding:5px;text-align:center}td.nm{text-align:right;font-weight:700}td.cd{background:#FFF7D6;color:#8A4B00}td.en{background:#E8F6EC;color:#1B7A3E;font-weight:700}
.spin{display:inline-block;width:18px;height:18px;border:3px solid #ccd;border-top-color:#1F3A6E;border-radius:50%;animation:r 1s linear infinite;vertical-align:middle}@keyframes r{to{transform:rotate(360deg)}}
</style></head><body><div class="w">
<h1>ترتيب الأسماء أبجدياً وتصديرها PDF</h1>
<div class="s">ارفع ملف CSV ← تُرتَّب السجلات حسب اسم رب الأسرة ويُعاد ترقيم التسلسل ← نزّل الـ PDF.</div>
<div class="c"><h2>١. ملف CSV</h2>
 <label class="drop" id="drop"><b>📂 اختر ملف CSV أو اسحبه هنا</b><span id="fn">أعمدة مطلوبة: رقم البطاقة، الاسم، مستحق (والمحجوب اختياري)</span>
 <input type="file" id="f" accept=".csv,.txt,.tsv" hidden></label></div>
<div class="c"><h2>٢. بيانات الترويسة (اختيارية)</h2><div class="g">
 <div><label>عنوان الورقة</label><input id="title" value="قائمة الأسماء مرتبة أبجدياً"></div>
 <div><label>اسم الوكيل</label><input id="agent"></div><div><label>الفترة / الشهر</label><input id="month"></div>
 <div><label>رقم الوكالة</label><input id="agency"></div><div><label>رقم المركز</label><input id="center"></div>
 <div><label>عدد الأسماء في الصفحة</label><input id="per" type="number" value="21" min="5" max="40"></div></div>
 <div class="row"><button class="btn p" id="go">⇅ ترتيب أبجدي وتوليد PDF</button><span id="busy"></span></div></div>
<div id="res"></div></div>
<script>
const $=i=>document.getElementById(i);let file=null;
const E=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function setFile(f){if(!f)return;file=f;$('fn').textContent='✔ '+f.name;$('drop').classList.add('ok')}
$('f').onchange=e=>setFile(e.target.files[0]);
['dragover','dragenter'].forEach(v=>$('drop').addEventListener(v,e=>e.preventDefault()));
$('drop').addEventListener('drop',e=>{e.preventDefault();setFile(e.dataTransfer.files[0])});
$('go').onclick=async()=>{
 if(!file){alert('اختر ملف CSV أولاً');return}
 const fd=new FormData();fd.append('csv',file);['title','agent','month','agency','center','per'].forEach(k=>fd.append(k,$(k).value));
 $('go').disabled=true;$('busy').innerHTML='<span class="spin"></span> جارٍ الترتيب والتوليد…';$('res').innerHTML='';
 try{const r=await fetch('/process',{method:'POST',body:fd});const j=await r.json();if(!j.ok)throw new Error(j.error);
  let h=`<div class="c"><div class="m ok">✔ تم ترتيب ${j.count.toLocaleString('en')} سجلاً أبجدياً وإعادة ترقيمها من 1 إلى ${j.count.toLocaleString('en')} — ${j.pages} صفحة</div>`;
  h+=j.warns.map(w=>`<div class="m wn">⚠ ${E(w)}</div>`).join('');
  h+='<div class="row">'+(j.pdf?`<a class="btn gr" href="/pdf/${j.id}">⬇ تنزيل PDF</a>`:'')+`<a class="btn" target="_blank" href="/preview/${j.id}">👁 معاينة (وطباعة من المتصفح)</a></div>`;
  h+='<div style="margin-top:10px;color:#5B6576">أول 15 سجلاً بعد الترتيب:</div><table><tr><th>ت</th><th>رقم البطاقة</th><th>اسم رب الأسرة</th><th>الأفراد المستحقة</th><th>المحجوبون</th></tr>';
  j.sample.forEach((r,i)=>h+=`<tr><td>${i+1}</td><td class="cd">${E(r.card)}</td><td class="nm">${E(r.name)}</td><td class="en">${E(r.ent)}</td><td>${E(r.blk)}</td></tr>`);
  $('res').innerHTML=h+'</table></div>';
 }catch(e){$('res').innerHTML=`<div class="m e">✖ ${E(e.message||e)}</div>`}
 $('go').disabled=false;$('busy').innerHTML='';};
</script></body></html>"""

@app.get("/")
def index():
    return Response(UI, mimetype="text/html; charset=utf-8")

@app.post("/process")
def do_process():
    f = request.files.get("csv")
    if not f or not f.filename:
        return jsonify(ok=False, error="لم يُرفع أي ملف.")
    cfg = {k: request.form.get(k, "") for k in ("title", "agent", "month", "agency", "center", "per")}
    try:
        res = process(f.read(), cfg, os.path.splitext(os.path.basename(f.filename))[0])
    except Exception as ex:
        return jsonify(ok=False, error=str(ex))
    fid = uuid.uuid4().hex
    if len(RESULTS) > 30:
        RESULTS.pop(next(iter(RESULTS)))
    RESULTS[fid] = res
    return jsonify(ok=True, id=fid, count=len(res["rows"]), pages=res["pages"], warns=res["warns"],
                   pdf=bool(res["pdf"]), sample=res["rows"][:15])

@app.get("/pdf/<fid>")
def get_pdf(fid):
    res = RESULTS.get(fid)
    if not res or not res["pdf"] or not os.path.exists(res["pdf"]):
        return Response("انتهت صلاحية الملف، أعد التوليد.", 404, mimetype="text/plain; charset=utf-8")
    with open(res["pdf"], "rb") as fh:
        data = fh.read()
    return Response(data, mimetype="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename=\"list.pdf\"; filename*=UTF-8''{quote(res['name'] + '.pdf')}"})

@app.get("/preview/<fid>")
def preview(fid):
    res = RESULTS.get(fid)
    if not res:
        return Response("انتهت صلاحية المعاينة.", 404, mimetype="text/plain; charset=utf-8")
    return Response(res["html"], mimetype="text/html; charset=utf-8")

def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]; s.close(); return ip
    except OSError:
        return "127.0.0.1"

if __name__ == "__main__":
    if len(sys.argv) > 1:   # وضع سطر الأوامر
        for path in sys.argv[1:]:
            with open(path, "rb") as fh:
                res = process(fh.read(), {}, os.path.splitext(os.path.basename(path))[0])
            print(f"{path} → {res['pdf']}  ({len(res['rows'])} سجل، {res['pages']} صفحة)")
            for w in res["warns"]:
                print("   ⚠", w)
    else:
        port = int(os.environ.get("PORT", "5050"))
        print(f"الواجهة تعمل الآن:\n  على هذا الحاسوب: http://127.0.0.1:{port}\n  من جهاز آخر على نفس الشبكة: http://{lan_ip()}:{port}\n(اضغط Ctrl+C للإيقاف)")
        threading.Timer(1.2, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
        app.run(host="0.0.0.0", port=port, debug=False, threaded=True)
