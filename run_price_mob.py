import html as html_lib
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pandas as pd
from playwright.sync_api import sync_playwright

# 雲端獨立輸出資料夾，不影響你本機原本的 C:\MetalMandi\exports
OUT_DIR = Path("exports_mob")
OUT_DIR.mkdir(parents=True, exist_ok=True)

# 每次要更新匯率或 LME 基準時，直接在手機 GitHub App 改這四行即可
INR_TO_TWD = 0.3553993
INR_TO_USD = 0.0107583
LME_CU_USD_MT = 11843.00
LME_AL_3M_USD_MT = 2622.50

# 從 GitHub Actions 讀取要抓取的地區，預設 NEW DELHI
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


def select_city(page, target_city: str):
    """在 MetalMandi 頁面上切換地區（支援 NEW DELHI / AHMEDABAD / KACHCHH）"""
    print(f"      嘗試切換地區至：{target_city}", flush=True)
    # 1. 若已經是目標地區就直接略過
    # 2. 先點開右上角目前顯示的地區選單（常見預設值）
    current_btn = page.get_by_text(re.compile(r"NEW DELHI|AHMEDABAD|KACHCHH", re.I)).first
    if current_btn.count():
        current_btn.click()
        page.wait_for_timeout(1000)

    # 3. 依序嘗試用 role=option、role=menuitem、或純文字點選目標地區
    for finder in [
        lambda: page.get_by_role("option", name=re.compile(rf"^{re.escape(target_city)}$", re.I)),
        lambda: page.get_by_role("menuitem", name=re.compile(rf"^{re.escape(target_city)}$", re.I)),
        lambda: page.get_by_text(re.compile(rf"^{re.escape(target_city)}$", re.I)),
    ]:
        loc = finder()
        if loc.count():
            # 若有多個符合，通常跳出來的選單會在較後面的 DOM 節點
            loc.last.click()
            page.wait_for_timeout(1800)
            print(f"      已點擊地區：{target_city}", flush=True)
            return

    print(f"      [警告] 找不到 {target_city} 選項，維持原頁面地區", flush=True)


def fetch_city_csv(stamp: str) -> Path:
    print(f"[1/3] 啟動雲端 Chromium 連線 MetalMandi（{TARGET_CITY}）...", flush=True)
    records = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto("https://www.metalmandi.in/", wait_until="networkidle", timeout=60000)

        select_city(page, TARGET_CITY)

        for tab in ["Copper", "Aluminium", "Iron", "Compressor"]:
            print(f"      抓取分類：{tab}", flush=True)
            btn = page.get_by_role("button", name=re.compile(rf"^{tab}$", re.I))
            if btn.count():
                btn.first.click()
                page.wait_for_timeout(1300)

            cards = page.locator("div, li, tr, article")
            for i in range(cards.count()):
                el = cards.nth(i)
                txt = (el.inner_text() or "").strip()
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

    df = pd.DataFrame(records).drop_duplicates(subset=["selected_tab", "item", "price_raw"])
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
        keep_rows.append(
            f"<tr>"
            f"<td>{html_lib.escape(cat)}</td>"
            f"<td>{html_lib.escape(item)}</td>"
            f"<td class='num'>{html_lib.escape(inr_str)}</td>"
            f"<td class='num {cls}'>{html_lib.escape(chg)}</td>"
            f"<td class='num'>{html_lib.escape(twd_str)}</td>"
            f"<td class='num'>{html_lib.escape(usd_str)}</td>"
            f"<td class='center'>{html_lib.escape(lme_lbl)}</td>"
            f"<td class='num'>{html_lib.escape(pct_lme)}</td>"
            f"<td>{html_lib.escape(note)}</td>"
            f"</tr>"
        )

    print(f"      比對完成，保留 {len(keep_rows)} 筆報價", flush=True)

    html_doc = f"""<!doctype html>
<html lang="zh-Hant">
<meta charset="utf-8">
<style>
  body {{ font-family: "Noto Sans CJK TC", "Microsoft JhengHei", sans-serif; font-size: 8.5pt; color: #1E293B; }}
  h2 {{ color: #0B4F3F; margin: 0 0 4px 0; }}
  .meta {{ font-size: 7.8pt; color: #475569; margin-bottom: 8px; }}
  table {{ width: 100%; border-collapse: collapse; }}
  th {{ background: #0B4F3F; color: #fff; padding: 5px; border: 0.5px solid #0B4F3F; font-size: 8pt; }}
  td {{ padding: 3.5px 5px; border: 0.5px solid #CBD5E1; }}
  tr:nth-child(even) td {{ background: #F4F8F6; }}
  .num {{ text-align: right; white-space: nowrap; }}
  .center {{ text-align: center; white-space: nowrap; }}
  .pos {{ color: #047857; }}
  .neg {{ color: #B91C1C; }}
  .foot {{ font-size: 7.5pt; color: #475569; margin-top: 8px; line-height: 1.5; }}
</style>
<body>
  <h2>MetalMandi 綜合行情報價單（{html_lib.escape(TARGET_CITY)}）— {html_lib.escape(stamp_title)}</h2>
  <div class="meta">
    資料來源：{html_lib.escape(csv_path.name)} ｜
    匯率：1 INR = {INR_TO_TWD:.6f} TWD ｜ 1 INR = {INR_TO_USD:.7f} USD ｜
    LME 銅基準：USD ${LME_CU_USD_MT:,.2f}/MT ｜ LME 鋁 3M 基準：USD ${LME_AL_3M_USD_MT:,.2f}/MT
  </div>
  <table>
    <thead>
      <tr>
        <th>大類</th><th>品項</th><th>₹/kg</th><th>漲跌</th>
        <th>TWD/kg</th><th>USD/MT</th><th>LME</th><th>佔 LME %</th><th>D 代碼／備註</th>
      </tr>
    </thead>
    <tbody>{''.join(keep_rows)}</tbody>
  </table>
  <div class="foot">
    註記：D-2604（整顆含殼馬達）需依銅／鋁／鐵比例折算並扣除絕緣與油脂損耗；D-2527 鐵系僅作地板價參考；
    D-2603、D-2528、D-2509、D-2507、D-2502、D-2503 需另行拆解或專案詢價。
  </div>
</body></html>"""

    pdf_path = OUT_DIR / f"印度金屬行情_{TARGET_CITY}({stamp_file}).pdf"
    render_pdf_with_playwright(html_doc, pdf_path)
    print(f"[3/3] 已產出 PDF：{pdf_path}", flush=True)
    return pdf_path


if __name__ == "__main__":
    # 強制使用台灣時間 (UTC+8)，避免雲端主機顯示英國時間
    tw_tz = timezone(timedelta(hours=8))
    now = datetime.now(tw_tz)
    csv_p = fetch_city_csv(now.strftime("%Y-%m-%d-%H-%M"))
    pdf_p = build_pdf(csv_p, now.strftime("%Y_%m_%d_%H_%M"), now.strftime("%Y/%m/%d %H:%M"))
    print("DONE:", csv_p, pdf_p, flush=True)
