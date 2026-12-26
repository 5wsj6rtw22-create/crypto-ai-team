import streamlit as st
from streamlit_autorefresh import st_autorefresh
import ccxt, pandas as pd, json
from datetime import datetime, timezone

st.set_page_config(page_title="AI Crypto Team 3", page_icon="🤖", layout="wide")
st_autorefresh(interval=60_000, key="refresh")

CFG = {
    "starting_cash": 1000.0, "symbols": ["BTC/USDT", "ETH/USDT", "SOL/USDT"],
    "timeframe": "1h", "risk_pct": 0.5, "max_position_pct": 10.0,
    "daily_loss_pct": 2.0, "max_positions": 3, "fee_pct": 0.1,
    "atr_mult": 1.5, "rr": 2.0
}

def ema(values, period):
    a = 2/(period+1)
    result = sum(values[:period])/period
    for x in values[period:]:
        result = a*x + (1-a)*result
    return result

def rsi(closes, period=14):
    changes = [closes[i]-closes[i-1] for i in range(len(closes)-period, len(closes))]
    gains = sum(max(x,0) for x in changes)/period
    losses = sum(max(-x,0) for x in changes)/period
    if losses == 0: return 100.0 if gains else 50.0
    rs = gains/losses
    return 100-100/(1+rs)

def atr(highs,lows,closes,period=14):
    vals=[]
    for i in range(len(closes)-period,len(closes)):
        vals.append(max(highs[i]-lows[i],abs(highs[i]-closes[i-1]),abs(lows[i]-closes[i-1])))
    return sum(vals)/period

def init_state():
    defaults = {
        "cash": CFG["starting_cash"], "positions": {}, "trades": [],
        "decisions": [], "daily_pnl": 0.0,
        "day": datetime.now(timezone.utc).date().isoformat(),
        "last_cycle": None, "running": True
    }
    for k,v in defaults.items():
        if k not in st.session_state: st.session_state[k]=v

def market_data(exchange, symbol):
    rows=exchange.fetch_ohlcv(symbol, timeframe=CFG["timeframe"], limit=100)
    if len(rows)<55: raise ValueError("Not enough candle data")
    return rows

def cycle():
    exchange=ccxt.binance({"enableRateLimit":True,"timeout":15000})
    today=datetime.now(timezone.utc).date().isoformat()
    if st.session_state.day != today:
        st.session_state.day=today
        st.session_state.daily_pnl=0.0

    for symbol in CFG["symbols"]:
        try:
            candles=market_data(exchange,symbol)
            closes=[x[4] for x in candles]
            highs=[x[2] for x in candles]
            lows=[x[3] for x in candles]
            volumes=[x[5] for x in candles]
            price=closes[-1]
            e20,e50=ema(closes,20),ema(closes,50)
            momentum,volatility=rsi(closes),atr(highs,lows,closes)
            buy=e20>e50 and price>e20 and 50<=momentum<=67

            # Agent 1: trend and momentum analyst
            a_vote="BUY" if buy else "WAIT"
            a_reason=f"EMA20 {e20:.4f}; EMA50 {e50:.4f}; RSI {momentum:.1f}"

            # Manage exits for existing paper positions
            if symbol in st.session_state.positions:
                p=st.session_state.positions[symbol]
                exit_reason=None
                if price<=p["stop"]: exit_reason="Stop loss"
                elif price>=p["target"]: exit_reason="Take profit"
                elif e20<e50: exit_reason="Trend reversal"
                if exit_reason:
                    gross=p["qty"]*price
                    fee=gross*CFG["fee_pct"]/100
                    pnl=(price-p["entry"])*p["qty"]-fee-p["entry_fee"]
                    st.session_state.cash += gross-fee
                    st.session_state.daily_pnl += pnl
                    st.session_state.trades.insert(0,{
                        "time":datetime.now(timezone.utc).isoformat(),"symbol":symbol,
                        "side":"SELL","price":price,"qty":p["qty"],"pnl":pnl,"reason":exit_reason
                    })
                    del st.session_state.positions[symbol]
                continue

            # Agent 2: portfolio risk manager
            risk_vote="NO"; risk_reason="لا توجد إشارة شراء."
            sizing={}
            if buy:
                equity=st.session_state.cash+sum(
                    x["qty"]*x["entry"] for x in st.session_state.positions.values())
                if st.session_state.daily_pnl <= -equity*CFG["daily_loss_pct"]/100:
                    risk_reason="تم بلوغ حد الخسارة اليومية."
                elif len(st.session_state.positions)>=CFG["max_positions"]:
                    risk_reason="تم بلوغ الحد الأقصى للمراكز."
                elif volatility<=0:
                    risk_reason="بيانات ATR غير صالحة."
                else:
                    stop=price-CFG["atr_mult"]*volatility
                    risk_cash=equity*CFG["risk_pct"]/100
                    qty=min(risk_cash/(price-stop),
                            equity*CFG["max_position_pct"]/100/price,
                            st.session_state.cash/(price*(1+CFG["fee_pct"]/100)))
                    if qty>0:
                        target=price+(price-stop)*CFG["rr"]
                        sizing={"qty":qty,"stop":stop,"target":target}
                        risk_vote="YES"
                        risk_reason=f"المخاطرة النظرية {qty*(price-stop):.2f} USDT."

            # Agent 3: independent validation
            avg_vol=sum(volumes[-21:-1])/20
            vol_ratio=volumes[-1]/avg_vol if avg_vol else 0
            atr_pct=volatility/price*100 if price else 0
            valid=buy and e20>e50 and 0.8<=vol_ratio<=8 and 0.15<=atr_pct<=5 and momentum<=67
            validator_vote="YES" if valid else "NO"
            validator_reason=(f"الحجم {vol_ratio:.2f}x؛ ATR {atr_pct:.2f}%."
                              if valid else f"فشل التحقق: حجم {vol_ratio:.2f}x؛ ATR {atr_pct:.2f}%.")

            approved=buy and risk_vote=="YES" and validator_vote=="YES"
            st.session_state.decisions.insert(0,{
                "time":datetime.now(timezone.utc).isoformat(),"symbol":symbol,"price":price,
                "agent1":a_vote,"agent2":risk_vote,"agent3":validator_vote,
                "result":"APPROVED" if approved else "REJECTED / WAIT",
                "details":f"A1: {a_reason} | A2: {risk_reason} | A3: {validator_reason}"
            })
            st.session_state.decisions=st.session_state.decisions[:200]

            if approved:
                qty=sizing["qty"]; cost=qty*price; fee=cost*CFG["fee_pct"]/100
                if cost+fee<=st.session_state.cash:
                    st.session_state.cash-=cost+fee
                    st.session_state.positions[symbol]={
                        "entry":price,"qty":qty,"stop":sizing["stop"],
                        "target":sizing["target"],"entry_fee":fee
                    }
                    st.session_state.trades.insert(0,{
                        "time":datetime.now(timezone.utc).isoformat(),"symbol":symbol,
                        "side":"BUY","price":price,"qty":qty,"pnl":0.0,
                        "reason":"Unanimous 3/3 approval"
                    })
            st.session_state.trades=st.session_state.trades[:500]
        except Exception as e:
            st.session_state.decisions.insert(0,{
                "time":datetime.now(timezone.utc).isoformat(),"symbol":symbol,
                "price":None,"agent1":"ERROR","agent2":"NO","agent3":"NO",
                "result":"NO TRADE","details":str(e)
            })
    st.session_state.last_cycle=datetime.now(timezone.utc).isoformat()

init_state()
st.title("🤖 AI Crypto Trading Team 3")
st.caption("نسخة مجانية تجريبية — لا يوجد ربط بحساب تداول أو تنفيذ أوامر حقيقية.")
with st.sidebar:
    st.subheader("إعدادات الحماية")
    st.success("Paper Trading فقط")
    st.write("الإجماع: 3 من 3")
    st.write("المخاطرة/صفقة: 0.5%")
    st.write("حد الخسارة اليومي: 2%")
    st.write("العملات: BTC / ETH / SOL")
    st.warning("هذه النسخة تعمل أثناء فتح التطبيق فقط. قد تتوقف عند إغلاق الصفحة أو نوم الاستضافة.")

c1,c2,c3,c4=st.columns(4)
prices={}
for d in st.session_state.decisions:
    if d["symbol"] not in prices and d["price"] is not None: prices[d["symbol"]]=d["price"]
equity=st.session_state.cash+sum(
    p["qty"]*prices.get(sym,p["entry"]) for sym,p in st.session_state.positions.items())
closed=[t for t in st.session_state.trades if t["side"]=="SELL"]
wins=sum(t["pnl"]>0 for t in closed)
c1.metric("قيمة المحفظة",f"${equity:,.2f}")
c2.metric("النقد المتاح",f"${st.session_state.cash:,.2f}")
c3.metric("الربح المحقق",f"${sum(t['pnl'] for t in closed):,.2f}")
c4.metric("نسبة الفوز",f"{wins/len(closed)*100:.1f}%" if closed else "—")

st.subheader("فريق الوكلاء")
a,b,c=st.columns(3)
a.info("**Agent 1 — محلل السوق**\n\nاتجاه EMA والزخم RSI والتذبذب ATR.")
b.warning("**Agent 2 — مدير المخاطر**\n\nحجم الصفقة ووقف الخسارة والهدف وحدود المحفظة.")
c.success("**Agent 3 — المدقق المستقل**\n\nفحص السيولة النسبية والتذبذب والاتجاه، مع حق الرفض.")

st.subheader("التحكم")
left,right=st.columns(2)
if left.button("🔄 شغّل دورة تحليل الآن",use_container_width=True):
    with st.spinner("الوكلاء يحللون السوق..."):
        cycle()
    st.rerun()
if right.button("🧹 إعادة ضبط المحفظة التجريبية",use_container_width=True):
    for k in ["cash","positions","trades","decisions","daily_pnl","day","last_cycle"]:
        st.session_state.pop(k,None)
    init_state()
    st.rerun()

st.caption(f"آخر دورة: {st.session_state.last_cycle or 'لم تبدأ بعد'}")
st.subheader("المراكز الافتراضية")
if st.session_state.positions:
    rows=[]
    for sym,p in st.session_state.positions.items():
        last=prices.get(sym,p["entry"])
        rows.append({"العملة":sym,"سعر الدخول":p["entry"],"آخر سعر معروف":last,
                     "الكمية":p["qty"],"وقف الخسارة":p["stop"],"هدف الربح":p["target"],
                     "ربح/خسارة غير محققة":(last-p["entry"])*p["qty"]-p["entry_fee"]})
    st.dataframe(pd.DataFrame(rows),use_container_width=True,hide_index=True)
else:
    st.info("لا توجد صفقات مفتوحة. الانتظار قرار صحيح عندما لا توجد فرصة.")

st.subheader("قرارات الوكلاء")
if st.session_state.decisions:
    st.dataframe(pd.DataFrame(st.session_state.decisions),use_container_width=True,hide_index=True)
else:
    st.info("اضغط «شغّل دورة تحليل الآن» لبدء أول تحليل.")

st.subheader("سجل الصفقات")
if st.session_state.trades:
    st.dataframe(pd.DataFrame(st.session_state.trades),use_container_width=True,hide_index=True)
else:
    st.info("لم تُنفذ صفقات افتراضية بعد.")

st.divider()
st.caption("ملاحظة: هذه نسخة أولية تعتمد قواعد فنية وليست ثلاثة نماذج ذكاء اصطناعي توليدية مستقلة. سجلها محفوظ في جلسة المتصفح وقد يضيع عند انتهاء الجلسة. لا تضمن الأرباح ولا تعمل باستمرار بعد إغلاق الصفحة.")
