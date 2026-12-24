import html as html_lib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
import pandas as pd
from playwright.sync_api import sync_playwright

# 雲端獨立輸出資料夾，不影響本機原本的 C:\MetalMandi\exports
OUT_DIR = Path("exports_mob")
OUT_DIR.mkdir(parents=True, exist_ok=True)

# 每次要更新匯率或 LME 基準時，直接改這四行即可
INR_TO_TWD = 0.3553993
INR_TO_USD = 0.0107583
LME_CU_USD_MT = 11843.00
LME_AL_3M_USD_MT = 2622.50

CITY_ID_FALLBACK = {
    "AHMEDABAD": 6,
    "KACHCHH": 302,
    "NEW DELHI": 478,
}

TARGET_CITY = os.environ.get("TARGET_CITY", "NEW DELHI").strip().upper()
CITY_SLUG = re.sub(r"[^a-z0-9]+", "_", TARGET_CITY.lower()).strip("_")

PRICE_RE = re.compile(r"₹\s*[\d,]+(?:\s*[-–]\s*[\d,]+)?\s*/\s*(?:kg|pcs)", re.I)
PCT_RE = re.compile(r"[+-]?\d+(?:\.\d+)?%")

NOTES = {
    "Telewire": "D-2601 拆解參考（電信銅線）",
    "Bareek Saaf": "D-2601 拆解參考（細淨銅線）",
    "Armature (Bhatti)": "D-2604 馬達轉子／電樞拆解銅料",
    "Wire Scrap": "D-2601 鋁線參考",
    "Motor Purja": "D-2604 馬達鋁殼／鋁件",
    "Piece to Piece": "D-2527 鐵系／混合五金地板參考",
    "Mixed": "D-2527 混合鐵料地板參考",
    "Selected": "D-2527 分選鐵料地板參考",
    "Fitting 2-6mm": "D-2601 細線徑帶皮銅線",
    "Fitting 6-12mm": "D-2601 中線徑帶皮銅線",
    "Fitting 12-20mm": "D-2601 粗線徑帶皮銅線",
    "Lead Heavy": "D-2601 鉛皮重電纜",
    "Copper Anaconda": "D-2601 特規／粗股銅電纜",
    "Dhada": "D-2601 低含銅雜線",
    "Aluminium Rotary": "D-2605 鋁芯迴轉式壓縮機",
    "Copper Baccha": "D-2605 小型銅芯壓縮機",
    "Copper Handiya(Medium)": "D-2605 中型銅芯壓縮機",
    "Rotary (AC)": "D-2605 交流迴轉式壓縮機",
    "Rotary (DC)": "D-2605 直流迴轉式壓縮機",
    "Scroll": "D-2605 渦卷式壓縮機",
    "Receiv(Tanki)": "D-2605 儲液槽／槽體",
}

COPPER_ITEMS = {
    "Laal Maal", "Telewire", "AC Jali Pipe", "Mota", "AC Taake Wala", "Medium",
    "Tel Wala Maal", "Bareek Saaf", "Bareek Second", "Kalaiyya", "Double Kalaiyya",
    "Armature (Bhatti)", "CC Rod", "CCR Rod(8mm)", "CCR Rod(1.6mm)",
    "Super D Rod(8mm)", "Super D Rod(1.6mm)", "Kaliya Rod-Zero(8mm)",
    "Kaliya Rod(1.6mm)", "Ingot(Kalaiyya)", "Ingot(Super D)",
}

AL_ITEMS = {
    "Wire Scrap", "Section", "Heatsink", "Alloy Wheel", "Bartan Scrap",
    "Motor Purja", "Hyzinc", "Brake Shoe", "Bus Sheet", "Hard Disk Purja",
    "AC Jali Patra", "Purja(Local)", "Purja(Imported)", "Company Rod(WIE/20)",
    "Local Rod", "Company Ingot", "Soft Wire", "Hard Wire", "Ingot",
}

IRON_ITEMS = {
    "Piece to Piece", "Mixed", "Selected", "MS Scrap(New)", "MS Scrap(Old)",
    "Billet", "MS Ingot", "Cast Iron(Local)", "Core Rutter", "CRC",
    "Melting Scrap", "Plant Cutting",
}

WIRE_ITEMS = {
    "Fitting 2-6mm", "Fitting 6-12mm", "Fitting 12-20mm",
    "Lead Heavy", "Copper Anaconda", "Dhada",
}

COMP_ITEMS = {
    "Aluminium Rotary", "Copper Baccha", "Copper Handiya(Medium)",
    "Rotary (AC)", "Rotary (DC)", "Scroll", "Receiv(Tanki)",
}

SUMMARY_PREFIXES = ("Al |", "Co |", "Ir |", "Br |")

HTML_TEMPLATE = (
    "<!doctype html><html lang='zh-Hant'><meta charset='utf-8'><style>"
    "body{font-family:'Noto Sans CJK TC','Microsoft JhengHei',sans-serif;font-size:8.5pt;color:#1E293B;}"
    "h2{color:#0B4F3F;margin:0 0 4px 0;}"
    ".meta{font-size:7.8pt;color:#475569;margin-bottom:8px;}"
    "table{width:100%;border-collapse:collapse;}"
    "th{background:#0B4F3F;color:#fff;padding:5px;border:0.5px solid #0B4F3F;font-size:8pt;}"
    "td{padding:3.5px 5px;border:0.5px solid #CBD5E1;}"
    "tr:nth-child(even) td{background:#F4F8F6;}"
    ".num{text-align:right;white-space:nowrap;}"
    ".center{text-align:center;white-space:nowrap;}"
    ".pos{color:#047857;}.neg{color:#B91C1C;}"
    ".foot{font-size:7.5pt;color:#475569;margin-top:8px;line-height:1.5;}"
    "</style><body>"
    "<h2>MetalMandi 綜合行情報價單（__TARGET_CITY__）— __STAMP_TITLE__</h2>"
    "<div class='meta'>資料來源：__CSV_NAME__ ｜ 匯率：1 INR = __INR_TWD__ TWD ｜ "
    "1 INR = __INR_USD__ USD ｜ LME 銅基準：USD $__LME_CU__/MT ｜ LME 鋁 3M 基準：USD $__LME_AL__/MT</div>"
    "<table><thead><tr>"
    "<th>大類</th><th>品項</th><th>₹/kg</th><th>漲跌</th>"
    "<th>TWD/kg</th><th>USD/MT</th><th>LME</th><th>佔 LME %</th><th>D 代碼／備註</th>"
    "</tr></thead><tbody>__ROWS__</tbody></table>"
    "<div class='foot'>註記：D-2604（整顆含殼馬達）需依銅／鋁／鐵比例折算並扣除絕緣與油脂損耗；"
    "D-2527 鐵系僅作地板價參考；D-2603、D-2528、D-2509、D-2507、D-2502、D-2503 需另行拆解或專案詢價。</div>"
    "</body></html>"
)


def _collect_price_rows(payload, city_name: str, tab_hint: str = ""):
    rows = []
    data = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(data, dict):
        return rows

    latest_list = data.get("latestUpdatedMaterialPricing") or []
    default_updated = ""
    if isinstance(latest_list, list) and latest_list and isinstance(latest_list[0], dict):
        default_updated = str(
            latest_list[0].get("Latest_created_time")
            or latest_list[0].get("latest_created_time")
            or ""
        ).strip()

    def fmt_price(node: dict) -> str:
        for k in ("price_raw", "priceRange", "price_range", "rate_text", "display_price"):
            v = node.get(k)
            if v is not None and str(v).strip():
                s = str(v).strip()
                return s if "₹" in s else f"₹{s} /kg"

        unit = str(node.get("unit") or node.get("uom") or "kg").strip()
        raw = None
        for k in ("price", "rate", "minPrice", "min_price", "todayPrice", "current_price"):
            v = node.get(k)
            if v is not None and not isinstance(v, (dict, list)) and str(v).strip():
                raw = str(v).strip()
                break
        if raw is None:
            return ""
        if raw.startswith("₹"):
            return re.sub(r"\s+", " ", raw)
        max_p = node.get("maxPrice") or node.get("max_price")
        if max_p is not None and str(max_p).strip() and str(max_p) != raw:
            return f"₹{raw}-{str(max_p).strip()} /{unit}"
        return f"₹{raw} /{unit}"

    def fmt_change(node: dict) -> str:
        for k in ("change_pct", "changePct", "changePercent", "percentage_change", "change", "delta"):
            v = node.get(k)
            if v is not None and not isinstance(v, (dict, list)) and str(v).strip():
                return str(v).strip()
        return ""

    def walk_sub(node, cat_name: str):
        if isinstance(node, list):
            for entry in node:
                walk_sub(entry, cat_name)
            return
        if not isinstance(node, dict):
            return

        name = (
            node.get("subcategory_name")
            or node.get("sub_category_name")
            or node.get("item_name")
            or node.get("material_name")
            or node.get("name")
            or node.get("title")
        )
        price_str = fmt_price(node)
        if name and price_str:
            updated = str(
                node.get("updatedAt")
                or node.get("updated_at")
                or node.get("Latest_created_time")
                or default_updated
            ).strip()
            rows.append({
                "city": city_name,
                "updatedAt": updated,
                "selected_tab": cat_name or tab_hint,
                "item": str(name).strip(),
                "price_raw": re.sub(r"\s+", " ", price_str),
                "change_pct": fmt_change(node),
            })

        for k in ("subcategories", "items", "materials", "rates", "children"):
            child = node.get(k)
            if isinstance(child, (dict, list)):
                walk_sub(child, cat_name)

    cats = data.get("dashboardMaterialPricing") or []
    if isinstance(cats, list):
        for cat in cats:
            if not isinstance(cat, dict):
                continue
            cat_name = str(
                cat.get("category_name")
                or cat.get("name")
                or tab_hint
            ).strip()
            walk_sub(cat.get("subcategories") or [], cat_name)

    return rows


def fetch_city_csv(stamp: str) -> Path:
    print(f"[1/3] 連線 MetalMandi 並依 cityId 抓取（{TARGET_CITY}）...", flush=True)
    records = []
    city_id = CITY_ID_FALLBACK.get(TARGET_CITY)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36"
            ),
        )
        page = context.new_page()
        page.goto("https://www.metalmandi.in/scrap-rate", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2000)

        meta_resp = context.request.get(
            "https://www.metalmandi.in/api/crm-proxy?path=/city-meta",
            headers={"Referer": "https://www.metalmandi.in/scrap-rate"},
        )
        if meta_resp.ok:
            try:
                meta_json = meta_resp.json()
                for entry in meta_json.get("data") or []:
                    cname = str(entry.get("name", "")).strip().upper()
                    if cname == TARGET_CITY and entry.get("id") is not None:
                        city_id = int(entry["id"])
                        break
            except Exception as e:
                print(f"      [city-meta 解析略過] {e}", flush=True)

        print(f"      目標城市 {TARGET_CITY} -> cityId={city_id}", flush=True)

        if city_id is not None:
            for sub_path in (f"/pricing?cityId={city_id}", f"/dashboard-pricing?cityId={city_id}"):
                api_url = f"https://www.metalmandi.in/api/crm-proxy?path={quote(sub_path, safe='')}"
                resp = context.request.get(
                    api_url,
                    headers={"Referer": "https://www.metalmandi.in/scrap-rate"},
                )
                print(f"      API {sub_path} -> status={resp.status}", flush=True)
                if not resp.ok:
                    continue
                try:
                    data = resp.json()
                except Exception:
                    continue
                parsed = _collect_price_rows(data, TARGET_CITY)
                if parsed:
                    records.extend(parsed)
                    (OUT_DIR / f"raw_{CITY_SLUG}_{stamp}.json").write_text(
                        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                    break
                else:
                    d = data.get("data") if isinstance(data, dict) else {}
                    if isinstance(d, dict):
                        cats = d.get("dashboardMaterialPricing") or []
                        cat0 = cats[0] if isinstance(cats, list) and cats else {}
                        subs = (cat0.get("subcategories") or []) if isinstance(cat0, dict) else []
                        sub0 = subs[0] if isinstance(subs, list) and subs else None
                        print(
                            "      [API_DEBUG]",
                            "data_keys=", list(d.keys()),
                            "cats_len=", len(cats) if isinstance(cats, list) else type(cats),
                            "cat0_keys=", list(cat0.keys()) if isinstance(cat0, dict) else None,
                            "cat0_name=", cat0.get("category_name") if isinstance(cat0, dict) else None,
                            "sub0=", sub0,
                            flush=True,
                        )
                    else:
                        print("      [API_DEBUG] raw_type=", type(data), str(data)[:300], flush=True)

        if not records:
            print("      [備援] API 未取得結構化報價，改由 DOM 卡片擷取", flush=True)
            for tab in ["Copper", "Aluminium", "Iron", "Compressor"]:
                btn = page.get_by_role("button", name=re.compile(rf"^{tab}$", re.I))
                if btn.count():
                    try:
                        btn.first.click(timeout=5000)
                        page.wait_for_timeout(1500)
                    except Exception:
                        pass
                cards = page.locator("div, li, tr, article")
                for i in range(min(cards.count(), 400)):
                    el = cards.nth(i)
                    try:
                        txt = (el.inner_text(timeout=500) or "").strip()
                    except Exception:
                        continue
                    if "₹" not in txt or not PRICE_RE.search(txt) or len(txt) > 220:
                        continue
                    lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
                    m_p = PRICE_RE.search(txt)
                    m_pct = PCT_RE.search(txt)
                    item = " | ".join(
                        ln for ln in lines
                        if not PRICE_RE.search(ln)
                        and not PCT_RE.fullmatch(ln)
                        and not ln.lower().startswith("update ")
                    )
                    if item and m_p:
                        records.append({
                            "city": TARGET_CITY,
                            "updatedAt": "",
                            "selected_tab": tab,
                            "item": item,
                            "price_raw": re.sub(r"\s+", " ", m_p.group(0)),
                            "change_pct": m_pct.group(0) if m_pct else "",
                        })

        browser.close()

    cols = ["city", "updatedAt", "selected_tab", "item", "price_raw", "change_pct"]
    df = pd.DataFrame(records, columns=cols)
    if not df.empty:
        df = df.drop_duplicates(subset=["selected_tab", "item", "price_raw"])
    csv_path = OUT_DIR / f"metalmandi_{CITY_SLUG}_{stamp}.csv"
    df.to_csv(csv_path, index=False, encoding="utf-8-sig")
    print(f"[2/3] 已存 CSV（{len(df)} 筆）：{csv_path}", flush=True)
    return csv_path


def parse_range(s: str):
    cleaned = re.sub(r"[₹/kg,\s]", "", str(s), flags=re.I)
    if "-" in cleaned or "–" in cleaned:
        a, b = re.split(r"[-–]", cleaned)
        return float(a), float(b), True
    v = float(cleaned)
    return v, v, False


def split_item_and_change(raw_item: str, fallback_pct: str):
    s = str(raw_item).strip()
    if s.startswith(SUMMARY_PREFIXES):
        return "", ""
    parts = [p.strip() for p in s.split("|") if p.strip()]
    if not parts:
        return "", ""
    item = parts[0]
    if len(parts) >= 2 and (PCT_RE.search(parts[1]) or "▲" in parts[1] or "▼" in parts[1]):
        chg = parts[1]
    else:
        chg = str(fallback_pct or "").strip()
    return item, chg


def render_pdf_with_playwright(html_str: str, pdf_path: Path):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content(html_str, wait_until="load")
        page.pdf(
            path=str(pdf_path),
            format="A4",
            landscape=True,
            print_background=True,
            margin={"top": "10mm", "bottom": "10mm", "left": "10mm", "right": "10mm"},
        )
        browser.close()


def build_pdf(csv_path: Path, stamp_file: str, stamp_title: str) -> Path:
    df = pd.read_csv(csv_path)

    seen_items = set()
    keep_rows = []
    for _, r in df.iterrows():
        price_raw = str(r.get("price_raw", ""))
        if "/pcs" in price_raw.lower():
            continue

        item, chg = split_item_and_change(r.get("item", ""), r.get("change_pct", ""))
        if not item or item in seen_items:
            continue

        try:
            low, high, is_rng = parse_range(price_raw)
        except ValueError:
            continue

        avg = (low + high) / 2
        usd_mt_avg = avg * INR_TO_USD * 1000

        if item in COPPER_ITEMS:
            cat, lme_lbl, lme_base = "Copper（銅）", "LME Cu", LME_CU_USD_MT
        elif item in AL_ITEMS:
            cat, lme_lbl, lme_base = "Aluminium（鋁）", "LME Al", LME_AL_3M_USD_MT
        elif item in IRON_ITEMS:
            cat, lme_lbl, lme_base = "Iron / MS（鐵）", "—", None
        elif item in WIRE_ITEMS:
            cat, lme_lbl, lme_base = "Wire（電線／D-2601）", "LME Cu", LME_CU_USD_MT
        elif item in COMP_ITEMS:
            cat, lme_lbl, lme_base = "Compressor（壓縮機／D-2605）", "LME Cu", LME_CU_USD_MT
        else:
            continue

        seen_items.add(item)
        inr_str = f"₹{low:,.0f}–{high:,.0f}" if is_rng else f"₹{low:,.0f}"
        twd_str = f"{low * INR_TO_TWD:,.1f}–{high * INR_TO_TWD:,.1f}" if is_rng else f"{low * INR_TO_TWD:,.1f}"
        usd_str = f"${low * INR_TO_USD * 1000:,.0f}–{high * INR_TO_USD * 1000:,.0f}" if is_rng else f"${low * INR_TO_USD * 1000:,.0f}"
        pct_lme = f"{usd_mt_avg / lme_base * 100:.1f}%" if lme_base else "—"
        note = NOTES.get(item, "")

        cls = "pos" if "▲" in chg else ("neg" if "▼" in chg else "")
        row_html = (
            "<tr>"
            "<td>" + html_lib.escape(cat) + "</td>"
            "<td>" + html_lib.escape(item) + "</td>"
            "<td class='num'>" + html_lib.escape(inr_str) + "</td>"
            "<td class='num " + cls + "'>" + html_lib.escape(chg) + "</td>"
            "<td class='num'>" + html_lib.escape(twd_str) + "</td>"
            "<td class='num'>" + html_lib.escape(usd_str) + "</td>"
            "<td class='center'>" + html_lib.escape(lme_lbl) + "</td>"
            "<td class='num'>" + html_lib.escape(pct_lme) + "</td>"
            "<td>" + html_lib.escape(note) + "</td>"
            "</tr>"
        )
        keep_rows.append(row_html)

    if not keep_rows:
        keep_rows.append(
            "<tr><td colspan='9' class='center'>本次未比對到符合品項的報價，請查看 raw JSON 或 log</td></tr>"
        )

    print(f"      比對完成，保留 {len(keep_rows)} 筆報價", flush=True)

    html_doc = (
        HTML_TEMPLATE
        .replace("__TARGET_CITY__", html_lib.escape(TARGET_CITY))
        .replace("__STAMP_TITLE__", html_lib.escape(stamp_title))
        .replace("__CSV_NAME__", html_lib.escape(csv_path.name))
        .replace("__INR_TWD__", f"{INR_TO_TWD:.6f}")
        .replace("__INR_USD__", f"{INR_TO_USD:.7f}")
        .replace("__LME_CU__", f"{LME_CU_USD_MT:,.2f}")
        .replace("__LME_AL__", f"{LME_AL_3M_USD_MT:,.2f}")
        .replace("__ROWS__", "".join(keep_rows))
    )

    pdf_path = OUT_DIR / f"印度金屬行情_{TARGET_CITY}({stamp_file}).pdf"
    render_pdf_with_playwright(html_doc, pdf_path)
    print(f"[3/3] 已產出 PDF：{pdf_path}", flush=True)
    return pdf_path


if __name__ == "__main__":
    tw_tz = timezone(timedelta(hours=8))
    now = datetime.now(tw_tz)
    csv_p = fetch_city_csv(now.strftime("%Y-%m-%d-%H-%M"))
    pdf_p = build_pdf(csv_p, now.strftime("%Y_%m_%d_%H_%M"), now.strftime("%Y/%m/%d %H:%M"))
    print("DONE:", csv_p, pdf_p, flush=True)