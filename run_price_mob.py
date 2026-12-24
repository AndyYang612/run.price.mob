import html as html_lib
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pandas as pd
from playwright.sync_api import sync_playwright

# 雲端獨立輸出資料夾，不影響本機原本的 C:\MetalMandi\exports
OUT_DIR = Path("exports_mob")
OUT_DIR.mkdir(parents=True, exist_ok=True)

# 每次要更新匯率或 LME 基準時，直接在手機 GitHub App 改這四行即可
INR_TO_TWD = 0.3553993
INR_TO_USD = 0.0107583
LME_CU_USD_MT = 11843.00
LME_AL_3M_USD_MT = 2622.50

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


def _read_price_snapshot(page) -> str:
    body = page.locator("body").inner_text(timeout=3000) or ""
    m = re.search(
        r"Laal Maal[\s\S]{0,80}?(₹\s*[\d,]+(?:\s*[-–]\s*[\d,]+)?\s*/\s*kg)",
        body,
        re.I,
    )
    if m:
        return f"Laal Maal {re.sub(r'\s+', ' ', m.group(1))}"
    prices = PRICE_RE.findall(body)
    return " / ".join(prices[:3]) if prices else "未抓到"


def _wait_for_city_update(page, before_snap: str, timeout_s: float = 8.0):
    deadline = datetime.now().timestamp() + timeout_s
    while datetime.now().timestamp() < deadline:
        page.wait_for_timeout(400)
        now_snap = _read_price_snapshot(page)
        if now_snap != "未抓到" and now_snap != before_snap:
            page.wait_for_timeout(1500)
            return now_snap
    page.wait_for_timeout(1800)
    return _read_price_snapshot(page)


def _scroll_and_click_city_in_dropdown(page, target_city: str) -> bool:
    target = target_city.strip().upper()
    # 先找可捲動的下拉容器，並逐段往下捲動搜尋目標城市
    for step in range(25):
        hit = page.evaluate(
            r"""(target) => {
                const norm = s => (s || '').replace(/\s+/g, ' ').trim().toUpperCase();
                const all = Array.from(document.querySelectorAll('div, ul, ol, section, aside'));
                const containers = all.filter(el => {
                    const st = getComputedStyle(el);
                    const r = el.getBoundingClientRect();
                    const scrollable = (st.overflowY === 'auto' || st.overflowY === 'scroll') && el.scrollHeight > el.clientHeight + 20;
                    return scrollable && r.width > 120 && r.height > 120 && /PARAGANAS|AGRA|DELHI|AHMEDABAD/i.test(el.innerText || '');
                });
                const box = containers[0] || null;
                const pool = box ? Array.from(box.querySelectorAll('button, [role="option"], li, a, div')) : Array.from(document.querySelectorAll('button, [role="option"], li, a'));
                for (const el of pool) {
                    if (el.children.length > 2) continue;
                    const txt = norm(el.innerText);
                    if (txt === target) {
                        el.scrollIntoView({block: 'center'});
                        const r = el.getBoundingClientRect();
                        if (r.width > 0 && r.height > 0) {
                            el.click();
                            return {ok: true, text: txt, x: Math.round(r.x + r.width/2), y: Math.round(r.y + r.height/2), hasBox: !!box};
                        }
                    }
                }
                if (box) {
                    const prev = box.scrollTop;
                    box.scrollTop = Math.min(box.scrollHeight, box.scrollTop + Math.max(180, box.clientHeight * 0.7));
                    return {ok: false, scrolled: box.scrollTop !== prev, scrollTop: box.scrollTop, scrollHeight: box.scrollHeight};
                }
                return {ok: false, scrolled: false, noBox: true};
            }""",
            target,
        )
        if isinstance(hit, dict) and hit.get("ok"):
            print(f"      [地區切換] 捲動命中並點擊：{hit}", flush=True)
            return True
        if isinstance(hit, dict) and (hit.get("noBox") or not hit.get("scrolled")):
            break
        page.wait_for_timeout(120)
    return False


def select_city(page, target_city: str):
    target = target_city.strip().upper()
    before_snap = _read_price_snapshot(page)
    print(f"      [地區切換] 目標：{target}（切換前：{before_snap}）｜URL：{page.url}", flush=True)

    if target == "NEW DELHI" and "1071" in before_snap:
        print("      [地區切換] 已在 NEW DELHI，略過切換", flush=True)
        return

    matched_responses = []

    def on_response(resp):
        if resp.request.resource_type in ("fetch", "xhr") and "dashboard-pricing" in resp.url:
            matched_responses.append(f"{resp.status} {resp.url}")

    page.on("response", on_response)
    try:
        # 1. 點開地區下拉選單（優先 Change City，其次目前顯示城市按鈕）
        opened = False
        for pat in [r"Change City", r"NEW DELHI", r"AHMEDABAD", r"KACHCHH"]:
            trigger = page.locator("button").filter(has_text=re.compile(pat, re.I))
            for i in range(trigger.count()):
                btn = trigger.nth(i)
                try:
                    if btn.is_visible():
                        btn.scroll_into_view_if_needed(timeout=3000)
                        btn.click(timeout=5000)
                        opened = True
                        print(f"      [地區切換] 已點開選單（命中 {pat} idx={i}）", flush=True)
                        break
                except Exception:
                    continue
            if opened:
                break

        page.wait_for_timeout(800)

        # 2. 在浮動捲動清單中找目標城市並點擊
        clicked = _scroll_and_click_city_in_dropdown(page, target)
        if not clicked:
            print(f"      [地區切換][警告] 浮動清單未命中 {target}，改用可見按鈕備援", flush=True)
            city_loc = page.locator("button, [role='option'], li, a").filter(
                has_text=re.compile(rf"^\s*{re.escape(target)}\s*$", re.I)
            )
            for i in range(city_loc.count()):
                el = city_loc.nth(i)
                try:
                    if el.is_visible():
                        el.scroll_into_view_if_needed(timeout=3000)
                        el.click(timeout=5000)
                        clicked = True
                        print(f"      [地區切換] 備援點擊：{target} (idx={i})", flush=True)
                        break
                except Exception:
                    continue

        # 3. 等待載入遮罩消失與價格變動
        try:
            page.locator("div.opacity-70").wait_for(state="detached", timeout=10000)
        except Exception:
            pass

        after_snap = _wait_for_city_update(page, before_snap, timeout_s=8.0)
        print(f"      [地區切換] 切換後：{after_snap}", flush=True)
        print(f"      [地區切換] dashboard-pricing 請求：{matched_responses[-8:]}", flush=True)
    except Exception as e:
        print(f"      [地區切換][例外略過] {e}", flush=True)
    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass


def fetch_city_csv(stamp: str) -> Path:
    print(f"[1/3] 啟動雲端 Chromium 連線 MetalMandi（{TARGET_CITY}）...", flush=True)
    records = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto("https://www.metalmandi.in/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(3000)

        select_city(page, TARGET_CITY)

        for tab in ["Copper", "Aluminium", "Iron", "Compressor"]:
            print(f"      抓取分類：{tab}", flush=True)
            btn = page.get_by_role("button", name=re.compile(rf"^{tab}$", re.I))
            if btn.count():
                try:
                    btn.first.click(timeout=5000)
                    page.wait_for_timeout(1500)
                except Exception:
                    pass

            cards = page.locator("div, li, tr, article")
            total = min(cards.count(), 400)
            for i in range(total):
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

    print(f"      比對完成，保留 {len(keep_rows)} 筆報價", flush=True)

    html_template = """<!doctype html>
<html lang="zh-Hant">
<meta charset="utf-8">
<style>
  body { font-family: "Noto Sans CJK TC", "Microsoft JhengHei", sans-serif; font-size: 8.5pt; color: #1E293B; }
  h2 { color: #0B4F3F; margin: 0 0 4px 0; }
  .meta { font-size: 7.8pt; color: #475569; margin-bottom: 8px; }
  table { width: 100%; border-collapse: collapse; }
  th { background: #0B4F3F; color: #fff; padding: 5px; border: 0.5px solid #0B4F3F; font-size: 8pt; }
  td { padding: 3.5px 5px; border: 0.5px solid #CBD5E1; }
  tr:nth-child(even) td { background: #F4F8F6; }
  .num { text-align: right; white-space: nowrap; }
  .center { text-align: center; white-space: nowrap; }
  .pos { color: #047857; }
  .neg { color: #B91C1C; }
  .foot { font-size: 7.5pt; color: #475569; margin-top: 8px; line-height: 1.5; }
</style>
<body>
  <h2>MetalMandi 綜合行情報價單（__TARGET_CITY__）— __STAMP_TITLE__</h2>
  <div class="meta">
    資料來源：__CSV_NAME__ ｜
    匯率：1 INR = __INR_TWD__ TWD ｜ 1 INR = __INR_USD__ USD ｜
    LME 銅基準：USD $__LME_CU__/MT ｜ LME 鋁 3M 基準：USD $__LME_AL__/MT
  </div>
  <table>
    <thead>
      <tr>
        <th>大類</th><th>品項</th><th>₹/kg</th><th>漲跌</th>
        <th>TWD/kg</th><th>USD/MT</th><th>LME</th><th>佔 LME %</th><th>D 代碼／備註</th>
      </tr>
    </thead>
    <tbody>__ROWS__</tbody>
  </table>
  <div class="foot">
    註記：D-2604（整顆含殼馬達）需依銅／鋁／鐵比例折算並扣除絕緣與油脂損耗；D-2527 鐵系僅作地板價參考；
    D-2603、D-2528、D-2509、D-2507、D-2502、D-2503 需另行拆解或專案詢價。
  </div>
</body></html>"""

    html_doc = (
        html_template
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