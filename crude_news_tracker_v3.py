"""
Macro/Geopolitics News + India-Linked Stock Signal Tracker
v3 - Multi-theme dashboard (Crude, Metals, Geopolitics, India-US Trade, Budget)

Structure: one top-level tab per theme. Each theme reuses the same generic
engine: benchmark price -> threshold check -> sensitive stock intraday move
-> direction-confirmation signal -> ATR stop-loss -> correlation check.
News headlines are sentiment-tagged per theme with theme-specific keyword sets.
"""

import streamlit as st
import feedparser
import yfinance as yf
import pandas as pd
import numpy as np
import requests
from datetime import datetime, time as dtime
from urllib.parse import quote

st.set_page_config(page_title="Macro & Geopolitics Tracker", layout="wide")

st.title("🌐 Macro / Geopolitics News + India-Linked Stock Signal Tracker - v3")
st.caption(f"Page loaded: {datetime.now().strftime('%d-%b-%Y %H:%M:%S')} (see 'As Of' tags for actual data timestamps)")

# ---------------------------
# GLOBAL THRESHOLDS (tune to your style)
# ---------------------------
BENCHMARK_MOVE_THRESHOLD_PCT = 1.5
STOCK_MOVE_THRESHOLD_PCT = 1.0
VOLUME_SPIKE_MULTIPLIER = 1.5

TELEGRAM_BOT_TOKEN = ""
TELEGRAM_CHAT_ID = ""

# ---------------------------
# AUTO-REFRESH DURING MARKET HOURS
# ---------------------------
try:
    from streamlit_autorefresh import st_autorefresh
    now_t = datetime.now().time()
    if dtime(9, 15) <= now_t <= dtime(15, 30):
        st_autorefresh(interval=60_000, key="auto_refresh")
        st.sidebar.success("🟢 Market hours - auto-refreshing every 60s")
    else:
        st.sidebar.info("🔴 Market closed - showing last available data")
except ImportError:
    st.sidebar.warning("Install `streamlit-autorefresh` for live auto-refresh: pip install streamlit-autorefresh")

def send_telegram_alert(message):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        requests.post(url, data={"chat_id": TELEGRAM_CHAT_ID, "text": message}, timeout=5)
    except Exception:
        pass

def data_as_of(index_timestamp):
    try:
        ts = pd.Timestamp(index_timestamp)
        if ts.tzinfo is not None:
            ts = ts.tz_convert("Asia/Kolkata")
        return ts.strftime("%d-%b-%Y %H:%M:%S")
    except Exception:
        return "N/A"

def color_change(val):
    if isinstance(val, (int, float)):
        return f"color: {'green' if val >= 0 else 'red'}"
    return ""

def style_dataframe(df, subset):
    styler = df.style
    if hasattr(styler, "map"):
        return styler.map(color_change, subset=subset)
    return styler.applymap(color_change, subset=subset)

def classify_headline(title, bullish_words, bearish_words, bull_label, bear_label):
    t = title.lower()
    bull_hits = sum(1 for w in bullish_words if w in t)
    bear_hits = sum(1 for w in bearish_words if w in t)
    if bull_hits > bear_hits:
        return f"🟢 {bull_label}"
    elif bear_hits > bull_hits:
        return f"🔴 {bear_label}"
    return "⚪ Neutral / unclear"

def fetch_news(query, bullish_words, bearish_words, bull_label, bear_label, limit=6):
    url = f"https://news.google.com/rss/search?q={quote(query)}&hl=en-IN&gl=IN&ceid=IN:en"
    feed = feedparser.parse(url)
    items = []
    for entry in feed.entries[:limit]:
        items.append({
            "title": entry.title,
            "link": entry.link,
            "published": entry.get("published", "N/A"),
            "source": entry.get("source", {}).get("title", "Unknown") if hasattr(entry, "source") else "Unknown",
            "sentiment": classify_headline(entry.title, bullish_words, bearish_words, bull_label, bear_label),
        })
    return items

def render_news_section(queries_dict, bullish_words, bearish_words, bull_label, bear_label):
    tabs = st.tabs(list(queries_dict.keys()))
    for tab, (label, query) in zip(tabs, queries_dict.items()):
        with tab:
            with st.spinner(f"Fetching {label} news..."):
                news_items = fetch_news(query, bullish_words, bearish_words, bull_label, bear_label, limit=6)
            if not news_items:
                st.info("No headlines found right now.")
            for item in news_items:
                st.markdown(f"**[{item['title']}]({item['link']})**  -  {item['sentiment']}")
                st.caption(f"{item['source']} · {item['published']}")
                st.divider()

@st.cache_data(ttl=120)
def fetch_benchmark_prices(benchmarks_dict):
    rows = []
    for ticker, label in benchmarks_dict.items():
        try:
            t = yf.Ticker(ticker)
            hist = t.history(period="5d", interval="1d")
            if len(hist) >= 2:
                prev_close = hist["Close"].iloc[-2]
                last_close = hist["Close"].iloc[-1]
                change_pct = ((last_close - prev_close) / prev_close) * 100
                rows.append({"Benchmark": label, "Ticker": ticker, "Last Price": round(last_close, 2),
                             "Change %": round(change_pct, 2), "As Of": data_as_of(hist.index[-1])})
        except Exception:
            rows.append({"Benchmark": label, "Ticker": ticker, "Last Price": "N/A", "Change %": "N/A", "As Of": "N/A"})
    return pd.DataFrame(rows)

def render_benchmarks(benchmarks_dict, primary_label):
    df = fetch_benchmark_prices(benchmarks_dict)
    cols = st.columns(len(df)) if len(df) else []
    primary_move_pct = 0.0
    for i, row in df.iterrows():
        with cols[i]:
            chg = row["Change %"]
            st.metric(row["Benchmark"], f"${row['Last Price']}" if isinstance(row["Last Price"], (int, float)) else "N/A",
                       f"{chg}%" if isinstance(chg, (int, float)) else "N/A")
            st.caption(f"As of: {row['As Of']}")
        if row["Benchmark"] == primary_label and isinstance(row["Change %"], (int, float)):
            primary_move_pct = row["Change %"]
    return primary_move_pct

@st.cache_data(ttl=180)
def fetch_stock_signals(tickers, _direction_dict):
    rows = []
    for ticker, label in tickers.items():
        try:
            stock = yf.Ticker(ticker)
            intraday = stock.history(period="1d", interval="5m")
            daily = stock.history(period="3mo", interval="1d")
            if intraday.empty or len(daily) < 15:
                raise ValueError("insufficient data")

            last_close = intraday["Close"].iloc[-1]
            day_open = intraday["Open"].iloc[0]
            change_pct = ((last_close - day_open) / day_open) * 100

            cur_vol = intraday["Volume"].sum()
            avg_vol = daily["Volume"].tail(10).mean()
            vol_ratio = cur_vol / avg_vol if avg_vol else np.nan

            high_low = daily["High"] - daily["Low"]
            high_close = (daily["High"] - daily["Close"].shift()).abs()
            low_close = (daily["Low"] - daily["Close"].shift()).abs()
            tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
            atr14 = tr.rolling(14).mean().iloc[-1]
            atr_pct = (atr14 / last_close) * 100 if last_close else np.nan
            suggested_stop_pct = round(atr_pct * 1.5, 2) if not np.isnan(atr_pct) else None

            rows.append({
                "Stock": label, "Ticker": ticker, "Last Price": round(last_close, 2),
                "Change % (today)": round(change_pct, 2),
                "Vol vs 10D Avg": round(vol_ratio, 2) if not np.isnan(vol_ratio) else "N/A",
                "Suggested Stop %": suggested_stop_pct, "As Of": data_as_of(intraday.index[-1]),
                "_daily_close": daily["Close"],
            })
        except Exception:
            rows.append({"Stock": label, "Ticker": ticker, "Last Price": "N/A", "Change % (today)": "N/A",
                          "Vol vs 10D Avg": "N/A", "Suggested Stop %": "N/A", "As Of": "N/A", "_daily_close": None})
    return rows

def render_stock_signals(stocks_dict, direction_dict, benchmark_move_pct, benchmark_label, theme_label):
    with st.spinner("Fetching live stock data..."):
        stock_rows = fetch_stock_signals(stocks_dict, direction_dict)

    st.caption(
        "⏱️ 'As Of' is the actual last 5-min candle timestamp from Yahoo Finance, not page-load time. "
        "NSE data via yfinance is typically delayed ~15 min from real-time."
    )

    display_df = pd.DataFrame([{k: v for k, v in r.items() if k != "_daily_close"} for r in stock_rows])
    st.dataframe(style_dataframe(display_df, ["Change % (today)"]), use_container_width=True, hide_index=True)

    st.markdown(f"**🚦 Active Signals ({theme_label})**")
    benchmark_signal_active = abs(benchmark_move_pct) >= BENCHMARK_MOVE_THRESHOLD_PCT
    alerts_fired = []
    for r in stock_rows:
        ticker = r["Ticker"]
        chg = r["Change % (today)"]
        vol_ratio = r["Vol vs 10D Avg"]
        if not isinstance(chg, (int, float)):
            continue
        expected_dir = direction_dict.get(ticker, 0)
        stock_signal = abs(chg) >= STOCK_MOVE_THRESHOLD_PCT
        vol_signal = isinstance(vol_ratio, (int, float)) and vol_ratio >= VOLUME_SPIKE_MULTIPLIER
        direction_confirmed = False
        if benchmark_signal_active and stock_signal:
            actual_dir = 1 if chg > 0 else -1
            expected_actual = expected_dir if benchmark_move_pct > 0 else -expected_dir
            direction_confirmed = (actual_dir == expected_actual)
        if benchmark_signal_active and stock_signal and direction_confirmed:
            tag = "🔥 HIGH CONVICTION" if vol_signal else "⚠️ WATCH"
            msg = (f"{tag}: {r['Stock']} moved {chg}% in line with {benchmark_label} {benchmark_move_pct}% move"
                   f"{' + volume spike' if vol_signal else ''}. Suggested stop: {r['Suggested Stop %']}%")
            alerts_fired.append(msg)

    if alerts_fired:
        for a in alerts_fired:
            st.success(a)
            send_telegram_alert(a)
    else:
        st.caption("No high-conviction signals right now - conditions not met.")

    return stock_rows

def render_correlation(stock_rows, benchmark_ticker, benchmark_label):
    @st.cache_data(ttl=3600)
    def fetch_benchmark_series(ticker):
        return yf.Ticker(ticker).history(period="3mo", interval="1d")["Close"]

    bench_series = fetch_benchmark_series(benchmark_ticker)
    corr_rows = []
    for r in stock_rows:
        if r["_daily_close"] is None:
            continue
        merged = pd.concat([r["_daily_close"], bench_series], axis=1, join="inner")
        merged.columns = ["stock", "bench"]
        if len(merged) >= 20:
            corr_30d = merged["stock"].pct_change().tail(30).corr(merged["bench"].pct_change().tail(30))
            corr_rows.append({"Stock": r["Stock"], f"30D Corr vs {benchmark_label}": round(corr_30d, 2) if pd.notna(corr_30d) else "N/A"})
    if corr_rows:
        st.markdown(f"**📊 30-Day Rolling Correlation vs {benchmark_label}**")
        st.dataframe(pd.DataFrame(corr_rows), use_container_width=True, hide_index=True)
        st.caption("Correlation near 0 = historical relationship has weakened - treat direction assumptions with caution.")

# =====================================================================
# THEME CONFIG
# =====================================================================

# ---- CRUDE ----
CRUDE_BENCHMARKS = {"BZ=F": "Brent Crude", "CL=F": "WTI Crude"}
CRUDE_NEWS_QUERIES = {
    "Iran / Hormuz": "Iran OR \"Strait of Hormuz\" tension",
    "Crude Oil": "crude oil prices Brent OR WTI",
    "India Energy Impact": "India crude oil import impact",
}
CRUDE_STOCKS = {
    "IOC.NS": "Indian Oil (OMC)", "BPCL.NS": "BPCL (OMC)", "HPCL.NS": "HPCL (OMC)",
    "ONGC.NS": "ONGC (Upstream)", "ASIANPAINT.NS": "Asian Paints (input cost)",
    "INDIGO.NS": "IndiGo (ATF cost)", "SRF.NS": "SRF (crude derivative)",
}
CRUDE_DIRECTION = {"IOC.NS": -1, "BPCL.NS": -1, "HPCL.NS": -1, "ONGC.NS": +1,
                    "ASIANPAINT.NS": -1, "INDIGO.NS": -1, "SRF.NS": -1}
CRUDE_BULL_WORDS = ["strike", "attack", "blockade", "sanction", "tension", "conflict",
                     "disrupt", "shutdown", "war", "missile", "seize", "escalat", "embargo"]
CRUDE_BEAR_WORDS = ["ceasefire", "talks", "deal", "truce", "agreement", "ease", "resume",
                     "surplus", "oversupply", "opec increase", "de-escalat"]

# ---- METALS (incl. gold & silver) ----
METAL_BENCHMARKS = {"GC=F": "Gold", "SI=F": "Silver", "HG=F": "Copper", "ALI=F": "Aluminium"}
METAL_NEWS_QUERIES = {
    "Gold / Silver": "gold price OR silver price OR \"safe haven\" demand",
    "Base Metals / China Demand": "copper OR aluminium price China demand",
    "India Metals Policy": "India steel import duty OR anti-dumping metals",
}
METAL_STOCKS = {
    "TATASTEEL.NS": "Tata Steel", "JSWSTEEL.NS": "JSW Steel", "HINDALCO.NS": "Hindalco (Aluminium)",
    "VEDL.NS": "Vedanta (Zinc/Alu/Oil)", "NMDC.NS": "NMDC (Iron Ore)", "SAIL.NS": "SAIL",
    "HINDZINC.NS": "Hindustan Zinc",
}
# These are all expected to move WITH metal prices (unlike OMCs vs crude)
METAL_DIRECTION = {k: +1 for k in METAL_STOCKS}
METAL_BULL_WORDS = ["safe haven", "rate cut", "inflation", "fed dovish", "china stimulus",
                     "supply disruption", "mine strike", "tariff", "shortage", "demand surge"]
METAL_BEAR_WORDS = ["rate hike", "fed hawkish", "dollar strength", "china slowdown",
                     "demand falls", "oversupply", "production increase", "stimulus withdrawn"]

# ---- GEOPOLITICS: US-IRAN ----
GEO_NEWS_QUERIES = {
    "US-Iran Tensions": "US Iran tension OR conflict OR sanctions",
    "Iran Nuclear / Military": "Iran nuclear OR military strike OR Hormuz",
    "Middle East Spillover": "Middle East conflict markets impact",
}
GEO_BULL_WORDS = ["strike", "attack", "military", "sanction", "escalat", "war", "missile",
                   "retaliat", "conflict", "threat", "blockade"]
GEO_BEAR_WORDS = ["talks", "deal", "ceasefire", "de-escalat", "agreement", "diplomacy", "truce"]
# Geopolitics maps best onto crude/gold reaction; no separate stock basket - use crude+gold benchmarks as proxy

# ---- INDIA-US TRADE ----
TRADE_NEWS_QUERIES = {
    "India-US Trade Deal": "India US trade deal OR tariff negotiation",
    "Tariff Impact India": "US tariff India exports impact",
    "India-US Relations": "India US relations OR diplomacy OR geopolitics",
}
TRADE_BULL_WORDS = ["deal signed", "agreement reached", "tariff cut", "trade pact", "exemption",
                     "boost exports", "resolved", "positive", "cooperation"]
TRADE_BEAR_WORDS = ["tariff hike", "trade war", "restriction", "ban", "dispute", "retaliatory",
                     "duty imposed", "friction", "sanctions"]
# Stocks most exposed to US trade/tariff swings: IT services, pharma exporters, textiles, auto ancillaries
TRADE_STOCKS = {
    "TCS.NS": "TCS (IT exports)", "INFY.NS": "Infosys (IT exports)",
    "SUNPHARMA.NS": "Sun Pharma (US generics)", "AUROPHARMA.NS": "Aurobindo Pharma (US generics)",
    "KPRMILL.NS": "KPR Mill (Textile exports)", "BHARATFORG.NS": "Bharat Forge (Auto exports)",
}
# Use USD/INR as the benchmark proxy for trade stress (tariff fear -> rupee weakens -> import-heavy names hurt, exporters can benefit short-term)
TRADE_BENCHMARKS = {"INR=X": "USD/INR"}
TRADE_DIRECTION = {  # direction vs USD/INR rising (rupee weakening) - exporters often benefit, but tariff-news context matters more than FX alone
    "TCS.NS": +1, "INFY.NS": +1, "SUNPHARMA.NS": +1, "AUROPHARMA.NS": +1,
    "KPRMILL.NS": +1, "BHARATFORG.NS": -1,  # auto ancillary more import-input sensitive
}

# ---- BUDGET (unchanged, static reference table) ----
BUDGET_ALLOCATION = [
    {"Sector": "Defence", "Allocation": "₹7.85 lakh crore", "YoY Change": "+7%",
     "Key Stocks": "HAL.NS, BEL.NS, BDL.NS, MAZDOCK.NS, COCHINSHIP.NS",
     "Note": "Capital outlay ₹2.19 lakh cr (+17.6%); domestic mfg push"},
    {"Sector": "Infrastructure / Capex", "Allocation": "₹12.2 lakh crore", "YoY Change": "+11.5%",
     "Key Stocks": "LT.NS, IRCON.NS, NCC.NS, GMRINFRA.NS",
     "Note": "Highest-ever capex; 7 high-speed rail corridors"},
    {"Sector": "Railways", "Allocation": "₹2.77 lakh crore", "YoY Change": "Record outlay",
     "Key Stocks": "IRFC.NS, RVNL.NS, TITAGARH.NS, IRCTC.NS",
     "Note": "Mumbai-Pune, Delhi-Varanasi corridors; freight corridor"},
    {"Sector": "Semiconductors / Electronics", "Allocation": "₹40,000 crore (ECMS) + ISM 2.0", "YoY Change": "Raised",
     "Key Stocks": "DIXON.NS, KAYNES.NS, TATAELXSI.NS",
     "Note": "Electronics Components Manufacturing Scheme"},
    {"Sector": "Energy / Nuclear", "Allocation": "₹20,000 cr (Nuclear Mission) + ₹20,000 cr (CCUS)", "YoY Change": "New",
     "Key Stocks": "NTPC.NS, PFC.NS, RECLTD.NS", "Note": "100 GW nuclear by 2047 target; SMR push"},
    {"Sector": "MSME", "Allocation": "₹10,000 crore (new SME Growth Fund)", "YoY Change": "New",
     "Key Stocks": "BAJFINANCE.NS, AUBANK.NS", "Note": "Equity-gap fund for scalable firms"},
]

# =====================================================================
# TOP-LEVEL THEME TABS
# =====================================================================
theme_tabs = st.tabs(["🛢️ Crude", "🥇 Metals", "⚔️ US-Iran Geopolitics", "🤝 India-US Trade", "💰 Budget"])

with theme_tabs[0]:
    st.header("🛢️ Crude Oil")
    brent_move = render_benchmarks(CRUDE_BENCHMARKS, "Brent Crude")
    if abs(brent_move) >= BENCHMARK_MOVE_THRESHOLD_PCT:
        st.warning(f"{'🔺 SPIKE' if brent_move > 0 else '🔻 DROP'}: Brent moved {brent_move}% - checking downstream stocks.")
    st.subheader("📰 Headlines")
    render_news_section(CRUDE_NEWS_QUERIES, CRUDE_BULL_WORDS, CRUDE_BEAR_WORDS, "Bullish for crude", "Bearish for crude")
    st.subheader("📈 Crude-Sensitive Stocks")
    crude_rows = render_stock_signals(CRUDE_STOCKS, CRUDE_DIRECTION, brent_move, "Brent", "Crude")
    render_correlation(crude_rows, "BZ=F", "Brent")

with theme_tabs[1]:
    st.header("🥇 Metals (Gold, Silver, Base Metals)")
    gold_move = render_benchmarks(METAL_BENCHMARKS, "Gold")
    if abs(gold_move) >= BENCHMARK_MOVE_THRESHOLD_PCT:
        st.warning(f"{'🔺 SPIKE' if gold_move > 0 else '🔻 DROP'}: Gold moved {gold_move}% - checking metal stocks.")
    st.subheader("📰 Headlines")
    render_news_section(METAL_NEWS_QUERIES, METAL_BULL_WORDS, METAL_BEAR_WORDS, "Bullish for metals", "Bearish for metals")
    st.subheader("📈 Metal-Sensitive Stocks")
    st.caption("Note: signal logic below benchmarks against Gold move. For base-metal names (Tata Steel, Hindalco, Vedanta), Copper/Aluminium prices above are the more relevant reference - read alongside Gold signal, not in place of it.")
    metal_rows = render_stock_signals(METAL_STOCKS, METAL_DIRECTION, gold_move, "Gold", "Metals")
    render_correlation(metal_rows, "HG=F", "Copper")

with theme_tabs[2]:
    st.header("⚔️ US-Iran Geopolitics")
    st.caption("No dedicated stock basket - geopolitical shocks here transmit primarily via Crude and Gold (see those tabs for signals). This tab is a pure news/sentiment early-warning feed.")
    render_news_section(GEO_NEWS_QUERIES, GEO_BULL_WORDS, GEO_BEAR_WORDS, "Escalation (bullish crude/gold)", "De-escalation (bearish crude/gold)")
    st.info("💡 If multiple headlines here tag 🟢 Escalation, check the Crude and Metals tabs - that's typically where the tradeable reaction shows up (crude up, gold up as safe haven, risk-off in equities).")

with theme_tabs[3]:
    st.header("🤝 India-US Trade")
    usdinr_move = render_benchmarks(TRADE_BENCHMARKS, "USD/INR")
    st.subheader("📰 Headlines")
    render_news_section(TRADE_NEWS_QUERIES, TRADE_BULL_WORDS, TRADE_BEAR_WORDS, "Positive for trade/exporters", "Negative for trade/exporters")
    st.subheader("📈 Trade-Exposed Stocks (IT, Pharma, Textiles, Auto Ancillary)")
    st.caption("Note: FX-based direction logic here is a rough proxy. Tariff-specific news (e.g. a sector-specific duty) often matters more than the USD/INR move itself - read headlines above alongside the signal below, do not rely on FX alone.")
    trade_rows = render_stock_signals(TRADE_STOCKS, TRADE_DIRECTION, usdinr_move, "USD/INR", "India-US Trade")

with theme_tabs[4]:
    st.header("💰 Union Budget 2026-27 - Sector Allocation & Stock Mapping")
    budget_df = pd.DataFrame(BUDGET_ALLOCATION)
    st.dataframe(budget_df, use_container_width=True, hide_index=True)
    st.caption(
        "⚠️ Manual data - sourced from PRS India / PwC budget analysis (Feb 2026 budget). "
        "Needs update once a year after the Budget is presented. Key Stocks are sector-linked candidates, not buy recommendations."
    )

st.divider()
st.caption(
    "v3 - All signals are rule-based on historical correlation logic, not predictions. "
    "Always confirm with your own chart/order-book read before placing a trade. "
    "Tune thresholds at the top of the script to your style."
)
