import time
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

import akshare as ak
import pandas as pd
import requests
import re
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(page_title="A股W底缩量选股雷达", page_icon="📈", layout="wide")

st.title("📈 A股W底缩量选股雷达")
st.caption("扫描最近60个交易日的日K线：双底接近、间隔合理、左底放量于右底，并识别颈线突破。")

st.info("数据来自公开行情接口。全市场扫描需要逐只读取历史K线，耗时较长；遇到数据源限流或断连时会跳过失败股票，请稍后重试。")

with st.sidebar:
    st.header("扫描参数")
    lookback = st.slider("回看交易日", 40, 120, 60, 5)
    bottom_tolerance = st.slider("双底价格差上限（%）", 1.0, 8.0, 3.0, 0.5)
    min_gap = st.slider("两底最少间隔（交易日）", 3, 20, 5)
    max_gap = st.slider("两底最多间隔（交易日）", 10, 45, 30)
    min_contraction = st.slider("右底最少缩量比例（%）", 0, 80, 10, 5)
    workers = st.select_slider("并发请求数", options=[1, 2, 3, 4, 5, 6], value=3)
    scan_limit = st.selectbox("扫描范围", ["全市场（耗时较长）", "先扫描前300只（测试）"], index=1)
    run_scan = st.button("🔍 开始扫描", type="primary", use_container_width=True)

@st.cache_data(ttl=21600, show_spinner=False)
def get_stock_list():
    # 使用 AKShare 的非东方财富股票列表接口，避免启动扫描时请求 push2 实时行情
    df = ak.stock_info_a_code_name()
    code_col = next((c for c in ["code", "代码", "证券代码"] if c in df.columns), None)
    name_col = next((c for c in ["name", "名称", "证券简称"] if c in df.columns), None)
    if code_col is None or name_col is None:
        raise RuntimeError(f"股票列表字段无法识别：{list(df.columns)}")
    out = df[[code_col, name_col]].copy()
    out.columns = ["代码", "名称"]
    out["代码"] = out["代码"].astype(str).str.zfill(6)
    out["名称"] = out["名称"].astype(str)
    out = out[out["代码"].str.fullmatch(r"\d{6}")]
    return out.dropna().drop_duplicates(subset=["代码"]).reset_index(drop=True)

@st.cache_data(ttl=60, show_spinner=False)
def get_tencent_quotes(codes):
    """腾讯 qt.gtimg.cn 实时报价；分批请求，避免单次URL过长。"""
    quotes = {}
    session = requests.Session()
    for start_idx in range(0, len(codes), 80):
        batch = codes[start_idx:start_idx + 80]
        symbols = [("sh" if code.startswith(("5", "6", "9")) else "sz") + code for code in batch]
        try:
            resp = session.get(
                "https://qt.gtimg.cn/q=" + ",".join(symbols),
                timeout=(5, 12),
                headers={"Referer": "https://gu.qq.com/"}
            )
            resp.raise_for_status()
            resp.encoding = "gbk"
            for line in resp.text.splitlines():
                m = re.search(r'v_(sh|sz)(\d{6})="([^"]*)"', line)
                if not m:
                    continue
                fields = m.group(3).split("~")
                if len(fields) < 5:
                    continue
                code = m.group(2)
                name = fields[1]
                price = pd.to_numeric(fields[3], errors="coerce")
                prev_close = pd.to_numeric(fields[4], errors="coerce")
                if pd.notna(price) and float(price) > 0:
                    change_pct = ((float(price) / float(prev_close)) - 1) * 100 if pd.notna(prev_close) and float(prev_close) > 0 else None
                    quotes[code] = {"name": name, "price": float(price), "change_pct": change_pct}
        except Exception:
            # 腾讯实时报价不可用时，继续用日K最新收盘价，不中断扫描
            continue
    return quotes

def find_local_lows(close):
    lows = []
    for i in range(2, len(close) - 2):
        window = close.iloc[i-2:i+3]
        if close.iloc[i] == window.min() and (close.iloc[i] < close.iloc[i-1] or close.iloc[i] < close.iloc[i+1]):
            lows.append(i)
    return lows

def analyze_one(code, name, cfg, quote=None):
    try:
        # 腾讯日K优先，新浪日K备用；扫描过程不再调用东方财富 push2/push2his
        market_code = ("sh" if code.startswith(("5", "6", "9")) else "sz") + code
        hist = None
        last_error = None
        for source in ("tx", "sina"):
            try:
                if source == "tx":
                    candidate = ak.stock_zh_a_hist_tx(symbol=market_code, start_date=cfg["start"], end_date=cfg["end"], adjust="qfq")
                else:
                    candidate = ak.stock_zh_a_daily(symbol=market_code, start_date=cfg["start"], end_date=cfg["end"], adjust="qfq")
                if candidate is not None and not candidate.empty:
                    hist = candidate.copy()
                    break
            except Exception as exc:
                last_error = exc
                time.sleep(0.25)
        if hist is None or hist.empty or len(hist) < 20:
            return None
        # 兼容腾讯/新浪接口不同字段命名
        aliases = {
            "日期":"date", "date":"date", "开盘":"open", "open":"open",
            "收盘":"close", "close":"close", "最高":"high", "high":"high",
            "最低":"low", "low":"low", "成交量":"volume", "volume":"volume",
            "成交额":"amount", "amount":"amount"
        }
        hist = hist.rename(columns={c: aliases[c] for c in hist.columns if c in aliases})
        needed = ["date", "open", "close", "high", "low", "volume"]
        if not all(c in hist.columns for c in needed):
            return None
        hist["date"] = pd.to_datetime(hist["date"])
        for c in ["open", "close", "high", "low", "volume"]:
            hist[c] = pd.to_numeric(hist[c], errors="coerce")
        hist = hist.dropna(subset=needed).tail(cfg["lookback"]).reset_index(drop=True)
        if len(hist) < 20:
            return None
        lows = find_local_lows(hist["low"])
        candidates = []
        for a in range(len(lows)):
            for b in range(a + 1, len(lows)):
                li, ri = lows[a], lows[b]
                gap = ri - li
                if gap < cfg["min_gap"] or gap > cfg["max_gap"]:
                    continue
                left_price = float(hist.loc[li, "low"])
                right_price = float(hist.loc[ri, "low"])
                price_diff = abs(left_price - right_price) / max(left_price, right_price) * 100
                if price_diff > cfg["tol"]:
                    continue
                between = hist.iloc[li+1:ri]
                if between.empty:
                    continue
                neck_idx = int(between["high"].idxmax())
                neck = float(hist.loc[neck_idx, "high"])
                if neck <= max(left_price, right_price) * 1.025:
                    continue
                left_vol = float(hist.loc[li, "volume"])
                right_vol = float(hist.loc[ri, "volume"])
                if left_vol <= 0 or right_vol <= 0 or right_vol >= left_vol:
                    continue
                contraction = (1 - right_vol / left_vol) * 100
                if contraction < cfg["min_contraction"]:
                    continue
                last = hist.iloc[-1]
                last_close = float(last["close"])
                current_price = quote.get("price", last_close) if quote else last_close
                change_pct = quote.get("change_pct") if quote else None
                dist_neck = (neck - last_close) / neck * 100
                if last_close >= neck:
                    level = "三级：放量突破确认"
                elif dist_neck <= 3:
                    level = "二级：接近颈线"
                else:
                    level = "一级：W底初步形成"
                candidates.append({
                    "代码": code, "名称": name, "当前价": current_price,
                    "涨跌幅%": round(change_pct, 2) if change_pct is not None else None,
                    "现价来源": "腾讯实时" if quote else "日K收盘价",
                    "左底日期": hist.loc[li, "date"].strftime("%Y-%m-%d"),
                    "左底价": left_price, "左底成交量": left_vol,
                    "右底日期": hist.loc[ri, "date"].strftime("%Y-%m-%d"),
                    "右底价": right_price, "右底成交量": right_vol,
                    "两底价差%": round(price_diff, 2),
                    "缩量比例%": round(contraction, 1),
                    "颈线": neck, "距颈线%": round(dist_neck, 2),
                    "信号级别": level, "_hist": hist
                })
        if not candidates:
            return None
        return sorted(candidates, key=lambda x: (x["信号级别"], -x["缩量比例%"]))[0]
    except Exception:
        return None

def draw_chart(item):
    h = item["_hist"]
    fig = go.Figure(data=[go.Candlestick(
        x=h["date"], open=h["open"], high=h["high"], low=h["low"], close=h["close"],
        name="日K"
    )])
    for label, date_key, price_key in [
        ("左底", "左底日期", "左底价"), ("右底", "右底日期", "右底价")
    ]:
        fig.add_trace(go.Scatter(
            x=[pd.to_datetime(item[date_key])], y=[item[price_key]],
            mode="markers+text", text=[label], textposition="bottom center",
            marker=dict(size=11, symbol="triangle-up"), name=label
        ))
    fig.add_hline(y=item["颈线"], line_dash="dash", annotation_text=f"颈线 {item['颈线']:.2f}")
    fig.update_layout(height=520, xaxis_rangeslider_visible=False, margin=dict(l=20,r=20,t=35,b=20))
    return fig

if run_scan:
    try:
        stocks = get_stock_list()
        if scan_limit.startswith("先扫描"):
            stocks = stocks.head(300)
        today = datetime.now().strftime("%Y%m%d")
        start = (pd.Timestamp.today() - pd.Timedelta(days=220)).strftime("%Y%m%d")
        cfg = {"lookback": lookback, "tol": bottom_tolerance, "min_gap": min_gap,
               "max_gap": max_gap, "min_contraction": min_contraction, "start": start, "end": today}
        results = []
        progress = st.progress(0)
        status = st.empty()
        rows = list(stocks.itertuples(index=False, name=None))
        quote_map = get_tencent_quotes([str(code) for code, _ in rows])
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(analyze_one, str(code), str(name), cfg, quote_map.get(str(code))): i for i, (code, name) in enumerate(rows)}
            for done, future in enumerate(as_completed(futures), 1):
                result = future.result()
                if result:
                    results.append(result)
                if done % 10 == 0 or done == len(rows):
                    progress.progress(done / len(rows))
                    status.write(f"已检查 {done}/{len(rows)} 只，发现 {len(results)} 只候选股票")
        st.session_state["wbottom_results"] = results
        st.success(f"扫描完成：发现 {len(results)} 只符合条件的候选股票。")
    except Exception as exc:
        st.error(f"扫描启动失败：{type(exc).__name__}: {exc}")

results = st.session_state.get("wbottom_results", [])
if results:
    st.subheader(f"筛选结果（{len(results)} 只）")
    display = pd.DataFrame([{k:v for k,v in r.items() if k != "_hist"} for r in results])
    order = {"三级：放量突破确认": 0, "二级：接近颈线": 1, "一级：W底初步形成": 2}
    display["_order"] = display["信号级别"].map(order)
    display = display.sort_values(["_order", "缩量比例%"], ascending=[True, False]).drop(columns="_order")
    st.dataframe(display, use_container_width=True, hide_index=True)
    st.download_button("⬇️ 导出 Excel（CSV格式）", display.to_csv(index=False, encoding="utf-8-sig"),
                       file_name=f"W底缩量筛选_{datetime.now():%Y%m%d}.csv", mime="text/csv")
    choices = [f'{r["代码"]} {r["名称"]}｜{r["信号级别"]}' for r in results]
    selected = st.selectbox("查看个股K线及双底标注", choices)
    idx = choices.index(selected)
    st.plotly_chart(draw_chart(results[idx]), use_container_width=True)
else:
    st.caption("尚无扫描结果。点击左侧“开始扫描”后显示候选股票及K线标注。")

st.divider()
st.caption("说明：本工具用于技术形态筛选，不构成投资建议。W底识别属于规则化近似判断，需结合成交量、趋势和基本面人工复核。")
