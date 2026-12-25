# ماسح فرص المراجحة CEX–DEX

ماسح **تنبيهات للقراءة فقط**. لا ينشئ أوامر تداول، ولا يوقّع معاملات، ولا ينفّذ تحويلات.

## كيف يقرر إرسال التنبيه؟

1. يجمع أسواق التداول الفوري وبيانات الأسعار من منصات CEX المهيأة، ويضيف CoinCarp كمصدر اكتشاف تكميلي إلى المصادر الموجودة.
2. يبحث عن مجمعات DEX عبر DexScreener، ويستخدم عناوين CoinGecko وCoinCarp عند الحاجة للبحث بعنوان العقد.
3. لا يعتمد المرشح إلا إذا تطابق عنوان العقد ورمز العملة مع سجل CoinGecko.
4. يطلب عرضاً قابلاً للتنفيذ من KyberSwap على شبكات EVM أو عرضاً للقراءة فقط من Jupiter على Solana، ثم يتحقق من دفتر أوامر CEX وعمقه لحجم الصفقة.
5. يحسب صافي العائد بعد الرسوم وتكاليف الشبكة والانزلاق، ويرسل فقط الفرص التي تجتاز حد الربح وتأكيد التنفيذ. تتضمن رسالة Telegram العملة ومكان الشراء والبيع والشبكة والعقد.

تم ضبط فلاتر السيولة والحجم وعدد المعاملات والعمر على صفر حتى لا تُستبعد العملات منخفضة السيولة أو التداول من مرحلة الاكتشاف، بما في ذلك عملات الميم. يقرأ CoinCarp صفحات أكبر الرابحين/الخاسرين وتصنيف الميم كمصدر اكتشاف إضافي. تُقسّم صفحات تصنيف الميم إلى دفعات متتابعة محفوظة في الحالة (20 صفحة كحد أقصى افتراضياً، و50 في إعداد GitHub Actions الحالي)، حتى لا تحتكر عملية الاكتشاف وقت الماسح؛ وتُدمج النتائج المرحلية ولا تُهمل العملات المؤجلة. في إعداد التشغيل الحالي، تبقى عملات الميم ضمن المرشحين مثل غيرها لأن حدود السيولة والحجم والعمر وعدد المعاملات مضبوطة على صفر. لا نفعّل `MEME_MODE` هنا لأنه يضع كل مجمعات DEX في فئة المخاطر العالية، وليس الميمكوينز وحدها؛ وهذا كان يضيف انزلاقاً احتياطياً إلى العملات العادية أيضاً. لا يعني إدراج العملة أنها فرصة قابلة للتنفيذ: تظل مطابقة هوية العقد، ووجود عرض DEX فعلي، وعمق دفتر أوامر CEX لكامل حجم الصفقة، وصافي ربح موجب مؤكد بعد الرسوم والانزلاق شروطاً إلزامية.

## ماسح PAPER الشامل: CEX↔DEX وCEX↔CEX وFunding

يعمل workflow `paper-agent` كل 15 دقيقة ويشغّل ماسح CEX↔DEX الموجود مع إضافة مقارنة CEX↔CEX بين BingX وLBank وBinance وBybit وOKX وKuCoin وKraken وCoinbase. لا يحل هذا المسار محل `arb_run.py` أو مراقب إدراجات BingX؛ كلاهما يبقى مستقلاً.

- تُفحص كل اتجاهات الشراء والبيع بين منصتين، ثم يُتحقق من عمق دفتر الأوامر بشراء ميزانية USDT محددة وبيع **كمية الأصل نفسها** على المنصة الأخرى.
- تُخصم رسوم taker لكل منصة من بيانات CCXT عندما تكون متاحة، وإلا تستخدم تقديرات الرسوم المعرفة في `agent.py`.
- الحد الافتراضي لحجم التداول اليومي هو صفر، لذلك لا تُستبعد العملة بسبب حجم منخفض أو بيانات حجم غير متاحة. يمكن ضبط `MIN_CEX_QUOTE_VOL` اختيارياً.
- `MIN_CEX_ARB_PCT` يحدد صافي النسبة الأدنى بعد الرسوم (الافتراضي 1%)، و`CEX_CEX_SIZE_USD` يحدد ميزانية PAPER (الافتراضي 5 USDT).
- Funding Rates تظهر في قسم معلومات منفصل من أسواق العقود الدائمة على BingX/Binance/Bybit؛ ليست فرص Spot ولا تدخل في حساب ربح Spot.
- Gate.io مستبعدة. جميع المسارات قراءة عامة ومحاكاة فقط: لا أوامر، ولا مفاتيح تداول، ولا توقيع أو تحويلات.
- صافي CEX↔CEX لا يشمل رسوم السحب/الشبكة أو زمن نقل الأصل أو توافر الإيداع والسحب أو رصيد الحسابين؛ لذلك لا يمثل ربحاً قابلاً للتحقق تلقائياً.

## التشغيل والاختبارات

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python arb_run.py
```

يتطلب التشغيل الفعلي `TELEGRAM_TOKEN` و`TELEGRAM_CHAT_ID` لإرسال التنبيهات. يمكن ضبط المنصات والشبكات وحجم الصفقة والرسوم عبر متغيرات البيئة وإعدادات مستودع GitHub. مفاتيح API الاختيارية تُحفظ كأسرار في إعدادات GitHub Actions، لا في الملفات.

يستخدم CCXT مجمع اتصالات HTTP بسعة تصل إلى 64 اتصالاً قابلاً لإعادة الاستخدام، من دون رفع التزامن بين طلبات كل منصة. يعتمد مراقب الإدراج والحذف على تصنيف Spot الصريح نفسه المستخدم في الماسح، ويرفض الأسواق المشتقة أو ذات النوع غير المعروف. تُستخدم بيانات ticker ذات نافذة 24 ساعة المتحركة عبر `rolling=True` في Binance spot فقط؛ تبقى بقية منصات CEX على واجهاتها الحالية. مفتاح Jupiter `JUPITER_API_KEY` اختياري ويُمرر من سر GitHub Actions عند توفره.

`ORDERBOOK_DEPTH` يحدد عدد مستويات دفتر الأوامر التي تُفحص (الافتراضي 100، والحد البرمجي 500؛ محول LBank يقيّده إلى 200). تُجزّأ دفعات Telegram الطويلة تلقائياً إلى رسائل ضمن الحد الآمن.

## مسح الأربيتراج بين منصات CEX

يعمل مسار إضافي للقراءة فقط على مقارنة السعر بين منصات CEX المهيأة، بشرط أن يكون زوج التداول بنفس عملة التسعير. تُرتّب المرشحات أولياً بعد رسوم المنصتين، ثم يُفحص دفتر الشراء للحجم المحدد، ويُطلب عمق بيع يغطي **كمية العملة نفسها** التي أمكن شراؤها. لا يُرسل التنبيه إلا بعد هذا الفحص واحتساب الرسوم والتكلفة الثابتة المقدّرة.

الإعدادات الاختيارية: `CEX_CEX_ENABLED=1`، و`CEX_CEX_MIN_NET_PCT=0.5`، و`CEX_CEX_MAX_PAIRS=60`. تنبيهات CEX–CEX توضح أن أرصدة الحسابات وحالة الإيداع والسحب والتحويل غير مؤكدة؛ لا تعني قابلية التحويل ولا تنفذ أي صفقة.

## التشغيل: GitHub Actions أو VPS دائم

- GitHub Actions يبقى خياراً احتياطياً/تجريبياً بجدولة كل 20 دقيقة، وليس مناسباً لاقتناص فرص تختفي خلال ثوانٍ.
- أضيف مشغّل VPS مستمر `persistent_runner.py` يعمل في عملية واحدة، يمنع التداخل بقفل نظامي، ويحافظ على حالة العملية. `ARB_LOOP_INTERVAL_SECONDS=15` يحدد أقل مهلة بعد انتهاء الفحص؛ لا يضمن دورة كاملة كل 15 ثانية إذا استغرق الفحص وقتاً أطول.
- ملفات systemd ونموذج البيئة ومثبت Ubuntu موجودة في `deploy/`. لا يمكن تشغيل VPS من GitHub؛ يجب توفير خادم Linux، إعداد `/etc/arb-bot.env` محلياً، ثم تفعيل الخدمتين.
- أضيف `market_ws.py` لاستقبال أفضل bid/ask العام عبر WebSockets من Binance وOKX وBybit لقائمة رموز محددة، مع إعادة اتصال وتخزين محلي مؤقت. هذه المرحلة تسجل بيانات WebSocket في cache مستقل ولا تستبدل بعدُ دفتر الأوامر/تأكيد السعر داخل محرك الفرص؛ لا تُستخدم cache كعرض قابل للتنفيذ ولا تُرسل فرصة اعتماداً عليها وحدها.
- ابدأ بقائمة صغيرة في `WS_SYMBOLS` لتجنب حدود الاشتراك ومعدلات الرسائل. لا توجد حاجة لمفاتيح تداول؛ هذه الاتصالات عامة للقراءة فقط.

يستخدم الماسح واجهة DexScreener مباشرة بالفعل، ويحافظ على عناوين CoinCarp التكميلية في ملف الحالة لمدة محدودة؛ لم تُضف مكتبة وسيطة أو تخزين لأسعار/عروض DEX لأنهما قد يصبحان قديمين قبل التأكيد النهائي.

إعداد `REQUIRE_CONFIRMED_NETWORK=0` يبقي توفر الإيداع والسحب على CEX غير مفحوص، كما هو مطلوب؛ التنبيه يوضح ذلك ولا يدّعي تأكيد قابلية التحويل. لا تغيّر هذا الإعداد أو تضف أي تنفيذ تداول آلي.

## حدود جودة الفرص

- الحدود الافتراضية تقلل المجمعات الضعيفة، لكنها لا تضمن الربحية أو إمكانية التحويل بين المنصات.
- لا تُرسل فرصة إلا بعد تأكيد عرض DEX وعمق دفتر CEX للحجم المحدد وبعد احتساب الرسوم والانزلاق والتكاليف المعروفة.
- تُفحص حالة الإيداع/السحب من بيانات الشبكات التي تعلنها المنصة عندما تكون متاحة، مع مطابقة العقد/عنوان mint واشتراط أن تكون الحالة صريحة ومفتوحة. إذا لم توفر المنصة بيانات موثوقة أو لم تتطابق الهوية، تُرفض المطابقة عند `REQUIRE_CONFIRMED_NETWORK=1`. على Solana يُستخدم عنوان mint نفسه، ولا تُقبل حالة مجهولة.
- لا تضع مفاتيح API في المستودع؛ استخدم GitHub Actions Secrets، ويفضّل مفاتيح قراءة فقط عند الحاجة.

## ملاحظات تشغيلية

- إذا تعذر التحقق من هوية العقد، أو لم يتوفر عرض DEX، أو لم يكفِ عمق دفتر CEX، يُحذف المرشح ولا يُرسل تنبيه.
- قد تتفاوت تغطية الأسواق بسبب قيود واجهات المنصات والشبكات، ودعم DexScreener وCoinGecko، وإتاحة واجهات مزودي الأسعار.
- عند غياب بيانات حجم أو سيولة من المصدر لا تُستخدم قيمة بديلة كحد أدنى؛ يظل اختبار التنفيذ الفعلي إلزامياً.


## وكيل الذكاء الاصطناعي الاختياري (OpenRouter)

أضيفت طبقة مراجعة استشارية بعد انتهاء محرك التحقق الحتمي من الفرص. تستخدم OpenRouter Auto Router افتراضياً، ويمكن تغيير النموذج عبر `OPENROUTER_MODEL`.

- أضف `OPENROUTER_API_KEY` إلى GitHub Actions Secrets لتفعيل المراجعة.
- `AI_REVIEW_ENABLED=0` يعطّل المراجعة؛ وعند غياب المفتاح يستمر الماسح كما كان.
- يراجع الوكيل التنبيهات المؤهلة فقط، ولا يجلب أسعاراً ولا يحسب الربح ولا يغيّر ترتيب/أهلية الفرص ولا ينفذ تداولاً.
- عند تعطل المزود أو رجوع استجابة غير صالحة، تُرسل التنبيهات الأصلية دون تعديل.
- أضف المفتاح من Settings → Secrets and variables → Actions → New repository secret. لا تضعه في ملفات المستودع.

اختبارات الطبقة: `python -m unittest discover -s tests -p 'test_ai_review.py' -v`.


## Exchange exclusion
Gate.io (CCXT IDs `gate` and `gateio`) is explicitly disabled in the scanner. It is filtered even if the repository-level `EXCHANGES` variable still contains it, and Gate fee variables are no longer passed by the workflow. No Gate.io market scanning or Gate.io opportunity alerts should be produced by this version.


## MEV Intelligence Observer (disabled for Spot-only operation)

The repository retains the experimental read-only MEV observer code and its tests for reference, but its scheduled GitHub Actions workflow is intentionally disabled. The automatic service is the Spot CEX–DEX scanner only; it does not monitor pending mempool transactions, submit trades, sign transactions, or transfer funds.


## مصادر الأربيتراج الخارجية (إضافية وليست مرجع تنفيذ)

### Genesis Arbitrage API
- أضيف موصل قراءة فقط لنقطتي `/arbitrage/spot-spot` و`/arbitrage/dex-spot`؛ الأخيرة قد تتطلب خطة Pro/Max.
- أضف سر GitHub Actions باسم `GENESIS_API_KEY`، ويمكن تعطيل DEX عبر `GENESIS_DEX_ENABLED=0`. لا تضع المفتاح داخل الكود.
- تُستخدم النتائج لاكتشاف الرموز فقط. تُرفض أي إشارة يظهر فيها Gate/Gate.io في أي طرف، ثم يعيد الماسح التحقق من هوية العقد والسوق ودفتر الأوامر وعرض DEX وصافي التكاليف. لا تُعامل نسبة السبريد الخارجية كربح مضمون.
- تُخزّن قائمة الرموز مؤقتاً وفق `GENESIS_CACHE_TTL_SECONDS` (الافتراضي 300 ثانية، والحد الأدنى 60 ثانية). أخطاء 403/429/503 لا توقف الماسح.

### ArbitrageScanner API
الموصل الموجود سابقاً يستعمل `ARBITRAGESCANNER_API_KEY` ويستورد فرص spot-spot كرموز مراقبة فقط. لا يُسمح لبيانات المزود بتجاوز فحوص الماسح الداخلية أو فلتر Gate.

### المصادر الأخرى من القائمة
- **P2P.Army:** تم ربط API الموثق في مراقب منفصل كل 10 دقائق. يجمع فروق أسعار P2P بين منصات مختلفة للعملة المحلية المحددة، ويعرض السعة الإعلانية المشتركة كمعلومة فقط. لا يدخل في فرص Spot CEX/DEX ولا يحسب ربحاً قابلاً للتنفيذ.
- **CryptoSpread / SpreadScan:** لم يظهر API عام موثق أو صلاحية ربط بيانات حساب؛ لذلك لم نكشط واجهات الدخول أو ننسخ قواعد بيانات خاصة. طُبقت المبادئ القابلة للتحقق داخل المحرك: VWAP حسب حجم الصفقة، فحص عمق دفتر الأوامر، الرسوم والتكاليف، وسجل الفرص. لا توجد حالياً احتمالية تقارب إحصائية 14 يوماً ولا تنبيه خروج آلي.
- **DexCexRadar:** لا يوجد feed/API عام موثق في الصفحة العامة. مبادئ CEX↔CEX وCEX↔DEX، عمق الدفتر، مقارنة عروض المجمعات والتحقق من المسار موجودة في محركنا المستقل؛ لا نسحب إشاراته الخاصة ولا ندعي اتصالاً بخوادمه.
- **VoltArb:** لا يوجد API عام موثق لبيانات Scanner/Tracker. نستخدم المبادئ المناسبة لوضع Spot فقط: دفاتر الأوامر، VWAP، التكاليف، حالة الشبكة وسجل PAPER. لم نفعّل Spot-Futures أو Futures-Futures أو التمويل/الرافعة لأنها خارج نطاق Spot فقط.
- **BJF Crypto Arbitrage Scanner المجاني:** تطبيق Windows مستقل؛ لا يوجد API معلن للنسخة المجانية. لا يجري كشط واجهة التطبيق أو هندسة عكسية له.
- **CexDexSpreadScanner Telegram:** لا تُقرأ قنوات خاصة عبر userbot أو جلسات شخصية؛ يلزم Bot API مصرح به أو webhook رسمي قبل الربط.

لا توجد مفاتيح Genesis أو ArbitrageScanner داخل المستودع. من دون مفاتيح API صالحة سيستمر البوت بمصادره الحالية دون توقف، ولن تظهر نتائج هذين المزودين. هذه الموصلات لا تنفذ أوامر تداول أو تحويلات.


## BSC token-security screening (GoPlus)

Inspired by the public research approach documented in [arbincept/bsc-arbitrage-scanner](https://github.com/arbincept/bsc-arbitrage-scanner) (MIT; no source code copied), this bot now performs a separate GoPlus security check for BSC contracts before confirming a BSC CEX–DEX candidate.

- Requires a complete GoPlus response for honeypot, cannot-sell-all, blacklist, buy-tax and sell-tax fields; missing/partial data is treated as unknown and rejected, not as a clean token.
- Rejects honeypot/blacklisted/cannot-sell-all tokens and tokens whose reported buy or sell tax exceeds `GOPLUS_MAX_TAX_PCT` (default 10%).
- Applies buy tax plus transfer tax to the DEX→CEX quantity, and transfer tax plus sell tax to the CEX→DEX quote quantity.
- Results are cached in-process for `GOPLUS_CACHE_TTL_SECONDS` (default 3600 seconds).
- Controlled by `GOPLUS_ENABLED` (default `1`). Set to `0` only if you deliberately want to disable this additional BSC security gate. An optional GoPlus access token can be stored as the GitHub Actions secret `GOPLUS_ACCESS_TOKEN`.

This is a conservative provider-based screen, not an audit or guarantee that a token is safe. Provider outages/partial responses can reduce BSC alerts because unknown contracts fail closed.

## External repository review notes

- `KVasquesMoviaUTN/cex-dex-arbitrage-challenge`: MIT-licensed Go design with block-triggered updates, worker-pool backpressure, decimal arithmetic, CEX order-book depth and Uniswap Quoter simulation. Useful architecture reference; not copied into this Python bot.
- `ericeric0101/DexCex_bot`: broad discovery workflow and contract-address cross-checking are useful ideas. No repository license was found during review, and the checked-in source contains a credential-like Graph endpoint URL; do not reuse that credential or copy its source without permission. Its live mode requires exchange and wallet secrets, so this bot remains read-only.
- `LinUxTo5re/all_in_one_code_4_all_exchanges-cex-dex`: README explicitly says the repository is no longer maintained; no license file was found. Not imported.
- `arbincept/bsc-arbitrage-scanner`: MIT-licensed BSC/Kyber/GoPlus/DexScreener research scanner. Its published code treats missing GoPlus data as zero tax/clean and does not reject unknown liquidity; this bot deliberately uses stricter fail-closed handling instead.
- `almienava/crypto-arbitrage-scanner`: README describes the Arbitradar hosted product, AI confidence claims and future API/webhook roadmap; no verifiable source-level feed interface was identified. Not scraped or treated as a data API.
- `BitMorphX/crypto_arbitrage_tracker_alert`: Apache-2.0 ticker-price demo limited to top-50 assets and Binance/Coinbase/Kraken; it compares spot ticker prices without order-book VWAP, transfer status, DEX routes or full cost accounting. Its alert logic is not suitable as an arbitrage confirmation engine.


## تكامل منظومة وكلاء الذكاء الاصطناعي (قراءة فقط)

أضيف ملف `agent_ecosystem.py` لتوثيق القدرات والتكاملات الممكنة بطريقة صريحة وآمنة. شغّله عبر:

```bash
python agent_ecosystem.py
python -m unittest discover -s tests -v
```

**الموصلات المتاحة بالفعل عبر CCXT في الماسح عند وجود المنصة في `EXCHANGES`:**
- OKX وBinance وKraken وBingX: بيانات الأسواق ودفاتر الأوامر ضمن خط المسح الحالي؛ لا حاجة إلى تشغيل Agent Trade Kit/CLI منفصل لتكرار نفس جلب البيانات.
- OKX Agent Trade Kit وBinance Agent Skills وKraken CLI وBingX AI: مسجلة كخيارات تكامل أصلية، لكن لم تُثبت حزمها ولا تُربط مفاتيحها. لا يتم استدعاء أدواتها التجارية.

**طبقة الوكيل وأطر العمل:**
- OpenRouter AI advisory الحالي هو طبقة المراجعة الاختيارية بعد التحقق الحتمي؛ لا يكتشف الأسعار ولا يقرر أهلية الفرصة.
- ElizaOS وOlas وVirtuals وGriffain وWayfinder مسجلة كأطر/خدمات خارجية للدراسة؛ لم يتم تضمين runtimes الخاصة بها في عملية Python أو تشغيل وكلاء مستقلين منها.

**المنصات التجارية ومشاريع GitHub:**
- ArbitrageScanner يبقى موصلاً اختيارياً عبر مفتاحه إذا كانت واجهة الحساب والخطة تدعمها. SuperBots وPionex وCryptohopper وHaasOnline وBitsgap و3Commas مسجلة كمنتجات خارجية غير متصلة؛ لا توجد مفاتيح أو عقود API مفترضة.
- مستودعات GitHub المذكورة مسجلة كمراجع فقط. Freqtrade/FreqAI وJesse مراجع للبحث والاختبار الخلفي، وليسا محرك تنفيذ داخل هذا الماسح.
- لا ننسخ كوداً غير مرخص أو غير مدقق، ولا نستورد مفاتيح أو إعدادات من مستودعات عامة.

**حدود الأمان:** لا أوامر شراء/بيع، لا توقيع معاملات، لا سحب أو تحويل أموال. Gate.io مستبعد من قائمة المنصات حتى لو ظهر ضمن متغير البيئة. لا يعني إدراج اسم خدمة أنها متصلة بحساب أو أن API الخاص بها مفعّل.


## اكتشاف الأربيتراج الثلاثي (Ticker leads)

أضيف ماسح قراءة فقط لدورات Spot ثلاثية داخل المنصة نفسها (مثل USDT → أصل A → أصل B → USDT). يستخدم أفضل bid/ask المتاحين ويخصم رسوم المنصة التقديرية لكل ساق، ثم يسجل عدد المسارات المرشحة في سجل التشغيل. هذه **إشارات أولية فقط** وليست فرصاً قابلة للتنفيذ: لا تُرسل إلى Telegram ولا تدخل في عدد الفرص المؤكدة لأنها لم تخضع بعد لاختبار عمق دفتر الأوامر لكل ساق، وحدود حجم الصفقة، وتوفر الأرصدة.

الإعدادات: `TRIANGULAR_ENABLED=1`، `TRIANGULAR_MIN_NET_PCT=0.2`، `TRIANGULAR_MAX_LEADS=100`. يمكن تعطيل الاكتشاف بوضع `TRIANGULAR_ENABLED=0`. لا يضيف هذا المسار أي تداول أو تحويل تلقائي.


## Independent multi-agent AI advisory (optional)

When `OPENROUTER_API_KEY` is configured, the scheduled scanner can run three independent specialist reviews in parallel:
- Security/token-risk reviewer.
- Network and transfer-route reviewer.
- Data-quality and execution-evidence reviewer.

A deterministic supervisor merges only short notes returned by the specialists. Partial provider failures do not remove alerts. The AI layer cannot discover candidates, change prices or net profit, change eligibility, suppress alerts, or execute trades. The feature is enabled in the GitHub Actions workflow with `AI_MULTI_AGENT_ENABLED=1`; it makes up to three OpenRouter requests per alert batch, so provider usage may incur API charges. If the key is absent or the provider fails, original alerts are preserved and the deterministic scanner continues.

## Independent API credentials for each AI specialist

All nine language-model specialists can use separate API credentials and OpenAI-compatible endpoints:
- Security: `AI_SECURITY_API_KEY`, `AI_SECURITY_API_URL`, `AI_SECURITY_MODEL`.
- Route: `AI_ROUTE_API_KEY`, `AI_ROUTE_API_URL`, `AI_ROUTE_MODEL`.
- Data quality: `AI_DATA_API_KEY`, `AI_DATA_API_URL`, `AI_DATA_MODEL`.
- Net-profit evidence: `AI_NET_PROFIT_API_KEY`, `AI_NET_PROFIT_API_URL`, `AI_NET_PROFIT_MODEL`.
- Liquidity depth: `AI_LIQUIDITY_DEPTH_API_KEY`, `AI_LIQUIDITY_DEPTH_API_URL`, `AI_LIQUIDITY_DEPTH_MODEL`.
- Market activity: `AI_MARKET_ACTIVITY_API_KEY`, `AI_MARKET_ACTIVITY_API_URL`, `AI_MARKET_ACTIVITY_MODEL`.
- Pool maturity: `AI_POOL_MATURITY_API_KEY`, `AI_POOL_MATURITY_API_URL`, `AI_POOL_MATURITY_MODEL`.
- Route consistency: `AI_ROUTE_CONSISTENCY_API_KEY`, `AI_ROUTE_CONSISTENCY_API_URL`, `AI_ROUTE_CONSISTENCY_MODEL`.
- Token identity: `AI_TOKEN_IDENTITY_API_KEY`, `AI_TOKEN_IDENTITY_API_URL`, `AI_TOKEN_IDENTITY_MODEL`.

Each role-specific key overrides `OPENROUTER_API_KEY`; when a role-specific key is absent, that reviewer falls back to the shared OpenRouter key/model/endpoint. The six numeric scoring agents remain deterministic and authoritative; their six LLM counterparts add commentary only and cannot alter scores, prices, net profit or eligibility. The nine role-specific API URLs must expose the OpenAI-compatible `/chat/completions` request/response format. Store keys only under GitHub Settings → Secrets and variables → Actions → Secrets; store non-secret endpoint/model values under Variables. Never paste keys into source files or chat. The six deterministic scoring agents continue to run without any LLM API keys; their matching AI reviewers are optional advisory layers.

The API reviews remain advisory only. Provider failures preserve the original alert; no AI provider can create opportunities, change profit/eligibility, or trade.

## Premium-style strategy and specialist-agent review (Spot / read-only)

This implementation is inspired by publicly described scanner techniques; it is an independent implementation, not copied proprietary source code.

- The existing deterministic scanner remains responsible for discovery, contract identity, DEX quotes, CEX order-book depth and net-profit calculation.
- Every already-confirmed CEX–DEX alert is additionally reviewed by six deterministic specialist agents: net-profit evidence, liquidity, market activity, pool maturity, route consistency and token identity.
- A supervisor combines their bounded scores into an explainable 0–100 advisory grade and lists missing/uncertain evidence. The score is informational only: it cannot create an opportunity, change the scanner's net-profit calculation, or override the scanner's accept/reject decision.
- Existing OpenRouter review remains an optional language-model commentary layer. It is not a source of prices or execution authority; without `OPENROUTER_API_KEY`, the deterministic scanner and specialist review continue to work.
- No exchange keys are needed for these review agents. No order placement, transaction signing, withdrawal or transfer capability is included.

The specialist review is integrated into the Telegram alert formatter in `arb_run.py`. Run `python -m unittest discover -s tests -v` to test it.

## OpenOcean read-only quote provider (optional)
- Added a quote-only adapter for OpenOcean V4 on Ethereum, BNB Chain, Base, Polygon, Arbitrum, Optimism, Avalanche and Linea.
- When enabled, the scanner compares validated OpenOcean output with KyberSwap and uses the higher quoted output for its existing order-book, fee, network-cost and profit checks.
- It calls only `/quote`; it never requests `/swap` or transaction calldata. No signing, approval, transaction or transfer capability is added.
- Disabled by default in GitHub Actions (`OPENOCEAN_ENABLED=0`) until the operator deliberately enables it after checking API availability and rate limits. Jupiter remains the Solana quote provider.
- OpenOcean quote API reference: https://docs.openocean.finance/docs/overview/fetching-quote

## PancakeSwap discovery and Bitget Wallet handoff (read-only)

- PancakeSwap pools returned by the existing DexScreener index are identified by their DEX ID and labeled separately in Telegram/dashboard alerts. This is indexed discovery, not exhaustive PancakeSwap coverage or a first-party PancakeSwap API integration.
- For matching pools on BNB Chain and Ethereum, alerts/dashboard expose a Bitget Wallet DApp-browser link to the PancakeSwap token pair for manual review only.
- No wallet account connection, private key, seed phrase, signature, approval, calldata, order submission or transfer is performed or stored.
- Independently verify token contract, chain, quote, price impact, fees, liquidity and route in the wallet before any manual action.


## Paper signal persistence and risk evidence

- Every confirmed CEX-DEX and CEX-CEX signal is observed across subsequent scanner cycles. The ledger records whether it remains present after 15 seconds and snapshots its net spread at the first subsequent scan at/after 1 minute and 5 minutes.
- Telegram `/paper` reports disappearance rates and strategy-level observations. This is quote persistence analysis, not order-fill simulation: it does not claim realized PnL or include execution latency, market impact, or actual fills.
- A deterministic risk evidence summary combines the existing GoPlus, Honeypot.is and TokenSniffer parser results. Missing providers, incomplete simulations, and unreported owner controls remain unknown; the summary is evidence coverage, not a safety certification.
- Automatic changes to profit thresholds or risk weights are intentionally disabled. Historical samples must be sufficiently numerous and validated out-of-sample before changing production acceptance rules.
- WebSocket depth is now consumed by the executable-size VWAP path when a fresh, sufficiently deep snapshot exists: Binance partial depth-20, OKX books5, and Bybit orderbook.50. Missing, stale, crossed, or insufficient-depth snapshots fall back to REST/CCXT; the scanner never treats a partial book as a full fill. A dynamic watchlist ranks USDT spot markets by observed CEX volume and caps subscriptions (default 40). Coverage is limited to that watchlist and provider stream limits, not every listed market.


## P2P.Army observer (separate from Spot CEX/DEX)

- Optional read-only P2P cross-market observer using the documented P2P.Army API `POST /get_p2p_order_book`.
- Uses only derived spread summaries; it does not store or redistribute raw row-level ads. Credit/source link is included in Telegram alerts, consistent with the provider's published terms.
- Compares the cheapest SELL ad (buy asset) with the highest BUY ad (sell asset) across different P2P markets. It reports a gross spread only; it does not call this a confirmed Spot CEX/DEX arbitrage opportunity.
- Configure GitHub Actions Secret `P2P_ARMY_API_KEY`. Optional repository Variables: `P2P_ARMY_FIATS` (default `EGP`), `P2P_ARMY_ASSETS` (default `USDT`), `P2P_ARMY_MARKETS` (default `binance,bybit,okx,bitget,bingx,kucoin,mexc`), and `P2P_ARMY_MIN_GROSS_SPREAD_PCT` (default `0.5`).
- Workflow `p2p-army-observer` runs every 10 minutes and can also be started manually. It has its own alert cooldown and never places orders, signs, transfers, or accesses wallets.
- P2P prices are not directly comparable with Spot order books: payment methods, advertiser limits, completion rate, account eligibility, fees, settlement delays and counterparty risk remain unverified. Treat every alert as a lead for manual review.
- API docs: https://p2p.army/en/p2p-api/docs. P2P.Army requires an API key in the `X-APIKEY` header for data methods. Raw/row-level data may not be redistributed or resold; only derived aggregate indicators are used here.


## مبادئ المقارنة من CryptoSpread وDexCexRadar وVoltArb (Spot فقط)

- **السعر القابل للتنفيذ لا أفضل سعر معلن:** يحسب الماسح متوسط التنفيذ المرجح بالحجم (VWAP) عبر مستويات دفتر الأوامر، ويقارن الكمية نفسها على جهة البيع، بدلاً من الاعتماد على ticker spread وحده.
- **CEX–CEX:** يُشترط عمق شراء كافٍ، ثم يُختبر بيع نفس كمية الأصل ويُخصم رسوم المنصتين والتكلفة المقدرة، مع التحقق من مسار الشبكة.
- **CEX–DEX:** تُراجع مجمعات DEX المكتشفة، وهوية العقد، مرجع السعر، الانزلاق، الرسوم، أمان الرمز، وتأكيد عرض المسار قبل إرسال التنبيه.
- **سجل الفرص وPAPER:** تُسجل الفرص المؤكدة ولقطات المحاكاة في SQLite ويمكن مراجعتها عبر أوامر Telegram `/history` و`/paper`. السجل ليس تاريخاً كاملاً لكل تحديثات السبريد ولا ينتج احتمالات تقارب إحصائية حتى الآن.
- **لا نقل لقواعد بيانات خاصة:** أسماء المنتجات ومزايا صفحاتها ليست ترخيصاً لنسخ قواعد بيانات المشتركين أو كشط واجهات تتطلب تسجيل دخول. تُستخدم الوثائق والبيانات العامة المصرح بها فقط، وأي مصدر API جديد يحتاج مفتاحاً رسمياً وشروط استخدام واضحة.

P2P.Army API docs: https://p2p.army/en/p2p-api/docs. P2P observer is separate and has its own cooldown state; it never changes the core Spot scanner's candidate filters.
