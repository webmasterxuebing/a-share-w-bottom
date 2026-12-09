import time
import re
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

import akshare as ak
import pandas as pd
import requests
import plotly.graph_objects as go
import streamlit as st

@st.cache_data(ttl=1800, show_spinner=False)
def get_industry_names():
    """东方财富行业列表失败时自动回退同花顺。"""
    sources = [
        ("东方财富", getattr(ak, "stock_board_industry_name_em", None)),
        ("同花顺", getattr(ak, "stock_board_industry_name_ths", None)),
    ]
    for source_name, loader in sources:
        if loader is None:
            continue
        try:
            df = loader()
            if df is None or df.empty:
                continue
            col = next((c for c in ["板块名称", "行业名称", "行业", "name", "名称"] if c in df.columns), None)
            if col is None:
                continue
            names = sorted(df[col].dropna().astype(str).str.strip().loc[lambda x: x.ne("")].unique().tolist())
            if names:
                return names
        except Exception:
            continue
    return []


def load_industry_constituents(industry):
    """东方财富成分股接口失败时回退同花顺。"""
    errors = []
    sources = [
        ("东方财富", getattr(ak, "stock_board_industry_cons_em", None)),
        ("同花顺", getattr(ak, "stock_board_industry_cons_ths", None)),
    ]
    for source_name, loader in sources:
        if loader is None:
            continue
        try:
            df = loader(symbol=industry)
            if df is None or df.empty:
                raise RuntimeError("接口返回空数据")
            code_col = next((c for c in ["代码", "证券代码", "股票代码", "成分股代码"] if c in df.columns), None)
            name_col = next((c for c in ["名称", "证券简称", "股票简称", "成分股名称"] if c in df.columns), None)
            if code_col is None or name_col is None:
                raise RuntimeError(f"未识别字段：{list(df.columns)}")
            out = df[[code_col, name_col]].copy()
            out.columns = ["代码", "名称"]
            out["代码"] = out["代码"].astype(str).str.replace(r"\.0$", "", regex=True).str.zfill(6)
            out["名称"] = out["名称"].astype(str)
            out = out[out["代码"].str.fullmatch(r"\d{6}")].drop_duplicates("代码")
            if not out.empty:
                return out
            raise RuntimeError("成分股列表为空")
        except Exception as exc:
            errors.append(f"{source_name}:{type(exc).__name__}:{exc}")
    raise RuntimeError(f"{industry} 成分股获取失败；" + "；".join(errors))

st.set_page_config(page_title="A股低位底部形态选股雷达", page_icon="📈", layout="wide")
st.title("📈 A股低位底部形态选股雷达 V2.1")
st.caption("V2.1 · 下降趋势末端标准W底 · 多重底 · 头肩底 · 量价/成本线/大盘环境综合筛选")

st.markdown("""
<style>
/* V2.1 蓝红清爽主题：全站浅色背景，蓝色结构色，红色重点强调 */
:root {
  --navy:#164b83;
  --blue:#2878c8;
  --blue-soft:#eaf3ff;
  --red:#d9364f;
  --red-soft:#fff0f2;
  --ink:#20344d;
  --muted:#647b96;
  --line:#d7e5f4;
}
.stApp {
  background:linear-gradient(180deg,#f4f8ff 0%,#ffffff 52%,#f7faff 100%);
  color:var(--ink);
}
[data-testid="stHeader"] {background:rgba(244,248,255,.92)}
[data-testid="stToolbar"] {right:1rem}
.block-container {padding-top:1.5rem;padding-bottom:2rem}
h1,h2,h3,h4 {color:var(--navy)!important;font-weight:750}
h1 {border-bottom:3px solid var(--red);padding-bottom:.55rem}
p, label, .stMarkdown, [data-testid="stCaptionContainer"] {color:var(--ink)}
[data-testid="stCaptionContainer"] p {color:var(--muted)}
[data-testid="stMetric"] {
  background:linear-gradient(145deg,#ffffff 0%,#edf5ff 100%);
  border:1px solid #c8dcf2;
  border-left:4px solid var(--blue);
  padding:12px 14px;border-radius:12px;
  box-shadow:0 3px 12px rgba(31,91,150,.07);
}
[data-testid="stMetricLabel"] {color:#55718f;font-size:12px;font-weight:650}
[data-testid="stMetricValue"] {color:#174f88;font-size:23px;font-weight:750}
[data-testid="stDataFrame"] {
  border:1px solid #cbddef;border-radius:10px;overflow:hidden;
  box-shadow:0 2px 10px rgba(31,91,150,.05);
}
section[data-testid="stSidebar"] {
  background:linear-gradient(180deg,#eaf3ff 0%,#f7faff 100%);
  border-right:1px solid #c9dcef;
}
section[data-testid="stSidebar"] h2,section[data-testid="stSidebar"] h3 {color:#174f88!important}
.stButton>button, .stDownloadButton>button {
  background:linear-gradient(100deg,#1766ad,#287fcf);
  color:#fff;border:1px solid #1766ad;border-radius:9px;
  font-weight:700;box-shadow:0 3px 9px rgba(25,100,170,.18);
}
.stButton>button:hover,.stDownloadButton>button:hover {
  background:linear-gradient(100deg,#d9364f,#ec5268);
  border-color:#d9364f;color:#fff;
}
.stButton>button:focus,.stDownloadButton>button:focus {box-shadow:0 0 0 .2rem rgba(217,54,79,.2)}
div[data-baseweb="select"]>div, .stTextInput input, .stNumberInput input {
  background:#fff;border-color:#c8d9eb;border-radius:8px;color:#20344d;
}
.stSlider [data-baseweb="slider"] div[role="slider"] {background:#d9364f;border-color:#d9364f}
.stAlert {border-radius:10px}
hr {border-color:#d8e5f3}
</style>
""", unsafe_allow_html=True)
st.info("数据源：实时价格使用新浪行情；个股历史日K统一使用腾讯前复权（qfq），周K由同一批腾讯前复权日K按周聚合，确保复权口径一致。接口失败会自动重试，单只股票失败跳过，不中断全市场扫描。")
st.info("无穷成本线采用成交量加权均价估算：逐日计算（最高价+最低价+收盘价）÷3作为当日典型成交价，再按当日成交量累计加权。无需依赖历史成交额字段；使用腾讯前复权日K计算，属于市场平均成本近似指标，并非所有软件的专有标准公式。主力净流入数据尚未接入，本工具不把成交量代理冒充主力资金。")

with st.sidebar:
    st.header("扫描参数")
    lookback = st.slider("形态回看交易日", 60, 180, 120, 10)
    bottom_tolerance = st.slider("左右底价格差上限（%）", 1.0, 5.0, 3.0, 0.5)
    min_middle_rise = st.slider("W中间反弹高度最低（%）", 8, 25, 12, 1)
    middle_peak_position = st.slider("中间高点位置容差（%）", 20, 40, 30, 5)
    min_gap = st.slider("底部最少间隔（交易日）", 3, 25, 5)
    max_gap = st.slider("底部最多间隔（交易日）", 10, 60, 40)
    min_contraction = st.slider("右底缩量最低比例（%）", 0, 80, 10, 5)
    only_standard_w = st.checkbox("只筛选标准W底（排除多重底/头肩底）", value=True)
    strict_w = True
    min_prior_drop = st.slider("左底前60日最低跌幅（%）", 10, 40, 20, 1)
    min_w_gap = st.slider("标准W底左右底最少间隔", 20, 40, 20, 1)
    max_w_gap = st.slider("标准W底左右底最多间隔", 40, 60, 60, 1)
    min_neck_rise = st.slider("左底反弹至颈线最低幅度（%）", 8, 25, 12, 1)
    right_vol_limit = st.slider("右底成交量不高于左底（%）", 40, 90, 70, 5)
    breakout_multiple = st.slider("突破放量倍数（相对20日均量）", 1.0, 3.0, 1.5, 0.1)
    market_filter = st.checkbox("启用大盘环境与相对强弱过滤", value=True)
    workers = st.select_slider("并发请求数", options=[1, 2, 3, 4, 5, 6], value=3)
    scan_limit = st.selectbox("扫描范围", ["全市场（耗时较长）", "先扫描前300只（测试）"], index=1)
    industry_options = get_industry_names()
    if industry_options:
        selected_industries = st.multiselect("指定选股行业（可多选；不选=全行业）", industry_options)
    else:
        selected_industries = []
        st.warning("行业列表暂时获取失败（已尝试东方财富和同花顺）。请稍后刷新；不选行业时仍可扫描全市场。")
    run_scan = st.button("🔍 开始扫描", type="primary", use_container_width=True)

@st.cache_data(ttl=21600, show_spinner=False)
def get_industry_constituents(industry):
    return load_industry_constituents(industry)

@st.cache_data(ttl=21600, show_spinner=False)
def get_stock_list():
    errors = []
    # 主列表接口失败时，回退新浪 A 股现货列表
    for source in ("code_name", "sina_spot_new", "sina_spot_legacy"):
        for attempt in range(3):
            try:
                if source == "code_name":
                    df = ak.stock_info_a_code_name()
                elif source == "sina_spot_new":
                    df = ak.stock_zh_a_spot_sina()
                else:
                    df = ak.stock_zh_a_spot()
                cc = next((c for c in ["code", "代码", "证券代码"] if c in df.columns), None)
                nc = next((c for c in ["name", "名称", "证券简称"] if c in df.columns), None)
                if cc is None or nc is None:
                    raise RuntimeError(f"股票列表字段无法识别：{list(df.columns)}")
                out = df[[cc, nc]].copy()
                out.columns = ["代码", "名称"]
                out["代码"] = out["代码"].astype(str).str.replace(r"\.0$", "", regex=True).str.zfill(6)
                out["名称"] = out["名称"].astype(str)
                out = out[out["代码"].str.fullmatch(r"\d{6}") & ~out["名称"].str.contains(r"ST|退", case=False, na=False)]
                if not out.empty:
                    return out.drop_duplicates("代码").reset_index(drop=True)
            except Exception as exc:
                errors.append(f"{source}第{attempt+1}次：{type(exc).__name__}: {exc}")
                time.sleep(0.8 * (attempt + 1))
    raise RuntimeError("股票列表接口连续失败；" + "；".join(errors[-4:]))

@st.cache_data(ttl=60, show_spinner=False)
def get_sina_quotes(codes):
    """新浪实时行情，分批请求并重试；避免单批断连导致全局失败。"""
    quotes = {}
    session = requests.Session()
    for j in range(0, len(codes), 80):
        batch = codes[j:j+80]
        symbols = [("sh" if c.startswith(("5", "6", "9")) else "sz") + c for c in batch]
        url = "https://hq.sinajs.cn/list=" + ",".join(symbols)
        for attempt in range(3):
            try:
                response = session.get(
                    url, timeout=(6, 18),
                    headers={"Referer": "https://finance.sina.com.cn/", "User-Agent": "Mozilla/5.0"}
                )
                response.raise_for_status()
                response.encoding = "gbk"
                for line in response.text.splitlines():
                    match = re.search(r'hq_str_(sh|sz)(\d{6})="([^"]*)"', line)
                    if not match:
                        continue
                    fields = match.group(3).split(",")
                    if len(fields) < 4:
                        continue
                    price = pd.to_numeric(fields[3], errors="coerce")
                    previous = pd.to_numeric(fields[2], errors="coerce")
                    if pd.notna(price) and price > 0:
                        quotes[match.group(2)] = {
                            "name": fields[0], "price": float(price),
                            "change_pct": (float(price) / float(previous) - 1) * 100
                            if pd.notna(previous) and previous > 0 else None
                        }
                break
            except Exception:
                if attempt < 2:
                    time.sleep(0.6 * (attempt + 1))
    return quotes

def normalize_hist(raw):
    aliases = {"日期":"date","date":"date","开盘":"open","open":"open","收盘":"close","close":"close",
               "最高":"high","high":"high","最低":"low","low":"low","成交量":"volume","volume":"volume",
               "成交额":"amount","amount":"amount"}
    h = raw.rename(columns={c:aliases[c] for c in raw.columns if c in aliases}).copy()
    need = ["date","open","close","high","low","volume"]
    if not all(c in h.columns for c in need): return pd.DataFrame()
    h["date"] = pd.to_datetime(h["date"], errors="coerce")
    for c in need[1:]: h[c] = pd.to_numeric(h[c], errors="coerce")
    if "amount" in h.columns: h["amount"] = pd.to_numeric(h["amount"], errors="coerce")
    h = h.dropna(subset=need).sort_values("date").drop_duplicates("date").reset_index(drop=True)
    return h

@st.cache_data(ttl=3600, show_spinner=False)
def fetch_history(code, start, end):
    # 个股历史K线固定使用腾讯前复权；不混用不同数据源的复权口径
    symbol = ("sh" if code.startswith(("5", "6", "9")) else "sz") + code
    for attempt in range(3):
        try:
            raw = ak.stock_zh_a_hist_tx(
                symbol=symbol, start_date=start, end_date=end, adjust="qfq"
            )
            if raw is not None and not raw.empty:
                hist = normalize_hist(raw)
                if len(hist) >= 30:
                    return hist
        except Exception:
            pass
        if attempt < 2:
            time.sleep(0.5 * (attempt + 1))
    # 单只股票失败返回空表，由扫描器跳过，不中断整个扫描
    return pd.DataFrame()

def make_weekly_history(daily):
    """由腾讯前复权日K聚合周K，确保日K/周K采用相同复权口径。"""
    if daily is None or daily.empty:
        return pd.DataFrame()
    d = daily.set_index("date").sort_index()
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    if "amount" in d.columns:
        agg["amount"] = "sum"
    return d.resample("W-FRI").agg(agg).dropna(subset=["open", "high", "low", "close"]).reset_index()

def get_local_lows(series):
    lows=[]
    for i in range(2,len(series)-2):
        w=series.iloc[i-2:i+3]
        if series.iloc[i] == w.min() and (series.iloc[i] < series.iloc[i-1] or series.iloc[i] < series.iloc[i+1]):
            lows.append(i)
    return lows

def normalize_index_hist(raw):
    """指数行情字段单独归一化：指数接口可能没有个股式成交量字段。"""
    aliases = {"日期":"date","date":"date","开盘":"open","open":"open","收盘":"close","close":"close",
               "最高":"high","high":"high","最低":"low","low":"low","成交量":"volume","volume":"volume",
               "成交额":"amount","amount":"amount"}
    h = raw.rename(columns={c: aliases[c] for c in raw.columns if c in aliases}).copy()
    required = ["date", "open", "close", "high", "low"]
    if not all(c in h.columns for c in required):
        return pd.DataFrame()
    h["date"] = pd.to_datetime(h["date"], errors="coerce")
    for c in ["open", "close", "high", "low"]:
        h[c] = pd.to_numeric(h[c], errors="coerce")
    if "volume" in h.columns:
        h["volume"] = pd.to_numeric(h["volume"], errors="coerce")
    elif "amount" in h.columns:
        # 指数缺少成交量时，用市场成交额作为活跃度权重
        h["volume"] = pd.to_numeric(h["amount"], errors="coerce")
    else:
        # 没有任何成交权重字段时，退化为每日等权典型价
        h["volume"] = 1.0
    h = h.dropna(subset=required + ["volume"])
    h = h[(h["volume"] > 0) & (h["close"] > 0)].sort_values("date")
    return h.drop_duplicates("date").reset_index(drop=True)

@st.cache_data(ttl=21600, show_spinner=False)
def get_index_state(start, end):
    h = pd.DataFrame()
    errors = []
    for src in ("tx", "sina"):
        try:
            raw = (ak.stock_zh_index_daily_tx(symbol="sh000001") if src == "tx"
                   else ak.stock_zh_index_daily(symbol="sh000001"))
            if raw is not None and not raw.empty:
                candidate = normalize_index_hist(raw)
                candidate = candidate[candidate["date"] >= pd.to_datetime(start)]
                if len(candidate) > len(h): h = candidate
                if len(h) > 30: break
        except Exception as exc:
            errors.append(f"{src}: {type(exc).__name__}: {exc}")
    if h.empty:
        return {"state":"指数数据不可用","above_cost":None,"return20":None,
                "cost":float("nan"),"hist":h,"error":"；".join(errors)}
    cost = calc_cost_line(h)
    last = float(h.iloc[-1]["close"])
    ret = (last / float(h.iloc[-21]["close"]) - 1) * 100 if len(h)>21 else None
    above = bool(pd.notna(cost) and last > cost)
    rising3 = bool(len(h)>=4 and all(float(h.iloc[-i]["close"])>float(h.iloc[-i-1]["close"]) for i in (1,2,3)))
    vol = h["volume"].astype(float)
    vol_expand = bool(len(vol)>=21 and vol.tail(3).mean()>vol.tail(20).mean())
    low60=float(h.tail(60)["low"].min()) if len(h)>=1 else last
    rebound60=(last/low60-1)*100 if low60>0 else None
    if above and rising3 and vol_expand: state="反转"
    elif pd.notna(cost) and abs(last/cost-1)<=0.03: state="震荡"
    elif not above and rebound60 is not None and rebound60<10: state="反弹"
    elif above: state="趋势偏强"
    else: state="弱势环境"
    return {"state":state,"above_cost":above,"cost":cost,"last":last,"return20":ret,
            "rebound60":rebound60,"rising3":rising3,"volume_expand":vol_expand,
            "hist":h,"error":"；".join(errors)}

def calc_cost_line(hist):
    """以每日典型价=(最高+最低+收盘)/3，按成交量累计加权估算上市以来平均成本。
    不依赖成交额字段；历史价格应来自同一前复权口径。
    """
    required = {"high", "low", "close", "volume"}
    if hist is None or hist.empty or not required.issubset(hist.columns):
        return float("nan")
    h = hist[["high", "low", "close", "volume"]].copy()
    for col in required:
        h[col] = pd.to_numeric(h[col], errors="coerce")
    h = h.dropna(subset=["high", "low", "close", "volume"])
    h = h[(h["volume"] > 0) & (h["high"] > 0) & (h["low"] > 0) & (h["close"] > 0)]
    if h.empty:
        return float("nan")
    typical_price = (h["high"] + h["low"] + h["close"]) / 3.0
    total_volume = float(h["volume"].sum())
    if total_volume <= 0:
        return float("nan")
    return float((typical_price * h["volume"]).sum() / total_volume)

def _prior_decline(h, left):
    # 不足完整60个交易日历史时不认定前置趋势跌幅，避免短区间夸大跌幅
    if left < 60: return None
    prior = h.iloc[left-60:left+1]
    if prior.empty: return None
    low = float(h.loc[left,"low"])
    return (float(prior["high"].max())/low-1)*100 if low>0 else None


def _ma_bearish_at(h, idx):
    if idx<24: return False
    close=h["close"].astype(float)
    ma5,ma10,ma20=close.rolling(5).mean(),close.rolling(10).mean(),close.rolling(20).mean()
    return bool(ma5.iloc[idx]<ma10.iloc[idx]<ma20.iloc[idx]
        and ma5.iloc[idx]<ma5.iloc[idx-5] and ma10.iloc[idx]<ma10.iloc[idx-5]
        and ma20.iloc[idx]<ma20.iloc[idx-5])


def _breakout_info(h, neck, start_idx, cfg):
    bi=None; confirmed=False
    for i in range(max(start_idx+1,1),len(h)):
        avg20=float(h.iloc[max(0,i-20):i]["volume"].mean())
        if avg20>0 and float(h.iloc[i]["close"])>neck and float(h.iloc[i]["volume"])>=avg20*cfg["breakout_multiple"]:
            bi=i
            later=h.iloc[i+1:min(i+4,len(h))]
            held=len(later)>=3 and bool((later["close"]>=neck).all())
            retest=bool(not later.empty and ((later["low"]>=neck*.97)&(later["low"]<=neck*1.03)
                &(later["close"]>=neck*.97)&(later["volume"]<avg20)).any())
            confirmed=held or retest
            break
    return bi,confirmed


def detect_patterns(h,cfg):
    lows=get_local_lows(h["low"]); found=[]
    if len(h)<35 or not lows: return found

    # A类：严格标准W。要求双底价格接近、中央反弹峰值突出且位于中段，避免把普通锯齿当W。
    for li,left in enumerate(lows[:-1]):
        for right in lows[li+1:]:
            gap=right-left
            if gap<cfg["min_w_gap"]: continue
            if gap>cfg["max_w_gap"]: break
            lp,rp=float(h.loc[left,"low"]),float(h.loc[right,"low"])
            if lp<=0 or rp<=0 or abs(rp/lp-1)>cfg["tol"]: continue
            drop=_prior_decline(h,left)
            if drop is None or drop<cfg["min_prior_drop"] or not _ma_bearish_at(h,left): continue
            if left+3>=len(h) or float(h.iloc[left+1:left+4]["low"].min())<lp: continue
            neck_slice=h.iloc[left+1:right]
            if neck_slice.empty: continue
            neck_idx=int(neck_slice["high"].idxmax()); neck=float(h.loc[neck_idx,"high"])
            rebound_left=(neck/lp-1)*100
            rebound_right=(neck/rp-1)*100
            # 中间峰值必须明显高于左右底，且落在两底区间的中段
            peak_pos=(neck_idx-left)/gap
            edge=cfg["middle_peak_position"]/100
            if peak_pos<edge or peak_pos>(1-edge): continue
            if min(rebound_left,rebound_right)<cfg["min_middle_rise"]: continue
            rebound=rebound_left
            if rebound<cfg["min_neck_rise"]: continue
            if rp<lp:
                if rp<lp*.95: continue
                recover=h.iloc[right:min(right+4,len(h))]
                if recover.empty or not bool((recover["close"]>=lp).any()): continue
            lv,rv=float(h.loc[left,"volume"]),float(h.loc[right,"volume"])
            if lv<=0 or rv>lv*cfg["right_vol_limit"]/100: continue
            pull=h.iloc[neck_idx:right+1]
            avg20=float(h.iloc[max(0,right-19):right+1]["volume"].mean())
            pull_ratio=float(pull["volume"].mean()/avg20) if avg20>0 else 99
            if pull_ratio>=1: continue
            seg=h.iloc[left:right+1]; delta=seg["close"].diff()
            upv=seg.loc[delta>0,"volume"].mean(); downv=seg.loc[delta<0,"volume"].mean()
            if pd.isna(upv) or pd.isna(downv) or upv<=downv: continue
            # 底部区间连续3日放量下跌直接排除
            v20=h["volume"].rolling(20).mean(); invalid=False
            for k in range(left+2,right+1):
                ids=(k-2,k-1,k)
                if all(float(h.loc[x,"close"])<float(h.loc[x-1,"close"])
                    and pd.notna(v20.iloc[x]) and float(h.loc[x,"volume"])>float(v20.iloc[x])*2
                    for x in ids):
                    invalid=True; break
            if invalid: continue
            bi,confirmed=_breakout_info(h,neck,right,cfg)
            found.append({"形态类型":"下降趋势反转W底","points":[left,right],"neck":neck,
                "neck_idx":neck_idx,"low_price":min(lp,rp),"contraction":(1-rv/max(lv,1))*100,
                "left_vol":lv,"right_vol":rv,"prior_drop":drop,"rebound_pct":rebound,
                "right_pullback_vol_ratio":pull_ratio,"breakout_idx":bi,"confirmed":confirmed,
                "trend_bottom":True,"pattern_start":int(h.iloc[left-60:left+1]["high"].idxmax()),"right_bottom":right})
            break

    # B类：多重底至少3个有效低点、60日前置跌幅>=15%、低点差<=4%、周期>=30日
    for n in (3,4):
        for j in range(max(0,len(lows)-16),len(lows)-n+1):
            pts=lows[j:j+n]
            if pts[-1]-pts[0]<30 or pts[-1]-pts[0]>cfg["lookback"]-5: continue
            prices=[float(h.loc[x,"low"]) for x in pts]
            if min(prices)<=0 or max(prices)/min(prices)-1>.04: continue
            if any(pts[k+1]-pts[k]<5 for k in range(n-1)): continue
            drop=_prior_decline(h,pts[0])
            if drop is None or drop<15: continue
            vols=[float(h.loc[x,"volume"]) for x in pts]
            if any(vols[k+1]>=vols[k] for k in range(n-1)): continue
            ns=h.iloc[pts[0]+1:pts[-1]]
            if ns.empty: continue
            ni=int(ns["high"].idxmax()); neck=float(h.loc[ni,"high"])
            if neck<=max(prices)*1.025: continue
            bi,confirmed=_breakout_info(h,neck,pts[-1],cfg)
            found.append({"形态类型":"多重底","points":pts,"neck":neck,"neck_idx":ni,
                "low_price":min(prices),"contraction":(1-vols[-1]/max(vols[0],1))*100,
                "left_vol":vols[0],"right_vol":vols[-1],"prior_drop":drop,
                "rebound_pct":(neck/min(prices)-1)*100,"right_pullback_vol_ratio":None,
                "breakout_idx":bi,"confirmed":confirmed,"trend_bottom":True,
                "pattern_start":int(h.iloc[pts[0]-60:pts[0]+1]["high"].idxmax()),"right_bottom":pts[-1]})

    # C类：头肩底前置60日跌幅>=20%，头部低于双肩至少5%
    for j in range(len(lows)-2):
        a,b,c=lows[j:j+3]
        if c-a>cfg["lookback"]-5 or b-a<cfg["min_gap"] or c-b<cfg["min_gap"]: continue
        lp,hp,rp=[float(h.loc[x,"low"]) for x in (a,b,c)]
        if min(lp,hp,rp)<=0 or hp>min(lp,rp)*.95: continue
        if abs(lp-rp)/max(lp,rp)>max(cfg["tol"],.06): continue
        drop=_prior_decline(h,a)
        if drop is None or drop<20: continue
        lpeak=h.iloc[a+1:b]["high"]; rpeak=h.iloc[b+1:c]["high"]
        if lpeak.empty or rpeak.empty: continue
        neck=(float(lpeak.max())+float(rpeak.max()))/2
        if neck<=max(lp,rp)*1.025: continue
        ni=int(b+1+rpeak.values.argmax()); bi,confirmed=_breakout_info(h,neck,c,cfg)
        found.append({"形态类型":"头肩底","points":[a,b,c],"neck":neck,"neck_idx":ni,
            "low_price":hp,"contraction":(1-float(h.loc[c,"volume"])/max(float(h.loc[a,"volume"]),1))*100,
            "left_vol":float(h.loc[a,"volume"]),"right_vol":float(h.loc[c,"volume"]),
            "prior_drop":drop,"rebound_pct":(neck/hp-1)*100,"right_pullback_vol_ratio":None,
            "breakout_idx":bi,"confirmed":confirmed,"trend_bottom":True,
            "pattern_start":int(h.iloc[a-60:a+1]["high"].idxmax()),"right_bottom":c})
    return found

def analyze_one(code,name,cfg,quote=None):
    try:
        hist=fetch_history(code,cfg["start"],cfg["end"])
        if hist.empty or len(hist)<60: return None
        cost=calc_cost_line(hist)
        h=hist.tail(cfg["lookback"]).reset_index(drop=True)
        if len(h)<35: return None
        # 通用风险排除：近10日单日跌幅超过7%且放量2倍；近20日创历史新低且无企稳
        recent10=hist.tail(10).reset_index(drop=True)
        if len(recent10)>=2:
            chg=recent10["close"].pct_change()
            v20=hist["volume"].rolling(20).mean().tail(10).reset_index(drop=True)
            if any((pd.notna(chg.iloc[i]) and chg.iloc[i] < -0.07 and pd.notna(v20.iloc[i])
                    and float(recent10.iloc[i]["volume"]) > float(v20.iloc[i])*2)
                   for i in range(1,len(recent10))):
                return None
        recent20=hist.tail(20)
        prior_hist=hist.iloc[:-20]
        if len(prior_hist)>=60 and float(recent20["low"].min()) <= float(prior_hist["low"].min()):
            stable=bool(float(hist.iloc[-1]["close"]) >= float(hist.iloc[-2]["close"])
                        and float(hist.iloc[-1]["close"]) >= float(hist.iloc[-1]["low"])*1.01)
            if not stable:
                return None
        patterns=detect_patterns(h,cfg)
        if cfg.get("only_standard_w", True):
            patterns=[p for p in patterns if p.get("形态类型")=="下降趋势反转W底"]
        if not patterns: return None
        p=max(patterns,key=lambda x:(x.get("breakout_idx") is not None,x["points"][-1]))
        weekly=make_weekly_history(hist)
        weekly_ma10=float(weekly["close"].tail(10).mean()) if len(weekly)>=10 else None
        weekly_bull=bool(weekly_ma10 is not None and float(weekly.iloc[-1]["close"])>=weekly_ma10)
        weekly_return4=((float(weekly.iloc[-1]["close"])/float(weekly.iloc[-5]["close"])-1)*100
            if len(weekly)>=5 and float(weekly.iloc[-5]["close"])>0 else None)
        last=h.iloc[-1]; close=float(last["close"])
        avg20=float(h["volume"].tail(20).mean()); vol_ratio=float(last["volume"])/avg20 if avg20>0 else 0
        delta=h["close"].diff()
        upv=float(h.loc[delta>0,"volume"].tail(20).mean()) if (delta>0).any() else 0
        downv=float(h.loc[delta<0,"volume"].tail(20).mean()) if (delta<0).any() else 0
        flow_ratio=upv/downv if downv>0 else 0
        above_cost=pd.notna(cost) and close>cost
        neck=float(p["neck"]); dist=(neck-close)/neck*100 if neck else 99
        breakout=p.get("breakout_idx") is not None
        confirmed=bool(p.get("confirmed"))
        # 突破后连续3个交易日收盘跌回颈线下方，或底部结构再度破位，判定失效
        invalid_break=False
        bi=p.get("breakout_idx")
        if bi is not None:
            post=h.iloc[bi+1:]
            for k in range(2,len(post)):
                if bool((post.iloc[k-2:k+1]["close"]<neck).all()):
                    invalid_break=True
                    break
        broken_low=bool(float(h.tail(20)["low"].min()) < float(p["low_price"])*.95)
        false_break=invalid_break or broken_low or bool(close<neck and float(last["high"])>neck*1.01 and
            (float(last["high"])-close)/max(float(last["high"]),.01)>.025)
        # 各类底部形态统一检查底部区间连续3日放量下跌
        v20_all=h["volume"].rolling(20).mean()
        area_start=int(p.get("points",[0])[0]); area_end=int(p.get("right_bottom",p["points"][-1]))
        for k in range(max(area_start+2,2),min(area_end+1,len(h))):
            ids=(k-2,k-1,k)
            if all(float(h.loc[x,"close"])<float(h.loc[x-1,"close"])
                and pd.notna(v20_all.iloc[x]) and float(h.loc[x,"volume"])>float(v20_all.iloc[x])*2
                for x in ids):
                false_break=True
                break
        recent=h.tail(5)
        pullback=bool((recent["low"]<=neck*1.03).any() and close>=neck*.97 and vol_ratio<1)
        if false_break: state="颈线突破失败风险"
        elif breakout and confirmed: state="放量突破颈线·有效确认"
        elif breakout: state="放量突破颈线·待确认"
        elif pullback: state="颈线附近缩量回踩"
        elif dist<=3: state="接近颈线·等待突破"
        else: state="趋势下跌后筑底"
        price=quote.get("price",close) if quote else close
        change=quote.get("change_pct") if quote else None
        ret20=(close/float(h.iloc[-21]["close"])-1)*100 if len(h)>21 else None
        rel=ret20-cfg["market"]["return20"] if ret20 is not None and cfg["market"]["return20"] is not None else None
        market_weak=cfg["market"].get("above_cost") is not True
        # 分级严格按形态确认、成本线、相对强弱组合，不用单一技术分数冒充评级条件
        score=0
        score+=25 if breakout else 12
        score+=15 if confirmed else 0
        score+=15 if above_cost else 0
        score+=15 if rel is not None and rel>0 else (5 if rel is not None and rel>=-3 else 0)
        score+=10 if flow_ratio>1 else 0
        score+=10 if p["contraction"]>=20 else 0
        score+=5 if weekly_bull else 0
        score+=5 if vol_ratio>=cfg["breakout_multiple"] else 0
        grade="C"
        if breakout and confirmed and above_cost and rel is not None and rel>0: grade="S"
        elif breakout and (pullback or confirmed) and (above_cost or abs(close/cost-1)<=.03 if pd.notna(cost) and cost>0 else False) and rel is not None and rel>0: grade="A"
        elif p["contraction"]>=10 and flow_ratio>=1 and (rel is None or rel>=-3): grade="B"
        if false_break: grade="排除"
        if not above_cost and grade in ("S","A"): grade="B"
        if market_weak and grade=="S": grade="A"
        if rel is not None and rel < -8 and not above_cost: grade="排除"
        return {"代码":code,"名称":name,"形态类型":p["形态类型"],"当前价":round(price,2),
            "涨跌幅%":round(change,2) if change is not None else None,
            "关键低点":round(p["low_price"],2),"颈线":round(neck,2),
            "缩量比例%":round(p["contraction"],1),"反弹/回调量比":round(flow_ratio,2),
            "前置下跌幅度%":round(p["prior_drop"],1) if p.get("prior_drop") is not None else None,
            "左底至颈线反弹%":round(p["rebound_pct"],1) if p.get("rebound_pct") is not None else None,
            "右底回调量/20日均量":round(p["right_pullback_vol_ratio"],2) if p.get("right_pullback_vol_ratio") is not None else None,
            "突破确认":"已确认" if breakout and confirmed else "待确认" if breakout else "未突破",
            "突破量倍数":round(vol_ratio,2),"无穷成本线(近似)":round(cost,2) if pd.notna(cost) else None,
            "高于成本线":above_cost,"个股20日涨跌幅%":round(ret20,2) if ret20 is not None else None,
            "相对大盘强弱":round(rel,2) if rel is not None else None,
            "周K趋势":"周收盘在10周均线上方" if weekly_bull else "周线偏弱/数据不足",
            "周K近4周涨跌幅%":round(weekly_return4,2) if weekly_return4 is not None else None,
            "左底":round(float(h.loc[p["points"][0],"low"]),2),
            "头部":round(float(h.loc[p["points"][1],"low"]),2) if len(p["points"])>=3 else None,
            "右底":round(float(h.loc[p["points"][-1],"low"]),2),"位置":state,"形态状态":"趋势下跌后筑底",
            "评分":score,"评级":grade,"_spark":[round(float(x),3) for x in h["close"].tail(30)],
            "_hist":h,"_points":p["points"],"_neck_idx":p["neck_idx"],
            "_breakout_idx":p.get("breakout_idx"),"_pattern_start":p.get("pattern_start"),
            "_right_bottom":p.get("right_bottom"),"_market":cfg["market"]}
    except Exception:
        return None

def draw_chart(item):
    h=item["_hist"]; pts=item["_points"]
    fig=go.Figure(data=[go.Candlestick(x=h["date"],open=h["open"],high=h["high"],
        low=h["low"],close=h["close"],name="日K",
        increasing_line_color="#d9364f",decreasing_line_color="#2878c8",
        increasing_fillcolor="#fff0f2",decreasing_fillcolor="#eaf3ff")])
    # 前置下跌段、底部点位、颈线和突破位
    start=item.get("_pattern_start")
    right=item.get("_right_bottom")
    if start is not None and right is not None and start<right:
        fig.add_vrect(x0=h.loc[start,"date"],x1=h.loc[right,"date"],
            fillcolor="rgba(40,120,200,0.10)",line_width=0,annotation_text="前置下跌+筑底区间")
        peak_idx=int(h.loc[start:right,"high"].idxmax())
        fig.add_trace(go.Scatter(x=[h.loc[peak_idx,"date"],h.loc[pts[0],"date"]],
            y=[h.loc[peak_idx,"high"],h.loc[pts[0],"low"]],mode="lines+markers",
            line=dict(color="#2878c8",dash="dot",width=2),name="前置下跌段"))
        fig.add_trace(go.Scatter(x=[h.loc[peak_idx,"date"]],y=[h.loc[peak_idx,"high"]],
            mode="markers+text",text=["前高"],textposition="top center",
            marker=dict(size=9,symbol="circle"),name="前置阶段高点"))
    fig.add_trace(go.Scatter(x=h.loc[pts,"date"],y=h.loc[pts,"low"],mode="markers+text",
        text=[f"底{i+1}" for i in range(len(pts))],textposition="bottom center",
        marker=dict(size=11,symbol="triangle-up"),name="底部点位"))
    neck=float(item["颈线"])
    fig.add_hline(y=neck,line_dash="dash",line_color="#d9364f",line_width=2,annotation_text=f"颈线 {neck:.2f}",annotation_font_color="#d9364f")
    cost=item["无穷成本线(近似)"]
    if cost is not None: fig.add_hline(y=cost,line_dash="dot",line_color="#2878c8",line_width=2,annotation_text=f"无穷成本线(近似) {cost:.2f}",annotation_font_color="#2878c8")
    bi=item.get("_breakout_idx")
    if bi is not None and bi<len(h):
        fig.add_trace(go.Scatter(x=[h.loc[bi,"date"]],y=[h.loc[bi,"close"]],
            mode="markers+text",text=["放量突破"],textposition="top center",
            marker=dict(size=12,symbol="star"),name="突破位"))
    if len(pts)==2:
        a,b=pts
        fig.add_vrect(x0=h.loc[a,"date"],x1=h.loc[b,"date"],
            fillcolor="rgba(217,54,79,0.10)",line_width=0,annotation_text="右底缩量观察区")
    fig.update_layout(height=540,template="plotly_white",paper_bgcolor="#ffffff",plot_bgcolor="#fbfdff",
        font=dict(color="#20344d",family="Arial, Microsoft YaHei, sans-serif"),
        xaxis=dict(gridcolor="#e6eef7",linecolor="#cbddef",zerolinecolor="#e6eef7"),
        yaxis=dict(gridcolor="#e6eef7",linecolor="#cbddef",zerolinecolor="#e6eef7"),
        legend=dict(bgcolor="rgba(255,255,255,.8)",bordercolor="#d7e5f4",borderwidth=1),
        xaxis_rangeslider_visible=False,margin=dict(l=20,r=20,t=35,b=20))
    return fig

if run_scan:
    try:
        stocks=get_stock_list()
        if selected_industries:
            parts=[]
            industry_membership={}
            for industry in selected_industries:
                members=get_industry_constituents(industry)
                parts.append(members)
                for code in members["代码"].astype(str):
                    industry_membership.setdefault(code,[]).append(industry)
            industry_stocks=pd.concat(parts,ignore_index=True).drop_duplicates("代码")
            stocks=stocks[stocks["代码"].isin(set(industry_stocks["代码"]))].copy()
            stocks["行业"]=stocks["代码"].map(lambda code:"、".join(industry_membership.get(str(code),[])))
            if stocks.empty:
                st.warning("所选行业没有匹配到可扫描的A股成分股，请检查行业接口或重新选择。")
                st.stop()
        else:
            stocks["行业"]="全部行业"
        if scan_limit.startswith("先扫描"): stocks=stocks.head(300)
        today=datetime.now().strftime("%Y%m%d")
        # 拉取尽可能长的历史区间用于累计成本线；形态计算只使用最近lookback根K线
        start="20000101"
        market=get_index_state(start,today)
        cfg={"lookback":lookback,"min_gap":min_gap,"max_gap":max_gap,
             "min_contraction":min_contraction,"breakout_multiple":breakout_multiple,
             "strict_w":True,"only_standard_w":only_standard_w,"tol":bottom_tolerance/100,"min_middle_rise":min_middle_rise,
             "middle_peak_position":middle_peak_position,"min_prior_drop":min_prior_drop,"min_w_gap":min_w_gap,
             "max_w_gap":max_w_gap,"min_neck_rise":min_neck_rise,"right_vol_limit":right_vol_limit,
             "start":start,"end":today,"market":market}
        st.subheader("市场环境")
        m1,m2,m3=st.columns(3)
        m1.metric("上证指数状态",market["state"])
        m2.metric("指数20日涨跌幅",f'{market["return20"]:.2f}%' if market["return20"] is not None else "暂无")
        m3.metric("指数近似成本线",f'{market["cost"]:.2f}' if market.get("cost") is not None and pd.notna(market["cost"]) else "暂无")
        if market["above_cost"] is not True:
            st.warning("指数尚未确认站上无穷成本线：按弱势/震荡/反弹环境处理，仅保留底部候选，不将反弹直接视为牛市反转。")
        rows=list(stocks[["代码","名称"]].itertuples(index=False,name=None))
        quote_map=get_sina_quotes([str(c) for c,n in rows])
        results=[]
        progress=st.progress(0); status=st.empty()
        st.caption(f"实时行情：新浪（成功取得 {len(quote_map)}/{len(rows)} 只）；历史日K：腾讯前复权 qfq；周K：腾讯前复权日K合成。")
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures=[pool.submit(analyze_one,str(c),str(n),cfg,quote_map.get(str(c))) for c,n in rows]
            for done,f in enumerate(as_completed(futures),1):
                r=f.result()
                if r:
                    r["所属行业"]=str(stocks.loc[stocks["代码"]==r["代码"],"行业"].iloc[0]) if "行业" in stocks.columns and (stocks["代码"]==r["代码"]).any() else "未分类"
                    results.append(r)
                if done%10==0 or done==len(futures):
                    progress.progress(done/len(futures)); status.write(f"已检查 {done}/{len(futures)} 只，发现 {len(results)} 只候选")
        if market_filter and market["return20"] is not None:
            # 过滤明显弱于大盘且成本线下方的弱势股；保留低位候选，不因指数未反转而清零
            results=[r for r in results if not (r["相对大盘强弱"] is not None and r["相对大盘强弱"] < -8 and not r["高于成本线"])]
        st.session_state["wbottom_results"]=results
        st.session_state["market_state"]={k:v for k,v in market.items() if k!="hist"}
        st.success(f"扫描完成：发现 {len(results)} 只候选股票。")
        if len(quote_map) == 0:
            st.warning("新浪实时行情暂时全部未取得；本次候选仍按腾讯前复权日K收盘价分析，请稍后重试实时行情。")
    except Exception as exc:
        st.error(f"扫描启动失败：{type(exc).__name__}: {exc}")
        st.caption("股票列表接口已配置重试和新浪列表回退；个股腾讯日K失败会跳过该股。")

results=st.session_state.get("wbottom_results",[])
market_view=st.session_state.get("market_state",{})
if results:
    ordered=sorted(results,key=lambda r:({"S":0,"A":1,"B":2,"C":3,"排除":4}.get(r.get("评级"),5),-r.get("评分",0)))
    s_rows=[r for r in ordered if r.get("评级")=="S"]
    a_rows=[r for r in ordered if r.get("评级")=="A"]
    b_rows=[r for r in ordered if r.get("评级") in ("B","C")]
    st.subheader("市场与扫描概览")
    m1,m2,m3,m4,m5,m6=st.columns(6)
    idx=market_view.get("last")
    idx_cost=market_view.get("cost")
    idx_ret=market_view.get("return20")
    m1.metric("上证指数",f"{idx:.2f}" if idx is not None else "暂无")
    m2.metric("指数近似成本线",f"{idx_cost:.2f}" if idx_cost is not None and pd.notna(idx_cost) else "暂无")
    m3.metric("指数20日涨跌幅",f"{idx_ret:+.2f}%" if idx_ret is not None else "暂无")
    m4.metric("市场状态",market_view.get("state","待扫描"))
    m5.metric("候选股票",len(results))
    m6.metric("今日扫描",len(results))
    st.info("分级说明：S级优先观察，A级重点研究，B/C级等待形态或量价进一步确认。评级由形态、量价、成本线、周线及相对大盘强弱综合计算，不代表买入建议。")

    def show_grade(title, subtitle, rows, color):
        st.markdown(f"#### <span style='color:{color}'>{title}</span>　<span style='color:#9aa4b2;font-size:12px'>{len(rows)}只</span>",unsafe_allow_html=True)
        st.caption(subtitle)
        if not rows:
            st.caption("暂无符合条件的股票")
            return
        fields=["代码","名称","所属行业","当前价","涨跌幅%","形态类型","形态状态","左底","头部","右底","颈线","缩量比例%","反弹/回调量比","前置下跌幅度%","左底至颈线反弹%","右底回调量/20日均量","突破确认","突破量倍数","无穷成本线(近似)","个股20日涨跌幅%","相对大盘强弱","位置","_spark"]
        data=[]
        for r in rows:
            data.append({k:r.get(k) for k in fields})
        df=pd.DataFrame(data)
        df=df.rename(columns={"当前价":"现价","形态类型":"形态","形态状态":"状态","缩量比例%":"缩量比","反弹/回调量比":"反弹/回调量比","前置下跌幅度%":"前跌幅","左底至颈线反弹%":"颈线反弹","右底回调量/20日均量":"右底量比","突破量倍数":"突破量比","无穷成本线(近似)":"成本线","个股20日涨跌幅%":"20日涨跌%","相对大盘强弱":"相对大盘","_spark":"K线标注"})
        column_cfg={
            "代码":st.column_config.TextColumn("代码",width="small"),
            "名称":st.column_config.TextColumn("名称",width="small"),
            "现价":st.column_config.NumberColumn("现价",format="%.2f"),
            "涨跌幅%":st.column_config.NumberColumn("涨跌%",format="%.2f"),
            "左底":st.column_config.NumberColumn("左底",format="%.2f"),
            "头部":st.column_config.NumberColumn("头部",format="%.2f"),
            "右底":st.column_config.NumberColumn("右底",format="%.2f"),
            "颈线":st.column_config.NumberColumn("颈线",format="%.2f"),
            "缩量比":st.column_config.NumberColumn("缩量比",format="%.1f"),
            "突破量比":st.column_config.NumberColumn("突破量比",format="%.2f"),
            "前跌幅":st.column_config.NumberColumn("前跌幅",format="%.1f"),
            "颈线反弹":st.column_config.NumberColumn("颈线反弹",format="%.1f"),
            "右底量比":st.column_config.NumberColumn("右底量比",format="%.2f"),
            "成本线":st.column_config.NumberColumn("成本线",format="%.2f"),
            "20日涨跌%":st.column_config.NumberColumn("20日涨跌%",format="%.2f"),
            "相对大盘":st.column_config.NumberColumn("相对大盘",format="%.2f"),
            "K线标注":st.column_config.LineChartColumn("K线标注",y_min=None,y_max=None,width="medium")
        }
        st.dataframe(df,use_container_width=True,hide_index=True,column_config=column_cfg)
    show_grade("🔴 S级｜优先观察","形态与量价条件较强，仍需结合盘面确认。",s_rows,"#ff6673")
    show_grade("🔴 A级｜重点研究","底部结构较清晰，等待突破或回踩信号。",a_rows,"#e7a64b")
    show_grade("🔵 B/C级｜等待确认","尚需改善量价、成本线或相对强弱。",b_rows,"#70a9ff")

    st.subheader("个股详细K线")
    choices=[f'{r["代码"]} {r["名称"]}｜{r["形态类型"]}｜{r["评级"]}' for r in ordered]
    selected=st.selectbox("选择股票查看底部形态标注",choices)
    item=ordered[choices.index(selected)]
    st.plotly_chart(draw_chart(item),use_container_width=True)
    display=pd.DataFrame([{k:v for k,v in r.items() if not k.startswith("_")} for r in ordered])
    st.download_button("⬇️ 导出全部候选 CSV",display.to_csv(index=False,encoding="utf-8-sig"),
        file_name=f"底部形态筛选_{datetime.now():%Y%m%d}.csv",mime="text/csv")
else:
    market_view=st.session_state.get("market_state",{})
    st.subheader("市场概览")
    m1,m2,m3,m4,m5,m6=st.columns(6)
    m1.metric("上证指数",f'{market_view.get("last"):.2f}' if market_view.get("last") is not None else "暂无")
    m2.metric("指数近似成本线",f'{market_view.get("cost"):.2f}' if market_view.get("cost") is not None and pd.notna(market_view.get("cost")) else "暂无")
    m3.metric("指数20日涨跌幅",f'{market_view.get("return20"):+.2f}%' if market_view.get("return20") is not None else "暂无")
    m4.metric("市场状态",market_view.get("state","尚未扫描"))
    m5.metric("候选股票",0)
    m6.metric("今日扫描",0)
    st.caption("点击左侧“开始扫描”后，候选股票将按S/A/B/C评级分组展示。")

st.divider()
st.caption("风险说明：形态和量价评分是规则化筛选，不保证收益。成交量比值仅为资金行为代理，不等于主力净流入。无穷成本线按每日（最高价+最低价+收盘价）/3作为典型价，并以成交量累计加权估算；受历史行情完整性、复权处理及成交量质量影响，不等同于逐笔成交成本。请人工核验数据与形态。")
