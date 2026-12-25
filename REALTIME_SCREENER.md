# تشغيل ماسح CEX-CEX المستمر

إضافة مستقلة لا تستبدل ماسح CEX-DEX أو مراقبة الإدراجات والشطب.

على VPS/PC دائم التشغيل: Python 3.11+، ثم pip install -r requirements.txt، ثم اضبط TELEGRAM_TOKEN وTELEGRAM_CHAT_ID وشغّل python realtime_screener.py.

الإعدادات: SCREENER_EXCHANGES=bingx,binance,bybit,okx,kucoin,lbank؛ SCAN_INTERVAL_SEC=10؛ MIN_SPREAD_PCT=0.8؛ MIN_CEX_QUOTE_VOL=0 (يعطل حد حجم التداول؛ الحجم المفقود لا يستبعد العملة)؛ SCREENER_TRADE_SIZE_USDT=100؛ SCREENER_TAKER_FEE_PCT=0.1؛ SCREENER_COOLDOWN_SEC=1800؛ SCREENER_DB_PATH=realtime_spreads.sqlite3.

يفحص كل اتجاه بين كل منصتين، ثم يحاكي شراء حجم USDT المحدد عبر مستويات Ask وبيع الكمية عبر Bid. لا يؤكد الفرصة إذا لم يكفِ عمق الدفتر. يحتسب رسوم taker لكل منصة عند توفرها من CCXT وإلا يستخدم الرسوم الاحتياطية.

Spot فقط، بيانات عامة، بلا مفاتيح أو أوامر أو توقيع أو تحويلات. Gate مستبعد. لا حد افتراضي لحجم التداول اليومي، والبيانات المفقودة تعامل كمجهولة. لا تشمل النتيجة رسوم التحويل والشبكة ومخاطر زمن النقل، وليست ربحًا مضمونًا. لا تشغّل حلقة مستمرة داخل GitHub Actions؛ استخدم VPS/PC.
