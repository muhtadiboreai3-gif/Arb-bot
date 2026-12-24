# ماسح فرص المراجحة CEX–DEX

ماسح **تنبيهات للقراءة فقط**. لا ينشئ أوامر تداول، ولا يوقّع معاملات، ولا ينفّذ تحويلات.

## كيف يقرر إرسال التنبيه؟

1. يجمع أسواق التداول الفوري وبيانات الأسعار من منصات CEX المهيأة، ويضيف CoinCarp كمصدر اكتشاف تكميلي إلى المصادر الموجودة.
2. يبحث عن مجمعات DEX عبر DexScreener، ويستخدم عناوين CoinGecko وCoinCarp عند الحاجة للبحث بعنوان العقد.
3. لا يعتمد المرشح إلا إذا تطابق عنوان العقد ورمز العملة مع سجل CoinGecko.
4. يطلب عرضاً قابلاً للتنفيذ من KyberSwap على شبكات EVM أو عرضاً للقراءة فقط من Jupiter على Solana، ثم يتحقق من دفتر أوامر CEX وعمقه لحجم الصفقة.
5. يحسب صافي العائد بعد الرسوم وتكاليف الشبكة والانزلاق، ويرسل فقط الفرص التي تجتاز حد الربح وتأكيد التنفيذ. تتضمن رسالة Telegram العملة ومكان الشراء والبيع والشبكة والعقد.

تم ضبط فلاتر السيولة والحجم وعدد المعاملات والعمر على صفر حتى لا تُستبعد العملات منخفضة السيولة أو التداول من مرحلة الاكتشاف، بما في ذلك عملات الميم. يقرأ CoinCarp صفحات أكبر الرابحين/الخاسرين وتصنيف الميم كمصدر اكتشاف إضافي. هذا لا يعني أن كل عملة ستنتج فرصة قابلة للتنفيذ: تظل مطابقة هوية العقد، ووجود عرض DEX فعلي، وعمق دفتر أوامر CEX لكامل حجم الصفقة، وصافي ربح مؤكد بعد الرسوم والانزلاق شروطاً إلزامية. تبقى عتبة صافي الربح للميم 8% مع انزلاق إضافي 2% لتقليل التنبيهات الوهمية.

## التشغيل والاختبارات

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python arb_run.py
```

يتطلب التشغيل الفعلي `TELEGRAM_TOKEN` و`TELEGRAM_CHAT_ID` لإرسال التنبيهات. يمكن ضبط المنصات والشبكات وحجم الصفقة والرسوم عبر متغيرات البيئة وإعدادات مستودع GitHub. مفاتيح API الاختيارية تُحفظ كأسرار في إعدادات GitHub Actions، لا في الملفات.

يستخدم CCXT مجمع اتصالات HTTP بسعة تصل إلى 64 اتصالاً قابلاً لإعادة الاستخدام، من دون رفع التزامن بين طلبات كل منصة. تُستخدم بيانات ticker ذات نافذة 24 ساعة المتحركة عبر `rolling=True` في Binance spot فقط؛ تبقى بقية منصات CEX على واجهاتها الحالية. مفتاح Jupiter `JUPITER_API_KEY` اختياري ويُمرر من سر GitHub Actions عند توفره.

`ORDERBOOK_DEPTH` يحدد عدد مستويات دفتر الأوامر التي تُفحص (الافتراضي 100، والحد البرمجي 500؛ محول LBank يقيّده إلى 200). تُجزّأ دفعات Telegram الطويلة تلقائياً إلى رسائل ضمن الحد الآمن.

## مسح الأربيتراج بين منصات CEX

يعمل مسار إضافي للقراءة فقط على مقارنة السعر بين منصات CEX المهيأة، بشرط أن يكون زوج التداول بنفس عملة التسعير. تُرتّب المرشحات أولياً بعد رسوم المنصتين، ثم يُفحص دفتر الشراء للحجم المحدد، ويُطلب عمق بيع يغطي **كمية العملة نفسها** التي أمكن شراؤها. لا يُرسل التنبيه إلا بعد هذا الفحص واحتساب الرسوم والتكلفة الثابتة المقدّرة.

الإعدادات الاختيارية: `CEX_CEX_ENABLED=1`، و`CEX_CEX_MIN_NET_PCT=0.5`، و`CEX_CEX_MAX_PAIRS=60`. تنبيهات CEX–CEX توضح أن أرصدة الحسابات وحالة الإيداع والسحب والتحويل غير مؤكدة؛ لا تعني قابلية التحويل ولا تنفذ أي صفقة.

## تشغيل GitHub Actions

يشغّل workflow الفحص كل خمس دقائق، بمهلة قصوى 20 دقيقة، وحد ميزانية مسح DEX مقداره 11 دقيقة لكل تشغيل. يشغّل اختبارات الانحدار قبل الماسح، ويستعيد ملف الحالة لتدوير الرموز وتطبيق فترات التهدئة.

يستخدم الماسح واجهة DexScreener مباشرة بالفعل، ويحافظ على عناوين CoinCarp التكميلية في ملف الحالة لمدة محدودة؛ لم تُضف مكتبة وسيطة أو تخزين لأسعار/عروض DEX لأنهما قد يصبحان قديمين قبل التأكيد النهائي.

إعداد `REQUIRE_CONFIRMED_NETWORK=0` يبقي توفر الإيداع والسحب على CEX غير مفحوص، كما هو مطلوب؛ التنبيه يوضح ذلك ولا يدّعي تأكيد قابلية التحويل. لا تغيّر هذا الإعداد أو تضف أي تنفيذ تداول آلي.

## حدود جودة الفرص

- الحدود الافتراضية تقلل المجمعات الضعيفة، لكنها لا تضمن الربحية أو إمكانية التحويل بين المنصات.
- لا تُرسل فرصة إلا بعد تأكيد عرض DEX وعمق دفتر CEX للحجم المحدد وبعد احتساب الرسوم والانزلاق والتكاليف المعروفة.
- حالة إيداع/سحب CEX لا تزال غير مؤكدة افتراضياً؛ يجب التحقق منها يدوياً قبل أي تحويل.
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


## MEV Intelligence Observer (optional, read-only)

An additional workflow `.github/workflows/mev-observer.yml` watches pending EVM transaction hashes
when explicitly enabled and configured with trusted WebSocket and HTTPS RPC providers. It classifies
a small set of common DEX swap and Aave flash-loan selectors as **unverified leads**, estimates a
rough gas ceiling in the native asset, and can send Telegram alerts. It includes a read-only
`eth_call` / `eth_estimateGas` helper for explicitly supplied candidate calldata.

This observer does not calculate guaranteed backrun profit, build or submit flash-loan bundles,
sign transactions, or perform sandwich/front-running. It is not an automated MEV trading bot.
Solana's existing Jupiter quote path remains unchanged; this EVM mempool observer does not claim
to monitor Solana's private/validator-side transaction flow.

Configure repository Actions secrets `MEV_WSS_URLS_JSON` and `MEV_RPC_URLS_JSON`, optionally
`MEV_ROUTER_ADDRESSES_JSON`, and retain the existing Telegram secrets. See [MEV_README.md](MEV_README.md)
for setup, limitations, and tests. The observer is disabled when endpoints are absent.
